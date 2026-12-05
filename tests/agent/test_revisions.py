"""Exercise real ESP32 header parsing; replace only physical hardware boundaries."""
import hashlib
import json
import struct

import pytest

from tests.agent.test_flash import esp32_application
from tests.agent.test_rollback import partition_table, table_entry
from virtualdevice.agent.adapters import SerialAdapter
from virtualdevice.agent.config import AgentConfig
from virtualdevice.agent.runtime import Agent


def revision_image(min_rev=0, min_full=0, max_full=0):
    data = bytearray(esp32_application()[:-32])
    struct.pack_into("<BHH", data, 14, min_rev, min_full, max_full)
    return bytes(data) + hashlib.sha256(data).digest()


def hardware_boundary(monkeypatch, evidence):
    adapter = SerialAdapter("NO-PHYSICAL-PORT", 115200, 0x10000)
    reads = []
    table = partition_table(table_entry(0, 0, 0x10000, 0x20000))

    async def probe(*args):
        return "VD-PROBE:" + json.dumps({"chip": "esp32", "mac": "aabbccddeeff", **evidence}) + "\n"

    async def read_region(offset, size):
        reads.append((offset, size))
        assert (offset, size) == (0x8000, 4096)
        return table

    monkeypatch.setattr("virtualdevice.agent.adapters.run_programmer", probe)
    monkeypatch.setattr(adapter, "read_region", read_region)
    return adapter, reads


@pytest.mark.asyncio
@pytest.mark.parametrize("min_rev,min_full,max_full", [(9, 0, 0), (9, 0, 65535), (0, 900, 999), (0, 0, 299)])
async def test_prepare_update_rejects_incompatible_revision_before_flash_reads(monkeypatch, min_rev, min_full, max_full):
    adapter, reads = hardware_boundary(monkeypatch, {"revision_major": 3, "revision": 301})
    image = revision_image(min_rev, min_full, max_full)
    adapter.validate_firmware(image)  # Valid image integrity is insufficient for this board.
    with pytest.raises(ValueError, match="revision"):
        await adapter.prepare_update(image)
    assert reads == []


@pytest.mark.asyncio
@pytest.mark.parametrize("evidence", [
    {}, {"revision": 301}, {"revision_major": 3},
    {"revision_major": 3, "revision": "301"}, {"revision_major": True, "revision": 100},
    {"revision_major": 3, "revision": 301.0}, {"revision_major": 3, "revision": -1},
    {"revision_major": 3, "revision": 65536}, {"revision_major": 2, "revision": 301},
])
async def test_prepare_update_rejects_missing_or_malformed_revision_evidence(monkeypatch, evidence):
    adapter, reads = hardware_boundary(monkeypatch, evidence)
    with pytest.raises(ValueError, match="revision"):
        await adapter.prepare_update(revision_image())
    assert reads == []


@pytest.mark.asyncio
@pytest.mark.parametrize("min_rev,min_full,max_full", [
    (3, 0, 0), (3, 0, 65535), (0, 900, 0), (0, 301, 301), (0, 301, 65535),
    (9, 300, 302), (9, 300, 65535), (0, 0, 301),
])
async def test_prepare_update_accepts_compatible_bounds_and_modern_override(monkeypatch, min_rev, min_full, max_full):
    adapter, reads = hardware_boundary(monkeypatch, {"revision_major": 3, "revision": 301})
    identity = await adapter.prepare_update(revision_image(min_rev, min_full, max_full))
    assert identity["chip"] == "esp32" and identity["offset"] == 0x10000
    assert reads == [(0x8000, 4096)]


@pytest.mark.asyncio
async def test_previous_backup_without_revision_fields_can_still_be_restored(tmp_path, monkeypatch):
    adapter, _ = hardware_boundary(monkeypatch, {"revision_major": 3, "revision": 301})
    table = partition_table(table_entry(0, 0, 0x10000, 0x20000))
    old_identity = {"chip": "esp32", "mac": "aabbccddeeff", "offset": 0x10000, "size": 0x20000,
                    "table_sha256": hashlib.sha256(table).hexdigest(), "ota_offset": None}
    agent = Agent(AgentConfig(server="ws://127.0.0.1", agent_id="lab", name="Lab", token="secret",
                              simulate=True, state_dir=tmp_path))
    device = agent.devices["lab:sim-esp32"]
    device.adapter, device.simulated = adapter, False
    previous = esp32_application().ljust(0x20000, b"\xff")
    written = []

    async def write_application(identity, data, restoring=False):
        written.append((identity, data, restoring))

    async def read_application(identity):
        return previous

    async def boot_verified():
        pass

    monkeypatch.setattr(adapter, "write_application", write_application)
    monkeypatch.setattr(adapter, "read_application", read_application)
    monkeypatch.setattr(adapter, "boot_verified", boot_verified)
    try:
        digest = agent.backups.save("old", device.id, old_identity, previous)
        agent.journal.put("old", device.id, "unknown", 0, "Interrupted previous release",
                          phase="recovery_required", rollback_status="ready", backup_sha256=digest)
        await agent._restore(device, "old")
        assert written == [(old_identity, previous, True)]
    finally:
        await agent.stop()
