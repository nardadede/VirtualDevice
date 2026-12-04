import hashlib
from base64 import b64decode

import pytest
from fastapi.testclient import TestClient

from test_server import acknowledged_request, descriptor, hello, login, make_app
from tests.agent.test_uno_hex import EOF, START, record

ENTRY = record(0x10, data=b"\x00\x00")


def test_micro_image_retains_last_sketch_byte_and_reserves_caterina_flash():
    from virtualdevice.micro_image import decode_micro_hex

    last = record(0x6FFF, data=b"\xa5")
    flash = decode_micro_hex(b"\n".join((START, ENTRY, last, EOF)))
    assert len(flash) == 28672 and flash[-1] == 0xa5
    assert flash[:4] == b"\x0c\x94\x08\x00" and flash[4:16] == b"\xff" * 12 and flash[16:18] == b"\x00\x00"
    with pytest.raises(ValueError, match="0x7000"):
        decode_micro_hex(b"\n".join((START, record(0x6FFF, data=b"\x00\x00"), EOF)))


def test_physical_micro_validates_arduino_sketch_before_job_is_created(tmp_path):
    path = "/api/devices/lab:esp"
    sketch = b"\n".join((START, ENTRY, EOF))
    with TestClient(make_app(tmp_path)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            hello(ws, [{**descriptor(), "board": "Arduino Micro", "simulated": False, "flash_offset": 0}],
                  simulated=False)
            acquired, _ = acknowledged_request(client, ws, "post", path + "/control")
            fields = {"epoch": acquired.json()["epoch"]}
            for name, content, expected in [
                ("blink.ino.hex", sketch, 422),
                ("x.with-bootloader.micro.ino.hex", sketch, 422),
                ("x.micro.ino.hex", b":00000001FF", 422),
                ("x.micro.ino.hex", b"\n".join((START, EOF)), 422),
                ("x.micro.ino.hex", b"\n".join((record(data=b"\x00\x00\x00\x00"), EOF)), 422),
                ("x.micro.ino.hex", b"\n".join((START, record(0x7000, data=b"\xff"), EOF)), 422),
                ("x.micro.ino.hex", b"x" * (128 * 1024 + 1), 413),
            ]:
                r = client.post(path + "/firmware", data=fields, files={"file": (name, content)})
                assert r.status_code == expected, (name, r.text)
            assert client.get(path + "/firmware").json()["jobs"] == []
            result, frame = acknowledged_request(client, ws, "post", path + "/firmware",
                data=fields, files={"file": ("Blink.micro.ino.HEX", sketch)})
            assert result.status_code == 202
            assert b64decode(frame["content_b64"]) == sketch
            assert result.json()["sha256"] == hashlib.sha256(sketch).hexdigest()


def test_micro_named_export_cannot_be_queued_for_uno_r3(tmp_path):
    from virtualdevice.uno_image import is_sketch_hex

    assert not is_sketch_hex("Blink.MICRO.INO.HEX")
    path = "/api/devices/lab:esp"
    with TestClient(make_app(tmp_path)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            hello(ws, [{**descriptor(), "board": "Arduino Uno R3", "simulated": False, "flash_offset": 0}],
                  simulated=False)
            acquired, _ = acknowledged_request(client, ws, "post", path + "/control")
            result = client.post(path + "/firmware", data={"epoch": acquired.json()["epoch"]},
                files={"file": ("Blink.MICRO.INO.HEX", b"\n".join((START, EOF)))})
            assert result.status_code == 422
            assert client.get(path + "/firmware").json()["jobs"] == []
