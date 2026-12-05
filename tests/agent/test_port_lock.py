"""No physical port access: only the OS lock and harmless serial doubles run."""
import asyncio
import base64
import hashlib
import json
from pathlib import Path
import stat
import subprocess
import sys
from types import SimpleNamespace

import pytest

from virtualdevice.agent.adapters import SerialAdapter
from virtualdevice.agent.config import AgentConfig
from virtualdevice.agent.runtime import Agent
from virtualdevice.agent.journal import FlashJournal
from virtualdevice.agent.port_lock import PortLock, port_identity
from tests.agent.test_core import frame
from tests.agent.test_flash import esp32_application


class SerialHandle:
    is_open = False

    def open(self):
        self.is_open = True

    def close(self):
        self.is_open = False


@pytest.mark.parametrize("registered", [True, False])
def test_usb_firmware_job_blocks_both_board_and_original_port(tmp_path, registered):
    old, new = str(tmp_path / "first"), str(tmp_path / "second")
    key = (0x0483, 0x374b, hashlib.sha256(old.encode()).hexdigest()[:24])
    lock = PortLock(old, usb_key=key, bound_board=registered, flash_capable=True)
    lock.begin_programming("interrupted-board")
    lock.close()
    replacement = PortLock(old, usb_key=(0x10c4, 0xea60, "replacement"), bound_board=True)
    try:
        with pytest.raises(ValueError, match="unknown"):
            replacement.require_idle()
        with pytest.raises(ValueError):
            replacement.end_programming("interrupted-board")
    finally:
        replacement.close()
    generic = PortLock(new, usb_key=key)
    try:
        with pytest.raises(ValueError, match="unknown"):
            generic.require_idle()
        with pytest.raises(ValueError):
            generic.end_programming("interrupted-board")
    finally:
        generic.close()
    recovery = PortLock(new, usb_key=key, bound_board=True)
    try:
        with pytest.raises(ValueError, match="match"):
            recovery.require_job("different-job")
        recovery.require_job("interrupted-board")
    finally:
        recovery.close()
    # A second interruption while restoring at the new port must keep both
    # addresses quarantined. Even a port-only Agent sees both markers.
    for port in (old, new):
        observer = PortLock(port)
        try:
            with pytest.raises(ValueError, match="unknown"):
                observer.require_idle()
        finally:
            observer.close()
    recovery = PortLock(new, usb_key=key, bound_board=True)
    try:
        recovery.end_programming("interrupted-board")
        recovery.require_idle()
    finally:
        recovery.close()
    old_port = PortLock(old)
    try:
        old_port.require_idle()
    finally:
        old_port.close()


def test_moved_recovery_refuses_conflicting_or_locked_original_port(tmp_path):
    old, new = str(tmp_path / "old"), str(tmp_path / "new")
    key = (0x0483, 0x374b, hashlib.sha256(old.encode()).hexdigest()[:24])
    first = PortLock(old, usb_key=key, bound_board=True)
    first.begin_programming("known-job")
    original_marker = first.directory / "programming.json"
    first.close()
    owner = PortLock(old)
    recovery = PortLock(new, usb_key=key, bound_board=True)
    try:
        with pytest.raises(ValueError):
            recovery.end_programming("known-job")
        owner.close()
        previous = original_marker.read_bytes()
        original_marker.write_text(json.dumps({"job_id": "another-job"}), encoding="utf-8")
        with pytest.raises(ValueError):
            recovery.end_programming("known-job")
        assert json.loads(original_marker.read_text())["job_id"] == "another-job"
        original_marker.write_bytes(previous)
        recovery.end_programming("known-job")
    finally:
        owner.close()
        recovery.close()


def test_duplicate_serial_monitors_can_open_separate_ports(tmp_path):
    usb_key = (0x10c4, 0xea60, "duplicate")
    a = PortLock(str(tmp_path / "a"), usb_key=usb_key)
    try:
        b = PortLock(str(tmp_path / "b"), usb_key=usb_key)
        try:
            a.require_idle()
            b.require_idle()
        finally:
            b.close()
    finally:
        a.close()


def test_partial_dual_marker_write_and_cleanup_can_be_retried(tmp_path, monkeypatch):
    from virtualdevice.agent import port_lock

    key = (0x0483, 0x374b, hashlib.sha256(str(tmp_path).encode()).hexdigest()[:24])
    previous = PortLock(str(tmp_path / "before"), usb_key=key, flash_capable=True)
    original_port_marker = previous.marker
    write = port_lock.write_marker

    def interrupt_port_write(path, value):
        if path == original_port_marker:
            raise OSError("interrupted port marker")
        write(path, value)

    try:
        with monkeypatch.context() as m:
            m.setattr(port_lock, "write_marker", interrupt_port_write)
            with pytest.raises(OSError, match="interrupted port"):
                previous.begin_programming("job")
        assert not original_port_marker.exists()
        with pytest.raises(ValueError, match="unknown"):
            previous.require_idle()
    finally:
        previous.close()
    recovery = PortLock(str(tmp_path / "after"), usb_key=key, bound_board=True)
    remove = port_lock.remove_marker

    def interrupt_cleanup(path):
        if path == recovery.usb_marker:
            raise OSError("interrupted index cleanup")
        remove(path)

    try:
        recovery.require_job("job")
        assert original_port_marker.exists() and recovery.marker.exists()
        with monkeypatch.context() as m:
            m.setattr(port_lock, "remove_marker", interrupt_cleanup)
            with pytest.raises(OSError, match="interrupted index"):
                recovery.end_programming("job")
        assert not original_port_marker.exists() and not recovery.marker.exists()
        with pytest.raises(ValueError, match="unknown"):
            recovery.require_idle()
        recovery.end_programming("job")
        recovery.require_idle()
    finally:
        recovery.close()


@pytest.mark.parametrize("bound", [False, True])
def test_previous_single_marker_remains_recoverable(tmp_path, bound):
    key = (0x0483, 0x374b, hashlib.sha256(str(tmp_path).encode()).hexdigest()[:24])
    original = PortLock(str(tmp_path / "before"), usb_key=key, bound_board=bound, flash_capable=True)
    try:
        path = original.usb_marker if bound else original.marker
        path.write_text(json.dumps({"job_id": "old-format"}), encoding="utf-8")
    finally:
        original.close()
    port = "moved" if bound else "before"
    recovery = PortLock(str(tmp_path / port), usb_key=key, bound_board=bound, flash_capable=True)
    try:
        with pytest.raises(ValueError, match="unknown"):
            recovery.require_idle()
        recovery.require_job("old-format")
        recovery.end_programming("old-format")
        recovery.require_idle()
    finally:
        recovery.close()


@pytest.fixture
def fake_serial(monkeypatch):
    monkeypatch.setattr("virtualdevice.agent.adapters.serial.serial_for_url", lambda *a, **kw: SerialHandle())


def contender(port, state_dir):
    # A complete second Agent owns its own journal before trying the same port.
    script = """
import asyncio, sys
from virtualdevice.agent.adapters import SerialAdapter
from virtualdevice.agent.config import AgentConfig
from virtualdevice.agent.runtime import Agent
import virtualdevice.agent.adapters as adapters
class Handle:
    is_open = False
    def open(self): self.is_open = True
    def close(self): self.is_open = False
adapters.serial.serial_for_url = lambda *a, **kw: Handle()
async def main():
    agent = Agent(AgentConfig(server='ws://127.0.0.1', agent_id='other', name='Other', token='key', state_dir=sys.argv[2]))
    adapter = SerialAdapter(sys.argv[1], 115200)
    try:
        await adapter.open()
    finally:
        await adapter.close()
        await agent.stop()
asyncio.run(main())
"""
    return subprocess.run([sys.executable, "-c", script, str(port), str(state_dir)],
                          capture_output=True, text=True, timeout=10)


@pytest.mark.asyncio
async def test_separate_agent_state_dirs_cannot_own_same_serial_port(tmp_path, fake_serial):
    port = str(tmp_path / "fake-physical-port")
    adapter = SerialAdapter(port, 115200)
    await adapter.open()
    try:
        result = await asyncio.to_thread(contender, port, tmp_path / "other-state")
        assert result.returncode != 0, "second Agent opened an already-owned physical port"
        assert "already in use" in result.stderr
    finally:
        await adapter.close()
    result = await asyncio.to_thread(contender, port, tmp_path / "other-state")
    assert result.returncode == 0, result.stderr


@pytest.mark.asyncio
async def test_port_ownership_survives_temporary_programmer_serial_close(tmp_path, fake_serial):
    port = str(tmp_path / "fake-physical-port")
    adapter = SerialAdapter(port, 115200, 0x10000)
    await adapter.open()
    try:
        adapter.begin_programming("job")
        await adapter.close(release_port=False)
        result = await asyncio.to_thread(contender, port, tmp_path / "other-state")
        assert result.returncode != 0
        assert "already in use" in result.stderr
        adapter.end_programming("job")
        await adapter.open()
        assert adapter.online
    finally:
        await adapter.close()


@pytest.mark.asyncio
async def test_interrupted_programmer_blocks_new_state_dir_until_exact_recovery(tmp_path, fake_serial):
    port = str(tmp_path / "fake-physical-port")
    Path(port).touch()
    script = """
import asyncio, os, sys
import virtualdevice.agent.adapters as adapters
class Handle:
    is_open = False
    def open(self): self.is_open = True
    def close(self): self.is_open = False
adapters.serial.serial_for_url = lambda *a, **kw: Handle()
async def main():
    adapter = adapters.SerialAdapter(sys.argv[1], 115200, 0x10000)
    await adapter.open()
    adapter.begin_programming('interrupted-job')
    await adapter.close(release_port=False)
    os._exit(0)
asyncio.run(main())
"""
    result = await asyncio.to_thread(subprocess.run, [sys.executable, "-c", script, port],
                                     capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    recovering = SerialAdapter(port, 115200, 0x10000)
    try:
        result = await asyncio.to_thread(contender, port, tmp_path / "other-state")
        assert result.returncode != 0 and "unknown" in result.stderr
        with pytest.raises(ValueError, match="match"):
            recovering.recover_programming("wrong-job")
        result = await asyncio.to_thread(contender, port, tmp_path / "other-state")
        assert result.returncode != 0
        recovering.recover_programming("interrupted-job")
        result = await asyncio.to_thread(contender, port, tmp_path / "other-state")
        assert result.returncode == 0, result.stderr
    finally:
        # Also clear a persisted marker when an assertion fails after it exists.
        recovering.recover_programming("interrupted-job")
        await recovering.close()


@pytest.mark.asyncio
async def test_aliases_of_one_port_share_ownership(tmp_path, fake_serial):
    target = tmp_path / "port"
    target.touch()
    alias = tmp_path / "alias"
    alias.symlink_to(target)
    owner = SerialAdapter(str(alias), 115200)
    contender_adapter = SerialAdapter(str(target), 115200)
    await owner.open()
    try:
        with pytest.raises(ValueError, match="already in use"):
            await contender_adapter.open()
    finally:
        await owner.close()
        await contender_adapter.close()


@pytest.mark.asyncio
async def test_agent_flash_holds_physical_ownership_until_programmer_and_reopen_finish(tmp_path, fake_serial, monkeypatch):
    from tests.agent.fake_programmer import EmulatedESP32
    agent = Agent(AgentConfig(server="ws://127.0.0.1", agent_id="lab", name="Lab", token="key",
                              simulate=True, state_dir=tmp_path / "owner-state"))
    device = agent.devices["lab:sim-esp32"]
    port = str(tmp_path / "physical-port")
    device.adapter = SerialAdapter(port, 115200, 0x10000)
    device.simulated = False
    await device.adapter.open()
    agent.connected("current")
    emulator = EmulatedESP32(tmp_path, esp32_application())
    blocked = []

    async def check_ownership():
        assert not device.adapter.online
        result = await asyncio.to_thread(contender, port, tmp_path / "other-state")
        blocked.append(result.returncode != 0 and "already in use" in result.stderr)
    emulator.check = check_ownership
    monkeypatch.setattr(asyncio, "create_subprocess_exec", emulator.spawn)
    try:
        assert (await agent.handle(frame(agent, "control", active=True)))["ok"]
        data = esp32_application()
        ack = await agent.handle(frame(agent, "flash", filename="app.bin", job_id="flash-job",
                                       sha256=hashlib.sha256(data).hexdigest(), content_b64=base64.b64encode(data).decode()))
        assert ack["ok"]
        await asyncio.gather(*list(agent.flash_tasks))
        assert len(blocked) >= 8 and all(blocked), "another Agent acquired the port during programming"
        assert agent.journal.jobs["flash-job"]["status"] == "succeeded"
        assert device.adapter.online
    finally:
        await agent.stop()


@pytest.mark.asyncio
async def test_restart_reconciles_only_exact_durably_completed_marker(tmp_path, fake_serial, monkeypatch):
    config = AgentConfig(server="ws://127.0.0.1", agent_id="lab", name="Lab", token="key",
                         simulate=True, state_dir=tmp_path / "state")
    agent = Agent(config)
    device_id, port = "lab:sim-esp32", str(tmp_path / "physical-port")
    Path(port).touch()
    adapter = SerialAdapter(port, 115200, 0x10000)
    await adapter.open()
    adapter.begin_programming("completed")
    # Model death in the narrow interval between terminal commit and marker unlink.
    agent.journal.put("completed", device_id, "succeeded", 100, "Read-back verified",
                      phase="completed", integrity="verified", rollback_status="ready", backup_sha256="a" * 64)
    await adapter.close()
    await agent.stop()
    restarted = Agent(config)
    device = restarted.devices[device_id]
    device.adapter = SerialAdapter(port, 115200, 0x10000)
    open_adapter = device.adapter.open
    async def opened():
        await open_adapter()
        restarted.running = False
    monkeypatch.setattr(device.adapter, "open", opened)
    restarted.running = True
    try:
        await asyncio.wait_for(restarted._read_loop(device), 2)
        assert device.adapter.online
        assert not device.adapter.port_lock.marker.exists()
    finally:
        await restarted.stop()


@pytest.mark.asyncio
async def test_explicit_agent_recovery_clears_its_persisted_port_quarantine(tmp_path, fake_serial):
    port = str(tmp_path / "physical-port")
    Path(port).touch()
    journal = FlashJournal(tmp_path / "owner-state", "lab")
    journal.put("interrupted", "lab:sim-esp32", "running", 35, "Programming")
    journal.close()
    previous_owner = PortLock(port)
    previous_owner.begin_programming("interrupted")
    previous_owner.close()
    agent = Agent(AgentConfig(server="ws://127.0.0.1", agent_id="lab", name="Lab", token="key",
                              simulate=True, state_dir=tmp_path / "owner-state"))
    device = agent.devices["lab:sim-esp32"]
    device.adapter = SerialAdapter(port, 115200, 0x10000)
    agent.connected("current")
    try:
        assert device.quarantined
        assert not (await agent.handle(frame(agent, "control", active=True)))["ok"]
        recovered = await agent.handle(frame(agent, "control", command_id="recovery", epoch=2, active=False,
                                              verify_idle=True, job_id="interrupted"))
        assert recovered["ok"] and not device.quarantined
        await device.adapter.open()
        assert device.adapter.online and not device.active
        assert "unverified" in agent.journal.jobs["interrupted"]["message"]
    finally:
        device.adapter.recover_programming("interrupted")
        await agent.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("job_id, accepted", [("interrupted", True), ("other-job", False)])
async def test_missing_journal_recovery_reconciles_only_matching_port_marker(tmp_path, fake_serial, job_id, accepted):
    port = str(tmp_path / "physical-port")
    Path(port).touch()
    previous_owner = PortLock(port)
    previous_owner.begin_programming("interrupted")
    previous_owner.close()
    agent = Agent(AgentConfig(server="ws://127.0.0.1", agent_id="lab", name="Lab", token="key",
                              simulate=True, state_dir=tmp_path / "fresh-state"))
    device = agent.devices["lab:sim-esp32"]
    device.adapter = SerialAdapter(port, 115200, 0x10000)
    agent.connected("current")
    try:
        assert agent.journal.jobs == {} and not device.quarantined
        recovered = await agent.handle(frame(agent, "control", command_id="recovery", epoch=2, active=False,
                                              verify_idle=True, job_id=job_id))
        assert recovered["ok"] is accepted
        assert agent.journal.jobs == {} and not device.active
        if accepted:
            assert "unverified" in recovered["message"]
            await device.adapter.open()
            assert device.adapter.online
        else:
            assert "match" in recovered["message"] and device.epoch == 0
            with pytest.raises(ValueError, match="unknown"):
                await device.adapter.open()
    finally:
        device.adapter.recover_programming("interrupted")
        await agent.stop()


@pytest.mark.asyncio
async def test_missing_posix_device_cannot_reconcile_a_different_path_identity(tmp_path, fake_serial, monkeypatch):
    """Exercise POSIX identity selection with a stat double, without a real tty."""
    port = str(tmp_path / "physical-port")
    Path(port).touch()
    actual_stat = Path.stat
    attached = True

    def device_stat(path, *args, **kwargs):
        if str(path) == port:
            if not attached:
                raise FileNotFoundError(port)
            return SimpleNamespace(st_mode=stat.S_IFCHR, st_rdev=int(hashlib.sha256(port.encode()).hexdigest()[:12], 16))
        return actual_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", device_stat)
    monkeypatch.setattr("virtualdevice.agent.port_lock.sys.platform", "linux")
    assert port_identity(port).startswith("device:")
    previous_owner = PortLock(port)
    previous_owner.begin_programming("interrupted")
    previous_owner.close()
    journal = FlashJournal(tmp_path / "state", "lab")
    journal.put("interrupted", "lab:sim-esp32", "running", 35, "Programming")
    journal.close()
    agent = Agent(AgentConfig(server="ws://127.0.0.1", agent_id="lab", name="Lab", token="key",
                              simulate=True, state_dir=tmp_path / "state"))
    device = agent.devices["lab:sim-esp32"]
    device.adapter = SerialAdapter(port, 115200, 0x10000)
    agent.connected("current")
    try:
        # The known quarantined device remains in inventory after unplugging.
        attached = False
        assert not port_identity(port).startswith("device:")
        rejected = await agent.handle(frame(agent, "control", command_id="absent", epoch=2, active=False,
                                             verify_idle=True, job_id="interrupted"))
        assert not rejected["ok"]
        assert agent.journal.jobs["interrupted"]["status"] == "unknown" and device.quarantined
        attached = True
        recovered = await agent.handle(frame(agent, "control", command_id="present", epoch=2, active=False,
                                              verify_idle=True, job_id="interrupted"))
        assert recovered["ok"] and not device.quarantined
        await device.adapter.open()
        assert device.adapter.online
    finally:
        attached = True
        device.adapter.recover_programming("interrupted")
        await agent.stop()
