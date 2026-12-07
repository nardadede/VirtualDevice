import sqlite3

from fastapi.testclient import TestClient

from test_server import acknowledged_request, descriptor, hello, login, make_app
from virtualdevice.server.store import timestamp


BOARD = "/api/devices/lab:esp"
EXPERIMENTS = BOARD + "/experiments"
AGENT = {"Authorization": "Bearer secret"}


def send_serial(ws, seq, text, *, stream="stream-a", direction="rx", replayed=False, device="lab:esp", at=None):
    ws.send_json({"type": "serial", "replayed": replayed, "record": {
        "device_id": device, "stream_id": stream, "seq": seq, "timestamp": at or timestamp(),
        "direction": direction, "text": text,
    }})


def flush(ws):
    ws.send_json({"type": "heartbeat"})
    assert ws.receive_json()["type"] == "heartbeat_ack"


def start(client):
    result = client.post(EXPERIMENTS)
    assert result.is_success, result.text
    return result.json()["experiment"]


def test_team_records_command_serial_and_observation_then_freezes_report(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app) as client:
        assert client.get(EXPERIMENTS).status_code == 401
        operator = login(client)
        operator_token = client.cookies.get("vd_session")
        assert client.post("/api/devices/missing/experiments").status_code == 404
        with client.websocket_connect("/ws/agent/lab", headers=AGENT) as ws:
            hello(ws, [descriptor(), {**descriptor(), "id": "lab:other"}])
            send_serial(ws, 1, "before recording")
            flush(ws)
            experiment = start(client)
            path = EXPERIMENTS + "/" + experiment["id"]
            assert experiment["device_name"] == "Bench" and experiment["board"] == "ESP32"
            assert experiment["simulated"] is True and experiment["agent_id"] == "lab"
            assert experiment["started_by"] == operator["name"] and experiment["ended_at"] is None
            assert client.post(EXPERIMENTS).status_code == 409
            lease, _ = acknowledged_request(client, ws, "post", BOARD + "/control")
            response, _ = acknowledged_request(client, ws, "post", BOARD + "/commands",
                                               json={"epoch": lease.json()["epoch"], "text": "ping"})
            assert response.json()["ok"]
            send_serial(ws, 2, "pong")
            send_serial(ws, 2, "pong", replayed=True)
            send_serial(ws, 1, "other board", device="lab:other")
            flush(ws)
            viewer = login(client, "viewer")
            assert client.post(EXPERIMENTS).status_code == 403
            assert client.post(path + "/finish").status_code == 403
            assert client.get(path.replace("lab:esp", "lab:other")).status_code == 404
            assert client.post(path.replace("lab:esp", "lab:other") + "/notes", json={"text": "test"}).status_code == 404
            assert client.post(path + "/notes", json={"text": " "}).status_code == 422
            note = client.post(path + "/notes", json={"text": "  LED yandı. "}).json()["event"]
            assert note["actor"] == viewer["name"] and note["text"] == "LED yandı."
            client.cookies.set("vd_session", operator_token, domain="testserver.local", path="/")
            finished = client.post(path + "/finish").json()["experiment"]
            assert finished["ended_by"] == operator["name"] and finished["ended_at"]
            assert client.post(path + "/notes", json={"text": "late"}).status_code == 409
            assert client.post(path + "/finish").json()["experiment"] == finished
            send_serial(ws, 3, "after recording")
            flush(ws)
            detail = client.get(path).json()
            commands = [e for e in detail["events"] if e["kind"] == "command"]
            assert commands and commands[0]["actor"] == operator["name"] and "ping" in commands[0]["text"]
            assert [e["text"] for e in detail["events"] if e["kind"] == "serial"] == ["pong"]
            assert detail["events"][-1] == note
            assert detail["experiment"]["event_count"] == len(detail["events"])
            tail = client.get(path, params={"limit": 1}).json()
            assert tail == {"events": [note], "experiment": finished}
    with TestClient(make_app(tmp_path)) as client:
        login(client, "viewer")
        assert client.get(EXPERIMENTS).json()["experiments"] == [finished]
        assert client.get(path).json() == detail


def test_active_recording_survives_restart_and_identifies_missing_serial_rows(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers=AGENT) as ws:
            hello(ws)
            send_serial(ws, 1, "before")
            flush(ws)
            path = EXPERIMENTS + "/" + start(client)["id"]
            send_serial(ws, 2, "first")
            flush(ws)
    with TestClient(make_app(tmp_path)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers=AGENT) as ws:
            hello(ws)
            send_serial(ws, 1, "before", replayed=True)
            send_serial(ws, 2, "first", replayed=True)
            sampled_at = "20261125T090000.123456+0300"
            send_serial(ws, 4, "after restart", replayed=True, at=sampled_at)
            flush(ws)
            events = client.get(path).json()["events"]
            assert [(e["text"], e["direction"]) for e in events if e["kind"] == "serial"] == [
                ("first", "rx"), ("after restart", "rx")
            ]
            assert any(e["kind"] == "gap" for e in events)
            assert events[-1]["timestamp"] == "2026-11-25T06:00:00.123+00:00"


def test_firmware_outcome_is_recorded_with_file_integrity_and_rollback(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers=AGENT) as ws:
            hello(ws)
            path = EXPERIMENTS + "/" + start(client)["id"]
            lease, _ = acknowledged_request(client, ws, "post", BOARD + "/control")
            result, frame = acknowledged_request(client, ws, "post", BOARD + "/firmware",
                data={"epoch": str(lease.json()["epoch"])}, files={"file": ("sensor.bin", b"VD-SIM\n{}")})
            assert result.status_code == 202
            ws.send_json({"type": "flash_status", "job_id": frame["job_id"], "device_id": "lab:esp",
                          "status": "failed", "progress": 75, "message": "Write verification failed, backup restored",
                          "phase": "completed", "integrity": "failed", "rollback_status": "succeeded"})
            flush(ws)
            outcome = [e for e in client.get(path).json()["events"] if e["kind"] == "firmware"][-1]
            assert "sensor.bin" in outcome["text"] and "backup restored" in outcome["text"]
            assert "başarısız" in outcome["text"] and "önceki yazılım geri yüklendi" in outcome["text"]


def test_serial_limit_counts_omissions_but_preserves_team_notes(tmp_path, monkeypatch):
    with TestClient(make_app(tmp_path)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers=AGENT) as ws:
            hello(ws)
            path = EXPERIMENTS + "/" + start(client)["id"]
            monkeypatch.setattr("virtualdevice.server.experiments.SERIAL_LIMIT", 2)
            for seq in range(1, 5):
                send_serial(ws, seq, f"line {seq}")
            flush(ws)
            note = client.post(path + "/notes", json={"text": "Ölçüm sonu"}).json()["event"]
            detail = client.get(path).json()
            assert [e["text"] for e in detail["events"]] == ["line 1", "line 2", note["text"]]
            assert detail["experiment"]["dropped_events"] == 2


def test_online_start_uses_agent_sequence_even_when_agent_clock_is_behind(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers=AGENT) as ws:
            hello(ws, [{**descriptor(), "last_seq": 1}])
            path = EXPERIMENTS + "/" + start(client)["id"]
            send_serial(ws, 1, "announced backlog", replayed=True)
            send_serial(ws, 2, "fresh response", replayed=True, at="2001-01-01T00:00:00+00:00")
            flush(ws)
            assert [e["text"] for e in client.get(path).json()["events"]] == ["fresh response"]


def test_offline_start_excludes_older_backlog_and_accepts_new_samples(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers=AGENT) as ws:
            hello(ws)
        path = EXPERIMENTS + "/" + start(client)["id"]
        with client.websocket_connect("/ws/agent/lab", headers=AGENT) as ws:
            hello(ws, [{**descriptor(), "last_seq": 2}])
            send_serial(ws, 1, "older", replayed=True, at="2001-01-01T00:00:00+00:00")
            send_serial(ws, 2, "in session", replayed=True)
            flush(ws)
            assert [e["text"] for e in client.get(path).json()["events"]] == ["in session"]


def test_existing_experiment_table_preserves_active_recording_when_upgraded(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers=AGENT) as ws:
            hello(ws)
            path = EXPERIMENTS + "/" + start(client)["id"]
            client.post(path + "/notes", json={"text": "Önceki gözlem"}).raise_for_status()
    with sqlite3.connect(tmp_path / "server.sqlite") as db:
        db.execute("ALTER TABLE experiments DROP COLUMN awaiting_backlog")
    with TestClient(make_app(tmp_path)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers=AGENT) as ws:
            hello(ws)
            send_serial(ws, 1, "pong")
            flush(ws)
            assert [e["text"] for e in client.get(path).json()["events"]] == ["Önceki gözlem", "pong"]
