"""Stock UNO R4 Minima USB DFU. All addresses here refer to RA4M1 code flash."""
from contextlib import contextmanager
import hashlib
import re
from time import monotonic, sleep

import libusb_package
import usb.core
import usb.util

from .firmware import VerificationError


VID, RUNTIME, BOOTLOADER = 0x2341, 0x0069, 0x0369
APP_BASE, APP_SIZE, BLOCK, PAGE = 0x4000, 0x3C000, 64, 2048
# ArduinoCore-renesas 1.6.0 UNO_R4 and 1.0.0 SANTIAGO dfu_minima.hex,
# address 0..0x3fff (erased gaps). Both stock binaries UPLOAD absolute blocks.
BOOT_HASHES = {"e0fac95144362af69bd57a33fdf0ebc5a9e2aee99eb9683fc48e04e7e5d9b33e",
               "c4b6f974e9b827bcea4e547cbd87afef92f3f7f9a349dc14a640d91600839ae9"}
CODE_LAYOUT = "@CodeFlash /0x00000000/8*2Ka,120*2Kg"
RESET_REQUIRED = "Minima DFU session is unconfirmed; double-press RESET and confirm the physical reset in recovery"
# A stock loader's ABORT does not clear the partial 2 KiB page buffer in RAM.
# Only controlled runtime DETACH or an operator-confirmed MCU reset establishes
# a clean buffer. Host-only re-enumeration cannot do so on an externally powered board.
_generations = {}


class _UnreadableSerial(ValueError):
    """A Minima was enumerated but its identity could not be confirmed."""


def _uid(value):
    return value.upper() if isinstance(value, str) and re.fullmatch("[0-9a-fA-F]{32}", value) else None


def _devices(pid):
    return usb.core.find(find_all=True, idVendor=VID, idProduct=pid,
                         backend=libusb_package.get_libusb1_backend())


def _device_uid(device):
    try:
        return _uid(device.serial_number)
    except (usb.core.USBError, ValueError):
        return None


def dfu_device_uids():
    """List connected Minima bootloaders, retaining unreadable and duplicate identities."""
    return [_device_uid(device) for device in _devices(BOOTLOADER)]


def _inventory(pid, *, strict=False):
    for device in _devices(pid):
        uid = _device_uid(device)
        if uid:
            yield uid, device
        elif strict:
            mode = "DFU" if pid == BOOTLOADER else "runtime"
            raise _UnreadableSerial(f"Cannot read Minima USB serial in {mode} mode (2341:{pid:04x})")


def dfu_serials():
    seen, duplicates = set(), set()
    for uid, _ in _inventory(BOOTLOADER):
        if uid in seen:
            duplicates.add(uid)
        seen.add(uid)
    return seen - duplicates


def _find(uid):
    matches = [device for pid in (BOOTLOADER, RUNTIME) for serial, device in _inventory(pid, strict=True)
               if serial == uid]
    if len(matches) > 1:
        raise ValueError("Duplicate Minima USB serial; cannot select a single physical board")
    return matches[0] if matches else None


def _functional(interfaces):
    for interface in interfaces:
        extra = bytes(interface.extra_descriptors)
        while extra:
            size = extra[0]
            if size < 2 or size > len(extra):
                raise ValueError("Malformed USB interface descriptor")
            if extra[1] == 0x21 and size == 9:
                yield extra[:9]
            extra = extra[size:]


@contextmanager
def _interface(device, boot):
    number = None
    try:
        interfaces = [i for i in device.get_active_configuration()
                      if (i.bInterfaceClass, i.bInterfaceSubClass, i.bInterfaceProtocol) == (0xFE, 1, 2 if boot else 1)]
        zeros = [i for i in interfaces if i.bAlternateSetting == 0]
        if len(zeros) != 1 or any(i.bInterfaceNumber != zeros[0].bInterfaceNumber for i in interfaces):
            raise ValueError("Missing or ambiguous Minima DFU interface")
        # The stock boot binary puts its shared DFU descriptor after alternate 1.
        descriptors = list(_functional(interfaces))
        if len(descriptors) != 1:
            raise ValueError("Missing or ambiguous Minima DFU functional descriptor")
        descriptor = descriptors[0]
        if boot:
            if (zeros[0].bInterfaceNumber != 0 or descriptor != bytes.fromhex("092107e80340000101")
                    or usb.util.get_string(device, zeros[0].iInterface) != CODE_LAYOUT):
                raise ValueError("Unexpected Minima code-flash DFU interface")
        elif not descriptor[2] & 8:  # WILL_DETACH, no host USB bus reset required
            raise ValueError("Minima runtime cannot detach to DFU")
        usb.util.claim_interface(device, zeros[0].bInterfaceNumber)
        number = zeros[0].bInterfaceNumber
        # Selecting another alternate is unsafe; check the active alternate without modifying it.
        if boot and bytes(device.ctrl_transfer(0x81, 10, 0, number, 1, timeout=1500)) != b"\x00":
            raise ValueError("Minima code-flash alternate 0 must be active")
        yield _DFU(device, number)
    finally:
        try:
            if number is not None:
                usb.util.release_interface(device, number)
        except usb.core.USBError:
            pass  # DETACH may have already removed this USB instance.
        finally:
            usb.util.dispose_resources(device)


class _DFU:
    def __init__(self, device, number):
        self.device, self.number = device, number
        self.deadline = monotonic() + 180

    def _timeout(self, limit):
        remaining = int((self.deadline - monotonic()) * 1000)
        if remaining <= 0:
            raise TimeoutError("Minima DFU session timed out")
        return min(remaining, limit)

    def get(self, request, value, length):
        result = bytes(self.device.ctrl_transfer(0xA1, request, value, self.number, length, timeout=self._timeout(1500)))
        if len(result) != length:
            raise ValueError("Incomplete Minima DFU response")
        return result

    def send(self, request, value=0, data=b""):
        sent = self.device.ctrl_transfer(0x21, request, value, self.number, data, timeout=self._timeout(3000))
        if sent != len(data):
            raise ValueError("Incomplete Minima DFU transfer")

    def idle(self):
        state = self.get(5, 0, 1)[0]
        if state == 9:  # Only a previous upload (read) can be abandoned safely.
            self.send(6)
            state = self.get(5, 0, 1)[0]
        if state != 2:
            raise ValueError(RESET_REQUIRED)

    def upload(self, start, size):
        # The stock callback calculates its address using THIS request length.
        # Even the last transfer must use the normal full 64-byte block size.
        first = start // BLOCK
        count = (size + BLOCK - 1) // BLOCK
        data = b"".join(self.get(2, index, BLOCK) for index in range(first, first + count))
        self.send(6)
        self.idle()
        return data[:size]

    def identify(self, uid):
        self.idle()
        digest = hashlib.sha256(self.upload(0, APP_BASE)).hexdigest()
        if digest not in BOOT_HASHES:
            raise ValueError("Unrecognized stock Minima bootloader or DFU read mapping")
        return {"chip": "ra4m1", "usb_serial": uid, "bootloader_sha256": digest,
                "offset": APP_BASE, "size": APP_SIZE}

    def download(self, image, finished):
        for start in range(0, len(image), BLOCK):
            self.send(1, start // BLOCK, image[start:start + BLOCK])
            deadline = monotonic() + 3
            while True:
                status = self.get(3, 0, 6)
                if status[0] != 0 or status[4] not in (3, 4, 5):
                    raise ValueError(RESET_REQUIRED)
                if status[4] == 5:
                    break
                delay = int.from_bytes(status[1:4], "little") / 1000
                if monotonic() + delay >= deadline:
                    raise TimeoutError(RESET_REQUIRED)
                sleep(max(delay, 0.001))
        # All complete 2 KiB blocks have been programmed. The stock zero-size
        # manifestation would reprogram the last block and close its flash driver.
        self.send(6)
        self.idle()
        finished()  # Full pages committed. A verify failure can now roll back safely.
        if self.upload(APP_BASE, len(image)) != image:
            raise VerificationError("Minima DFU flash read-back differs from the programmed application")


def _enrolled(serial):
    uid = _uid(serial)
    if uid is None:
        raise ValueError("Expected a 32-hex-digit Minima USB serial")
    try:
        device = _find(uid)
    except (ValueError, usb.core.USBError):
        _generations.pop(uid, None)
        raise
    if device is None:
        _generations.pop(uid, None)
        raise ValueError("Enrolled Minima USB device is unavailable")
    return uid, device


@contextmanager
def _verified_boot(uid, device, *, fresh):
    location = (device.bus, device.address)
    clean = _generations.pop(uid, None) == location
    if None in location or not (fresh or clean):
        raise ValueError(RESET_REQUIRED)
    with _interface(device, True) as dfu:
        state = dfu.get(5, 0, 1)[0]
        if state != 2 and (fresh or state != 9):
            raise ValueError(RESET_REQUIRED)
        identity = dfu.identify(uid)
        _generations[uid] = location
        yield dfu, identity


def confirm_physical_reset(serial):
    """Called only after an operator confirms physically resetting this enrolled board."""
    uid, device = _enrolled(serial)
    _generations.pop(uid, None)
    if device.idProduct == BOOTLOADER:
        with _verified_boot(uid, device, fresh=True):
            pass


def _wait_for_loader(uid):
    # Windows can enumerate the new USB instance before its descriptors are readable.
    # Repeat the full identity scan; duplicate identities remain an immediate failure.
    deadline = monotonic() + 8
    while True:
        try:
            device = _find(uid)
        except (_UnreadableSerial, usb.core.USBError) as error:
            if monotonic() >= deadline:
                raise TimeoutError(f"After DFU detach, USB serial check timed out: {error}") from error
        else:
            if device is not None and device.idProduct == BOOTLOADER:
                return device
            if monotonic() >= deadline:
                raise TimeoutError("After DFU detach, the enrolled Minima did not appear with its USB serial")
        sleep(0.1)


@contextmanager
def _stock(serial):
    uid, device = _enrolled(serial)
    from_runtime = device.idProduct == RUNTIME
    if from_runtime:
        _generations.pop(uid, None)
        with _interface(device, False) as runtime:
            runtime.send(0, 1000)
        device = _wait_for_loader(uid)
    with _verified_boot(uid, device, fresh=from_runtime) as session:
        yield session


def probe(serial):
    with _stock(serial) as (_, identity):
        return identity


def read(serial, size):
    if type(size) is not int or not 0 < size <= APP_SIZE:
        raise ValueError("Minima read exceeds the application range")
    with _stock(serial) as (dfu, _):
        return dfu.upload(APP_BASE, size)


def write(serial, data):
    if not isinstance(data, bytes) or not 0 < len(data) <= APP_SIZE:
        raise ValueError("Minima write exceeds the application range")
    image = data.ljust(((len(data) + PAGE - 1) // PAGE) * PAGE, b"\xff")
    with _stock(serial) as (dfu, _):
        uid = _uid(serial)
        location = _generations.pop(uid)

        def completed():
            _generations[uid] = location

        dfu.download(image, completed)


def boot(serial):
    with _stock(serial) as (dfu, _):
        _generations.pop(_uid(serial))
        dfu.send(0, 1000)
