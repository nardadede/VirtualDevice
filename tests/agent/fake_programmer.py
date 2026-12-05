"""Harmless child processes emulate esptool's file boundary, never serial I/O."""
import asyncio
import hashlib
import json
from pathlib import Path
import sys

from tests.agent.test_rollback import partition_table, table_entry


class EmulatedESP32:
    def __init__(self, directory, old_image, failure=None):
        self.path = directory / "emulated-flash.bin"
        self.table = partition_table(table_entry(0, 0, 0x10000, 0x20000))
        self.old_partition = old_image.ljust(0x20000, b"\xff")
        flash = bytearray(b"\xff" * 0x30000)
        flash[0x8000:0x9000], flash[0x10000:] = self.table, self.old_partition
        self.path.write_bytes(flash)
        self.failure = failure
        self.calls = []
        self.writes = []
        self.readbacks = 0
        self.actual_spawn = asyncio.create_subprocess_exec
        self.check = None

    async def spawn(self, *args, **options):
        if self.check:
            await self.check()
        if args[1:3] == ("-m", "virtualdevice.agent.probe"):
            self.calls.append(("probe",))
            return await self.actual_spawn(sys.executable, "-c",
                "print('VD-PROBE:' + " + repr(json.dumps({"chip": "esp32", "mac": "aabbccddeeff",
                                                        "revision_major": 3, "revision": 301})) + ")", **options)
        assert args[:5] == (sys.executable, "-m", "esptool", "--chip", "esp32")
        operation = args[13]
        self.calls.append((operation, *args[14:]))
        assert args[11:13] == ("--after", "hard-reset" if operation == "read-mac" else "no-reset")
        code = "from pathlib import Path;import sys;p=Path(sys.argv[1]);data=bytearray(p.read_bytes());"
        if operation == "read-flash":
            offset, size = int(args[14], 0), int(args[15])
            self.readbacks += offset == 0x10000 and bool(self.writes)
            corrupt = self.failure in ("verify", "restore") and len(self.writes) == 1 and offset == 0x10000
            code += "v=data[int(sys.argv[2]):int(sys.argv[2])+int(sys.argv[3])];"
            if corrupt:
                code += "v[0]^=1;"
            code += "Path(sys.argv[4]).write_bytes(v)"
            params = [str(offset), str(size), args[16]]
        elif operation == "write-flash":
            offset = int(args[14], 0)
            assert offset == 0x10000, "Only the selected application may be written"
            value = Path(args[15]).read_bytes()
            self.writes.append(value)
            code += "v=Path(sys.argv[3]).read_bytes();offset=int(sys.argv[2]);data[offset:offset+len(v)]=v;p.write_bytes(data);"
            fail = (self.failure == "write" and len(self.writes) == 1) or (self.failure == "restore" and len(self.writes) == 2)
            code += "raise SystemExit(" + str(int(fail)) + ")"
            params = [str(offset), args[15]]
        elif operation == "read-mac":
            assert self.readbacks, "Application reset preceded read-back"
            code += "print('MAC: aa:bb:cc:dd:ee:ff')"
            params = []
        else:
            raise AssertionError(operation)
        return await self.actual_spawn(sys.executable, "-c", code, str(self.path), *params, **options)

    def application_hash(self):
        return hashlib.sha256(self.path.read_bytes()[0x10000:]).hexdigest()
