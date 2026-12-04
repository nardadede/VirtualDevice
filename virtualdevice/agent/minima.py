"""UNO R4 Minima monitoring and stock native-USB DFU transactions."""
from virtualdevice.minima_image import MINIMA_OFFSET, MINIMA_SIZE, validate_minima_image

from . import minima_dfu
from .adapters import MINIMA_RUNTIME_USB, SerialAdapter, serial_worker


class MinimaAdapter(SerialAdapter):
    observe_dtr = True  # Arduino's native SerialUSB exposes sketch traffic only with DTR asserted.
    validate_firmware = staticmethod(validate_minima_image)

    def __init__(self, port, baudrate, serial_number):
        if baudrate == 1200:
            raise ValueError("1200 baud is a bootloader request on the UNO R4 Minima")
        super().__init__(port, baudrate, flash_offset=MINIMA_OFFSET)
        self.uid = serial_number
        self.last_identity = None
        self.prepared_for_update = False

    @property
    def dfu_only(self):
        return self.port == "dfu://" + self.uid

    def _require_binding(self):
        if not self.bound_board or self.usb_key != (*MINIMA_RUNTIME_USB, self.uid):
            raise ValueError("Minima operations require an enrolled native USB MCU UID")

    def check_usb_connection(self):
        self._require_binding()
        if self.dfu_only:
            if self.uid not in minima_dfu.dfu_serials():
                raise ValueError("Reconnect the original UNO R4 Minima before DFU recovery")
        else:
            super().check_usb_connection()

    async def open(self):
        if not self.dfu_only:
            await super().open()

    async def _usb(self, operation, *args):
        self._require_binding()

        def run():
            try:
                return operation(self.uid, *args)
            finally:
                # Only the thread that closed the USB handle can report it idle.
                self.programmer_idle = True

        self.programmer_idle = False
        return await serial_worker(run)

    async def prepare_update(self, data=None):
        if data is not None:
            self.validate_firmware(data)
        preparing = data is not None or self.prepared_for_update
        self.last_identity = None
        try:
            actual = await self._usb(minima_dfu.probe)
            if (not isinstance(actual, dict) or actual.get("chip") != "ra4m1" or actual.get("offset") != MINIMA_OFFSET
                    or actual.get("size") != MINIMA_SIZE or actual.get("usb_serial") != self.uid):
                raise ValueError("Minima DFU chip, USB UID or application area does not match the enrolled board")
        except (OSError, ValueError) as error:
            self.prepared_for_update = False
            if preparing:
                raise ValueError(str(error)[:250] + "; if the board is still in DFU, press RESET once "
                                 "to restart the unchanged sketch") from error
            raise
        self.last_identity = actual
        if data is not None:
            self.prepared_for_update = True
        return actual

    def _require_identity(self, identity):
        if self.last_identity is None or self.last_identity != identity:
            raise ValueError("Minima operation requires the probed application's identity")

    async def read_application(self, identity, length=None):
        self._require_identity(identity)
        size = MINIMA_SIZE if length is None else length
        if type(size) is not int or not 0 < size <= MINIMA_SIZE:
            raise ValueError("Minima flash read outside the application")
        return await self._usb(minima_dfu.read, size)

    async def write_application(self, identity, data, restoring=False):
        self._require_identity(identity)
        self.validate_firmware(data)
        if restoring and len(data) != MINIMA_SIZE:
            raise ValueError("Minima restoration requires the complete previous application")
        self.prepared_for_update = False
        await self._usb(minima_dfu.write, data)

    async def boot_verified(self):
        if self.last_identity is None:
            raise ValueError("Minima boot requires a probed target")
        self.prepared_for_update = False
        await self._usb(minima_dfu.boot)

    async def leave_preparation(self):
        if self.prepared_for_update:
            await self.boot_verified()

    async def confirm_physical_reset(self):
        if self.port_lock is None or not self.programmer_idle:
            raise ValueError("Minima rollback requires an idle, exclusively owned device")
        await self._usb(minima_dfu.confirm_physical_reset)

    async def reset(self):
        if self.dfu_only or not self.online:
            raise OSError("Minima sketch serial port is offline")
        await serial_worker(self.check_usb_connection)
        await self.close(release_port=False)
        await self._usb(minima_dfu.boot)
