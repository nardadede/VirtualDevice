"""Stock Uno loader transactions on a byte-level serial emulator; no hardware."""
import hashlib
import struct
from types import SimpleNamespace

import pytest


def sketch(version=1):
    data = bytearray(b"\xff" * 32256)
    data[:4] = b"\x0c\x94\x34\x00"  # JMP word 0x34
    data[104:108] = b"\x00\x00\xff\xcf"
    data[4096] = version
    return bytes(data)


class Optiboot:
    def __init__(self):
        self.flash = bytearray(sketch() + bytes(range(256)) * 2)
        self.signature = b"\x1e\x95\x0f"
        self.corrupt = False
        self.fail_write = False
        self.pages = []
        self.boots = self.opens = self.closes = 0

    def serial(self, **kwargs):
        assert kwargs["baudrate"] == 115200 and kwargs["write_timeout"] > 0 and kwargs["timeout"] > 0
        target = self

        class Wire:
            def __init__(self):
                self.reply = b""
                self.address = None
                self.reset_seen = False

            def open(self):
                target.opens += 1

            def close(self):
                target.closes += 1

            @property
            def dtr(self):
                return False

            @dtr.setter
            def dtr(self, active):
                if active:
                    self.reset_seen = True

            def reset_input_buffer(self):
                self.reply = b""

            def write(self, packet):
                assert self.reset_seen
                assert packet[-1] == 0x20
                command, payload = packet[0], packet[1:-1]
                output = b""
                if command == 0x30:  # synchronize
                    assert not payload
                elif command == 0x75:
                    output = target.signature
                elif command == 0x55:
                    self.address = struct.unpack("<H", payload)[0] * 2
                elif command in (0x74, 0x64):
                    size = int.from_bytes(payload[:2], "big")
                    assert size == 128 and payload[2] == ord("F") and self.address % 128 == 0
                    if command == 0x74:
                        assert len(payload) == 3 and self.address + size <= 32768
                        output = target.flash[self.address:self.address + size]
                    else:
                        assert len(payload) == 131 and self.address + size <= 32256
                        if target.fail_write:
                            raise OSError("USB disconnected while writing")
                        target.pages.append(self.address)
                        target.flash[self.address:self.address + size] = payload[3:]
                        if target.corrupt:
                            target.flash[self.address] ^= 1
                elif command == 0x51:
                    assert not payload
                    target.boots += 1
                else:
                    raise AssertionError(f"Unexpected STK opcode {command:#x}")
                self.reply = b"\x14" + output + b"\x10"
                return len(packet)

            def read(self, n):
                data, self.reply = self.reply[:n], self.reply[n:]
                return data

        return Wire()


@pytest.fixture
def lab(monkeypatch):
    from virtualdevice.agent import uno
    target = Optiboot()
    port = SimpleNamespace(device="COM7", vid=0x2341, pid=0x0043, serial_number="UNO-R3-1")
    monkeypatch.setattr("virtualdevice.agent.adapters.list_ports.comports", lambda: [port])
    monkeypatch.setattr(uno.serial, "Serial", target.serial)
    monkeypatch.setattr(uno, "sleep", lambda seconds: None)
    monkeypatch.setattr(uno, "STOCK_BOOT_SHA256", hashlib.sha256(target.flash[-512:]).hexdigest())
    board = uno.UnoAdapter("COM7", 9600)
    board.bound_board = True
    board.usb_key = (port.vid, port.pid, port.serial_number)
    return board, target, port


async def test_stock_uno_backup_write_readback_and_restore(lab):
    board, target, _ = lab
    identity = await board.prepare_update(sketch(2))
    assert identity["offset"] == 0 and identity["size"] == 32256
    old = await board.read_application(identity)
    boot = bytes(target.flash[-512:])
    assert old == sketch()
    opens = target.opens
    await board.write_application(identity, sketch(2))
    assert target.opens == opens + 1 and target.pages == [4096]
    assert await board.read_application(identity, 4097) == sketch(2)[:4097]
    assert target.boots == 0
    await board.boot_verified()
    assert target.boots == 1
    await board.write_application(identity, old, restoring=True)
    assert await board.read_application(identity) == old
    assert target.flash[-512:] == boot
    assert target.opens == target.closes and board.programmer_idle


@pytest.mark.parametrize("change", ["signature", "bootloader", "bridge", "backup-id"])
async def test_changed_board_or_loader_rejected_before_page_writes(lab, change):
    board, target, port = lab
    identity = await board.prepare_update()
    if change == "signature":
        target.signature = b"\x1e\x95\x16"
    elif change == "bootloader":
        target.flash[-90] ^= 1
    elif change == "bridge":
        port.serial_number = "OTHER"
    else:
        identity = dict(identity, size=32768)
    with pytest.raises(ValueError):
        await board.write_application(identity, sketch(2))
    assert not target.pages and not target.boots and board.programmer_idle


@pytest.mark.parametrize("fault", ["corrupt", "fail_write"])
async def test_uno_write_fault_does_not_resume_or_reopen_in_session(lab, fault):
    board, target, _ = lab
    identity = await board.prepare_update()
    setattr(target, fault, True)
    opens = target.opens
    with pytest.raises((ValueError, OSError)):
        await board.write_application(identity, sketch(2))
    assert target.opens == target.closes == opens + 1 and not target.boots
    assert board.programmer_idle


def test_uno_reset_vectors_must_land_on_non_erased_application_code(lab):
    board, _, _ = lab
    board.validate_firmware(sketch())
    board.validate_firmware(b"\x01\xc0\xff\xff\x00\x00")  # RJMP to byte 4
    for raw in (b"\xff" * 32256, b"\x0c\x94\x00\x3f", b"\x01\xc0\xff\xff\xff\xff",
                b"\xfd\xcf\x00\x00", b"\xff\xcf\x00\x00", sketch() + b"\xff"):
        with pytest.raises(ValueError):
            board.validate_firmware(raw)


def test_idle_expired_bootloader_session_cannot_issue_another_command(monkeypatch):
    from virtualdevice.agent import uno

    now, sent = [100.0], []
    monkeypatch.setattr(uno, "monotonic", lambda: now[0])
    wire = SimpleNamespace(write=lambda data: sent.append(data) or len(data),
                           read=lambda size: b"\x14\x10")
    loader = uno._Loader(wire)
    loader.request(b"\x30")
    now[0] += 2
    with pytest.raises(TimeoutError):
        loader.request(b"\x51")
    assert sent == [b"\x30\x20"]
