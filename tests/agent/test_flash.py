import asyncio
import base64
import hashlib
import sys
import struct

import pytest

from virtualdevice.agent.adapters import SerialAdapter, SimulatorAdapter
from virtualdevice.agent.config import AgentConfig
from virtualdevice.agent.programmer import run_programmer
from virtualdevice.agent.runtime import Agent
from tests.agent.test_core import frame


def esp32_application(version=0):
    # Hand-built valid ESP32 app descriptor, segment header, XOR checksum, SHA-256.
    payload = struct.pack("<I", 0xABCD5432) + bytes([version]) * 252
    header = struct.pack("<BBBBI", 0xE9, 1, 0, 0x20, 0x40080000) + bytes(15) + b"\x01"
    image = header + struct.pack("<II", 0x3F400020, len(payload)) + payload
    checksum = 0xEF
    for byte in payload:
        checksum ^= byte
    image += bytes((15 - len(image) % 16) % 16) + bytes([checksum])
    return image + hashlib.sha256(image).digest()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure, expected", [(None, "succeeded"), ("write", "failed"), ("verify", "failed"), ("restore", "unknown")])
async def test_verified_all_bytes_reach_subprocess_and_reopen_precedes_result(tmp_path, monkeypatch, failure, expected):
    from tests.agent.fake_programmer import EmulatedESP32
    from tests.agent.test_port_lock import SerialHandle
    agent = Agent(AgentConfig(server="ws://127.0.0.1:8000", agent_id="lab", name="Lab", token="secret", simulate=True, state_dir=tmp_path))
    device = agent.devices["lab:sim-esp32"]
    adapter = SerialAdapter(str(tmp_path / "fake-port"), 115200, 0x10000)
    device.adapter = adapter
    device.simulated = False
    monkeypatch.setattr("virtualdevice.agent.adapters.serial.serial_for_url", lambda *a, **k: SerialHandle())
    await adapter.open()
    emulator = EmulatedESP32(tmp_path, esp32_application(), failure)
    data = esp32_application(2)

    async def check():
        assert not adapter.online and device.lock.locked()
    emulator.check = check
    monkeypatch.setattr(asyncio, "create_subprocess_exec", emulator.spawn)
    agent.connected("new")
    await agent.handle(frame(agent, "control", active=True))
    request = frame(agent, "flash", filename="real.bin", job_id="real", sha256="0" * 64, content_b64=base64.b64encode(data).decode())
    assert not (await agent.handle(request))["ok"]
    assert emulator.calls == []
    request.update(command_id="verified", sha256=hashlib.sha256(data).hexdigest())
    assert (await agent.handle(request))["ok"]
    await asyncio.gather(*agent.flash_tasks)
    assert emulator.writes[0] == data
    assert adapter.online == (expected != "unknown")
    assert not device.flashing and not device.lock.locked()
    assert agent.journal.jobs["real"]["status"] == expected
    if failure:
        assert emulator.writes[1] == emulator.old_partition
        if failure != "restore":
            assert emulator.application_hash() == hashlib.sha256(emulator.old_partition).hexdigest()
    else:
        assert len(emulator.writes) == 1
    assert [call[0] for call in emulator.calls].count("read-mac") == (expected != "unknown")
    statuses = [event for event in list(agent.events._queue) if event["type"] == "flash_status"]
    assert statuses[-1]["status"] == expected
    await agent.stop()


@pytest.mark.asyncio
async def test_simulator_image_is_rejected_by_real_profile_before_subprocess(tmp_path):
    adapter = SerialAdapter("COM9", 115200, 0x10000)
    with pytest.raises(ValueError, match="Simulator"):
        adapter.validate_firmware(b'VD-SIM\n{"name":"a","version":"1"}')


@pytest.mark.asyncio
async def test_terminal_status_exposes_failed_serial_reopen(tmp_path):
    class ReopenFailure(SimulatorAdapter):
        async def open(self):
            raise OSError("unplugged")
    agent = Agent(AgentConfig(server="ws://127.0.0.1:8000", agent_id="lab", name="Lab", token="secret", simulate=True, state_dir=tmp_path))
    device = agent.devices["lab:sim-esp32"]
    device.adapter = ReopenFailure("Failure", True)
    agent.connected("new")
    await agent.handle(frame(agent, "control", active=True))
    data = b'VD-SIM\n{"name":"Demo","version":"2"}'
    assert (await agent.handle(frame(agent, "flash", filename="sim.bin", job_id="job", sha256=hashlib.sha256(data).hexdigest(), content_b64=base64.b64encode(data).decode())))["ok"]
    await asyncio.gather(*agent.flash_tasks)
    assert not device.adapter.online
    assert "serial reopen failed" in agent.journal.jobs["job"]["message"]
    agent.journal.close()


@pytest.mark.parametrize("corruption", ["magic", "chip", "checksum", "digest", "truncated", "bootloader"])
def test_real_firmware_rejects_malformed_wrong_chip_or_nonapplication(corruption):
    adapter = SerialAdapter("COM9", 115200, 0x10000)
    image = bytearray(esp32_application())
    if corruption == "magic":
        image[0] = 0
    elif corruption == "chip":
        image[12] = 5
    elif corruption == "checksum":
        image[-33] ^= 1
    elif corruption == "digest":
        image[-1] ^= 1
    elif corruption == "truncated":
        del image[-40:]
    else:
        image[32:36] = bytes(4)
        # Keep all generic integrity checks valid: rejection must identify the
        # missing application descriptor, rather than incidental corruption.
        image[-33] = 0xEF
        image[-32:] = hashlib.sha256(image[:-32]).digest()
    with pytest.raises(ValueError):
        adapter.validate_firmware(bytes(image))


@pytest.mark.asyncio
async def test_cancellation_during_programmer_launch_reaps_late_child(monkeypatch):
    started, release = asyncio.Event(), asyncio.Event()
    actual_spawn = asyncio.create_subprocess_exec
    children = []

    async def slow_launch(*args, **options):
        process = await actual_spawn(*args, **options)
        children.append(process)
        started.set()
        await release.wait()
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", slow_launch)
    adapter = SerialAdapter("COM9", 115200, 0x10000)
    command = [sys.executable, "-c", "import time; time.sleep(30)"]
    task = asyncio.create_task(run_programmer(adapter, command))
    try:
        await asyncio.wait_for(started.wait(), 3)
        task.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert children[0].returncode is not None, "cancelled launch left an external programmer alive"
        assert adapter.programmer_idle
    finally:
        for child in children:
            if child.returncode is None:
                child.kill()
                await child.wait()


@pytest.mark.asyncio
async def test_programmer_failure_drains_pipes_before_releasing_operation(monkeypatch):
    actual_spawn = asyncio.create_subprocess_exec
    children = []

    async def noisy_programmer(*args, **options):
        process = await actual_spawn(*args, **options)
        children.append(process)
        read = process.stdout.read

        async def failing_read(size=-1):
            await read(size)
            # Restore normal reads so communicate() can drain the pipe.
            monkeypatch.setattr(process.stdout, "read", read)
            await asyncio.sleep(0.1)  # Let the remaining output fill the bounded pipe.
            raise OSError("Programmer output unavailable")

        monkeypatch.setattr(process.stdout, "read", failing_read)
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", noisy_programmer)
    adapter = SerialAdapter("COM9", 115200, 0x10000)
    command = [
        sys.executable, "-c",
        "import sys, time; sys.stdout.write('x' * 262144); sys.stdout.flush(); time.sleep(30)",
    ]
    try:
        with pytest.raises(OSError, match="Programmer output unavailable"):
            await asyncio.wait_for(run_programmer(adapter, command), 3)
        assert children[0].returncode is not None
        assert adapter.programmer_idle
    finally:
        for child in children:
            if child.returncode is None:
                child.kill()
            await child.communicate()
