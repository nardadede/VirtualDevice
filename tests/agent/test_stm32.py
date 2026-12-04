"""Exercise SWD control scripts against emulated STM32 registers, without a probe."""
from pathlib import Path
import struct
import sys

import pytest

from virtualdevice.agent.stm32 import STM32Adapter


def test_agent_can_use_openocd_from_its_own_environment(tmp_path, monkeypatch):
    from virtualdevice.agent.stm32 import openocd_executable

    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    monkeypatch.setenv("PATH", "")
    with pytest.raises(FileNotFoundError, match="OpenOCD"):
        openocd_executable()
    executable = tmp_path / "opt" / "openocd" / "bin" / ("openocd.exe" if sys.platform == "win32" else "openocd")
    executable.parent.mkdir(parents=True)
    executable.touch(mode=0o755)
    assert Path(openocd_executable()) == executable


SERIAL = "066FFF525052877267071934"
FLASH_BYTES = 512 * 1024


def adapter():
    return STM32Adapter("COM7", 115200, SERIAL)


def application(size=1024, sp=0x20020000, reset=0x08000101):
    return struct.pack("<II", sp, reset) + bytes([0x42]) * (size - 8)


@pytest.mark.parametrize("data", [
    b"VD-SIM\n{}", b"\xff" * 256, application(sp=0x20021000), application(sp=0x20020004),
    application(reset=0x08000100), application(reset=0x08010001), application(reset=0x08000003),
    application(FLASH_BYTES + 1),
], ids=["simulator", "blank", "stack-range", "stack-alignment", "non-thumb", "outside-image",
        "points-into-vector-table", "too-large"])
def test_wrong_vectors_or_size_rejected(data):
    board = adapter()
    with pytest.raises(ValueError):
        board.validate_firmware(data)


def test_full_flash_backup_and_unpadded_upload_use_same_vector_checks():
    board = adapter()
    board.validate_firmware(application())
    board.validate_firmware(application().ljust(FLASH_BYTES, b"\xff"))


class OpenOcdTarget:
    """Run the actual guard and operation Tcl, emulating only OpenOCD commands."""

    def __init__(self, interp):
        self.interp = interp
        self.registers = {
            0xE0042000: (0x10000421,), 0x1FFF7A22: (512,),
            0x1FFF7A10: (0xF1234567, 0x02233445, 0x3456ABCD), 0x40023C14: (0x00FFAAED,),
        }
        self.flash = bytearray(application().ljust(FLASH_BYTES, b"\xff"))
        self.writes = 0
        self.boots = 0

    def dump_image(self, filename, address, size):
        assert int(address, 0) == 0x08000000
        Path(filename).write_bytes(self.flash[:int(size, 0)])

    def flash_command(self, *args):
        operation, erase, filename, base, kind = args
        assert (operation, erase, int(base, 0), kind) == ("write_image", "erase", 0x08000000, "bin")
        data = Path(filename).read_bytes()
        self.flash[:len(data)] = data
        self.writes += 1

    async def run(self, _board, args):
        interp = self.interp
        output, errors, options = [], [], {}
        def read_memory(address, width, count):
            key = int(address, 0)
            assert (int(width), int(count)) == {
                0xE0042000: (32, 1), 0x1FFF7A22: (16, 1),
                0x1FFF7A10: (32, 3), 0x40023C14: (32, 1),
            }[key]
            return " ".join(hex(value) for value in self.registers[key])

        def reset(action):
            if action == "run":
                self.boots += 1
            else:
                assert action in ("halt", "init")

        assert Path(args[0]).stem.lower() == "openocd"
        for name in ("gdb_port", "tcl_port", "telnet_port", "adapter"):
            interp.createcommand(name, lambda *a, name=name: options.update({name: a}))
        for name, callback in {
            "init": lambda: None, "read_memory": read_memory, "echo": output.append,
            "reset": reset, "dump_image": self.dump_image, "flash": self.flash_command,
            "shutdown": lambda *a: errors.extend(a),
        }.items():
            interp.createcommand(name, callback)
        for flag, value in zip(args[1::2], args[2::2], strict=True):
            if flag == "-f":
                assert value == "board/st_nucleo_f4.cfg"
            else:
                assert flag == "-c"
                interp.eval(value)
        assert options == {"adapter": ("serial", SERIAL), "gdb_port": ("disabled",),
                           "tcl_port": ("disabled",), "telnet_port": ("disabled",)}
        if errors:
            raise RuntimeError(" ".join(output))
        return "\n".join(output)


@pytest.fixture(scope="module")
def tcl_interpreter():
    tkinter = pytest.importorskip("tkinter", reason="Tcl interpreter needed for scripted SWD emulation")
    # Windows venvs do not always set Tcl's package location in the base Python.
    with pytest.MonkeyPatch.context() as env:
        tcl_dir = Path(sys.base_prefix) / "tcl" / "tcl8.6"
        if (tcl_dir / "init.tcl").is_file():
            env.setenv("TCL_LIBRARY", str(tcl_dir))
        yield tkinter.Tcl()


@pytest.fixture
def swd(monkeypatch, tcl_interpreter):
    board = adapter()
    target = OpenOcdTarget(tcl_interpreter)
    monkeypatch.setattr("virtualdevice.agent.stm32.shutil.which", lambda _: "openocd")
    monkeypatch.setattr("virtualdevice.agent.stm32.run_programmer", target.run)
    return board, target


async def test_full_backup_program_readback_and_restart_restore_same_chip(swd):
    board, target = swd
    identity = await board.prepare_update(application())
    assert identity["size"] == FLASH_BYTES
    assert identity["offset"] == 0x08000000
    backup = await board.read_application(identity)
    assert len(backup) == FLASH_BYTES
    new = application(size=3072)
    await board.write_application(identity, new)
    assert await board.read_application(identity, len(new)) == new
    assert target.boots == 0
    await board.boot_verified()
    assert target.boots == 1
    restarted = adapter()
    assert await restarted.prepare_update() == identity
    await restarted.write_application(identity, backup, restoring=True)
    assert await restarted.read_application(identity) == backup
    await restarted.boot_verified()
    assert target.writes == 2 and target.boots == 2


async def test_corrupt_flash_fails_in_the_writing_swd_session_before_detach(swd, monkeypatch):
    board, target = swd
    identity = await board.prepare_update()
    write = target.flash_command

    def corrupt_after_writing(*args):
        write(*args)
        target.flash[40] ^= 1

    monkeypatch.setattr(target, "flash_command", corrupt_after_writing)
    with pytest.raises(RuntimeError, match="read-back"):
        await board.write_application(identity, application())
    assert target.writes == 1 and target.boots == 0


@pytest.mark.parametrize("address,bad_value", [
    (0xE0042000, (0x10000413,)), (0x1FFF7A22, (256,)),
    (0x40023C14, (0x00FFBBED,)), (0x40023C14, (0x00FDAAED,)), (0x40023C14, (0x80FFAAED,)),
    (0x1FFF7A10, (0, 0, 0)), (0x1FFF7A10, (0xFFFFFFFF,) * 3),
    (0x1FFF7A10, (1, 2, 3)),
])
async def test_each_operation_rechecks_physical_target_before_access(swd, address, bad_value):
    board, target = swd
    identity = await board.prepare_update()
    target.registers[address] = bad_value
    for action in (board.read_application(identity), board.write_application(identity, application()),
                   board.boot_verified()):
        with pytest.raises((RuntimeError, ValueError)):
            await action
    assert target.writes == target.boots == 0


def test_no_wildcard_or_script_in_stlink_identifier():
    board = adapter()
    with pytest.raises(ValueError):
        type(board)("COM7", 115200, "a;reset run")
