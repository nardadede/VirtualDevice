from concurrent.futures import ThreadPoolExecutor
import time

import pytest
from fastapi.testclient import TestClient

from test_server import acknowledged_request, descriptor, hello, login, make_app


DEVICE = "/api/devices/lab:esp"
PATH = DEVICE + "/connection-test"
AGENT = {"Authorization": "Bearer secret"}


def acquire(client, ws):
    response, _ = acknowledged_request(client, ws, "post", DEVICE + "/control")
    return response.json()["epoch"]


def serial(ws, seq, direction, text, *, replayed=False, device_id="lab:esp"):
    ws.send_json({"type": "serial", "replayed": replayed, "record": {
        "device_id": device_id, "stream_id": "stream-a", "seq": seq,
        "timestamp": "2026-11-25T12:00:00Z", "direction": direction, "text": text,
    }})


def confirm(ws, frame, seq=None, *, stream="stream-a"):
    ack = {"type": "ack", "command_id": frame["command_id"], "ok": True, "message": "Serial write completed"}
    if seq is not None:
        ack["serial_write"] = {"stream_id": stream, "seq": seq}
    ws.send_json(ack)


def test_connection_test_enforces_role_lease_and_firmware_lock(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        assert client.post(PATH, json={"epoch": 1}).status_code == 401
        login(client, "viewer")
        assert client.post(PATH, json={"epoch": 1}).status_code == 403
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers=AGENT) as ws:
            hello(ws)
            assert client.post(PATH, json={"epoch": 1}).status_code == 409
            epoch = acquire(client, ws)
            assert client.post(PATH, json={"epoch": epoch + 1}).status_code == 409
            upload, _ = acknowledged_request(client, ws, "post", DEVICE + "/firmware",
                data={"epoch": str(epoch)}, files={"file": ("test.bin", b"VD-SIM\n{}", "application/octet-stream")})
            assert upload.status_code == 202
            assert client.post(PATH, json={"epoch": epoch}).status_code == 409


def test_connection_test_uses_real_command_path_and_requires_fresh_pong(tmp_path):
    with TestClient(make_app(tmp_path)) as client, ThreadPoolExecutor() as workers:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers=AGENT) as ws:
            hello(ws)
            epoch = acquire(client, ws)
            experiment = client.post(DEVICE + "/experiments").json()["experiment"]
            serial(ws, 1, "tx", "ping")
            serial(ws, 2, "rx", "pong")
            ws.send_json({"type": "heartbeat"})
            assert ws.receive_json()["type"] == "heartbeat_ack"
            sending = workers.submit(client.post, PATH, json={"epoch": epoch})
            frame = ws.receive_json()
            assert (frame["type"], frame["text"], frame["line_ending"]) == ("command", "ping", "lf")
            serial(ws, 3, "tx", "ping")
            serial(ws, 4, "rx", "pong")
            confirm(ws, frame, 3)
            result = sending.result(5)
            assert result.status_code == 200 and result.json()["status"] == "responded"
            report = client.get(DEVICE + "/experiments/" + experiment["id"]).json()
            assert any(event["kind"] == "command" and event["text"] == "ping" for event in report["events"])


@pytest.mark.parametrize(("live_tx", "expected"), [(True, "no_reply"), (False, "inconclusive")])
def test_other_boards_receipts_telemetry_replay_and_old_pong_do_not_pass(tmp_path, monkeypatch, live_tx, expected):
    monkeypatch.setattr("virtualdevice.server.coordinator.PING_TIMEOUT", 0.25)
    with TestClient(make_app(tmp_path)) as client, ThreadPoolExecutor() as workers:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers=AGENT) as ws:
            other = {**descriptor(), "id": "lab:other"}
            hello(ws, [descriptor(), other])
            epoch = acquire(client, ws)
            sending = workers.submit(client.post, PATH, json={"epoch": epoch})
            frame = ws.receive_json()
            serial(ws, 1, "rx", "pong")
            serial(ws, 2, "tx", "ping", replayed=not live_tx)
            serial(ws, 3, "rx", '{"value":"pong"}')
            serial(ws, 4, "rx", "pong", replayed=True)
            serial(ws, 1, "rx", "pong", device_id="lab:other")
            confirm(ws, frame, 2)
            assert sending.result(5).json()["status"] == expected


def test_stream_replacement_during_probe_is_inconclusive(tmp_path):
    with TestClient(make_app(tmp_path)) as client, ThreadPoolExecutor() as workers:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers=AGENT) as ws:
            hello(ws)
            epoch = acquire(client, ws)
            sending = workers.submit(client.post, PATH, json={"epoch": epoch})
            frame = ws.receive_json()
            serial(ws, 1, "tx", "ping")
            confirm(ws, frame, 1)
            ws.send_json({"type": "devices", "devices": [{**descriptor(), "stream_id": "other-stream"}]})
            assert sending.result(3).json()["status"] == "inconclusive"


def test_missing_ack_has_a_bounded_write_deadline_and_does_not_retry(tmp_path, monkeypatch):
    monkeypatch.setattr("virtualdevice.server.coordinator.PING_TIMEOUT", 0.35)
    with TestClient(make_app(tmp_path, ack_timeout=10)) as client, ThreadPoolExecutor() as workers:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers=AGENT) as ws:
            hello(ws)
            epoch = acquire(client, ws)
            sending = workers.submit(client.post, PATH, json={"epoch": epoch})
            frame = ws.receive_json()
            response = sending.result(3)
            assert response.status_code == 504
            assert frame["expires_at_ms"] <= int(time.time() * 1000) + 100
            ws.send_json({"type": "heartbeat"})
            assert ws.receive_json()["type"] == "heartbeat_ack"


@pytest.mark.parametrize("proof", [None, 3, 5])
def test_delayed_pair_cannot_stand_in_for_the_probed_write(tmp_path, monkeypatch, proof):
    monkeypatch.setattr("virtualdevice.server.coordinator.PING_TIMEOUT", 0.3)
    with TestClient(make_app(tmp_path)) as client, ThreadPoolExecutor() as workers:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers=AGENT) as ws:
            hello(ws)
            epoch = acquire(client, ws)
            sending = workers.submit(client.post, PATH, json={"epoch": epoch})
            frame = ws.receive_json()
            serial(ws, 1, "tx", "ping")
            serial(ws, 2, "rx", "pong")
            confirm(ws, frame, proof)
            serial(ws, 3, "tx", "ping")
            serial(ws, 4, "rx", "pong")
            result = sending.result(3).json()
            assert result["status"] == ("responded" if proof == 3 else "inconclusive")
            if proof is None:
                assert "Agent" in result["message"]


@pytest.mark.parametrize(("port", "loader"), [("dfu://" + "A" * 32, "DFU"),
                                              ("caterina://COM18", "Caterina")])
def test_bootloader_only_target_returns_before_any_serial_write(tmp_path, port, loader):
    with TestClient(make_app(tmp_path)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers=AGENT) as ws:
            hello(ws, [{**descriptor(), "port": port}])
            epoch = acquire(client, ws)
            result = client.post(PATH, json={"epoch": epoch})
            assert result.status_code == 409 and loader in result.json()["detail"]
            ws.send_json({"type": "heartbeat"})
            assert ws.receive_json()["type"] == "heartbeat_ack"
