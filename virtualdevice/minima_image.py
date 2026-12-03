"""Arduino UNO R4 Minima raw sketches linked after the stock DFU bootloader."""
import struct


MINIMA_BOARD = "Arduino Uno R4 Minima"
MINIMA_OFFSET = 0x4000
MINIMA_SIZE = 0x40000 - MINIMA_OFFSET
MINIMA_SUFFIX = ".uno-r4-minima.bin"


def is_minima_image(filename):
    return filename.lower().endswith(MINIMA_SUFFIX)


def validate_minima_image(data):
    if not 64 <= len(data) <= MINIMA_SIZE:
        raise ValueError("Minima sketch must fit the 240 KiB application area")
    stack, reset = struct.unpack_from("<II", data)
    if not 0x20000000 < stack <= 0x20008000 or stack % 8:
        raise ValueError("Initial stack pointer is outside aligned RA4M1 SRAM")
    entry = (reset & ~1) - MINIMA_OFFSET
    if not reset & 1 or not 64 <= entry <= len(data) - 2 or data[entry:entry + 2] == b"\xff\xff":
        raise ValueError("Reset vector must point to Thumb code inside a Minima sketch linked at 0x4000")
