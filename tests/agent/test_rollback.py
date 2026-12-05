import asyncio
import base64
import hashlib
import json
import sqlite3
import struct

import pytest

from virtualdevice.agent.config import AgentConfig
from virtualdevice.agent.runtime import Agent
from tests.agent.test_core import frame


def simulated(version="2", **options):
    return b"VD-SIM\n" + json.dumps({"name": "Firmware", "version": version, "simulate_delay_ms": 0, **options}).encode()


def make_agent(path):
    return Agent(AgentConfig(server="ws://127.0.0.1", agent_id="lab", name="Lab", token="key",
                             simulate=True, state_dir=path))


async def upload(agent, data, job_id="update"):
    agent.connected("current")
    assert (await agent.handle(frame(agent, "control", active=True, epoch=agent.devices["lab:sim-esp32"].epoch + 1,
                                    command_id="lease-" + job_id)))["ok"]
    ack = await agent.handle(frame(agent, "flash", epoch=agent.devices["lab:sim-esp32"].epoch,
        command_id="flash-" + job_id, job_id=job_id, filename="firmware.bin",
        sha256=hashlib.sha256(data).hexdigest(), content_b64=base64.b64encode(data).decode()))
    assert ack["ok"], ack
    await asyncio.gather(*list(agent.flash_tasks))
    return agent.journal.jobs[job_id]


@pytest.mark.asyncio
async def test_success_requires_persisted_backup_and_readback_metadata(tmp_path):
    agent = make_agent(tmp_path)
    try:
        job = await upload(agent, simulated())
        assert job["status"] == "succeeded" and job.get("integrity") == "verified"
        assert job["phase"] == "completed" and job["rollback_status"] == "ready"
        assert len(job["backup_sha256"]) == 64
        assert agent.devices["lab:sim-esp32"].adapter.version == "2"
    finally:
        await agent.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["write", "verify"])
async def test_failed_update_restores_previous_bytes_without_success_claim(tmp_path, failure):
    agent = make_agent(tmp_path)
    try:
        await upload(agent, simulated("7"), "old")
        job = await upload(agent, simulated("8", simulate_failure=failure), "bad")
        assert job["status"] == "failed" and job.get("rollback_status") == "succeeded"
        assert agent.devices["lab:sim-esp32"].adapter.version == "7"
        assert job["integrity"] != "verified"
    finally:
        await agent.stop()


@pytest.mark.asyncio
async def test_failed_restore_survives_restart_and_exact_retry_restores_old_version(tmp_path):
    agent = make_agent(tmp_path)
    await upload(agent, simulated("7"), "old")
    job = await upload(agent, simulated("8", simulate_failure="rollback"), "bad")
    assert job["status"] == "unknown" and job.get("rollback_status") == "failed"
    assert agent.devices["lab:sim-esp32"].quarantined
    await agent.stop()
    restarted = make_agent(tmp_path)
    try:
        restarted.connected("new")
        device = restarted.devices["lab:sim-esp32"]
        assert device.quarantined
        assert device.adapter.version != "7"
        ack = await restarted.handle(frame(restarted, "rollback", epoch=2, job_id="bad", confirm_hardware_idle=True))
        assert ack["ok"], ack
        await asyncio.gather(*list(restarted.flash_tasks))
        job = restarted.journal.jobs["bad"]
        assert job["status"] == "failed" and job["rollback_status"] == "succeeded"
        assert device.adapter.version == "7" and not device.quarantined
    finally:
        await restarted.stop()


@pytest.mark.asyncio
async def test_restorable_unknown_cannot_be_cleared_by_manual_resolve(tmp_path):
    agent = make_agent(tmp_path)
    try:
        await upload(agent, simulated(simulate_failure="rollback"))
        ack = await agent.handle(frame(agent, "control", epoch=2, active=False, verify_idle=True,
                                       command_id="resolve", job_id="update"))
        assert not ack["ok"]
        assert agent.journal.jobs["update"]["status"] == "unknown"
    finally:
        await agent.stop()


@pytest.mark.asyncio
async def test_backup_failure_prevents_write(tmp_path, monkeypatch):
    agent = make_agent(tmp_path)
    try:
        def fail_backup(*args, **kwargs):
            raise OSError("Disk full")
        monkeypatch.setattr(agent.backups, "save", fail_backup)
        job = await upload(agent, simulated())
        assert job["status"] == "failed" and job["rollback_status"] == "unavailable"
        assert agent.devices["lab:sim-esp32"].adapter.version == "1.0"
    finally:
        await agent.stop()


def table_entry(kind, subtype, offset, size, name=b"app"):
    return struct.pack("<HBBII16sI", 0x50AA, kind, subtype, offset, size, name, 0)


def partition_table(*entries):
    raw = b"".join(entries)
    return (raw + b"\xeb\xeb" + b"\xff" * 14 + hashlib.md5(raw).digest()).ljust(4096, b"\xff")


def test_partition_validation_rejects_overlap_wrong_offset_and_oversize():
    from virtualdevice.agent.firmware import select_partition
    table = partition_table(table_entry(0, 0, 0x10000, 0x20000))
    assert select_partition(table, 0x10000, 100)["size"] == 0x20000
    for offset, size in ((0, 100), (0x10000, 0x20001)):
        with pytest.raises(ValueError):
            select_partition(table, offset, size)
    overlapping = partition_table(table_entry(0, 0, 0x10000, 0x20000), table_entry(1, 2, 0x20000, 0x1000))
    with pytest.raises(ValueError):
        select_partition(overlapping, 0x10000, 100)


@pytest.mark.parametrize("already_migrated", [False, True])
def test_legacy_success_never_claims_unearned_readback_verification(tmp_path, already_migrated):
    database = sqlite3.connect(tmp_path / "flash.sqlite3")
    database.execute("CREATE TABLE jobs (job_id TEXT PRIMARY KEY,device_id TEXT,status TEXT,progress INTEGER,message TEXT,updated_at TEXT)")
    database.execute("INSERT INTO jobs VALUES ('old','lab:sim-esp32','succeeded',100,'Legacy programmed','2026-10-01')")
    if already_migrated:
        for name, definition in (("phase", "TEXT DEFAULT 'preparing'"), ("integrity", "TEXT DEFAULT 'pending'"),
                                 ("rollback_status", "TEXT DEFAULT 'none'"), ("backup_sha256", "TEXT")):
            database.execute(f"ALTER TABLE jobs ADD COLUMN {name} {definition}")
    database.commit()
    database.close()
    agent = make_agent(tmp_path)
    try:
        hello_job = agent.hello()["jobs"][0]
        assert hello_job["status"] == "succeeded"
        assert "integrity" not in hello_job and "legacy" not in hello_job
        assert "phase" not in agent.state_snapshot()[1]
        assert agent.journal.jobs["old"]["integrity"] == "pending"
    finally:
        agent.journal.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("override", [dict(epoch=1), dict(expires_at_ms=1), dict(confirm_hardware_idle=False),
                                     dict(connection_id="old"), dict(job_id="other"), dict(device_id="lab:sim-monitor")])
async def test_rollback_rejects_stale_unattested_or_wrong_job(tmp_path, override):
    agent = make_agent(tmp_path)
    try:
        await upload(agent, simulated(simulate_failure="rollback"))
        request = frame(agent, "rollback", epoch=2, job_id="update", confirm_hardware_idle=True)
        request.update(override)
        ack = await agent.handle(request)
        assert not ack["ok"]
        assert agent.journal.jobs["update"]["status"] == "unknown"
        assert not agent.flash_tasks
    finally:
        await agent.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("damage", ["bytes", "device", "identity", "malformed"])
async def test_recovery_rejects_corrupt_or_foreign_backup_before_restore(tmp_path, damage, monkeypatch):
    agent = make_agent(tmp_path)
    try:
        await upload(agent, simulated(simulate_failure="rollback"))
        directory = agent.backups.directory("update")
        if damage == "bytes":
            (directory / "backup.bin").write_bytes(bytes(4096))
        elif damage == "malformed":
            (directory / "manifest.json").write_text("[]")
        else:
            manifest = json.loads((directory / "manifest.json").read_text())
            if damage == "device":
                manifest["device_id"] = "another-device"
            else:
                manifest["identity"]["mac"] = "another-chip"
            (directory / "manifest.json").write_text(json.dumps(manifest))
        writes = []
        async def write(*args, **kwargs):
            writes.append(args)
        monkeypatch.setattr(agent.devices["lab:sim-esp32"].adapter, "write_application", write)
        ack = await agent.handle(frame(agent, "rollback", epoch=2, job_id="update", confirm_hardware_idle=True))
        if damage == "identity":
            assert ack["ok"]
            await asyncio.gather(*list(agent.flash_tasks))
        else:
            assert not ack["ok"]
        assert not writes
        assert agent.journal.jobs["update"]["status"] == "unknown"
    finally:
        await agent.stop()


@pytest.mark.asyncio
async def test_cancellation_keeps_backup_and_restart_can_restore(tmp_path, monkeypatch):
    agent = make_agent(tmp_path)
    await upload(agent, simulated("7"), "old")
    device = agent.devices["lab:sim-esp32"]
    write = device.adapter.write_application
    started = asyncio.Event()
    async def stalled_write(*args, **kwargs):
        await write(*args, **kwargs)
        started.set()
        await asyncio.Event().wait()
    monkeypatch.setattr(device.adapter, "write_application", stalled_write)
    operation = asyncio.create_task(upload(agent, simulated("8"), "cancelled"))
    await asyncio.wait_for(started.wait(), 2)
    task = next(iter(agent.flash_tasks))
    task.cancel()
    await operation
    assert agent.journal.jobs["cancelled"]["status"] == "unknown"
    assert agent.journal.jobs["cancelled"]["rollback_status"] == "ready"
    assert device.adapter.version == "8" and device.quarantined
    await agent.stop()
    restarted = make_agent(tmp_path)
    try:
        restarted.connected("new")
        assert (await restarted.handle(frame(restarted, "rollback", epoch=3, job_id="cancelled", confirm_hardware_idle=True)))["ok"]
        await asyncio.gather(*list(restarted.flash_tasks))
        assert restarted.devices[device.id].adapter.version == "7"
    finally:
        await restarted.stop()


@pytest.mark.asyncio
async def test_changed_chip_before_write_is_rejected_without_mutation(tmp_path, monkeypatch):
    agent = make_agent(tmp_path)
    adapter = agent.devices["lab:sim-esp32"].adapter
    original = adapter.prepare_update
    async def replaced(data=None):
        identity = await original(data)
        return identity if data is not None else {**identity, "mac": "replacement"}
    monkeypatch.setattr(adapter, "prepare_update", replaced)
    try:
        job = await upload(agent, simulated())
        assert job["status"] == "failed" and adapter.version == "1.0"
        assert "identity changed" in job["message"]
    finally:
        await agent.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["file_fsync", "parent_fsync", "writing_journal"])
async def test_durable_storage_failure_prevents_application_write(tmp_path, monkeypatch, failure):
    agent = make_agent(tmp_path)
    writes = []
    async def unexpected_write(*args, **kwargs):
        writes.append(args)
    monkeypatch.setattr(agent.devices["lab:sim-esp32"].adapter, "write_application", unexpected_write)
    def fail(*args):
        raise OSError("Storage durability failed")
    if failure == "file_fsync":
        monkeypatch.setattr("virtualdevice.agent.firmware.os.fsync", fail)
    elif failure == "parent_fsync":
        def root_sync(path):
            if path == agent.backups.root:
                fail()
        monkeypatch.setattr("virtualdevice.agent.firmware.sync_directory", root_sync)
    else:
        put = agent.journal.put
        def journal(*args, **kwargs):
            if kwargs.get("phase") == "writing":
                fail()
            return put(*args, **kwargs)
        monkeypatch.setattr(agent.journal, "put", journal)
    try:
        job = await upload(agent, simulated())
        assert job["status"] == "failed" and not writes
        assert not list(tmp_path.rglob("*.pending"))
    finally:
        await agent.stop()


def test_backup_quota_never_evicts_unresolved_recovery(tmp_path):
    agent = make_agent(tmp_path)
    try:
        store = agent.backups
        store.max_bytes = 4096
        identity = {"size": 4096}
        backup = simulated().ljust(4096, b"\xff")
        digest = store.save("unknown", "lab:sim-esp32", identity, backup)
        agent.journal.put("unknown", "lab:sim-esp32", "unknown", 0, "Interrupted", backup_sha256=digest)
        with pytest.raises(OSError, match="quota"):
            store.save("new", "lab:sim-esp32", identity, backup)
        assert store.load("unknown", "lab:sim-esp32", digest)[1] == backup
        agent.journal.put("unknown", "lab:sim-esp32", "failed", 0, "Resolved")
        store.save("new", "lab:sim-esp32", identity, backup)
        assert not store.directory("unknown").exists()
    finally:
        agent.journal.close()


@pytest.mark.parametrize("options", [dict(simulate_failure="erase"), dict(simulate_delay_ms=1001),
                                    dict(simulate_delay_ms=True), dict(simulate_delay_ms=-1)])
def test_simulator_failure_injection_is_bounded(options):
    from virtualdevice.agent.adapters import SimulatorAdapter
    with pytest.raises(ValueError):
        SimulatorAdapter("Test", True).validate_firmware(simulated(**options))


@pytest.mark.parametrize("damage", ["checksum", "unchecked", "encrypted", "duplicate", "ota1", "factory_and_ota0"])
def test_partition_rejects_unsupported_boot_layouts(damage):
    from virtualdevice.agent.firmware import select_partition
    app = table_entry(0, 0, 0x10000, 0x10000)
    table = partition_table(app)
    offset = 0x10000
    if damage == "checksum":
        table = table[:48] + bytes([table[48] ^ 1]) + table[49:]
    elif damage == "unchecked":
        table = app.ljust(4096, b"\xff")
    elif damage == "encrypted":
        table = partition_table(app[:-4] + struct.pack("<I", 1))
    elif damage == "duplicate":
        table = partition_table(app, table_entry(0, 0, 0x20000, 0x10000))
    elif damage == "ota1":
        table = partition_table(table_entry(0, 0x11, 0x10000, 0x10000))
    else:
        table = partition_table(app, table_entry(0, 0x10, 0x20000, 0x10000))
        offset = 0x20000
    with pytest.raises(ValueError):
        select_partition(table, offset, 100)


@pytest.mark.asyncio
@pytest.mark.parametrize("subtype, selector", [(0x10, b"\xff"), (0x10, b"\x00"), (0, b"\x00")])
async def test_real_profile_requires_default_erased_ota_selection(monkeypatch, subtype, selector):
    from virtualdevice.agent.adapters import SerialAdapter
    adapter = SerialAdapter("UNOPENED-TEST-PORT", 115200, 0x10000)
    table = partition_table(table_entry(1, 0, 0xE000, 8192), table_entry(0, subtype, 0x10000, 0x20000))
    async def probe(*args):
        return 'VD-PROBE:{"chip":"esp32","mac":"aabbccddeeff","revision_major":3,"revision":301}\n'
    async def read_region(offset, size):
        assert (offset, size) in ((0x8000, 4096), (0xE000, 8192))
        return table if offset == 0x8000 else selector * 8192
    monkeypatch.setattr("virtualdevice.agent.adapters.run_programmer", probe)
    monkeypatch.setattr(adapter, "read_region", read_region)
    if selector == b"\xff":
        assert (await adapter.prepare_update())["ota_offset"] == 0xE000
    else:
        with pytest.raises(ValueError, match="OTA selection"):
            await adapter.prepare_update()


@pytest.mark.parametrize("failure", [None, "chip", "secure_boot", "encrypted", "mac"])
def test_hardware_identity_probe_rejects_unsafe_targets_without_reset(monkeypatch, capsys, failure):
    from virtualdevice.agent import probe
    class Chip:
        CHIP_DETECT_MAGIC_REG_ADDR = 0
        MAGIC_VALUE = 123
        closed = False
        _port = None
        def __init__(self):
            self._port = self
        def connect(self, mode, attempts):
            assert mode == "default-reset" and attempts == 3
        def read_reg(self, address):
            return 456 if failure == "chip" else 123
        def get_secure_boot_enabled(self):
            return failure == "secure_boot"
        def get_flash_encryption_enabled(self):
            return failure == "encrypted"
        def read_mac(self):
            return None if failure == "mac" else bytes.fromhex("aabbccddeeff")
        def get_major_chip_version(self):
            return 3
        def get_chip_revision(self):
            return 301
        def close(self):
            self.closed = True
    chip = Chip()
    monkeypatch.setattr(probe, "ESP32ROM", lambda port, baud: chip)
    if failure:
        with pytest.raises(ValueError):
            probe.main("UNOPENED-TEST-PORT")
    else:
        probe.main("UNOPENED-TEST-PORT")
        result = json.loads(capsys.readouterr().out.strip().removeprefix("VD-PROBE:"))
        assert result == {"chip": "esp32", "mac": "aabbccddeeff", "revision_major": 3, "revision": 301}
    assert chip.closed


@pytest.mark.asyncio
async def test_cancellation_during_serial_reopen_releases_device_lock(tmp_path, monkeypatch):
    agent = make_agent(tmp_path)
    device = agent.devices["lab:sim-esp32"]
    opening = asyncio.Event()
    async def stalled_open():
        opening.set()
        await asyncio.Event().wait()
    monkeypatch.setattr(device.adapter, "open", stalled_open)
    operation = asyncio.create_task(upload(agent, simulated()))
    try:
        await asyncio.wait_for(opening.wait(), 2)
        next(iter(agent.flash_tasks)).cancel()
        await operation
        assert not device.lock.locked() and not device.flashing
        assert agent.journal.jobs["update"]["status"] == "succeeded"
    finally:
        # Avoid hanging shutdown when demonstrating the old leaked-lock bug.
        if device.lock.locked():
            device.lock.release()
        await agent.stop()


@pytest.mark.asyncio
async def test_redundant_status_note_failure_preserves_durable_terminal_result(tmp_path, monkeypatch):
    agent = make_agent(tmp_path)
    put = agent.journal.put
    terminals = 0
    def fail_second_terminal(*args, **kwargs):
        nonlocal terminals
        if args[2] == "succeeded":
            terminals += 1
            if terminals == 2:
                raise OSError("Redundant note commit failed")
        return put(*args, **kwargs)
    monkeypatch.setattr(agent.journal, "put", fail_second_terminal)
    try:
        job = await upload(agent, simulated())
        events = [event for event in agent.events._queue if event["type"] == "flash_status"]
        assert job["status"] == "succeeded" and events[-1]["status"] == "succeeded"
        assert events[-1]["integrity"] == "verified"
    finally:
        await agent.stop()
