"""Arduino Uno R3 application region and compatible sketch exports."""
from .avr_image import HEX_LIMIT as HEX_LIMIT, decode_application_hex, is_application_hex
from .micro_image import MICRO_SUFFIX


UNO_BOARD = "Arduino Uno R3"
APP_SIZE = 32256


def is_sketch_hex(filename):
    return is_application_hex(filename) and not filename.lower().endswith(MICRO_SUFFIX)


def decode_sketch_hex(content):
    return decode_application_hex(content, APP_SIZE, "Uno")
