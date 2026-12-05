import struct

import pytest


def test_minima_sketch_targets_application_flash_and_sram():
    from virtualdevice.minima_image import validate_minima_image

    def image(stack=0x20008000, reset=0x4041, size=128, instruction=b"\x70\x47"):
        data = bytearray(b"\xff" * size)
        struct.pack_into("<II", data, 0, stack, reset)
        data[64:66] = instruction
        return bytes(data)

    validate_minima_image(image())
    validate_minima_image(image(size=245760))
    for invalid in (image(stack=0x20008008), image(stack=0x20000000), image(stack=0x20000101),
                    image(reset=0x41), image(reset=0x4040), image(reset=0x4081),
                    image(instruction=b"\xff\xff"), image(size=245761), b"short"):
        with pytest.raises(ValueError):
            validate_minima_image(invalid)


def test_minima_upload_uses_the_board_specific_raw_image_limit():
    from virtualdevice.server.coordinator import firmware_format

    assert firmware_format({"board": "Arduino Uno R4 Minima", "simulated": False}) == (
        ".uno-r4-minima.bin", 245760)


def test_simulator_with_minima_label_still_accepts_simulator_bin(tmp_path):
    import base64
    import hashlib
    from virtualdevice.agent.runtime import Agent
    from tests.agent.test_board_discovery import configured

    agent = Agent(configured(tmp_path, simulate=True))
    device = next(d for d in agent.devices.values() if d.flash_offset is not None)
    device.board = "Arduino Uno R4 Minima"
    data = b'VD-SIM\n{"name":"demo","version":"1"}'
    request = dict(job_id="sim", filename="demo.bin", sha256=hashlib.sha256(data).hexdigest(),
                   content_b64=base64.b64encode(data).decode())
    try:
        assert agent._firmware(request, device) == data
    finally:
        agent.journal.close()
