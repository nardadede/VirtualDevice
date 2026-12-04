import pytest

from tests.agent.fake_micro import Board, LOCATION, NEW, OLD, PAGE, SIZE, Wire, port
from virtualdevice.agent import micro
from virtualdevice.agent.firmware import VerificationError


@pytest.fixture
def target(monkeypatch):
    board = Board()
    monkeypatch.setattr(micro, "discover_ports", lambda: board.ports)
    monkeypatch.setattr(micro.serial, "Serial", board.wire)
    adapter = micro.MicroAdapter(board.app.device, 115200, LOCATION)
    adapter.usb_product = (0x2341, 0x8037)
    adapter.usb_key = ("micro", "location", LOCATION)
    adapter.bound_board = True
    adapter.port_lock = object()
    return board, adapter


async def test_application_backup_write_read_and_boot_on_the_original_usb_socket(target):
    board, adapter = target
    identity = await adapter.prepare_update(NEW)
    assert await adapter.read_application(identity) == OLD
    assert await adapter.prepare_update() == identity
    await adapter.write_application(identity, NEW)
    assert await adapter.read_application(identity, 9) == NEW[:9]
    assert board.flash[SIZE:] == b"\x72" * 4096
    assert board.programs[-1] == 0 and max(board.programs) == SIZE-PAGE
    await adapter.boot_verified()
    assert board.app in board.ports
    assert board.opens == ["COM3", "COM8"]


async def test_listed_bootloader_port_can_become_openable_after_the_first_attempt(target, monkeypatch):
    board, adapter = target
    original_open = Wire.open
    attempts = []

    def open_after_windows_registers_port(wire):
        if wire.port == board.boot.device:
            attempts.append(wire.port)
            if len(attempts) == 1:
                raise micro.serial.SerialException("could not open port 'COM8': FileNotFoundError(2)")
        original_open(wire)

    monkeypatch.setattr(Wire, "open", open_after_windows_registers_port)
    identity = await adapter.prepare_update(NEW)
    assert attempts == ["COM8", "COM8"]
    assert await adapter.read_application(identity) == OLD
    await adapter.write_application(identity, NEW)
    assert await adapter.read_application(identity) == NEW
    await adapter.boot_verified()
    assert board.opens == ["COM3", "COM8"]


@pytest.mark.parametrize("bootloader_disappears", [False, True])
async def test_unopenable_bootloader_times_out_without_reopening_the_sketch(target, monkeypatch,
                                                                          bootloader_disappears):
    board, adapter = target
    original_open = Wire.open
    attempts = []
    clock = 0.0

    def advance(seconds):
        nonlocal clock
        clock += seconds

    def unavailable_boot_port(wire):
        if wire.port == board.boot.device:
            attempts.append(wire.port)
            if bootloader_disappears:
                board.ports = [board.app, board.other]
            raise micro.serial.SerialException("could not open port 'COM8': FileNotFoundError(2)")
        original_open(wire)

    monkeypatch.setattr(micro, "monotonic", lambda: clock)
    monkeypatch.setattr(micro, "sleep", advance)
    monkeypatch.setattr(micro, "BOOT_WAIT", 0.2)
    monkeypatch.setattr(Wire, "open", unavailable_boot_port)

    with pytest.raises(TimeoutError, match="bootloader port could not be opened"):
        await adapter.prepare_update(NEW)
    assert clock == pytest.approx(0.2)
    assert len(attempts) == (1 if bootloader_disappears else 4)
    assert board.opens == ["COM3"] and not board.programs and board.flash[:SIZE] == OLD


@pytest.mark.parametrize("failure", ["wrong signature", "wrong boot size", "duplicated location"])
async def test_unsafe_targets_are_rejected_before_programming(target, failure):
    board, adapter = target
    if failure == "wrong signature":
        board.signature = b"\x0f\x95\x1e"
    elif failure == "wrong boot size":
        board.fuse = 0xde
    else:
        board.ports.append(port("COM9", 0x8037, LOCATION))
    with pytest.raises(ValueError):
        await adapter.prepare_update(NEW)
    assert not board.programs and "COM5" not in board.opens and "COM9" not in board.opens


async def test_readback_corruption_can_be_restored_through_the_same_handle(target):
    board, adapter = target
    identity = await adapter.prepare_update(NEW)
    backup = await adapter.read_application(identity)
    board.corrupt = True
    with pytest.raises(VerificationError):
        await adapter.write_application(identity, NEW)
    assert board.flash[:2] == b"\xff\xff"
    assert await adapter.prepare_update() == identity
    await adapter.write_application(identity, backup, restoring=True)
    assert await adapter.read_application(identity) == OLD
    await adapter.boot_verified()
    assert board.opens == ["COM3", "COM8"]


async def test_lost_loader_cannot_reopen_another_board_for_automatic_rollback(target):
    board, adapter = target
    identity = await adapter.prepare_update(NEW)
    board.disconnect = True
    with pytest.raises(OSError):
        await adapter.write_application(identity, NEW)
    with pytest.raises(ValueError):
        await adapter.prepare_update()
    assert board.opens == ["COM3", "COM8"]
    board.disconnect = False
    await adapter.confirm_same_board()
    assert await adapter.prepare_update() == identity
    await adapter.write_application(identity, OLD, restoring=True)
    await adapter.boot_verified()
    assert board.opens == ["COM3", "COM8", "COM8"]


async def test_leaving_preparation_restarts_the_original_sketch_without_writing(target):
    board, adapter = target
    lock = adapter.port_lock
    identity = await adapter.prepare_update(NEW)
    assert await adapter.read_application(identity) == OLD
    await adapter.leave_preparation()
    assert board.app in board.ports and not board.programs
    assert adapter.port_lock is lock and adapter.programmer_idle
    with pytest.raises(ValueError):
        await adapter.read_application(identity)
