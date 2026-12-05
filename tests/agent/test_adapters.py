import asyncio
import sys
import threading
from types import SimpleNamespace

import pytest

from virtualdevice.agent.adapters import SerialAdapter, SimulatorAdapter, discover_ports
from virtualdevice.agent.config import AgentConfig
from virtualdevice.agent.runtime import Agent


@pytest.mark.asyncio
async def test_real_pyserial_loopback_reads_written_bytes():
    adapter = SerialAdapter("loop://", 115200)
    await adapter.open()
    try:
        assert await adapter.write(b"hello\n") == 6
        assert await adapter.read() == b"hello\n"
    finally:
        await adapter.close()
    assert not adapter.online


def test_esptool_transaction_targets_the_expected_application_without_resetting():
    adapter = SerialAdapter("COM9", 115200, 0x10000)
    args = adapter.transaction_arguments("write-flash", "0x10000", "image.bin")
    assert args[:3] == [sys.executable, "-m", "esptool"]
    assert args[3:] == ["--chip", "esp32", "--port", "COM9", "--baud", "460800", "--before", "default-reset", "--after", "no-reset", "write-flash", "0x10000", "image.bin"]


@pytest.mark.asyncio
async def test_simulator_firmware_rejects_invalid_images():
    adapter = SimulatorAdapter("ESP32", flash_supported=True)
    for data in (b"real firmware", b"VD-SIM\n{}", b"VD-SIM\n[]", b"VD-SIM\n{\"name\":1,\"version\":2}"):
        with pytest.raises(ValueError):
            adapter.validate_firmware(data)
    await adapter.open()
    await adapter.write(b"led on\n")
    assert adapter.led
    assert b"LED on" in await adapter.read()


def test_discovery_allowlist_does_not_open_ports():
    assert discover_ports(("COM-nonexistent",)) == []


def test_stable_port_alias_allowlist_matches_enumerated_target(tmp_path, monkeypatch):
    target = tmp_path / "ttyUSB0"
    target.touch()
    alias = tmp_path / "serial-by-id-usb-board"
    alias.symlink_to(target)
    monkeypatch.setattr("virtualdevice.agent.adapters.list_ports.comports", lambda: [SimpleNamespace(device=str(target), description="USB serial")])
    found = discover_ports((str(alias),))
    assert len(found) == 1 and found[0].device == str(alias)


@pytest.mark.asyncio
async def test_cancelled_serial_open_closes_late_handle(monkeypatch):
    started = threading.Event()
    release = threading.Event()
    closed = threading.Event()
    class Handle:
        is_open = False
        def open(self):
            started.set()
            release.wait(2)
            self.is_open = True
        def close(self):
            self.is_open = False
            closed.set()
    handle = Handle()
    monkeypatch.setattr("virtualdevice.agent.adapters.serial.serial_for_url", lambda *a, **k: handle)
    adapter = SerialAdapter("never-opened", 115200)
    task = asyncio.create_task(adapter.open())
    await asyncio.to_thread(started.wait, 1)
    task.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0.03)
    assert closed.is_set() and not adapter.online


@pytest.mark.asyncio
async def test_cancelling_serial_write_waits_for_worker_before_releasing_operation():
    started = threading.Event()
    finished = threading.Event()
    release = threading.Event()
    class SerialHarness:
        is_open = True
        def write(self, data):
            started.set()
            release.wait(2)
            finished.set()
            return len(data)
    adapter = SerialAdapter("never-opened", 115200)
    adapter.serial = SerialHarness()
    task = asyncio.create_task(adapter.write(b"data"))
    await asyncio.to_thread(started.wait, 1)
    task.cancel()
    await asyncio.sleep(0.03)
    try:
        assert not task.done()
    finally:
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert finished.is_set()


@pytest.mark.asyncio
async def test_discovery_retains_offline_device_and_reopens_same_stream(tmp_path, monkeypatch):
    ports = [SimpleNamespace(device="COM-SAFE", description="Harness")]
    monkeypatch.setattr("virtualdevice.agent.runtime.discover_ports", lambda allowlist: ports)
    class LoopAdapter(SerialAdapter):
        async def open(self):
            configured_port = self.port
            self.port = "loop://"
            try:
                await super().open()
            finally:
                self.port = configured_port
    monkeypatch.setattr("virtualdevice.agent.runtime.SerialAdapter", LoopAdapter)
    agent = Agent(AgentConfig(server="ws://127.0.0.1:8000", agent_id="lab", name="Lab", token="key", state_dir=tmp_path, flash_port="COM-SAFE"))
    await agent.start()
    try:
        device = next(iter(agent.devices.values()))
        stream_id = device.buffer.stream_id
        await asyncio.sleep(0.15)
        assert device.adapter.online
        assert device.descriptor()["flash_supported"]
        ports.clear()
        await agent.discover()
        await asyncio.sleep(0.15)
        assert not device.adapter.online and len(agent.devices) == 1
        ports.append(SimpleNamespace(device="COM-SAFE", description="Harness"))
        await agent.discover()
        await asyncio.sleep(0.15)
        assert device.adapter.online and device.buffer.stream_id == stream_id
    finally:
        await agent.stop()


@pytest.mark.asyncio
async def test_explicit_flash_profile_matches_the_discovered_port_alias(tmp_path, monkeypatch):
    target = tmp_path / "serial-target"
    target.touch()
    alias = tmp_path / "configured-stable-port"
    alias.symlink_to(target)
    monkeypatch.setattr("virtualdevice.agent.runtime.discover_ports",
                        lambda allowlist: [SimpleNamespace(device=str(target), description="USB serial")])
    agent = Agent(AgentConfig(server="ws://127.0.0.1", agent_id="lab", name="Lab", token="key",
                              state_dir=tmp_path / "state", flash_port=str(alias)))
    try:
        # Discover without starting readers: no physical port is touched.
        await agent.discover()
        device = next(iter(agent.devices.values()))
        assert device.descriptor()["flash_supported"]
        assert device.descriptor()["board"] == "ESP32"
    finally:
        await agent.stop()
