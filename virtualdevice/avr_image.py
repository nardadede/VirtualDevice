"""Intel HEX decoding and reset vector checks for 32 KiB Arduino AVR boards."""
from io import StringIO

from intelhex import IntelHex, IntelHexError


HEX_LIMIT = 128 * 1024


def is_application_hex(filename):
    name = filename.lower().replace("-", "_")
    return name.endswith(".hex") and "with_bootloader" not in name


def decode_application_hex(content, app_size, board):
    if not 0 < len(content) <= HEX_LIMIT:
        raise ValueError("Arduino sketch Intel HEX must be nonempty and at most 128 KiB")
    try:
        lines = content.decode("ascii").splitlines()
    except UnicodeDecodeError as error:
        raise ValueError(f"Expected ASCII Intel HEX exported for {board}") from error
    # IntelHex stops at the first EOF and also accepts a missing EOF. Require
    # the whole upload to describe one sketch before trusting its addresses.
    if not lines or lines[-1].upper() != ":00000001FF":
        raise ValueError("Arduino sketch must end with the Intel HEX EOF record")
    if any(line[7:9] not in ("00", "02", "04") for line in lines[:-1]):
        raise ValueError("Unexpected record in Arduino sketch Intel HEX")
    try:
        image = IntelHex(StringIO("\n".join(lines)))
    except IntelHexError as error:
        raise ValueError(f"Invalid Arduino sketch Intel HEX: {error}") from error
    if image.minaddr() != 0 or image.maxaddr() >= app_size:
        raise ValueError(f"Arduino sketch must start at zero and fit below the {board} bootloader at 0x{app_size:04X}")
    return image.tobinstr(start=0, size=app_size)


def validate_application(data, app_size, board):
    if not 4 <= len(data) <= app_size:
        raise ValueError(f"{board} application must fit the {app_size}-byte application flash")
    opcode = int.from_bytes(data[:2], "little")
    if opcode == 0x940C:  # JMP with high address bits zero on these 32 KiB chips.
        entry = 2 * int.from_bytes(data[2:4], "little")
        instruction_size = 4
    elif opcode >> 12 == 0xC:  # RJMP signed 12-bit displacement, in words.
        displacement = opcode & 0xFFF
        if displacement & 0x800:
            displacement -= 0x1000
        entry = 2 * ((1 + displacement) % 0x4000)
        instruction_size = 2
    else:
        raise ValueError(f"{board} reset vector must be an AVR JMP or RJMP")
    if not instruction_size <= entry <= len(data) - 2 or data[entry:entry + 2] == b"\xff\xff":
        raise ValueError(f"{board} reset vector points outside usable application code")
