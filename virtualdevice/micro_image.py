"""Arduino Micro sketch input and the application flash below stock Caterina."""
from .avr_image import decode_application_hex, is_application_hex, validate_application


MICRO_BOARD = "Arduino Micro"
MICRO_SIZE = 0x7000
MICRO_SUFFIX = ".micro.ino.hex"


def is_micro_hex(filename):
    return filename.lower().endswith(MICRO_SUFFIX) and is_application_hex(filename)


def validate_micro_application(data):
    validate_application(data, MICRO_SIZE, MICRO_BOARD)


def decode_micro_hex(content):
    application = decode_application_hex(content, MICRO_SIZE, MICRO_BOARD)
    validate_micro_application(application)
    return application
