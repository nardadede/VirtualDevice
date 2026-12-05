"""Multipart upload through the coordinator, Agent and DFU control transfers."""
import asyncio
import hashlib
from pathlib import Path

import httpx
import pytest

from tests.agent.test_board_discovery import configured, usb
from tests.agent.test_minima_dfu import Device as USBDevice, lab as lab
from tests.agent.test_port_lock import SerialHandle
from virtualdevice.agent.runtime import Agent
from virtualdevice.server.app import create_app
from virtualdevice.server.config import Settings
from virtualdevice.server.coordinator import Agent as ConnectedAgent


SAMPLE = (Path(__file__).resolve().parents[2] / "examples" / "arduino-uno-r4-minima"
          / "minima_lab.uno-r4-minima.bin")
APP_START = 0x4000
APP_SIZE = 240 * 1024


@pytest.mark.asyncio
async def test_minima_http_upload_and_full_restore_after_bad_dfu_download(tmp_path, monkeypatch, lab):
    _, loader, usb_bus = lab  # The USB emulator's bootloader digest is enrolled by this fixture.
    uid = hashlib.sha256(str(tmp_path).encode()).hexdigest()[:32].upper()
    loader.serial_number = uid
    runtime = USBDevice(0x0069, uid)
    runtime.extras = bytes.fromhex("09210de80300100101")
    usb_bus[:] = [runtime]

    def enter_bootloader():
        usb_bus[:] = [loader]

    def boot_application():
        usb_bus[:] = [runtime]

    runtime.detached = enter_bootloader
    loader.detached = boot_application
    port = usb(str(tmp_path / "minima-cdc"), uid, 0x2341, 0x0069)
    monkeypatch.setattr("virtualdevice.agent.adapters.list_ports.comports",
                        lambda: [port] if runtime in usb_bus else [])
    monkeypatch.setattr("virtualdevice.agent.adapters.serial.serial_for_url", lambda *a, **kw: SerialHandle())

    sample = SAMPLE.read_bytes()
    boot_region = bytes(loader.flash[:APP_START])
    # Keep the emulator's non-erased tail, including the very last application block.
    loader.flash[APP_START:APP_START + len(sample)] = sample
    loader.flash[APP_START + len(sample) - 1] ^= 1
    old_flash = bytes(loader.flash[APP_START:])
    assert len(old_flash) == APP_SIZE

    agent = Agent(configured(tmp_path / "agent", auto_boards=True))
    app = create_app(Settings(database_path=str(tmp_path / "server.sqlite"), demo_mode=True))
    try:
        await agent.discover()
        target, = agent.devices.values()
        await target.adapter.open()
        async with app.router.lifespan_context(app):
            coord = app.state.coordinator

            class Channel:
                async def send_json(self, message):
                    if message["type"] == "welcome":
                        agent.connected(message["connection_id"])
                    else:
                        coord.ack(connection, await agent.handle(message))

            connection = ConnectedAgent("lab", "Lab", False, Channel())
            await coord.attach(connection, coord.validate_inventory("lab", agent.inventory()), [])
            path = "/api/devices/" + target.id
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
                assert (await client.post("/api/auth/demo", json={"role": "operator"})).status_code == 200
                info = (await client.get(path)).json()
                assert (info["board"], info["flash_offset"], info["simulated"]) == ("Arduino Uno R4 Minima", 0x4000, False)

                async def upload(image):
                    lease = await client.post(path + "/control")
                    assert lease.status_code == 200, lease.text
                    reply = await client.post(path + "/firmware", data={"epoch": lease.json()["epoch"]},
                                              files={"file": (SAMPLE.name, image)})
                    assert reply.status_code == 202, reply.text
                    await asyncio.gather(*list(agent.flash_tasks))
                    while not agent.events.empty():
                        event = agent.events.get_nowait()
                        if event["type"] == "flash_status":
                            coord.job_report("lab", event)
                        elif event["type"] == "devices":
                            coord.inventory(connection, coord.validate_inventory("lab", event["devices"]))
                    history = (await client.get(path + "/firmware")).json()["jobs"]
                    return next(job for job in history if job["id"] == reply.json()["id"])

                installed = await upload(sample)
                assert (installed["status"], installed["integrity"]) == ("succeeded", "verified"), installed
                assert installed["sha256"] == hashlib.sha256(sample).hexdigest()
                assert installed["backup_sha256"] == hashlib.sha256(old_flash).hexdigest()
                previous = bytes(loader.flash[APP_START:])
                assert previous[:len(sample)] == sample and previous != old_flash
                assert usb_bus == [runtime]

                # Acknowledge one USB download but leave one stored byte corrupted.
                # The next download must be able to write that same block correctly.
                transfer = loader.ctrl_transfer
                loader.corrupt = True

                def corrupt_first_block(kind, request, value, index, data, timeout):
                    result = transfer(kind, request, value, index, data, timeout)
                    if (kind, request) == (0x21, 1):
                        loader.corrupt = False
                    return result

                monkeypatch.setattr(loader, "ctrl_transfer", corrupt_first_block)
                loader.transfers.clear()
                failed = await upload(sample)
                assert (failed["status"], failed["integrity"], failed["rollback_status"]) == (
                    "failed", "failed", "succeeded"), failed
                assert failed["backup_sha256"] == hashlib.sha256(previous).hexdigest()
                assert bytes(loader.flash[APP_START:]) == previous
                assert bytes(loader.flash[:APP_START]) == boot_region
                downloads = [block for kind, request, block, _ in loader.transfers if (kind, request) == (0x21, 1)]
                restore_blocks = list(range(APP_SIZE // 64))
                assert downloads[-len(restore_blocks):] == restore_blocks
                assert usb_bus == [runtime] and (await client.get(path)).json()["online"]
    finally:
        await agent.stop()
