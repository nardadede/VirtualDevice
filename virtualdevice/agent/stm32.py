"""Onboard ST-LINK/SWD on dedicated, single-application NUCLEO-F446RE boards."""
from pathlib import Path
import re
import shutil
import struct
import sys
import tempfile

from .adapters import SerialAdapter
from .programmer import run_programmer


FLASH_BASE = 0x08000000
FLASH_BYTES = 512 * 1024

# STM32F446 reference manual RM0390: DBGMCU_IDCODE, flash size, FLASH_OPTCR
# (RDP level 0, all eight sectors writable, PCROP off) and 96-bit unique ID.
# Run these checks in the same SWD session as each read, write or reset.
_CHECK_TARGET = """
set devid [lindex [read_memory 0xE0042000 32 1] 0]
set kib [lindex [read_memory 0x1FFF7A22 16 1] 0]
if {($devid & 0xfff) != 0x421 || $kib != 512} {
    error "Expected STM32F446 with 512 KiB flash"
}
set options [lindex [read_memory 0x40023C14 32 1] 0]
if {($options & 0x80ffff00) != 0x00ffaa00} {
    error "STM32 flash is protected or has unsupported options"
}
set words [read_memory 0x1FFF7A10 32 3]
if {[llength $words] != 3} {error "Incomplete STM32 UID"}
set uid [format %08x%08x%08x [lindex $words 0] [lindex $words 1] [lindex $words 2]]
if {$uid eq "000000000000000000000000" || $uid eq "ffffffffffffffffffffffff"} {
    error "Invalid STM32 UID"
}
"""

# ST-LINK leaves debug mode when OpenOCD exits. Compare actual flash bytes
# while still attached and halted, before the independent Agent SHA-256 check.
_PROGRAM = f"""
reset halt
flash write_image erase $vd_file {FLASH_BASE:#x} bin
dump_image "$vd_file.readback" {FLASH_BASE:#x} [file size $vd_file]
set original [open $vd_file rb]
set actual [open "$vd_file.readback" rb]
set matches [string equal [read $original] [read $actual]]
close $actual
close $original
if {{!$matches}} {{error "STM32 flash read-back differs from the programmed bytes"}}
"""


def _tcl_file(path):
    # A local temporary directory can contain spaces, Tcl substitutions or quotes.
    value = re.sub(r'([\\$"\[])', r'\\\1', path.resolve().as_posix())
    return f'set vd_file "{value}"'


def openocd_executable():
    executable = shutil.which("openocd")
    if not executable and sys.prefix != sys.base_prefix:
        executable = shutil.which("openocd", path=str(Path(sys.prefix) / "opt" / "openocd" / "bin"))
    if not executable:
        raise FileNotFoundError("Install OpenOCD 0.12+ with its board scripts on PATH or under the Agent venv's opt/openocd")
    return executable


class STM32Adapter(SerialAdapter):
    def __init__(self, port, baudrate, probe_serial):
        super().__init__(port, baudrate)
        if not isinstance(probe_serial, str) or not re.fullmatch(r"[0-9a-fA-F]{24}", probe_serial):
            raise ValueError("NUCLEO-F446RE requires the 24-digit onboard ST-LINK USB serial number")
        self.probe_serial = probe_serial
        self.last_identity = None

    def validate_firmware(self, data):
        if not 64 <= len(data) <= FLASH_BYTES:
            raise ValueError("STM32 image must fit the 512 KiB application flash")
        stack, reset = struct.unpack_from("<II", data)
        if not 0x20000000 < stack <= 0x20020000 or stack % 8:
            raise ValueError("STM32 initial stack pointer is outside aligned F446 SRAM")
        entry = (reset & ~1) - FLASH_BASE
        if not reset & 1 or not 64 <= entry <= len(data) - 2 or data[entry:entry + 2] == b"\xff\xff":
            raise ValueError("STM32 reset vector does not point to Thumb code inside the application")

    def _identity(self, uid):
        return {"chip": "stm32f446re", "probe_serial": self.probe_serial, "uid": uid,
                "offset": FLASH_BASE, "size": FLASH_BYTES}

    async def _swd(self, operation="", identity=None, path=None):
        executable = openocd_executable()
        args = [executable, "-c", "gdb_port disabled", "-c", "tcl_port disabled", "-c", "telnet_port disabled",
                "-f", "board/st_nucleo_f4.cfg", "-c", f"adapter serial {self.probe_serial}"]
        if path is not None:
            args.extend(["-c", _tcl_file(path)])
        script = "init\n" + _CHECK_TARGET
        if identity is not None:
            uid = identity.get("uid")
            if not isinstance(uid, str) or not re.fullmatch("[0-9a-f]{24}", uid) or identity != self._identity(uid):
                raise ValueError("Invalid STM32 backup target or flash geometry")
            script += f'if {{$uid ne "{uid}"}} {{error "STM32 target identity changed"}}\n'
        script += operation + '\necho "VD-F446-UID:$uid"\n'
        args.extend(["-c", "if {[catch {\n" + script + "} why]} {echo $why; shutdown error} else {shutdown}"])
        output = await run_programmer(self, args)
        uids = re.findall(r"^VD-F446-UID:([0-9a-f]{24})\r?$", output, re.MULTILINE)
        if len(uids) != 1:
            raise ValueError("Missing STM32 target identity or incomplete OpenOCD operation")
        return self._identity(uids[0])

    async def prepare_update(self, data=None):
        if data is not None:
            self.validate_firmware(data)
        self.last_identity = await self._swd()
        return self.last_identity

    async def read_application(self, identity, length=None):
        size = FLASH_BYTES if length is None else length
        if type(size) is not int or not 0 < size <= FLASH_BYTES:
            raise ValueError("STM32 flash read outside the application")
        with tempfile.TemporaryDirectory(prefix="virtualdevice-swd-read-") as directory:
            path = Path(directory) / "application.bin"
            await self._swd(f"dump_image $vd_file {FLASH_BASE:#x} {size}", identity, path)
            if path.stat().st_size != size:
                raise ValueError("Incomplete STM32 flash read-back")
            return path.read_bytes()

    async def write_application(self, identity, data, restoring=False):
        self.validate_firmware(data)
        if restoring and len(data) != FLASH_BYTES:
            raise ValueError("STM32 restoration requires the entire original flash")
        with tempfile.TemporaryDirectory(prefix="virtualdevice-swd-write-") as directory:
            path = Path(directory) / "application.bin"
            path.write_bytes(data)
            await self._swd(_PROGRAM, identity, path)

    async def boot_verified(self):
        if self.last_identity is None:
            raise ValueError("STM32 boot requires a verified target identity")
        await self._swd("reset run", self.last_identity)

    async def reset(self):
        await self._swd("reset run", self.last_identity)
