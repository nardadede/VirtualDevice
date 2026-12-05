"""Multipart API to Agent transaction with a memory-backed SWD target; no USB access."""
import asyncio
import base64
import hashlib
import struct
from types import SimpleNamespace

import httpx
import pytest

from tests.agent.test_flash import esp32_application
from tests.agent.test_core import frame
from tests.agent.test_port_lock import SerialHandle
from tests.agent.test_uno import Optiboot
from virtualdevice.agent.config import AgentConfig
from virtualdevice.agent.runtime import Agent
from virtualdevice.agent.stm32 import STM32Adapter
from virtualdevice.server.app import create_app
from virtualdevice.server.config import Settings
from virtualdevice.server.coordinator import Agent as ConnectedAgent


BASE = 0x08000000
SIZE = 512 * 1024
PROBE = "0123456789abcdef01234567"


def application(version):
    image = bytearray(512)
    struct.pack_into("<II", image, 0, 0x20020000, BASE + 0x1A1)
    image[0x1A0:0x1A4] = bytes([0, 0xBF, 0xFE, 0xE7])
    image[-1] = version
    return bytes(image)


def uno_sketch(version):
    records = []
    raw = bytearray(b"\xff" * 32256)
    for offset, data in [(0, bytes.fromhex("0C943400")), (104, bytes([0, 0, version, 0xC0]))]:
        body = bytes([len(data)]) + offset.to_bytes(2, "big") + b"\x00" + data
        records.append(":" + (body + bytes([-sum(body) % 256])).hex().upper())
        raw[offset:offset + len(data)] = data
    records.append(":00000001FF")
    return ("\r\n".join(records) + "\r\n").encode("ascii"), bytes(raw)


class MemorySWD:
    def __init__(self, adapter):
        self.flash = application(1).ljust(SIZE, b"\xff")
        self.identity = adapter._identity("112233445566778899aabbcc")
        self.corrupt_next_write = False
        self.writes = []

    async def perform(self, operation="", identity=None, path=None):
        if operation:
            assert identity == self.identity
        if operation.startswith("dump_image "):
            size = int(operation.split()[-1], 0)
            path.write_bytes(self.flash[:size])
        elif "flash write_image " in operation:
            data = path.read_bytes()
            self.writes.append(data)
            self.flash = data.ljust(SIZE, b"\xff")
            if self.corrupt_next_write:
                self.flash = self.flash[:16] + bytes([self.flash[16] ^ 1]) + self.flash[17:]
                self.corrupt_next_write = False
        else:
            assert operation in ("", "reset run")
        return self.identity


@pytest.mark.asyncio
async def test_multi_board_http_upload_readback_and_rollback(tmp_path, monkeypatch):
    app = create_app(Settings(database_path=str(tmp_path / "server.sqlite"), demo_mode=True))
    agent = Agent(AgentConfig(server="ws://localhost", agent_id="lab", name="Lab", token="key",
                  state_dir=tmp_path / "host", boards=("esp32=USB-ESP", f"nucleo-f446re={PROBE}", "uno-r3=USB-UNO")))
    monkeypatch.setattr("virtualdevice.agent.adapters.serial.serial_for_url", lambda *a, **k: SerialHandle())
    ports = [
        SimpleNamespace(device=str(tmp_path / "stm"), description="ST-LINK", vid=0x0483, pid=0x374B,
                        serial_number=PROBE),
        SimpleNamespace(device=str(tmp_path / "esp"), description="ESP32", vid=0x10C4, pid=0xEA60,
                        serial_number="USB-ESP"),
        SimpleNamespace(device=str(tmp_path / "uno"), description="Arduino Uno", vid=0x2341, pid=0x0043,
                        serial_number="USB-UNO"),
    ]
    monkeypatch.setattr("virtualdevice.agent.adapters.list_ports.comports", lambda: ports)
    monkeypatch.setattr(agent, "_start_reader", lambda device: None)
    try:
        await agent.discover()
        devices = {d.board: d for d in agent.devices.values()}
        stm, esp, uno = devices["STM32 NUCLEO-F446RE"], devices["ESP32"], devices["Arduino Uno R3"]
        assert isinstance(stm.adapter, STM32Adapter)
        target = MemorySWD(stm.adapter)
        monkeypatch.setattr(stm.adapter, "_swd", target.perform)
        avr = Optiboot()
        avr.flash[:32256] = uno_sketch(1)[1]
        bootloader = bytes(avr.flash[32256:])

        def serial_connector(**settings):
            wire = avr.serial(**settings)
            transmit = wire.write

            def send_packet(packet):
                result = transmit(packet)
                if packet[0] == 0x64:  # Only one STK_PROG_PAGE is faulty; restoration can succeed.
                    avr.corrupt = False
                return result

            wire.write = send_packet
            return wire

        monkeypatch.setattr("virtualdevice.agent.uno.serial.Serial", serial_connector)
        monkeypatch.setattr("virtualdevice.agent.uno.sleep", lambda seconds: None)
        monkeypatch.setattr("virtualdevice.agent.uno.STOCK_BOOT_SHA256", hashlib.sha256(bootloader).hexdigest())
        await stm.adapter.open()
        await esp.adapter.open()
        await uno.adapter.open()

        async with app.router.lifespan_context(app):
            coord = app.state.coordinator

            class Channel:
                async def send_json(self, frame):
                    if frame["type"] == "welcome":
                        agent.connected(frame["connection_id"])
                    else:
                        coord.ack(connection, await agent.handle(frame))

            connection = ConnectedAgent("lab", "Lab", False, Channel())
            await coord.attach(connection, coord.validate_inventory("lab", agent.inventory()), [])

            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                         base_url="http://testserver") as client:
                assert (await client.post("/api/auth/demo", json={"role": "operator"})).status_code == 200
                stm_path, esp_path, uno_path = ("/api/devices/" + d.id for d in (stm, esp, uno))
                assert (await client.get(stm_path)).json()["flash_offset"] == BASE
                assert (await client.get(esp_path)).json()["flash_offset"] == 0x10000
                assert (await client.get(uno_path)).json()["flash_offset"] == 0

                async def send(path, name, data):
                    lease = await client.post(path + "/control")
                    assert lease.status_code == 200
                    reply = await client.post(path + "/firmware", data={"epoch": lease.json()["epoch"]},
                                              files={"file": (name, data)})
                    assert reply.status_code == 202, reply.text
                    job_id = reply.json()["id"]
                    await asyncio.gather(*list(agent.flash_tasks))
                    while not agent.events.empty():
                        event = agent.events.get_nowait()
                        if event["type"] == "flash_status":
                            coord.job_report("lab", event)
                        elif event["type"] == "devices":
                            coord.inventory(connection, coord.validate_inventory("lab", event["devices"]))
                    return next(j for j in (await client.get(path + "/firmware")).json()["jobs"]
                                if j["id"] == job_id)

                filename = "app.nucleo-f446re.bin"
                assert (await send(stm_path, "app.bin", application(2)))["status"] == "failed"
                assert (await send(stm_path, filename, esp32_application()))["status"] == "failed"
                assert (await send(esp_path, filename, application(2)))["status"] == "failed"
                assert not target.writes

                accepted = await send(stm_path, filename, application(2))
                assert accepted["filename"] == filename
                assert accepted["status"] == "succeeded" and accepted["integrity"] == "verified"
                previous = target.flash
                target.corrupt_next_write = True
                failed = await send(stm_path, filename, application(3))
                assert failed["status"] == "failed" and failed["integrity"] == "failed"
                assert failed["rollback_status"] == "succeeded"
                assert failed["backup_sha256"] == hashlib.sha256(previous).hexdigest()
                assert target.flash == previous
                assert target.writes == [application(2), application(3), previous]

                text, raw = uno_sketch(2)
                bad_checksum = text.replace(b":04000000", b":04000100", 1)
                rejected = await send(uno_path, "demo.ino.hex", bad_checksum)
                assert rejected["status"] == "failed" and not avr.pages
                flashed = await send(uno_path, "demo.ino.hex", text)
                assert flashed["status"] == "succeeded" and flashed["integrity"] == "verified"
                assert flashed["size"] == len(text) and flashed["sha256"] == hashlib.sha256(text).hexdigest()
                assert avr.flash[:32256] == raw and avr.pages == [0]
                avr.corrupt = True
                text3, raw3 = uno_sketch(3)
                failed = await send(uno_path, "demo.ino.hex", text3)
                assert failed["status"] == "failed" and failed["integrity"] == "failed"
                assert failed["rollback_status"] == "succeeded"
                assert failed["backup_sha256"] == hashlib.sha256(raw).hexdigest()
                assert avr.flash[:32256] == raw and raw3 != raw
                assert avr.pages == [0, 0, 0] and avr.flash[32256:] == bootloader
    finally:
        await agent.stop()


@pytest.mark.asyncio
async def test_interrupted_stm32_restores_after_another_board_takes_its_port(tmp_path, monkeypatch):
    old_port, new_port = tmp_path / "first-port", tmp_path / "moved-port"
    old_port.touch()
    new_port.touch()
    serial_a, serial_b = (hashlib.sha256(str(p).encode()).hexdigest()[:24] for p in (old_port, new_port))

    def vcp(path, serial):
        return SimpleNamespace(device=str(path), description="NUCLEO", vid=0x0483, pid=0x374B,
                               serial_number=serial)

    ports = [vcp(old_port, serial_a)]
    monkeypatch.setattr("virtualdevice.agent.adapters.list_ports.comports", lambda: ports)
    monkeypatch.setattr("virtualdevice.agent.adapters.serial.serial_for_url", lambda *a, **k: SerialHandle())
    agent = Agent(AgentConfig(server="ws://localhost", agent_id="lab", name="Lab", token="key",
                  state_dir=tmp_path / "agent", boards=(f"nucleo-f446re={serial_a}", f"nucleo-f446re={serial_b}")))
    monkeypatch.setattr(agent, "_start_reader", lambda device: None)
    job_id = "interrupted-stm32-update"

    async def request(device, kind, command_id, **fields):
        return await agent.handle(frame(agent, kind, command_id=command_id, device_id=device.id, **fields))

    async def restore(device, command_id, epoch):
        return await request(device, "rollback", command_id, epoch=epoch, job_id=job_id, confirm_hardware_idle=True)

    try:
        await agent.discover()
        board = next(iter(agent.devices.values()))
        target = MemorySWD(board.adapter)
        original = target.flash
        update = application(2)

        async def disconnect_after_write(operation="", identity=None, path=None):
            board.adapter.check_usb_connection()
            result = await target.perform(operation, identity, path)
            if "flash write_image " in operation:
                ports.clear()
            return result

        monkeypatch.setattr(board.adapter, "_swd", disconnect_after_write)
        await board.adapter.open()
        agent.connected("current")
        assert (await request(board, "control", "original-lease", active=True))["ok"]
        ack = await request(board, "flash", "update", job_id=job_id, filename="app.nucleo-f446re.bin",
                            content_b64=base64.b64encode(update).decode(), sha256=hashlib.sha256(update).hexdigest())
        assert ack["ok"]
        await asyncio.gather(*list(agent.flash_tasks))
        job = agent.journal.jobs[job_id]
        assert job["status"] == "unknown" and job["rollback_status"] == "failed"
        assert job["backup_sha256"] == hashlib.sha256(original).hexdigest()
        assert target.writes == [update] and target.flash != original

        await agent.discover()
        assert not board.present and not (await restore(board, "missing-board", 2))["ok"]
        ports[:] = [vcp(old_port, serial_b), vcp(new_port, serial_a)]
        await agent.discover()
        assert board.present and board.port == str(new_port) and board.quarantined
        other = next(d for d in agent.devices.values() if d.port == str(old_port))
        replacement = MemorySWD(other.adapter)
        replacement.flash = application(99).ljust(SIZE, b"\xff")
        monkeypatch.setattr(other.adapter, "_swd", replacement.perform)
        monkeypatch.setattr(board.adapter, "_swd", target.perform)
        with pytest.raises(ValueError, match="unknown"):
            await other.adapter.open()
        assert not (await restore(other, "replacement-rollback", 2))["ok"]

        # A matching USB probe alone cannot authorize writing another target's backup.
        saved_identity = target.identity
        target.identity = board.adapter._identity("ffeeddccbbaa998877665544")
        assert (await restore(board, "wrong-silicon", 2))["ok"]
        await asyncio.gather(*list(agent.flash_tasks))
        assert agent.journal.jobs[job_id]["status"] == "unknown"
        assert target.writes == [update] and not replacement.writes
        target.identity = saved_identity
        assert (await restore(board, "original-silicon", 3))["ok"]
        await asyncio.gather(*list(agent.flash_tasks))
        job = agent.journal.jobs[job_id]
        assert job["status"] == "failed" and job["rollback_status"] == "succeeded"
        assert target.writes == [update, original] and target.flash == original
        assert not replacement.writes and replacement.flash == application(99).ljust(SIZE, b"\xff")
        assert board.adapter.online and not board.quarantined
        await other.adapter.open()
        assert (await request(other, "control", "replacement-lease", active=True))["ok"]
    finally:
        await agent.stop()
