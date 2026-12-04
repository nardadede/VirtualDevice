"""Serial operations run off the event loop; no physical port is opened on import."""
import asyncio
from collections import deque
import copy
import hashlib
import json
import math
from pathlib import Path
import re
import sys
import struct
import tempfile
import time

import serial
from serial.tools import list_ports

from .port_lock import PortLock, port_identity
from .programmer import run_programmer
from .firmware import durable_write, select_partition
from .micro_usb import MICRO_USB, MICRO_BOOT_USB, MICRO_RUNTIME_USB, micro_location, windows_micro_sockets


MINIMA_RUNTIME_USB = (0x2341, 0x0069)


def usb_serial_number(port):
    serial_number = getattr(port, "serial_number", None)
    if serial_number and (getattr(port, "vid", None), getattr(port, "pid", None)) == MINIMA_RUNTIME_USB:
        return serial_number.upper()
    return serial_number


def discover_ports(allowlist=()):
    enumerated = list(list_ports.comports())
    if sys.platform == "win32":
        micro_ports = [p for p in enumerated if (getattr(p, "vid", None), getattr(p, "pid", None)) in MICRO_USB]
        if micro_ports:
            try:
                sockets = windows_micro_sockets()
            except OSError:
                sockets = {}
            for port in micro_ports:
                port.micro_socket = sockets.get((port.device.upper(), port.vid, port.pid))
    if not allowlist:
        return enumerated
    result = []
    for port in enumerated:
        for configured in allowlist:
            if "://" in configured:
                continue
            exact = configured.casefold() == port.device.casefold() if sys.platform == "win32" else configured == port.device
            alias = False
            if not exact:
                try:
                    alias = Path(configured).exists() and Path(configured).resolve() == Path(port.device).resolve()
                except OSError:
                    pass
            if exact or alias:
                selected = copy.copy(port)
                selected.device = configured
                result.append(selected)
                break
    return result


async def serial_worker(function, *args):
    """A cancelled asyncio waiter must not release the port while its thread runs."""
    task = asyncio.create_task(asyncio.to_thread(function, *args))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        try:
            await task
        finally:
            raise


class SerialAdapter:
    observe_dtr = False

    def __init__(self, port, baudrate, flash_offset=None):
        self.port = port
        self.baudrate = baudrate
        self.flash_offset = flash_offset
        self.serial = None
        self.port_lock = None
        self.programmer_idle = True
        self.usb_key = None
        self.usb_product = None
        self.bound_board = False

    def _lock_port(self, require_present=False):
        return PortLock(self.port, require_present=require_present, usb_key=self.usb_key, bound_board=self.bound_board,
                        flash_capable=self.flash_offset is not None)

    def check_usb_connection(self):
        if self.usb_product in MICRO_RUNTIME_USB and not self.bound_board:
            # Re-check before opening an unbound Micro: Caterina can reuse the very same COM number.
            matches = [p for p in discover_ports() if port_identity(p.device) == port_identity(self.port)]
            if (len(matches) != 1 or (matches[0].vid, matches[0].pid) != self.usb_product
                    or (self.usb_key and micro_location(matches[0]) != self.usb_key[2])):
                raise ValueError("Arduino Micro changed port or USB mode")
            return
        if not self.bound_board:
            # A fixed COM can be reassigned between inventory scans, including to a Caterina loader.
            if "://" not in self.port and any(
                (getattr(p, "vid", None), getattr(p, "pid", None)) in MICRO_USB
                and port_identity(p.device) == port_identity(self.port) for p in list_ports.comports()
            ):
                raise ValueError("Arduino Micro replaced the device on this port")
            return
        matches = [p for p in list_ports.comports() if usb_serial_number(p) == self.usb_key[2]]
        if (len(matches) != 1 or (matches[0].vid, matches[0].pid) != self.usb_key[:2]
                or port_identity(matches[0].device) != port_identity(self.port)):
            raise ValueError("The selected USB board has moved, disconnected or has a duplicate serial number")

    @property
    def online(self):
        return self.serial is not None and self.serial.is_open

    async def open(self):
        def opener():
            self.check_usb_connection()
            if self.usb_product in MICRO_BOOT_USB:
                raise ValueError("Arduino Micro Caterina has no sketch serial terminal")
            if self.baudrate == 1200 and self.usb_product in MICRO_RUNTIME_USB:
                raise ValueError("1200 baud requests the Arduino Micro bootloader")
            if self.baudrate == 1200 and self.usb_product == MINIMA_RUNTIME_USB:
                raise ValueError("1200 baud is a bootloader request on the UNO R4 Minima")
            obj = serial.serial_for_url(self.port, baudrate=self.baudrate, timeout=0.1,
                                        write_timeout=2, do_not_open=True)
            obj.dtr = self.observe_dtr
            obj.rts = False
            if sys.platform != "win32":
                obj.exclusive = True
            try:
                obj.open()
                self.check_usb_connection()
            except BaseException:
                obj.close()
                raise
            return obj
        if not self.online:
            if self.port_lock is None and "://" not in self.port:
                self.port_lock = self._lock_port()
            try:
                if self.port_lock is not None:
                    self.port_lock.require_idle()
            except BaseException:
                self.port_lock.close()
                self.port_lock = None
                raise
            task = asyncio.create_task(asyncio.to_thread(opener))
            try:
                self.serial = await asyncio.shield(task)
            except asyncio.CancelledError:
                try:
                    late_handle = await task
                except Exception:
                    pass
                else:
                    await serial_worker(late_handle.close)
                if self.port_lock is not None:
                    self.port_lock.close()
                    self.port_lock = None
                raise
            except BaseException:
                if self.port_lock is not None:
                    self.port_lock.close()
                    self.port_lock = None
                raise

    async def close(self, release_port=True):
        obj, self.serial = self.serial, None
        if obj is not None:
            await serial_worker(obj.close)
        if release_port and self.port_lock is not None:
            self.port_lock.close()
            self.port_lock = None

    def begin_programming(self, job_id):
        if self.port_lock is None:
            raise ValueError("Firmware requires exclusive physical port ownership")
        self.port_lock.begin_programming(job_id)

    def end_programming(self, job_id):
        if self.port_lock is not None:
            self.port_lock.end_programming(job_id)

    def recover_programming(self, job_id):
        # On POSIX an unplugged tty has no st_rdev. A pathname fallback would
        # select a different lock and falsely report its marker as absent.
        self.check_usb_connection()
        ownership = self.port_lock or self._lock_port(require_present=sys.platform != "win32")
        try:
            ownership.end_programming(job_id)
        finally:
            if ownership is not self.port_lock:
                ownership.close()

    def acquire_recovery(self, job_id):
        self.check_usb_connection()
        ownership = self.port_lock or self._lock_port(require_present=sys.platform != "win32")
        try:
            ownership.require_job(job_id)
        except BaseException:
            if ownership is not self.port_lock:
                ownership.close()
            raise
        self.port_lock = ownership

    def transaction_arguments(self, *operation, after="no-reset"):
        return [sys.executable, "-m", "esptool", "--chip", "esp32", "--port", self.port,
                "--baud", "460800", "--before", "default-reset", "--after", after, *operation]

    async def read_region(self, offset, size):
        await asyncio.to_thread(self.check_usb_connection)
        with tempfile.TemporaryDirectory(prefix="virtualdevice-read-") as directory:
            output = Path(directory) / "flash.bin"
            await run_programmer(self, self.transaction_arguments("read-flash", hex(offset), str(size), str(output)))
            if output.stat().st_size != size:
                raise ValueError("Incomplete flash read-back")
            return output.read_bytes()

    async def prepare_update(self, data=None):
        from .esp32_session import bound_operation, validate_revision

        await asyncio.to_thread(self.check_usb_connection)
        if data is not None:
            self.validate_firmware(data)
        if self.bound_board:
            identity = await bound_operation(self, "probe")
            validate_revision(data, identity["revision_major"], identity["revision"])
            if data is not None and len(data) > identity["size"]:
                raise ValueError("Firmware does not fit the configured application partition")
            self._esp32_identity = identity
            return identity
        output = await run_programmer(self, [sys.executable, "-m", "virtualdevice.agent.probe", self.port])
        lines = [line[9:] for line in output.splitlines() if line.startswith("VD-PROBE:")]
        if len(lines) != 1:
            raise ValueError("Missing ESP32 identity/security evidence")
        chip = json.loads(lines[0])
        if (not isinstance(chip, dict) or chip.get("chip") != "esp32"
                or not isinstance(chip.get("mac"), str) or not re.fullmatch(r"[0-9a-f]{12}", chip["mac"])):
            raise ValueError("Invalid ESP32 identity")
        major, revision = chip.get("revision_major"), chip.get("revision")
        validate_revision(data, major, revision)
        table = await self.read_region(0x8000, 4096)
        identity = select_partition(table, self.flash_offset, len(data) if data is not None else 1)
        if identity["ota_offset"] is not None:
            selection = await self.read_region(identity["ota_offset"], 8192)
            if selection != b"\xff" * 8192:
                raise ValueError("Active/custom OTA selection is unsupported; boot metadata is never rewritten")
        # Keep the persisted identity compatible with backups from earlier releases.
        return {**identity, "chip": chip["chip"], "mac": chip["mac"]}

    async def read_application(self, identity, length=None):
        if self.bound_board:
            from .esp32_session import bound_operation

            return await bound_operation(self, "read", identity, length=identity["size"] if length is None else length)
        return await self.read_region(identity["offset"], identity["size"] if length is None else length)

    async def write_application(self, identity, data, restoring=False):
        await asyncio.to_thread(self.check_usb_connection)
        if self.bound_board:
            from .esp32_session import bound_operation

            await bound_operation(self, "restore" if restoring else "write", identity, data=data)
            return
        with tempfile.TemporaryDirectory(prefix="virtualdevice-write-") as directory:
            image = Path(directory) / "application.bin"
            image.write_bytes(data)
            await run_programmer(self, self.transaction_arguments("write-flash", hex(identity["offset"]), str(image)))

    async def boot_verified(self):
        await asyncio.to_thread(self.check_usb_connection)
        if self.bound_board:
            from .esp32_session import bound_operation

            await bound_operation(self, "boot", getattr(self, "_esp32_identity", None))
            return
        await run_programmer(self, self.transaction_arguments("read-mac", after="hard-reset"))

    async def read(self):
        if not self.online:
            raise OSError("Serial port is offline")
        return await serial_worker(self.serial.read, min(max(self.serial.in_waiting, 1), 4096))

    async def write(self, data):
        if not self.online:
            raise OSError("Serial port is offline")
        return await serial_worker(self.serial.write, data)

    async def reset(self):
        if self.flash_offset is None:
            raise ValueError("Reset requires an explicitly configured ESP32 profile")
        def pulse():
            self.check_usb_connection()
            self.serial.dtr = False
            self.serial.rts = True
            time.sleep(0.1)
            self.serial.rts = False
            time.sleep(0.1)
        await serial_worker(pulse)

    def validate_firmware(self, data):
        if self.flash_offset is None:
            raise ValueError("Firmware requires an explicitly configured ESP32 profile")
        if data.startswith(b"VD-SIM"):
            raise ValueError("Simulator firmware cannot be programmed into real hardware")
        from esptool.bin_image import LoadFirmwareImage

        try:
            image = LoadFirmwareImage("esp32", data)
            if image.chip_id != 0:
                raise ValueError("Firmware targets a different ESP32 chip family")
            if not 1 <= len(image.segments) <= 16 or image.checksum != image.calculate_checksum():
                raise ValueError("ESP32 image segment checksum is invalid")
            if image.append_digest and (len(image.stored_digest) != 32 or image.stored_digest != image.calc_digest):
                raise ValueError("ESP32 image appended SHA-256 is invalid")
            first = image.segments[0].data
            if len(first) < 256 or first[:4] != struct.pack("<I", 0xABCD5432):
                raise ValueError("Expected an ESP-IDF/Arduino ESP32 application image; bootloader and merged images are unsupported")
        except Exception as error:
            raise ValueError("Invalid ESP32 application image: " + str(error)[:300]) from error


class SimulatorAdapter:
    def __init__(self, name, flash_supported=False, state_path=None):
        self.name = name
        self.version = "1.0"
        self.flash_supported = flash_supported
        self.programmer_idle = True
        self.online = True
        self.led = False
        self.output = deque(maxlen=64)
        self.next_telemetry = 0.0
        self.state_path = Path(state_path) if state_path else None
        self.failure = None
        self.step_delay = 0.15
        self.image = b"VD-SIM\n" + json.dumps({"name": self.name, "version": self.version}).encode()
        if self.state_path and self.state_path.exists():
            self.image = self.state_path.read_bytes()
            value = self.validate_firmware(self.image) if flash_supported else json.loads(self.image[7:])
            self.name, self.version = value["name"], value["version"]

    async def open(self):
        self.online = True

    async def close(self, release_port=True):
        self.online = False

    def begin_programming(self, job_id):
        pass

    def end_programming(self, job_id):
        pass

    def recover_programming(self, job_id):
        pass

    def acquire_recovery(self, job_id):
        self.failure = None

    async def prepare_update(self, data=None):
        if data is not None:
            value = self.validate_firmware(data)
            self.failure = value.get("simulate_failure")
            self.step_delay = value.get("simulate_delay_ms", 150) / 1000
        await asyncio.sleep(self.step_delay)
        return {"chip": "simulator", "mac": "simulated", "offset": 0x10000, "size": 4096,
                "table_sha256": hashlib.sha256(b"virtualdevice-sim-partition-v1").hexdigest(), "ota_offset": None}

    async def read_application(self, identity, length=None):
        await asyncio.sleep(self.step_delay)
        value = self.image.ljust(identity["size"], b"\xff")
        if length is not None and self.failure in ("verify", "rollback"):
            return bytes([value[0] ^ 1]) + value[1:length]
        return value if length is None else value[:length]

    async def write_application(self, identity, data, restoring=False):
        await asyncio.sleep(self.step_delay)
        if restoring and self.failure == "rollback":
            raise OSError("Simulated previous-firmware restoration failure")
        value = self.validate_firmware(data.rstrip(b"\xff"))
        self.image = data.rstrip(b"\xff")
        if self.state_path:
            durable_write(self.state_path, self.image)
        self.name, self.version = value["name"], value["version"]
        if not restoring and self.failure == "write":
            raise OSError("Simulated interrupted firmware write")
        if restoring:
            self.failure = None

    async def boot_verified(self):
        await self.reset()

    async def read(self):
        if self.output:
            return self.output.popleft()
        now = time.monotonic()
        if self.online and now >= self.next_telemetry:
            self.next_telemetry = now + 0.75
            return (json.dumps({"temperature": round(23 + math.sin(now / 9), 2),
                                "humidity": round(48 + 3 * math.cos(now / 11), 2)}) + "\n").encode()
        return b""

    async def write(self, data):
        text = data.decode("utf-8", "replace").strip()
        command = text.lower()
        if command == "help":
            reply = "Commands: help, ping, status, led on, led off"
        elif command == "ping":
            reply = "pong"
        elif command == "status":
            reply = json.dumps({"name": self.name, "version": self.version, "led": self.led})
        elif command in ("led on", "led off"):
            self.led = command == "led on"
            reply = "LED " + ("on" if self.led else "off")
        else:
            reply = f"Echo: {text}; unknown command, use help"
        self.output.append((reply[:4096] + "\n").encode())
        return len(data)

    async def reset(self):
        self.led = False
        self.output.append(f"[SIMULATED] boot {self.name} firmware {self.version}\n".encode())

    def validate_firmware(self, data):
        if not self.flash_supported:
            raise ValueError("Generic simulator is a serial monitor only")
        if not data.startswith(b"VD-SIM\n"):
            raise ValueError("Simulator firmware must begin with VD-SIM newline")
        try:
            value = json.loads(data[7:])
        except (ValueError, RecursionError, UnicodeError) as error:
            raise ValueError("Invalid simulator firmware JSON") from error
        if not isinstance(value, dict) or any(not isinstance(value.get(k), str) or not 1 <= len(value[k]) <= 64 for k in ("name", "version")):
            raise ValueError("Simulator firmware requires string name and version (1-64 characters)")
        if value.get("simulate_failure") not in (None, "write", "verify", "rollback"):
            raise ValueError("Invalid simulator failure mode")
        if type(value.get("simulate_delay_ms", 0)) is not int or not 0 <= value.get("simulate_delay_ms", 0) <= 1000:
            raise ValueError("Simulator delay must be an integer from 0 to 1000 ms")
        if len(data) > 4096:
            raise ValueError("Simulator firmware exceeds its application partition")
        return value
