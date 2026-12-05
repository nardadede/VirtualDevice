"""Arduino Micro multipart uploads through discovery, the Agent journal and emulated AVR109."""
import asyncio
import hashlib
import os
from pathlib import Path

import httpx
import pytest

from tests.agent.fake_micro import Board, OLD, PAGE, SIZE
from tests.agent.test_board_discovery import configured
from tests.agent.test_port_lock import SerialHandle
from tests.agent.test_uno_hex import EOF, record
from virtualdevice.agent.runtime import Agent
from virtualdevice.micro_image import decode_micro_hex
from virtualdevice.server.app import create_app
from virtualdevice.server.config import Settings
from virtualdevice.server.coordinator import Agent as ConnectedAgent


SAMPLE = Path(__file__).resolve().parents[2] / "examples/arduino-micro/micro_lab.micro.ino.hex"


@pytest.mark.parametrize("fault", ["readback", "disconnect"])
async def test_micro_demo_hex_and_recovery(tmp_path, monkeypatch, fault):
    board = Board()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PROGRAMDATA", str(tmp_path))
    if os.name != "nt":
        (tmp_path / board.boot.device).touch()  # Recovery requires an enumerated device node to exist.
    monkeypatch.setattr("virtualdevice.agent.adapters.list_ports.comports", lambda: board.ports)
    monkeypatch.setattr("virtualdevice.agent.adapters.windows_micro_sockets",
                        lambda: {(p.device, p.vid, p.pid): p.location.split(":")[0] for p in board.ports})
    monkeypatch.setattr("virtualdevice.agent.runtime.minima_dfu.dfu_serials", set)
    monkeypatch.setattr("virtualdevice.agent.adapters.serial.serial_for_url", lambda *args, **kwargs: SerialHandle())
    monkeypatch.setattr("virtualdevice.agent.micro.serial.Serial", board.wire)
    agent = Agent(configured(tmp_path / "agent", auto_boards=True))
    monkeypatch.setattr(agent, "_start_reader", lambda device: None)
    app = create_app(Settings(database_path=str(tmp_path / "server.sqlite"), demo_mode=True))
    try:
        await agent.discover()
        device, = agent.devices.values()
        await device.adapter.open()
        async with app.router.lifespan_context(app):
            server = app.state.coordinator

            class Channel:
                async def send_json(self, frame):
                    if frame["type"] == "welcome":
                        agent.connected(frame["connection_id"])
                    else:
                        server.ack(connection, await agent.handle(frame))

            connection = ConnectedAgent("lab", "Lab", False, Channel())
            await server.attach(connection, server.validate_inventory("lab", agent.inventory()), [])
            path = "/api/devices/" + device.id
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
                (await client.post("/api/auth/demo", json={"role": "operator"})).raise_for_status()
                info = (await client.get(path)).json()
                assert (info["board"], info["flash_offset"], info["simulated"]) == ("Arduino Micro", 0, False)

                async def job_state(job_id):
                    await asyncio.gather(*agent.flash_tasks)
                    while not agent.events.empty():
                        event = agent.events.get_nowait()
                        if event["type"] == "flash_status":
                            server.job_report("lab", event)
                        elif event["type"] == "devices":
                            server.inventory(connection, server.validate_inventory("lab", event["devices"]))
                    jobs = (await client.get(path + "/firmware")).json()["jobs"]
                    return next(job for job in jobs if job["id"] == job_id)

                async def install(filename, payload):
                    lease = await client.post(path + "/control")
                    lease.raise_for_status()
                    reply = await client.post(path + "/firmware", data={"epoch": lease.json()["epoch"]},
                                              files={"file": (filename, payload)})
                    assert reply.status_code == 202, reply.text
                    return await job_state(reply.json()["id"])

                sketch = SAMPLE.read_bytes()
                installed = await install(SAMPLE.name, sketch)
                assert (installed["status"], installed["integrity"]) == ("succeeded", "verified"), installed
                assert installed["sha256"] == hashlib.sha256(sketch).hexdigest()
                assert installed["backup_sha256"] == hashlib.sha256(OLD).hexdigest()
                expected = decode_micro_hex(sketch)
                assert board.flash[:SIZE] == expected and board.app in board.ports

                board.corrupt = fault == "readback"
                board.disconnect = fault == "disconnect"
                other = b"\n".join((record(data=b"\x01\xc0\xff\xff\x00\x00"), record(PAGE, data=b"\xae"), EOF))
                failed = await install("other.micro.ino.hex", other)
                assert board.opens == ["COM3", "COM8", "COM3", "COM8"]
                if fault == "readback":
                    assert failed["integrity"] == "failed", failed
                else:
                    assert (failed["status"], failed["rollback_status"]) == ("unknown", "failed"), failed
                    assert board.flash[:SIZE] != expected and board.flash[SIZE:] == b"\x72" * 4096
                    board.disconnect = False
                    await agent.discover()
                    await job_state(failed["id"])
                    assert (await client.get(path)).json()["port"] == "caterina://COM8"
                    rollback = f"{path}/firmware/{failed['id']}/rollback"
                    denied = await client.post(rollback, json={"confirm_hardware_idle": True})
                    assert denied.status_code == 422 and board.opens.count("COM8") == 2
                    recovered = await client.post(rollback, json={
                        "confirm_hardware_idle": True, "confirm_micro_same_board": True})
                    assert recovered.status_code == 202, recovered.text
                    failed = await job_state(failed["id"])
                    assert board.opens == ["COM3", "COM8", "COM3", "COM8", "COM8"]
                assert (failed["status"], failed["rollback_status"]) == ("failed", "succeeded"), failed
                assert failed["backup_sha256"] == hashlib.sha256(expected).hexdigest()
                assert board.flash[:SIZE] == expected and board.flash[SIZE:] == b"\x72" * 4096
    finally:
        await agent.stop()
