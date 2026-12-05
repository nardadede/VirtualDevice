import asyncio
import base64
import hashlib
import struct
import time

import pytest

from tests.agent.test_board_discovery import configured, usb
from virtualdevice.agent.port_lock import port_identity
from virtualdevice.agent.runtime import Agent
from virtualdevice.minima_image import MINIMA_BOARD, MINIMA_OFFSET, MINIMA_SIZE


UID = "0123456789ABCDEFABCDEF0123456789"
OTHER = "1" * 32


def sketch(tag=1):
    image = bytearray(b"\xff" * 128)
    struct.pack_into("<II", image, 0, 0x20008000, MINIMA_OFFSET + 65)
    image[64:68] = bytes((0x70, 0x47, tag, 0))
    return bytes(image)


class Monitor:
    is_open = False

    def open(self):
        self.is_open = True

    def close(self):
        self.is_open = False


class Hardware:
    def __init__(self, monkeypatch, tmp_path):
        from virtualdevice.agent import minima_dfu

        self.uid = hashlib.sha256(str(tmp_path).encode()).hexdigest()[:32].upper()
        self.port = str(tmp_path / "ttyACM0")
        self.ports = [usb(self.port, self.uid, 0x2341, 0x0069)]
        self.bootloaders = set()
        self.handles = []
        self.writes = []
        self.boots = []
        self.confirmed_resets = []
        self.identity = dict(chip="ra4m1", offset=MINIMA_OFFSET, size=MINIMA_SIZE,
                             usb_serial=self.uid, bootloader_sha256="a" * 64)
        self.original = sketch(1).ljust(MINIMA_SIZE, b"\xff")
        self.flash = self.original
        self.fail_writes = False
        monkeypatch.setattr("virtualdevice.agent.runtime.discover_ports", lambda _: self.ports)
        monkeypatch.setattr("virtualdevice.agent.adapters.list_ports.comports", lambda: self.ports)
        monkeypatch.setattr("virtualdevice.agent.adapters.serial.serial_for_url", self.monitor)
        monkeypatch.setattr(minima_dfu, "dfu_serials", lambda: self.bootloaders.copy())
        monkeypatch.setattr(minima_dfu, "probe", self.probe)
        monkeypatch.setattr(minima_dfu, "read", lambda uid, size: self.flash[:size] if uid == self.uid else b"")
        monkeypatch.setattr(minima_dfu, "write", self.write)
        monkeypatch.setattr(minima_dfu, "boot", self.boot)
        monkeypatch.setattr(minima_dfu, "confirm_physical_reset", self.confirmed_resets.append)
        monkeypatch.setattr(Agent, "_start_reader", lambda *_: None)

    def monitor(self, port, **kwargs):
        assert port == self.port and not self.bootloaders
        handle = Monitor()
        self.handles.append(handle)
        return handle

    def probe(self, uid):
        assert uid == self.uid
        self.bootloaders.add(uid)
        self.ports.clear()
        return self.identity.copy()

    def write(self, uid, data):
        assert uid == self.uid
        self.writes.append(data)
        self.flash = data.ljust(MINIMA_SIZE, b"\xff")
        if self.fail_writes:
            raise OSError("disconnected during DFU download")

    def boot(self, uid):
        assert uid == self.uid
        self.boots.append(uid)
        self.bootloaders.clear()
        self.ports[:] = [usb(self.port, self.uid, 0x2341, 0x0069)]


def test_minima_config_requires_uid_and_non_touch_baud(tmp_path):
    assert configured(tmp_path, "uno-r4-minima=" + UID.lower()).board_profiles[UID] == "uno-r4-minima"
    for bindings, baud in ((["uno-r4-minima=1234"], 9600), (["uno-r4-minima=" + UID], 1200),
                           (["uno-r4-minima=" + UID, "uno-r4-minima=" + UID.lower()], 9600),
                           (["esp32=" + UID.lower(), "uno-r4-minima=" + UID.upper()], 9600)):
        with pytest.raises(ValueError):
            configured(tmp_path, *bindings, baudrate=baud)


@pytest.mark.asyncio
@pytest.mark.parametrize("with_uid", [False, True])
async def test_generic_minima_cannot_trigger_bootloader_or_legacy_esp_writer(tmp_path, monkeypatch, with_uid):
    serial_number = hashlib.sha256(str(tmp_path).encode()).hexdigest()[:32].upper() if with_uid else None
    port = str(tmp_path / "ttyACM0")
    ports = [usb(port, serial_number, 0x2341, 0x0069)]
    monkeypatch.setattr("virtualdevice.agent.runtime.discover_ports", lambda _: ports)
    monkeypatch.setattr("virtualdevice.agent.adapters.serial.serial_for_url",
                        lambda *args, **kwargs: pytest.fail("1200 baud must not open the CDC interface"))
    agent = Agent(configured(tmp_path / "state", flash_port=port, baudrate=1200))
    monkeypatch.setattr(agent, "_start_reader", lambda *_: None)
    try:
        await agent.discover()
        target = next(iter(agent.devices.values()))
        assert target.board == "Generic Serial" and target.flash_offset is None
        with pytest.raises(ValueError, match="1200"):
            await target.adapter.open()
        ports[:] = [usb(port, serial_number)]  # Legacy ESP32 first, then a Minima in the same socket.
        await agent.discover()
        esp = next(d for d in agent.devices.values() if d.present)
        assert esp.board == "ESP32" and not target.present
        ports[:] = [usb(port, serial_number, 0x2341, 0x0069)]
        await agent.discover()
        assert target.present and not esp.present and target.flash_offset is None
    finally:
        await agent.stop()


@pytest.mark.asyncio
async def test_only_bound_minima_uses_dtr_and_dfu_is_not_a_serial_port(tmp_path, monkeypatch):
    hw = Hardware(monkeypatch, tmp_path)
    hw.bootloaders.update((hw.uid, OTHER))  # overlapping enumerations during re-enumeration
    hw.ports.append(usb("other-board", OTHER, 0x2341, 0x1002))
    agent = Agent(configured(tmp_path, "uno-r4-minima=" + hw.uid.lower()))
    try:
        await agent.discover()
        target, other = agent.devices.values()
        assert (target.board, target.flash_offset, target.port) == (MINIMA_BOARD, MINIMA_OFFSET, hw.port)
        assert other.board == "Generic Serial"
        hw.bootloaders.clear()
        await target.adapter.open()
        assert hw.handles[-1].dtr is True
        assert not hw.handles[-1].rts
        target.active = True
        hw.probe(hw.uid)
        await agent.discover()
        assert target.present and not target.active and not target.descriptor()["online"]
        assert target.adapter.usb_key == (0x2341, 0x0069, hw.uid)
        await target.adapter.open()
        with pytest.raises((ValueError, OSError)):
            await target.adapter.reset()
        assert not hw.boots and not hw.confirmed_resets and len(hw.handles) == 1
        hw.boot(hw.uid)
        await agent.discover()
        assert target.port == hw.port and len(agent.devices) == 2
        await target.adapter.open()
        await target.adapter.reset()
        assert hw.boots == [hw.uid, hw.uid] and not hw.writes and not target.adapter.online
    finally:
        await agent.stop()


@pytest.mark.asyncio
async def test_unknown_minima_job_restores_full_backup_from_dfu_after_restart(tmp_path, monkeypatch):
    from virtualdevice.agent import minima_dfu

    hw = Hardware(monkeypatch, tmp_path)
    monkeypatch.chdir(tmp_path)
    dfu_id = port_identity("dfu://" + hw.uid, require_present=True)
    cfg = configured(tmp_path / "state", "uno-r4-minima=" + hw.uid, ports=(hw.port,))
    agent = Agent(cfg)
    try:
        await agent.discover()
        target = next(iter(agent.devices.values()))
        device_id = target.id
        await target.adapter.open()
        upload = sketch(2)
        request = dict(job_id="bad", filename="blink.ino.bin", sha256=hashlib.sha256(upload).hexdigest(),
                       content_b64=base64.b64encode(upload).decode())
        with pytest.raises(ValueError, match="uno-r4-minima"):
            agent._firmware(request, target)
        request["filename"] = "blink.uno-r4-minima.bin"
        assert agent._firmware(request, target) == upload
        hw.fail_writes = True
        agent.journal.put("bad", device_id, "running", 0, "starting")
        await target.lock.acquire()
        target.flashing = True
        await agent._flash(target, "bad", upload)
        assert agent.journal.jobs["bad"]["status"] == "unknown" and hw.bootloaders == {hw.uid}
        assert not hw.boots and len(hw.handles) == 1
    finally:
        await agent.stop()

    monkeypatch.chdir(tmp_path / "state")
    assert port_identity("dfu://" + hw.uid, require_present=True) == dfu_id
    agent = Agent(cfg)
    try:
        hw.fail_writes = False
        await agent.discover()
        target = agent.devices[device_id]
        assert target.present and target.quarantined and not target.adapter.online
        agent.connected("new")
        request = dict(type="rollback", connection_id="new",
            epoch=2, expires_at_ms=int(time.time() * 1000) + 30000, confirm_hardware_idle=True,
            device_id=device_id, job_id="bad")
        for index, extra in enumerate(({}, {"confirm_minima_reset": False}, {"confirm_minima_reset": 1})):
            rejected = await agent.handle(dict(request, command_id="missing-reset-" + str(index), **extra))
            assert not rejected["ok"] and "RESET" in rejected["message"], rejected
        assert target.quarantined and not hw.confirmed_resets and not agent.flash_tasks
        already_written = list(hw.writes)

        def reject_unready(uid):
            assert target.lock.locked() and target.adapter.port_lock is not None and uid == hw.uid
            raise ValueError("USB device is not in DFU idle state")

        with monkeypatch.context() as attempt:
            attempt.setattr(minima_dfu, "confirm_physical_reset", reject_unready)
            rejected = await agent.handle(dict(request, command_id="busy-loader", confirm_minima_reset=True))
            assert rejected["ok"], rejected
            await asyncio.gather(*list(agent.flash_tasks))
            assert agent.journal.jobs["bad"]["status"] == "unknown"
            assert target.quarantined and hw.writes == already_written and not hw.boots
        response = await agent.handle(dict(request, command_id="restore", epoch=3, confirm_minima_reset=True))
        assert response["ok"], response
        await asyncio.gather(*list(agent.flash_tasks))
        job = agent.journal.jobs["bad"]
        assert (job["status"], job["rollback_status"]) == ("failed", "succeeded")
        assert hw.flash == hw.writes[-1] == hw.original and len(hw.flash) == MINIMA_SIZE
        assert hw.confirmed_resets == hw.boots == [hw.uid] and not target.quarantined
        await agent.discover()
        await target.adapter.open()
        assert target.port == hw.port and target.descriptor()["online"]
    finally:
        await agent.stop()


@pytest.mark.asyncio
async def test_prewrite_backup_rejection_returns_minima_to_runtime(tmp_path, monkeypatch):
    hw = Hardware(monkeypatch, tmp_path)
    hw.flash = bytes(MINIMA_SIZE)
    agent = Agent(configured(tmp_path / "state", "uno-r4-minima=" + hw.uid))
    try:
        await agent.discover()
        target = next(iter(agent.devices.values()))
        await target.adapter.open()
        agent.journal.put("bad-backup", target.id, "running", 0, "starting")
        await target.lock.acquire()
        target.flashing = True
        await agent._flash(target, "bad-backup", sketch())
        assert agent.journal.jobs["bad-backup"]["status"] == "failed"
        assert hw.boots == [hw.uid] and not hw.writes and target.adapter.online
    finally:
        await agent.stop()


@pytest.mark.asyncio
async def test_probe_refusal_after_detach_explains_physical_reset_without_booting_unknown_loader(tmp_path, monkeypatch):
    from virtualdevice.agent import minima_dfu

    hw = Hardware(monkeypatch, tmp_path)

    def reject_stock(uid):
        hw.probe(uid)  # Runtime detached, but the bootloader could not be identified.
        raise ValueError("Unrecognized stock Minima bootloader")

    monkeypatch.setattr(minima_dfu, "probe", reject_stock)
    agent = Agent(configured(tmp_path / "state", "uno-r4-minima=" + hw.uid))
    try:
        await agent.discover()
        target = next(iter(agent.devices.values()))
        await target.adapter.open()
        agent.journal.put("loader", target.id, "running", 0, "starting")
        await target.lock.acquire()
        target.flashing = True
        await agent._flash(target, "loader", sketch())
        job = agent.journal.jobs["loader"]
        assert job["status"] == "failed" and "Unrecognized stock" in job["message"]
        assert "press RESET once" in job["message"]
        assert hw.bootloaders == {hw.uid} and not hw.boots and not hw.writes and not hw.confirmed_resets
    finally:
        await agent.stop()


@pytest.mark.asyncio
async def test_dfu_only_reader_reconciles_committed_marker_without_opening_serial(tmp_path, monkeypatch):
    hw = Hardware(monkeypatch, tmp_path)
    cfg = configured(tmp_path / "state", "uno-r4-minima=" + hw.uid)
    agent = Agent(cfg)
    try:
        await agent.discover()
        target = next(iter(agent.devices.values()))
        await target.adapter.open()
        target.adapter.begin_programming("done")
        marker = target.adapter.port_lock.marker
        agent.journal.put("done", target.id, "succeeded", 100, "verified", phase="completed", integrity="verified")
        assert marker.exists()
    finally:
        await agent.stop()
    hw.probe(hw.uid)
    agent = Agent(cfg)
    try:
        await agent.discover()
        agent.running = True
        reader = asyncio.create_task(agent._read_loop(agent.devices[target.id]))
        try:
            for _ in range(50):
                if not marker.exists():
                    break
                await asyncio.sleep(0.01)
        finally:
            agent.running = False
            await reader
        assert not marker.exists() and len(hw.handles) == 1 and not hw.boots
    finally:
        await agent.stop()
