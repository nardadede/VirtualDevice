"""Keep sketch-local profiles usable after Arduino's normal initial upload."""
import csv
import hashlib
from pathlib import Path
import struct

import pytest

from tests.agent.test_flash import esp32_application
from virtualdevice.agent.adapters import SerialAdapter


@pytest.mark.asyncio
@pytest.mark.parametrize("sketch", ["analog_sensor", "sensor_lab"])
async def test_example_factory_profile_accepts_update_without_reading_arduino_ota_bytes(monkeypatch, sketch):
    profile = Path(__file__).resolve().parents[2] / "examples" / "esp32" / sketch / "partitions.csv"
    assert profile.is_file(), "Each sketch needs a factory profile; Arduino's default initializes active OTA data"
    rows = csv.reader(line for line in profile.read_text().splitlines() if line.strip() and not line.lstrip().startswith("#"))
    wire = bytearray()
    regions = []
    types = {"app": 0, "data": 1}
    subtypes = {(0, "factory"): 0, (1, "nvs"): 2, (1, "coredump"): 3, (1, "spiffs"): 0x82}
    for row in rows:
        name, kind, subtype, start, size, flags = (value.strip() for value in row)
        kind = types[kind]
        start, size = int(start, 0), int(size, 0)
        assert not flags, "The example profile must not encrypt partitions"
        assert start + size <= 0x400000, "Example boards have 4 MB flash"
        assert start + size <= 0xE000 or start >= 0x10000, "Reserve Arduino's boot_app0 write at 0xE000"
        regions.append((name, kind, subtypes[kind, subtype], start, size))
        wire.extend(struct.pack("<HBBII16sI", 0x50AA, kind, subtypes[kind, subtype], start, size, name.encode(), 0))
    assert ("nvs", 1, 2, 0x9000, 0x5000) in regions
    assert [(kind, subtype, start, size) for _, kind, subtype, start, size in regions if kind == 0] == [
        (0, 0, 0x10000, 0x200000)]
    table = (wire + b"\xeb\xeb" + b"\xff" * 14 + hashlib.md5(wire).digest()).ljust(4096, b"\xff")
    adapter = SerialAdapter("NO-PHYSICAL-PORT", 115200, 0x10000)
    reads = []

    async def probe(*args):
        return 'VD-PROBE:{"chip":"esp32","mac":"aabbccddeeff","revision_major":3,"revision":301}\n'

    async def read_region(offset, size):
        reads.append((offset, size))
        assert (offset, size) == (0x8000, 4096), "Factory selection must ignore boot_app0 bytes in the reserved gap"
        return table

    monkeypatch.setattr("virtualdevice.agent.adapters.run_programmer", probe)
    monkeypatch.setattr(adapter, "read_region", read_region)
    identity = await adapter.prepare_update(esp32_application())
    assert identity["offset"] == 0x10000 and identity["size"] == 0x200000
    assert identity["ota_offset"] is None
    assert reads == [(0x8000, 4096)]
