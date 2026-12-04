"""Single-connection STK500v1 application updates for a stock Arduino Uno R3."""
import hashlib
import struct
from time import monotonic, sleep

import serial

from virtualdevice.avr_image import validate_application
from virtualdevice.uno_image import APP_SIZE
from .adapters import SerialAdapter, serial_worker
from .firmware import VerificationError


PAGE_SIZE = 128
FLASH_SIZE = 32768
# ArduinoCore-avr 1.8.6 bootloaders/optiboot/optiboot_atmega328.hex,
# decoded at 0x7e00..0x7fff with erased gaps. A different loader may own more flash.
STOCK_BOOT_SHA256 = "e36d971b54b3336178813bf16cddf2658866367874587f7fc6c560fb629fbc74"
ATMEGA328P_SIGNATURE = b"\x1e\x95\x0f"


def _reset_pulse(wire):
    # Negative-logic DTR drives the Uno R3 reset capacitor. AVRDUDE also
    # allows it to discharge when opening two bootloader sessions back to back.
    wire.dtr = False
    sleep(0.250)
    wire.dtr = True
    sleep(0.0001)
    wire.dtr = False
    sleep(0.100)


class _Loader:
    def __init__(self, wire):
        self.wire = wire
        self.deadline = monotonic() + 90
        self.last_request = None

    def request(self, payload, count=0):
        now = monotonic()
        if now >= self.deadline:
            raise TimeoutError("Uno programming session timed out")
        # Stock Optiboot starts the sketch after about 1 s without UART input.
        # Fail before sending another command if the host was suspended/preempted.
        if self.last_request is not None and now - self.last_request >= 0.65:
            raise TimeoutError("Uno bootloader session expired between commands")
        self.last_request = now
        packet = payload + b"\x20"  # CRC_EOP
        if self.wire.write(packet) != len(packet):
            raise OSError("Incomplete Uno bootloader command")
        reply = self.wire.read(count + 2)
        if len(reply) != count + 2 or reply[0] != 0x14 or reply[-1] != 0x10:
            raise ValueError("Missing or invalid Uno bootloader acknowledgement")
        return reply[1:-1]

    def identify(self):
        _reset_pulse(self.wire)
        # Startup LED flashes can delay the first response. Only the harmless
        # synchronization command is retried, never a page program or reset.
        for attempt in range(3):
            self.wire.reset_input_buffer()
            try:
                self.request(b"\x30")
                break
            except ValueError:
                if attempt == 2:
                    raise
        if self.request(b"\x75", 3) != ATMEGA328P_SIGNATURE:
            raise ValueError("Bootloader did not report the ATmega328P signature")
        boot = self.read_region(APP_SIZE, FLASH_SIZE - APP_SIZE)
        if hashlib.sha256(boot).hexdigest() != STOCK_BOOT_SHA256:
            raise ValueError("Uno bootloader does not match the supported stock 512-byte Optiboot image")

    def address(self, start):
        self.request(b"\x55" + struct.pack("<H", start // 2))

    def read_page(self, start):
        self.address(start)
        return self.request(b"\x74\x00\x80F", PAGE_SIZE)

    def read_region(self, start, length):
        pages = (self.read_page(addr) for addr in range(start, start + length, PAGE_SIZE))
        return b"".join(pages)[:length]

    def write_image(self, image):
        # A full flash page is erased by Optiboot even for a shorter transfer.
        # Iterate only the application, posting 128 bytes and an explicit word address.
        for start in range(0, APP_SIZE, PAGE_SIZE):
            page = image[start:start + PAGE_SIZE]
            if self.read_page(start) != page:
                self.address(start)
                self.request(b"\x64\x00\x80F" + page)
        if self.read_region(0, APP_SIZE) != image:
            raise VerificationError("Uno flash read-back differs from the programmed application")


class UnoAdapter(SerialAdapter):
    def __init__(self, port, baudrate):
        super().__init__(port, baudrate, flash_offset=0)
        self.last_identity = None

    def validate_firmware(self, data):
        validate_application(data, APP_SIZE, "Uno")

    async def _session(self, operation, identity=None, *, data=None, length=None):
        def transaction():
            if not self.bound_board or not self.usb_key or not self.usb_key[2]:
                raise ValueError("Uno firmware needs an enrolled USB serial number")
            self.check_usb_connection()
            wire = serial.Serial(port=None, baudrate=115200, timeout=0.45, write_timeout=1, exclusive=True)
            wire.port = self.port
            wire.dtr = wire.rts = False
            try:
                wire.open()
                self.check_usb_connection()
                loader = _Loader(wire)
                loader.identify()
                vid, pid, serial_number = self.usb_key
                actual = {"chip": "atmega328p", "usb_vid": vid, "usb_pid": pid, "usb_serial": serial_number,
                          "bootloader_sha256": STOCK_BOOT_SHA256, "offset": 0, "size": APP_SIZE}
                if operation == "probe":
                    return actual
                if identity != actual:
                    raise ValueError("Uno USB or application identity does not match the backup")
                if operation == "read":
                    return loader.read_region(0, length)
                if operation in ("write", "restore"):
                    loader.write_image(data)
                elif operation == "boot":
                    loader.request(b"\x51")  # stock Optiboot starts its 16 ms watchdog
                else:
                    raise ValueError("Unknown Uno operation")
            finally:
                wire.close()

        def guarded_transaction():
            try:
                return transaction()
            finally:
                # A second cancellation can interrupt the async wait. Only the
                # worker that actually closed the handle may declare it idle.
                self.programmer_idle = True

        self.programmer_idle = False
        return await serial_worker(guarded_transaction)

    async def prepare_update(self, data=None):
        if data is not None:
            self.validate_firmware(data)
        self.last_identity = await self._session("probe")
        return self.last_identity

    async def read_application(self, identity, length=None):
        size = APP_SIZE if length is None else length
        if type(size) is not int or not 0 < size <= APP_SIZE:
            raise ValueError("Uno flash read outside the application")
        return await self._session("read", identity, length=size)

    async def write_application(self, identity, data, restoring=False):
        self.validate_firmware(data)
        if restoring and len(data) != APP_SIZE:
            raise ValueError("Uno restore requires the complete application backup")
        await self._session("restore" if restoring else "write", identity, data=data.ljust(APP_SIZE, b"\xff"))

    async def boot_verified(self):
        if self.last_identity is None:
            raise ValueError("Uno boot requires an identified target")
        await self._session("boot", self.last_identity)

    async def reset(self):
        def pulse():
            self.check_usb_connection()
            _reset_pulse(self.serial)
        if not self.online:
            raise OSError("Uno serial port is offline")
        await serial_worker(pulse)
