"""Arduino Micro native-USB application programming with the stock Caterina AVR109 loader."""
from time import monotonic, sleep

import serial

from virtualdevice.micro_image import MICRO_SIZE, validate_micro_application
from .adapters import SerialAdapter, discover_ports, serial_worker
from .firmware import VerificationError
from .micro_usb import MICRO_BOOT_USB, MICRO_RUNTIME_USB, micro_location
from .port_lock import port_identity


PAGE_SIZE = 128
BOOT_WAIT = 10.0


class _Caterina:
    def __init__(self, wire):
        self.wire = wire
        # Caterina can start the sketch after 8 seconds without a block operation.
        self.last_block = monotonic()

    def request(self, packet, size, expected=None):
        sent_at = monotonic()
        if sent_at - self.last_block >= 5:
            raise TimeoutError("Micro bootloader session expired; no further commands were sent")
        if self.wire.write(packet) != len(packet):
            raise OSError("Incomplete Micro bootloader write")
        response = self.wire.read(size)
        if len(response) != size or (expected is not None and response != expected):
            raise ValueError("Unexpected Micro bootloader response")
        if packet[:1] in (b"B", b"g"):
            self.last_block = sent_at
        return response

    def identify(self):
        # The seven-byte software identifier is the first seven bytes of "CATERINA".
        self.request(b"S", 7, b"CATERIN")
        self.request(b"s", 3, b"\x87\x95\x1e")  # AVR109 transmits signature bytes in reverse order.
        self.request(b"b", 3, b"Y\x00\x80")
        fuse = self.request(b"N", 1)[0]
        if fuse & 7:
            raise ValueError("Micro requires the 4 KiB boot section and the boot reset vector")

    def _address(self, offset):
        if not 0 <= offset < MICRO_SIZE or offset % 2:
            raise ValueError("Micro word address outside application flash")
        self.request(b"A" + (offset // 2).to_bytes(2, "big"), 1, b"\r")

    def read(self, offset, length):
        if offset < 0 or length < 1 or offset + length > MICRO_SIZE:
            raise ValueError("Micro read outside application flash")
        self._address(offset)
        data = bytearray()
        while len(data) < length:
            count = min(PAGE_SIZE, length - len(data))
            # Flash addresses increment after a complete 16-bit word.
            count += count % 2
            data.extend(self.request(b"g" + count.to_bytes(2, "big") + b"F", count))
        return bytes(data[:length])

    def _page(self, offset, data):
        if offset % PAGE_SIZE or len(data) != PAGE_SIZE:
            raise ValueError("Micro writes require a complete aligned flash page")
        self._address(offset)
        self.request(b"B\x00\x80F" + data, 1, b"\r")

    def program(self, data):
        old = self.read(0, MICRO_SIZE)
        if old == data:
            return
        # Stock Caterina stays in the loader while the first application word is erased.
        # Keep the reset vector erased until all other pages have passed readback.
        erased = b"\xff" * PAGE_SIZE
        if old[:PAGE_SIZE] != erased:
            self._page(0, erased)
            if self.read(0, PAGE_SIZE) != erased:
                raise VerificationError("Micro reset-vector page did not erase")
        for offset in range(PAGE_SIZE, MICRO_SIZE, PAGE_SIZE):
            page = data[offset:offset + PAGE_SIZE]
            if old[offset:offset + PAGE_SIZE] != page:
                self._page(offset, page)
        if self.read(PAGE_SIZE, MICRO_SIZE - PAGE_SIZE) != data[PAGE_SIZE:]:
            raise VerificationError("Micro application flash read-back mismatch")
        self._page(0, data[:PAGE_SIZE])
        if self.read(0, PAGE_SIZE) != data[:PAGE_SIZE]:
            raise VerificationError("Micro reset-vector read-back mismatch")


class MicroAdapter(SerialAdapter):
    observe_dtr = True
    validate_firmware = staticmethod(validate_micro_application)

    def __init__(self, port, baudrate, location):
        if baudrate == 1200:
            raise ValueError("1200 baud requests the Arduino Micro bootloader")
        super().__init__(port, baudrate, flash_offset=0)
        self.location = location
        self._loader = None
        self._identity = None
        self._recovery_confirmed = False

    @property
    def bootloader_only(self):
        return self.usb_product in MICRO_BOOT_USB

    def _port(self):
        if not self.bound_board or not self.location or self.usb_key != ("micro", "location", self.location):
            raise ValueError("Micro programming requires an enrolled USB location")
        matches = [port for port in discover_ports() if micro_location(port) == self.location]
        if len(matches) > 1:
            raise ValueError("Ambiguous Micro USB location")
        if matches and (matches[0].vid, matches[0].pid) not in MICRO_RUNTIME_USB | MICRO_BOOT_USB:
            raise ValueError("A different USB device occupies the enrolled Micro location")
        return matches[0] if matches else None

    def _require_port(self, expected):
        current = self._port()
        if (current is None or (current.vid, current.pid) != (expected.vid, expected.pid)
                or port_identity(current.device) != port_identity(expected.device)):
            raise ValueError("The selected Micro USB port changed")

    def check_usb_connection(self):
        current = self._port()
        if (current is None or port_identity(current.device) != port_identity(self.port)
                or (current.vid, current.pid) != self.usb_product):
            raise ValueError("Reconnect the Arduino Micro at its enrolled USB location")

    def _open_wire(self, port):
        # Open at the loader's normal speed first so checking a port cannot trigger a touch.
        self._require_port(port)
        wire = serial.Serial(port=None, baudrate=57600, timeout=1, write_timeout=1, exclusive=True)
        wire.port, wire.dtr, wire.rts = port.device, True, False
        try:
            wire.open()
            self._require_port(port)
        except BaseException:
            wire.close()
            raise
        return wire

    def _touch(self, port):
        if port is None or (port.vid, port.pid) not in MICRO_RUNTIME_USB:
            raise ValueError("Micro reset requires its application-mode USB port")
        wire = self._open_wire(port)
        try:
            wire.baudrate = 1200
            wire.dtr = False
        finally:
            wire.close()

    def _enter_loader(self, recovery=False):
        if self.port_lock is None:
            raise ValueError("Micro programming requires exclusive USB ownership")
        if not recovery:
            self.check_usb_connection()
        port = self._port()
        if port is None:
            raise ValueError("Arduino Micro is absent from its enrolled USB location")
        if (port.vid, port.pid) in MICRO_RUNTIME_USB:
            self._touch(port)
        deadline = monotonic() + BOOT_WAIT
        open_error = None
        while monotonic() < deadline:
            port = self._port()
            if port and (port.vid, port.pid) in MICRO_BOOT_USB:
                # Windows can enumerate a COM port before the handle can be opened.
                try:
                    wire = self._open_wire(port)
                except serial.SerialException as error:
                    open_error = error
                else:
                    break
            sleep(0.05)
        else:
            if open_error is not None:
                raise TimeoutError(
                    f"Micro bootloader port could not be opened at the enrolled USB location: {open_error}"
                ) from open_error
            raise TimeoutError("Micro bootloader did not appear at the enrolled USB location")
        try:
            loader = _Caterina(wire)
            loader.identify()
        except BaseException:
            wire.close()
            raise
        self._loader = loader
        self._identity = dict(chip="atmega32u4", bootloader="Caterina", usb_location=self.location,
                              boot_vid=port.vid, boot_pid=port.pid, offset=0, size=MICRO_SIZE)

    def _drop_loader(self):
        loader, self._loader = self._loader, None
        self._identity = None
        if loader:
            loader.wire.close()

    async def _work(self, operation, *args):
        def execute():
            try:
                return operation(*args)
            except VerificationError:
                # A complete read with different bytes leaves the AVR109 stream synchronized.
                raise
            except BaseException:
                # Partial frames, disconnects and timeouts invalidate this session. Never resume
                # automatic restoration through a freshly enumerated board at the same socket.
                self._drop_loader()
                raise
            finally:
                self.programmer_idle = True
        self.programmer_idle = False
        return await serial_worker(execute)

    async def open(self):
        if not self.bootloader_only:
            await super().open()

    async def close(self, release_port=True):
        if self._loader is not None:
            await serial_worker(self._drop_loader)
        self._recovery_confirmed = False
        await super().close(release_port)

    async def confirm_same_board(self):
        if self.port_lock is None or not self.programmer_idle or self._loader is not None:
            raise ValueError("Micro recovery requires an idle, exclusively owned board")
        self._recovery_confirmed = True

    async def prepare_update(self, data=None):
        if data is not None:
            self.validate_firmware(data)
        if self._loader is None:
            recovery, self._recovery_confirmed = self._recovery_confirmed, False
            if data is None and not recovery:
                raise ValueError("Micro USB session was lost; explicitly confirm the original board before recovery")
            await self._work(self._enter_loader, recovery)
        return dict(self._identity)

    def _require_identity(self, identity):
        if self._loader is None or self._identity != identity:
            raise ValueError("Micro application operation requires the identified bootloader session")

    async def read_application(self, identity, length=None):
        self._require_identity(identity)
        count = MICRO_SIZE if length is None else length
        if type(count) is not int or not 0 < count <= MICRO_SIZE:
            raise ValueError("Micro flash read outside the application")
        return await self._work(self._loader.read, 0, count)

    async def write_application(self, identity, data, restoring=False):
        self._require_identity(identity)
        self.validate_firmware(data)
        if restoring and len(data) != MICRO_SIZE:
            raise ValueError("Micro restore requires the complete application backup")
        await self._work(self._loader.program, data.ljust(MICRO_SIZE, b"\xff"))

    async def boot_verified(self):
        if self._loader is None:
            raise ValueError("Micro boot requires the identified bootloader session")

        def exit_loader():
            self._loader.request(b"E", 1, b"\r")
            self._drop_loader()

        await self._work(exit_loader)

    async def leave_preparation(self):
        if self._loader:
            await self.boot_verified()

    async def reset(self):
        if self.bootloader_only or not self.online:
            raise OSError("Micro sketch serial port is offline")
        await self.close(release_port=False)

        def reset_sketch():
            self.check_usb_connection()
            self._touch(self._port())

        await self._work(reset_sketch)
