import hashlib
import json
from types import SimpleNamespace

import pytest

from tests.agent.test_flash import esp32_application
from tests.agent.test_rollback import partition_table, table_entry


KEY = [0x10C4, 0xEA60, "LAB-ESP"]
OFFSET = 0x10000


@pytest.fixture
def target(monkeypatch):
    from virtualdevice.agent import esp32_session as module

    table = partition_table(table_entry(0, 0, OFFSET, 8192))
    original = esp32_application().ljust(8192, b"\xff")
    state = SimpleNamespace(mac=b"\x02\x22\x33\x44\x55\x66", revision=301, table=table, secure=False,
                            encrypted=False, flash=original, writes=0, boots=0, closes=0, connects=0)
    class Wire:
        def __init__(self, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *_): state.closes += 1

    class Rom:
        CHIP_DETECT_MAGIC_REG_ADDR, MAGIC_VALUE = 0x40001000, 0x00F01D83
        def __init__(self, port, baud):
            self._port = port

        def connect(self, mode, attempts):
            state.connects += 1

        def read_reg(self, _): return self.MAGIC_VALUE
        def get_secure_boot_enabled(self): return state.secure
        def get_flash_encryption_enabled(self): return state.encrypted
        def read_mac(self): return state.mac
        def get_chip_revision(self): return state.revision
        def get_major_chip_version(self): return state.revision // 100
        def change_baud(self, _): pass
        def hard_reset(self): state.boots += 1

    def read_flash(esp, address, size, no_progress):
        assert esp._port is not None
        return state.table if address == 0x8000 else state.flash[:size]

    def write_flash(esp, images, no_progress):
        # esptool 5.5.0 only reopens the port on a serial failure if attempts > 1.
        assert esp.WRITE_FLASH_ATTEMPTS == 1
        assert images[0][0] == OFFSET
        state.flash = images[0][1].ljust(8192, b"\xff")
        state.writes += 1

    port = SimpleNamespace(device="COM7", vid=KEY[0], pid=KEY[1], serial_number=KEY[2])
    monkeypatch.setattr(module.list_ports, "comports", lambda: [port])
    monkeypatch.setattr(module, "SingleOpenPort", Wire)
    monkeypatch.setattr(module, "ESP32ROM", Rom)
    monkeypatch.setattr(module, "run_stub", lambda esp: esp)
    monkeypatch.setattr(module, "attach_flash", lambda esp: None)
    monkeypatch.setattr(module, "detect_flash_size", lambda esp: "4MB")
    monkeypatch.setattr(module, "read_flash", read_flash)
    monkeypatch.setattr(module, "write_flash", write_flash)
    return module, state


def test_probed_handle_validates_and_programs_only_selected_partition(target, tmp_path):
    module, state = target
    req = dict(port="COM7", usb_key=KEY, offset=OFFSET)
    identity = module.perform(**req, operation="probe")
    assert identity["table_sha256"] == hashlib.sha256(state.table).hexdigest()
    old = state.flash
    file = tmp_path / "application.bin"
    file.write_bytes(esp32_application(2))
    module.perform(**req, operation="write", identity=identity, path=file)
    module.perform(**req, operation="read", identity=identity, path=file, length=len(esp32_application(2)))
    assert file.read_bytes() == esp32_application(2)
    file.write_bytes(old)
    module.perform(**req, operation="restore", identity=identity, path=file)
    assert state.flash == old and state.writes == 2 and not state.boots
    module.perform(**req, operation="boot", identity=identity)
    assert state.boots == 1 and state.connects == state.closes == 5


@pytest.mark.parametrize("field,value", [("mac", b"\x02\x98\x76\x54\x32\x10"), ("revision", 300),
    ("table", partition_table(table_entry(0, 0, OFFSET, 16384))), ("secure", True), ("encrypted", True)])
def test_swap_or_protection_change_blocks_write_and_reset_in_current_session(target, tmp_path, field, value):
    module, state = target
    req = dict(port="COM7", usb_key=KEY, offset=OFFSET)
    identity = module.perform(**req, operation="probe")
    setattr(state, field, value)
    file = tmp_path / "image.bin"
    file.write_bytes(esp32_application())
    for op in ("write", "boot", "read"):
        with pytest.raises(ValueError):
            module.perform(**req, operation=op, identity=identity, path=file, length=288)
    assert state.writes == state.boots == 0 and state.closes == 4


def test_reopening_a_lost_serial_session_fails_without_acquiring_a_new_handle(monkeypatch):
    from virtualdevice.agent.esp32_session import SingleOpenPort
    import serial

    opens = []
    monkeypatch.setattr(serial.Serial, "open", lambda port: opens.append(port))
    handle = SingleOpenPort(port=None)
    handle.open()
    with pytest.raises(ValueError, match="reopen"):
        handle.open()
    assert opens == [handle]


async def test_bound_serial_adapter_sends_backup_write_and_boot_to_selected_usb_session(target, monkeypatch):
    from virtualdevice.agent.adapters import SerialAdapter

    module, state = target
    board = SerialAdapter("COM7", 115200, OFFSET)
    board.bound_board = True
    board.usb_key = tuple(KEY)

    async def dispatch(_adapter, args):
        assert args[1:3] == ["-m", "virtualdevice.agent.esp32_session"]
        return "VD-SESSION:" + json.dumps(module.perform(**json.loads(args[3])))

    async def unexpected_launch(*args, **kwargs):
        pytest.fail("An enrolled board must use its selected USB session")

    monkeypatch.setattr(module, "run_programmer", dispatch)
    monkeypatch.setattr("virtualdevice.agent.adapters.run_programmer", unexpected_launch)
    new = esp32_application(2)
    identity = await board.prepare_update(new)
    old = await board.read_application(identity)
    await board.write_application(identity, new)
    assert await board.read_application(identity, len(new)) == new
    await board.boot_verified()
    await board.write_application(identity, old, restoring=True)
    assert state.flash == old and state.boots == 1
