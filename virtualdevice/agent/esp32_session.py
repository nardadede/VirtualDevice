"""Bind an enrolled board's esptool operation to one open USB handle and chip."""
import json
from pathlib import Path
import sys
import tempfile

from esptool.bin_image import LoadFirmwareImage
from esptool.cmds import attach_flash, detect_flash_size, read_flash, run_stub, write_flash
from esptool.targets.esp32 import ESP32ROM
from esptool.util import flash_size_bytes
import serial
from serial.tools import list_ports

from .firmware import select_partition
from .port_lock import port_identity
from .programmer import run_programmer


class SingleOpenPort(serial.Serial):
    """esptool reset and flash retries must never reopen a recycled COM/tty."""

    def open(self):
        if getattr(self, "_opened_before", False):
            raise ValueError("Lost enrolled ESP32 connection; refusing to reopen the port")
        super().open()
        self._opened_before = True


def validate_revision(data, major, revision):
    if (type(major) is not int or type(revision) is not int or not 0 <= major <= 255
            or not 0 <= revision <= 65535 or revision // 100 != major):
        raise ValueError("Missing or invalid ESP32 chip revision evidence")
    if data is None:
        return
    image = LoadFirmwareImage("esp32", data)
    # esptool's legacy/full revision selection. At application offsets the CLI
    # only warns about incompatibility.
    full = image.max_rev_full != 0 and not (
        image.max_rev_full == 65535 and image.min_rev_full == 0 and image.min_rev != 0)
    compatible = image.min_rev_full <= revision <= image.max_rev_full if full else major >= image.min_rev
    if not compatible:
        raise ValueError("Firmware chip revision requirements do not match connected ESP32")


def perform(port, usb_key, offset, operation, identity=None, path=None, length=None):
    if operation not in ("probe", "read", "write", "restore", "boot") or (operation != "probe" and not identity):
        raise ValueError("Invalid or unbound ESP32 operation")
    path = Path(path) if path is not None else None
    data = path.read_bytes() if operation in ("write", "restore") else None
    wire = SingleOpenPort(port=None, baudrate=115200, exclusive=True)
    wire.port = port
    wire.rts = wire.dtr = False
    with wire:
        matches = [p for p in list_ports.comports() if p.serial_number == usb_key[2]]
        if (len(matches) != 1 or [matches[0].vid, matches[0].pid] != list(usb_key[:2])
                or port_identity(matches[0].device) != port_identity(port)):
            raise ValueError("Enrolled USB identity does not match the open ESP32 port")
        rom = ESP32ROM(wire, 115200)
        rom.connect(mode="default-reset", attempts=1)
        if rom.read_reg(rom.CHIP_DETECT_MAGIC_REG_ADDR) != rom.MAGIC_VALUE:
            raise ValueError("Configured profile requires classic ESP32")
        if rom.get_secure_boot_enabled() or rom.get_flash_encryption_enabled():
            raise ValueError("Protected ESP32 flash is unsupported")
        mac = bytes(rom.read_mac())
        if len(mac) != 6 or mac in (bytes(6), b"\xff" * 6):
            raise ValueError("Invalid ESP32 MAC")
        major, revision = rom.get_major_chip_version(), rom.get_chip_revision()
        validate_revision(data, major, revision)
        chip = {"chip": "esp32", "mac": mac.hex(), "revision_major": major, "revision": revision}
        if identity and any(identity.get(key) != value for key, value in chip.items()):
            raise ValueError("ESP32 target identity or revision changed")
        esp = run_stub(rom)
        esp.change_baud(460800)
        attach_flash(esp)
        capacity = flash_size_bytes(detect_flash_size(esp))
        table = read_flash(esp, 0x8000, 4096, no_progress=True)
        actual = {**select_partition(table, offset, len(data) if data is not None else 1), **chip}
        ota = actual["ota_offset"]
        if not capacity or offset + actual["size"] > capacity or (ota is not None and ota + 8192 > capacity):
            raise ValueError("ESP32 application or OTA metadata exceeds detected physical flash")
        if ota is not None and read_flash(esp, ota, 8192, no_progress=True) != b"\xff" * 8192:
            raise ValueError("Active/custom OTA selection is unsupported")
        if identity is not None and identity != actual:
            raise ValueError("ESP32 chip or partition identity changed before operation")
        if operation == "read":
            if type(length) is not int or not 0 < length <= actual["size"]:
                raise ValueError("ESP32 read outside the application partition")
            readback = read_flash(esp, offset, length, no_progress=True)
            if len(readback) != length:
                raise ValueError("Incomplete ESP32 flash read-back")
            path.write_bytes(readback)
        elif operation in ("write", "restore"):
            if operation == "restore" and len(data) != actual["size"]:
                raise ValueError("Incomplete ESP32 application backup")
            esp.WRITE_FLASH_ATTEMPTS = 1
            write_flash(esp, [(offset, data)], no_progress=True)
        elif operation == "boot":
            esp.hard_reset()
        return actual


async def bound_operation(adapter, operation, identity=None, *, data=None, length=None):
    request = dict(port=adapter.port, usb_key=adapter.usb_key, offset=adapter.flash_offset,
                   operation=operation, identity=identity, length=length)
    with tempfile.TemporaryDirectory(prefix="virtualdevice-esp32-") as directory:
        path = Path(directory) / "application.bin"
        if data is not None:
            path.write_bytes(data)
        request["path"] = str(path)
        result = await run_programmer(adapter, [sys.executable, "-m", "virtualdevice.agent.esp32_session",
                                                json.dumps(request)])
        lines = [s.removeprefix("VD-SESSION:") for s in result.splitlines() if s.startswith("VD-SESSION:")]
        if len(lines) != 1:
            raise ValueError("Missing ESP32 operation completion evidence")
        if operation == "read":
            if path.stat().st_size != length:
                raise ValueError("Incomplete ESP32 flash read-back")
            return path.read_bytes()
        return json.loads(lines[0])


if __name__ == "__main__":
    print("VD-SESSION:" + json.dumps(perform(**json.loads(sys.argv[1]))), flush=True)
