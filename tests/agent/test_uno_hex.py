import pytest

from virtualdevice.uno_image import APP_SIZE, decode_sketch_hex, is_sketch_hex


def record(address=0, kind=0, data=b""):
    content = bytes([len(data)]) + address.to_bytes(2, "big") + bytes([kind]) + data
    return b":" + (content + bytes([-sum(content) % 256])).hex().upper().encode()


START = record(data=b"\x0c\x94\x08\x00")
EOF = record(kind=1)


def test_normalizes_sparse_hex_to_the_full_sketch_region():
    small = b"\r\n".join([record(kind=4, data=b"\x00\x00"), START, record(16, data=b"\xcf\x93"), EOF, b""])
    flash = decode_sketch_hex(small)
    assert len(flash) == APP_SIZE == 32256
    assert flash[:4] == b"\x0c\x94\x08\x00" and flash[16:18] == b"\xcf\x93"
    assert flash[4:16] == b"\xff" * 12 and flash[18:] == b"\xff" * (APP_SIZE - 18)


@pytest.mark.parametrize("records", [
    [START], [START, EOF, START], [START, EOF, EOF], [START[:-2]+b"00", EOF],
    [record(data=b"\x01"), START, EOF], [record(kind=1,address=1), START, EOF],
    [record(32255, data=b"\x00\x01"), START, EOF], [record(0x7e00, data=b"\xff"), START, EOF],
    [record(kind=4,data=b"\x00\x81"), START, EOF], [record(16,data=b"\x00"), EOF], [EOF],
    [START, b"arbitrary", EOF], [b"\xff", EOF],
])
def test_invalid_or_outside_sketch_rejected(records):
    with pytest.raises(ValueError):
        decode_sketch_hex(b"\n".join(records))


@pytest.mark.parametrize(("name", "valid"), [
    ("Blink.ino.hex", True), ("fixture.HEX", True), ("Blink.ino.with_bootloader.hex", False),
    ("Blink.with-bootloader.HEX", False), ("Blink.ino.eep", False), ("image.bin", False),
])
def test_operator_selects_only_a_sketch_hex(name, valid):
    assert is_sketch_hex(name) is valid
