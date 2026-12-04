"""Bounded partition validation and durable, identity-bound update snapshots."""
import hashlib
import json
import os
from pathlib import Path
import struct

MAX_PARTITION = 4 * 1024 * 1024
JOB_FIELDS = ("job_id", "device_id", "status", "progress", "message", "phase", "integrity",
              "rollback_status", "backup_sha256")


class VerificationError(ValueError):
    pass


def wire_job(job):
    # Historical successes predate read-back; retain their legacy wire shape.
    fields = JOB_FIELDS[:5] if job.get("legacy") else JOB_FIELDS
    return {key: job[key] for key in fields}


def select_partition(table, offset, image_size):
    if len(table) != 4096:
        raise ValueError("Partition table must be one complete sector")
    entries = []
    checksum = False
    for index in range(0, 0xC00, 32):
        raw = table[index:index + 32]
        if raw[:2] == b"\xeb\xeb":
            if raw[2:16] != b"\xff" * 14 or raw[16:] != hashlib.md5(table[:index]).digest():
                raise ValueError("Partition table checksum mismatch")
            checksum = True
            if table[index + 32:] != b"\xff" * (4096 - index - 32):
                raise ValueError("Unexpected partition data after checksum")
            break
        if raw[:2] != b"\xaa\x50":
            raise ValueError("Malformed or unchecked partition table")
        _, kind, subtype, start, size, name, flags = struct.unpack("<HBBII16sI", raw)
        if flags or start < 0x9000 or not size or start % 4096 or size % 4096 or start + size > 16 * 1024 * 1024:
            raise ValueError("Unsupported, encrypted or unaligned partition")
        if kind == 0 and start % 0x10000:
            raise ValueError("Application partition alignment is invalid")
        if any(start < e["offset"] + e["size"] and e["offset"] < start + size for e in entries):
            raise ValueError("Overlapping partitions")
        entries.append(dict(kind=kind, subtype=subtype, offset=start, size=size))
    if not checksum or not entries:
        raise ValueError("Missing partition checksum")
    matches = [e for e in entries if e["kind"] == 0 and e["offset"] == offset]
    if len(matches) != 1 or not 0 < image_size <= matches[0]["size"] <= MAX_PARTITION:
        raise ValueError("Firmware does not fit the configured application partition")
    selected = matches[0]
    if sum(e["kind"] == 0 and e["subtype"] == selected["subtype"] for e in entries) != 1:
        raise ValueError("Ambiguous application boot partition")
    if selected["subtype"] not in (0, 0x10):
        raise ValueError("Only factory or initial ota_0 direct serial programming is supported")
    if selected["subtype"] == 0x10 and any(e["kind"] == 0 and e["subtype"] == 0 for e in entries):
        raise ValueError("Factory boot selection conflicts with ota_0 programming")
    ota = [e for e in entries if e["kind"] == 1 and e["subtype"] == 0]
    if len(ota) > 1 or (ota and ota[0]["size"] != 8192) or (selected["subtype"] == 0x10 and not ota):
        raise ValueError("Unsupported OTA selection metadata")
    return {"offset": offset, "size": selected["size"], "table_sha256": hashlib.sha256(table).hexdigest(),
            "ota_offset": ota[0]["offset"] if ota else None}


def sync_directory(path):
    if os.name != "nt":
        descriptor = os.open(path, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def durable_write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".pending")
    try:
        with temporary.open("wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        sync_directory(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


class BackupStore:
    def __init__(self, state_dir, journal, max_bytes=64 * 1024 * 1024):
        self.root = Path(state_dir) / "firmware-backups"
        self.journal = journal
        self.max_bytes = max_bytes

    def directory(self, job_id):
        return self.root / hashlib.sha256(job_id.encode()).hexdigest()

    def save(self, job_id, device_id, identity, data):
        if len(data) != identity["size"] or not 0 < len(data) <= MAX_PARTITION:
            raise ValueError("Incomplete application backup")
        directory = self.directory(job_id)
        if directory.exists():
            raise ValueError("An existing backup cannot be overwritten")
        self.root.mkdir(parents=True, exist_ok=True)
        # The root's name and the new job directory's name must also survive a
        # crash, not only the contents of the leaf directory.
        sync_directory(self.root.parent)
        files = list(self.root.glob("*/backup.bin"))
        used = sum(path.stat().st_size for path in files)
        protected = {self.directory(j["job_id"]) for j in self.journal.jobs.values()
                     if j["status"] in ("queued", "running", "unknown")}
        for path in sorted(files, key=lambda p: p.stat().st_mtime):
            if used + len(data) <= self.max_bytes:
                break
            if path.parent not in protected:
                size = path.stat().st_size
                path.unlink()
                (path.parent / "manifest.json").unlink(missing_ok=True)
                path.parent.rmdir()
                used -= size
        if used + len(data) > self.max_bytes:
            raise OSError("Firmware backup quota is full; unresolved backups are retained")
        digest = hashlib.sha256(data).hexdigest()
        manifest = dict(job_id=job_id, device_id=device_id, identity=identity, sha256=digest, size=len(data))
        durable_write(directory / "backup.bin", data)
        durable_write(directory / "manifest.json", json.dumps(manifest, sort_keys=True).encode())
        sync_directory(self.root)
        # The destructive operation may use only bytes re-read from committed storage.
        self.load(job_id, device_id, digest)
        return digest

    def load(self, job_id, device_id, digest):
        directory = self.directory(job_id)
        manifest_path, data_path = directory / "manifest.json", directory / "backup.bin"
        if manifest_path.stat().st_size > 4096 or data_path.stat().st_size > MAX_PARTITION:
            raise ValueError("Oversized backup metadata or contents")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        data = data_path.read_bytes()
        if (not isinstance(manifest, dict) or manifest.get("job_id") != job_id or manifest.get("device_id") != device_id
                or manifest.get("sha256") != digest or manifest.get("size") != len(data)
                or hashlib.sha256(data).hexdigest() != digest):
            raise ValueError("Backup binding or SHA-256 mismatch")
        identity = manifest.get("identity")
        if not isinstance(identity, dict) or identity.get("size") != len(data) or not data:
            raise ValueError("Invalid backup identity")
        return identity, data
