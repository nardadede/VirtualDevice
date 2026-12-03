import hashlib
import threading
import time

import pytest
from fastapi.testclient import TestClient


def make_app(tmp_path, **kwargs):
    from virtualdevice.server.app import create_app
    from virtualdevice.server.config import Settings

    return create_app(
        Settings(
            database_path=str(tmp_path / "server.sqlite"),
            demo_mode=True,
            agent_keys={"lab": "secret"},
            allowed_origins=["http://testserver"],
            **kwargs,
        )
    )


def descriptor(**changes):
    return dict(
        id="lab:esp",
        name="Bench",
        port="COM3",
        board="ESP32",
        online=True,
        simulated=True,
        baudrate=115200,
        flash_supported=True,
        flash_offset=65536,
        stream_id="stream-a",
        last_seq=0,
        **changes,
    )


def hello(ws, devices=None, jobs=None, *, simulated=True):
    ws.send_json(
        dict(
            type="hello",
            protocol=1,
            name="Lab",
            simulated=simulated,
            devices=devices or [descriptor()],
            jobs=jobs or [],
        )
    )
    return ws.receive_json()


def login(client, role="operator"):
    result = client.post("/api/auth/demo", json={"role": role})
    assert result.status_code == 200
    return result.json()["user"]


def acknowledged_request(client, ws, method, path, **kwargs):
    result = []

    def run():
        result.append(getattr(client, method)(path, **kwargs))

    thread = threading.Thread(target=run)
    thread.start()
    frame = ws.receive_json()
    ws.send_json({"type": "ack", "command_id": frame["command_id"], "ok": True, "message": "applied"})
    thread.join(5)
    assert not thread.is_alive()
    return result[0], frame


def test_auth_sessions_and_demo_guard(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        assert client.get("/api/devices").status_code == 401
        user = login(client)
        assert client.get("/api/auth/me").json()["user"] == user
        assert client.post("/api/auth/logout").status_code == 200
        assert client.get("/api/auth/me").status_code == 401
    from virtualdevice.server.app import create_app
    from virtualdevice.server.config import Settings

    with TestClient(create_app(Settings(database_path=str(tmp_path / "other.sqlite")))) as client:
        assert client.post("/api/auth/demo", json={"role": "operator"}).status_code == 404


def test_serial_only_board_rejects_hardware_actions_but_can_send_commands(tmp_path):
    serial_only = {**descriptor(), "board": "Generic Serial", "simulated": False,
                   "flash_supported": False, "flash_offset": None}
    path = "/api/devices/lab:esp"
    with TestClient(make_app(tmp_path, ack_timeout=0.15)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            assert hello(ws, [serial_only], simulated=False)["type"] == "welcome"
            lease, _ = acknowledged_request(client, ws, "post", path + "/control")
            epoch = lease.json()["epoch"]
            assert client.post(path + "/reset", json={"epoch": epoch}).status_code == 409
            response = client.post(path + "/firmware", data={"epoch": epoch},
                                   files={"file": ("test.bin", b"test")})
            assert response.status_code == 409
            command, frame = acknowledged_request(client, ws, "post", path + "/commands",
                json={"epoch": epoch, "text": "ping"})
            assert command.json()["ok"] and frame["type"] == "command"


def test_control_waits_for_ack_fences_release_and_same_user_sessions(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app) as client:
        user = login(client)
        first_cookie = client.cookies.get("vd_session")
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            assert hello(ws)["type"] == "welcome"
            r, frame = acknowledged_request(client, ws, "post", "/api/devices/lab:esp/control")
            assert r.status_code == 200
            epoch = r.json()["epoch"]
            assert frame["active"] is True
            login(client)
            assert client.post("/api/devices/lab:esp/control").status_code == 409
            client.cookies.set("vd_session", first_cookie, domain="testserver.local", path="/")
            r, frame = acknowledged_request(
                client,
                ws,
                "post",
                "/api/devices/lab:esp/commands",
                json={"epoch": epoch, "text": "ping", "line_ending": "lf"},
            )
            assert r.json()["ok"] is True
            r, frame = acknowledged_request(client, ws, "delete", "/api/devices/lab:esp/control")
            assert r.status_code == 200 and frame["epoch"] > epoch
            assert (
                client.post(
                    "/api/devices/lab:esp/commands",
                    json={"epoch": epoch, "text": "ping", "line_ending": "lf"},
                ).status_code
                == 409
            )
            login(client, "viewer")
            assert client.post("/api/devices/lab:esp/control").status_code == 403
            assert user["role"] == "operator"


def test_agent_identity_and_origin_rejected(tmp_path):
    from starlette.websockets import WebSocketDisconnect

    with TestClient(make_app(tmp_path)) as client:
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer wrong"}):
                pass
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
                hello(ws, [{**descriptor(), "id": "other:esp"}])
        login(client)
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/ws/browser", headers={"Origin": "https://evil.example"}):
                pass


def test_replay_deduplicates_and_marks_stream_change(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            hello(ws)
            record = dict(
                device_id="lab:esp",
                stream_id="stream-a",
                seq=1,
                timestamp="2026-10-11T00:00:00Z",
                direction="rx",
                text="temperature",
                telemetry={"temperature": 23},
            )
            ws.send_json({"type": "serial", "record": record})
            ws.send_json({"type": "serial", "record": record})
            ws.send_json({"type": "heartbeat"})
            assert ws.receive_json()["type"] == "heartbeat_ack"
            logs = client.get("/api/devices/lab:esp/logs?after=0").json()
            assert len(logs["records"]) == 1 and logs["latest_seq"] == 1
            assert client.get("/api/devices/lab:esp").json()["latest_telemetry"] == {"temperature": 23}
            assert client.get("/api/devices/lab:esp/logs?stream_id=old").json()["gap"] is True
            with client.websocket_connect("/ws/browser", headers={"Origin": "http://testserver"}) as browser:
                assert browser.receive_json()["type"] == "snapshot"
                browser.send_json(
                    {"type": "subscribe", "device_id": "lab:esp", "after": 0, "stream_id": None}
                )
                assert len(browser.receive_json()["records"]) == 1


def test_flash_missing_on_reconnect_retains_lock(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            hello(ws)
            result, _ = acknowledged_request(client, ws, "post", "/api/devices/lab:esp/control")
            epoch = result.json()["epoch"]
            result, flash = acknowledged_request(
                client,
                ws,
                "post",
                "/api/devices/lab:esp/firmware",
                data={"epoch": str(epoch)},
                files={"file": ("test.bin", b"VD-SIM\n{}", "application/octet-stream")},
            )
            assert result.status_code == 202
            job = result.json()
            assert flash["job_id"] == job["id"]
            assert client.delete("/api/devices/lab:esp/control").status_code == 409
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            hello(ws)
            assert client.get("/api/devices/lab:esp/firmware").json()["jobs"][0]["status"] == "unknown"
            assert client.post("/api/devices/lab:esp/control").status_code == 409
            ws.send_json(
                {
                    "type": "flash_status",
                    "job_id": job["id"],
                    "device_id": "lab:esp",
                    "status": "succeeded",
                    "progress": 100,
                    "message": "verified",
                }
            )
            ws.send_json({"type": "heartbeat"})
            assert ws.receive_json()["type"] == "heartbeat_ack"
            assert client.get("/api/devices/lab:esp/firmware").json()["jobs"][0]["status"] == "succeeded"
            result, _ = acknowledged_request(client, ws, "post", "/api/devices/lab:esp/control")
            assert result.status_code == 200 and result.json()["epoch"] > epoch


def test_restart_persists_epochs_and_uncertain_jobs(tmp_path):
    from virtualdevice.server.store import Store

    store = Store(str(tmp_path / "server.sqlite"))
    assert store.next_epoch("lab:esp") == 1
    assert store.next_epoch("lab:esp") == 2
    store.close()
    store = Store(str(tmp_path / "server.sqlite"))
    assert store.next_epoch("lab:esp") > 2
    store.close()


def test_password_login_revocation_and_cross_origin_posts(tmp_path):
    with TestClient(
        make_app(tmp_path, admin_email="admin@example.test", admin_password="correct-secret")
    ) as client:
        assert (
            client.post(
                "/api/auth/login", json={"email": "admin@example.test", "password": "wrong"}
            ).status_code
            == 401
        )
        assert (
            client.post(
                "/api/auth/login", json={"email": "admin@example.test", "password": "correct-secret"}
            ).status_code
            == 200
        )
        assert (
            "HttpOnly"
            in client.post(
                "/api/auth/login", json={"email": "admin@example.test", "password": "correct-secret"}
            ).headers["set-cookie"]
        )
        assert client.post("/api/auth/logout", headers={"Origin": "https://evil.example"}).status_code == 403
        assert client.post("/api/auth/logout").status_code == 200
        assert client.get("/api/activity").status_code == 401


def test_timeout_does_not_claim_control_or_command_success(tmp_path):
    with TestClient(make_app(tmp_path, ack_timeout=0.05)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            hello(ws)
            assert client.post("/api/devices/lab:esp/control").status_code == 504
            frame = ws.receive_json()
            assert frame["type"] == "control"
            assert client.get("/api/devices/lab:esp").json()["controller"] is None


def test_expiry_fences_with_a_new_epoch(tmp_path):
    with TestClient(make_app(tmp_path, lease_seconds=0.1)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            hello(ws)
            acquired, _ = acknowledged_request(client, ws, "post", "/api/devices/lab:esp/control")
            epoch = acquired.json()["epoch"]
            time.sleep(0.15)
            assert (
                client.post(
                    "/api/devices/lab:esp/commands",
                    json={"epoch": epoch, "text": "ping", "line_ending": "lf"},
                ).status_code
                == 409
            )
            expired = ws.receive_json()
            assert expired["active"] is False and expired["epoch"] > epoch
            assert client.get("/api/devices/lab:esp").json()["controller"] is None


def test_upload_validation_and_failed_ack_unlock(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            hello(ws)
            acquired, _ = acknowledged_request(client, ws, "post", "/api/devices/lab:esp/control")
            epoch = acquired.json()["epoch"]
            for filename, content, status in [
                ("bad.txt", b"abc", 422),
                ("empty.bin", b"", 422),
                ("big.bin", b"x" * (4 * 1024 * 1024 + 1), 413),
            ]:
                response = client.post(
                    "/api/devices/lab:esp/firmware",
                    data={"epoch": epoch},
                    files={"file": (filename, content)},
                )
                assert response.status_code == status
            assert client.get("/api/devices/lab:esp/firmware").json()["jobs"] == []
            assert (
                client.post(
                    "/api/devices/lab:esp/commands",
                    json={"epoch": epoch, "text": "é" * 3000, "line_ending": "lf"},
                ).status_code
                == 422
            )


def test_uno_hex_upload_limits_and_cross_board_format(tmp_path):
    app = make_app(tmp_path)
    path = "/api/devices/lab:esp"
    with TestClient(app) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            uno = {**descriptor(), "board": "Arduino Uno R3", "simulated": False, "flash_offset": 0}
            hello(ws, [uno], simulated=False)
            acquired, _ = acknowledged_request(client, ws, "post", path + "/control")
            fields = {"epoch": acquired.json()["epoch"]}
            for name, data, status in [
                ("sketch.bin", b"x", 422), ("app.with_bootloader.hex", b"x", 422),
                ("app.with-BOOTLOADER.HEX", b"x", 422), ("empty.hex", b"", 422),
                ("large.hex", b"x" * (128 * 1024 + 1), 413),
            ]:
                response = client.post(path + "/firmware", data=fields, files={"file": (name, data)})
                assert response.status_code == status, (name, response.text)
            assert client.get(path + "/firmware").json()["jobs"] == []
            # This layer caps transfer bytes. The connected Agent validates each record.
            data = b":00000001FF\n"
            response, frame = acknowledged_request(client, ws, "post", path + "/firmware",
                data=fields, files={"file": ("sketch.ino.HEX", data)})
            assert response.status_code == 202 and frame["filename"] == "sketch.ino.HEX"

    for board, simulated in (("ESP32", False), ("Arduino Uno R3", True)):
        with TestClient(make_app(tmp_path)) as client:
            login(client)
            with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
                # Distinct IDs isolate these examples from the accepted Uno job.
                device = {**descriptor(), "id": "lab:example-" + str(simulated), "board": board, "simulated": simulated}
                hello(ws, [device], simulated=simulated)
                target = "/api/devices/" + device["id"]
                lease, _ = acknowledged_request(client, ws, "post", target + "/control")
                response = client.post(target + "/firmware", data={"epoch": lease.json()["epoch"]},
                                       files={"file": ("sketch.hex", data)})
                assert response.status_code == 422


def test_minima_multipart_rejects_wrong_target_and_forwards_valid_sketch(tmp_path):
    from pathlib import Path

    image = (Path(__file__).resolve().parents[2] / "examples" / "arduino-uno-r4-minima" /
             "minima_lab.uno-r4-minima.bin").read_bytes()
    path = "/api/devices/lab:esp"
    with TestClient(make_app(tmp_path)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            hello(ws, [{**descriptor(), "board": "Arduino Uno R4 Minima", "simulated": False,
                        "flash_offset": 0x4000}], simulated=False)
            lease, _ = acknowledged_request(client, ws, "post", path + "/control")
            fields = {"epoch": lease.json()["epoch"]}
            for name, data, status in (("uno.hex", image, 422), ("wifi.ino.bin", image, 422),
                                       ("bad.uno-r4-minima.bin", b"x" * 1000, 422),
                                       ("big.uno-r4-minima.bin", bytes(245761), 413)):
                response = client.post(path + "/firmware", data=fields, files={"file": (name, data)})
                assert response.status_code == status, response.text
            assert client.get(path + "/firmware").json()["jobs"] == []
            response, frame = acknowledged_request(client, ws, "post", path + "/firmware", data=fields,
                                                   files={"file": ("minima_lab.uno-r4-minima.bin", image)})
            assert response.status_code == 202
            assert frame["sha256"] == hashlib.sha256(image).hexdigest()


def test_browser_logout_revokes_open_socket(tmp_path):
    from starlette.websockets import WebSocketDisconnect

    with TestClient(make_app(tmp_path)) as client:
        login(client)
        with client.websocket_connect("/ws/browser", headers={"Origin": "http://testserver"}) as browser:
            browser.receive_json()
            client.post("/api/auth/logout")
            with pytest.raises(WebSocketDisconnect):
                browser.receive_json()


def test_malformed_agent_frame_closes_only_that_connection(tmp_path):
    from starlette.websockets import WebSocketDisconnect

    with TestClient(make_app(tmp_path)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            hello(ws)
            ws.send_json({"type": "ack", "command_id": ["invalid"], "ok": True})
            with pytest.raises(WebSocketDisconnect):
                ws.receive_json()
        assert client.get("/api/health").status_code == 200


def test_bounded_logs_keep_visible_gap(tmp_path):
    with TestClient(make_app(tmp_path, log_capacity=2)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            hello(ws)
            for seq in range(1, 5):
                ws.send_json(
                    {
                        "type": "serial",
                        "record": dict(
                            device_id="lab:esp",
                            stream_id="stream-a",
                            seq=seq,
                            timestamp="2026-10-11T00:00:00Z",
                            direction="rx",
                            text=str(seq),
                        ),
                    }
                )
            ws.send_json({"type": "heartbeat"})
            ws.receive_json()
            logs = client.get("/api/devices/lab:esp/logs?after=0").json()
            assert [r["seq"] for r in logs["records"]] == [3, 4] and logs["gap"] is True


def test_unknown_flash_requires_idle_ack_for_manual_resolution(tmp_path):
    app = make_app(tmp_path, ack_timeout=0.05)
    with TestClient(app) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            hello(ws)
            acquired, _ = acknowledged_request(client, ws, "post", "/api/devices/lab:esp/control")
            epoch = acquired.json()["epoch"]
            response = client.post(
                "/api/devices/lab:esp/firmware",
                data={"epoch": epoch},
                files={"file": ("x.bin", b"VD-SIM\n{}")},
            )
            ws.receive_json()
            job = response.json()
            assert job["status"] == "unknown"
            url = "/api/devices/lab:esp/firmware/" + job["id"] + "/resolve"
            assert client.post(url, json={"confirm_hardware_idle": False}).status_code == 422
            result, frame = acknowledged_request(
                client, ws, "post", url, json={"confirm_hardware_idle": True}
            )
            assert frame["verify_idle"] is True and frame["active"] is False
            assert (
                result.json()["status"] == "failed"
                and "previous outcome unknown" in result.json()["message"].lower()
            )


def test_revoked_session_cannot_wait_for_lock_then_execute(tmp_path):
    from fastapi import HTTPException
    from virtualdevice.server.coordinator import Coordinator
    from virtualdevice.server.config import Settings
    from virtualdevice.server.store import Store

    store = Store(str(tmp_path / "guard.sqlite"))
    user = store.ensure_user("x@example.test", "Operator", "operator")
    token = store.new_session(user["id"], 60)
    coord = Coordinator(Settings(), store)
    coord.devices["lab:esp"] = {**descriptor(), "agent_id": "lab", "last_seen": None, "latest_telemetry": {}}
    coord.leases["lab:esp"] = dict(
        token=token, user_id=user["id"], name=user["name"], epoch=1, expires=time.time() + 60
    )
    store.revoke(token)
    with pytest.raises(HTTPException) as exc:
        coord.require_owner("lab:esp", token, 1)
    assert exc.value.status_code == 409
    store.close()


def test_local_user_cli_creates_viewer_and_disable_revokes_login(tmp_path):
    import os
    import subprocess
    import sys

    environment = {
        **os.environ,
        "VD_DATABASE": str(tmp_path / "server.sqlite"),
        "VD_TEST_PASSWORD": "viewer-secret",
    }
    command = [sys.executable, "-m", "virtualdevice.server.users"]
    created = subprocess.run(
        command
        + [
            "create",
            "--email",
            "reader@example.test",
            "--name",
            "Reader",
            "--role",
            "viewer",
            "--password-env",
            "VD_TEST_PASSWORD",
        ],
        env=environment,
        capture_output=True,
        text=True,
    )
    assert created.returncode == 0, created.stderr
    assert "viewer-secret" not in created.stdout
    with TestClient(make_app(tmp_path)) as client:
        assert (
            client.post(
                "/api/auth/login", json={"email": "reader@example.test", "password": "viewer-secret"}
            ).status_code
            == 200
        )
        assert client.get("/api/auth/me").json()["user"]["role"] == "viewer"
        disabled = subprocess.run(
            command + ["disable", "--email", "reader@example.test"],
            env=environment,
            capture_output=True,
            text=True,
        )
        assert disabled.returncode == 0, disabled.stderr
        assert client.get("/api/auth/me").status_code == 401
        assert (
            client.post(
                "/api/auth/login", json={"email": "reader@example.test", "password": "viewer-secret"}
            ).status_code
            == 401
        )


def test_bootstrap_does_not_overwrite_existing_account_password(tmp_path):
    app = make_app(tmp_path, admin_email="admin@example.test", admin_password="original")
    with TestClient(app):
        pass
    with TestClient(
        make_app(tmp_path, admin_email="admin@example.test", admin_password="replacement")
    ) as client:
        assert (
            client.post(
                "/api/auth/login", json={"email": "admin@example.test", "password": "replacement"}
            ).status_code
            == 401
        )
        assert (
            client.post(
                "/api/auth/login", json={"email": "admin@example.test", "password": "original"}
            ).status_code
            == 200
        )


def test_two_sessions_race_for_only_one_confirmed_lease(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app) as client:
        login(client)
        first = client.cookies.get("vd_session")
        login(client)
        second = client.cookies.get("vd_session")
        client.cookies.clear()
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            hello(ws)
            results = []

            def acquire(token):
                results.append(
                    client.post("/api/devices/lab:esp/control", headers={"Cookie": "vd_session=" + token})
                )

            workers = [threading.Thread(target=acquire, args=(token,)) for token in (first, second)]
            for worker in workers:
                worker.start()
            frame = ws.receive_json()
            ws.send_json({"type": "ack", "command_id": frame["command_id"], "ok": True, "message": "applied"})
            for worker in workers:
                worker.join(5)
                assert not worker.is_alive()
            assert sorted(result.status_code for result in results) == [200, 409]


def test_agent_inactivity_invalidates_control_and_blocks_offline_command(tmp_path):
    with TestClient(make_app(tmp_path, heartbeat_timeout=0.1)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            hello(ws)
            acquired, _ = acknowledged_request(client, ws, "post", "/api/devices/lab:esp/control")
            time.sleep(0.6)
            device = client.get("/api/devices/lab:esp").json()
            assert device["online"] is False and device["controller"] is None
            assert client.post("/api/devices/lab:esp/control").status_code == 503
            assert (
                client.post(
                    "/api/devices/lab:esp/commands",
                    json={"epoch": acquired.json()["epoch"], "text": "ping", "line_ending": "lf"},
                ).status_code
                == 409
            )


def test_restart_marks_persisted_flash_unknown_then_reconciles_journal(tmp_path):
    from virtualdevice.server.store import Store

    store = Store(str(tmp_path / "server.sqlite"))
    job = dict(
        id="persisted-job",
        device_id="lab:esp",
        filename="image.bin",
        size=5,
        sha256="00",
        status="running",
        progress=20,
        message="programming",
        created_at="2026-10-11T00:00:00Z",
        updated_at="2026-10-11T00:00:00Z",
        simulated=True,
    )
    store.save_job(job)
    store.close()
    with TestClient(make_app(tmp_path)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            hello(
                ws,
                jobs=[
                    dict(
                        job_id="persisted-job",
                        device_id="lab:esp",
                        status="failed",
                        progress=20,
                        message="Agent process restarted; interrupted",
                    )
                ],
            )
            result = client.get("/api/devices/lab:esp/firmware").json()["jobs"][0]
            assert result["status"] == "failed"
            acquired, _ = acknowledged_request(client, ws, "post", "/api/devices/lab:esp/control")
            assert acquired.status_code == 200


def test_rate_limit_blocks_eleven_login_attempts(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        for _ in range(10):
            assert (
                client.post(
                    "/api/auth/login", json={"email": "missing@example.test", "password": "bad"}
                ).status_code
                == 401
            )
        assert (
            client.post(
                "/api/auth/login", json={"email": "missing@example.test", "password": "bad"}
            ).status_code
            == 429
        )


def test_unknown_flash_busy_recovery_keeps_lock(tmp_path):
    app = make_app(tmp_path, ack_timeout=0.05)
    with TestClient(app) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            hello(ws)
            acquired, _ = acknowledged_request(client, ws, "post", "/api/devices/lab:esp/control")
            response = client.post(
                "/api/devices/lab:esp/firmware",
                data={"epoch": acquired.json()["epoch"]},
                files={"file": ("x.bin", b"VD-SIM\n{}")},
            )
            ws.receive_json()
            job = response.json()
            result = []
            thread = threading.Thread(
                target=lambda: result.append(
                    client.post(
                        "/api/devices/lab:esp/firmware/" + job["id"] + "/resolve",
                        json={"confirm_hardware_idle": True},
                    )
                )
            )
            thread.start()
            frame = ws.receive_json()
            ws.send_json(
                {
                    "type": "ack",
                    "command_id": frame["command_id"],
                    "ok": False,
                    "message": "programmer still active",
                }
            )
            thread.join(5)
            assert result[0].status_code == 409
            assert client.post("/api/devices/lab:esp/control").status_code == 409
            assert client.get("/api/devices/lab:esp/firmware").json()["jobs"][0]["status"] == "unknown"


def test_slow_subscriber_is_removed_with_bounded_queue(tmp_path):
    import asyncio
    from virtualdevice.server.coordinator import Browser, Coordinator
    from virtualdevice.server.config import Settings
    from virtualdevice.server.store import Store

    class Socket:
        async def close(self, code):
            pass

    async def run():
        store = Store(str(tmp_path / "queue.sqlite"))
        coord = Coordinator(Settings(), store)
        user = store.ensure_user("slow@example.test", "Slow Subscriber", "viewer")
        browser = Browser(Socket(), store.new_session(user["id"], 60), asyncio.Queue(maxsize=1))
        coord.browsers.add(browser)
        coord.broadcast({"type": "activity", "event": {"message": "one"}})
        coord.broadcast({"type": "activity", "event": {"message": "two"}})
        assert browser not in coord.browsers and browser.queue.qsize() == 1
        await asyncio.sleep(0)
        store.close()

    asyncio.run(run())


def test_offline_quarantined_serial_can_only_receive_explicit_idle_recovery(tmp_path):
    from virtualdevice.server.store import Store

    store = Store(str(tmp_path / "server.sqlite"))
    store.save_job(
        dict(
            id="interrupted-job",
            device_id="lab:esp",
            filename="image.bin",
            size=5,
            sha256="00",
            status="unknown",
            progress=20,
            message="programmer interrupted; outcome unknown",
            created_at="2026-10-11T00:00:00Z",
            updated_at="2026-10-11T00:00:00Z",
            simulated=False,
        )
    )
    store.close()
    with TestClient(make_app(tmp_path, ack_timeout=0.05)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            offline = {**descriptor(), "online": False}
            hello(
                ws,
                devices=[offline],
                jobs=[
                    dict(
                        job_id="interrupted-job",
                        device_id="lab:esp",
                        status="unknown",
                        progress=20,
                        message="serial quarantined",
                    )
                ],
            )
            assert client.post("/api/devices/lab:esp/control").status_code == 409
            url = "/api/devices/lab:esp/firmware/interrupted-job/resolve"
            # Connected Agent receives recovery despite its quarantined offline serial descriptor;
            # lack of an ACK still leaves the durable unknown lock untouched.
            assert client.post(url, json={"confirm_hardware_idle": True}).status_code == 504
            frame = ws.receive_json()
            assert frame["active"] is False and frame["verify_idle"] is True
            assert frame["job_id"] == "interrupted-job"
            assert client.get("/api/devices/lab:esp/firmware").json()["jobs"][0]["status"] == "unknown"
            response, frame = acknowledged_request(
                client, ws, "post", url, json={"confirm_hardware_idle": True}
            )
            assert response.status_code == 200 and response.json()["status"] == "failed"
            assert frame["active"] is False and frame["verify_idle"] is True
            assert client.get("/api/devices/lab:esp").json()["online"] is False
            assert client.post("/api/devices/lab:esp/control").status_code == 503


def test_recovery_preserves_authoritative_terminal_status_arriving_before_idle_ack(tmp_path):
    from virtualdevice.server.store import Store

    store = Store(str(tmp_path / "server.sqlite"))
    store.save_job(
        dict(
            id="uncertain-job",
            device_id="lab:esp",
            filename="image.bin",
            size=5,
            sha256="00",
            status="unknown",
            progress=20,
            message="result unknown",
            created_at="2026-10-11T00:00:00Z",
            updated_at="2026-10-11T00:00:00Z",
            simulated=True,
        )
    )
    store.close()
    with TestClient(make_app(tmp_path)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            hello(
                ws,
                jobs=[
                    dict(
                        job_id="uncertain-job",
                        device_id="lab:esp",
                        status="unknown",
                        progress=20,
                        message="result unknown",
                    )
                ],
            )
            results = []
            thread = threading.Thread(
                target=lambda: results.append(
                    client.post(
                        "/api/devices/lab:esp/firmware/uncertain-job/resolve",
                        json={"confirm_hardware_idle": True},
                    )
                )
            )
            thread.start()
            frame = ws.receive_json()
            ws.send_json(
                dict(
                    type="flash_status",
                    job_id="uncertain-job",
                    device_id="lab:esp",
                    status="succeeded",
                    progress=100,
                    message="verified programming completed",
                )
            )
            ws.send_json(dict(type="ack", command_id=frame["command_id"], ok=True, message="idle confirmed"))
            thread.join(5)
            assert not thread.is_alive()
            assert results[0].status_code == 200 and results[0].json()["status"] == "succeeded"
            assert results[0].json()["message"] == "verified programming completed"
            assert client.get("/api/devices/lab:esp/firmware").json()["jobs"][0]["status"] == "succeeded"
            assert client.get("/api/devices/lab:esp").json()["status"] == "available"


def test_spa_assets_and_traversal_are_bounded(tmp_path):
    frontend = tmp_path / "site"
    frontend.mkdir()
    (frontend / "index.html").write_text("<h1>VirtualDevice</h1>")
    (frontend / "app.js").write_text('console.log("ok")')
    with TestClient(make_app(tmp_path, frontend_dir=str(frontend))) as client:
        assert "<h1>VirtualDevice</h1>" in client.get("/workspace").text
        assert client.get("/app.js").status_code == 200
        assert client.get("/missing.js").status_code == 404
        assert client.get("/api/missing").status_code == 404
        assert client.get("/%2e%2e/server.sqlite").status_code == 404


def test_malformed_http_validation_returns_human_readable_detail(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        response = client.post("/api/auth/login", json={"email": "x"})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)
        assert (
            client.post(
                "/api/auth/login", content=b"x" * 70000, headers={"Content-Type": "application/json"}
            ).status_code
            == 413
        )
        login(client)
        assert (
            client.post(
                "/api/devices/missing/firmware", content=b"x", headers={"Content-Length": "invalid"}
            ).status_code
            == 400
        )


def test_terminal_flash_status_survives_missing_ack(tmp_path):
    with TestClient(make_app(tmp_path, ack_timeout=0.1)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            hello(ws)
            acquired, _ = acknowledged_request(client, ws, "post", "/api/devices/lab:esp/control")
            results = []
            thread = threading.Thread(
                target=lambda: results.append(
                    client.post(
                        "/api/devices/lab:esp/firmware",
                        data={"epoch": acquired.json()["epoch"]},
                        files={"file": ("x.bin", b"VD-SIM\n{}")},
                    )
                )
            )
            thread.start()
            frame = ws.receive_json()
            ws.send_json(
                dict(
                    type="flash_status",
                    job_id=frame["job_id"],
                    device_id="lab:esp",
                    status="succeeded",
                    progress=100,
                    message="verified completed",
                )
            )
            thread.join(5)
            assert results[0].json()["status"] == "succeeded"
            assert client.get("/api/devices/lab:esp/firmware").json()["jobs"][0]["status"] == "succeeded"
            assert client.get("/api/devices/lab:esp").json()["status"] == "in_use"


def test_agent_counts_separate_online_and_registered_devices(tmp_path):
    def counts(client):
        agent, = client.get("/api/agents").json()["agents"]
        return agent["device_count"], agent["registered_device_count"]

    def publish(ws, devices):
        ws.send_json({"type": "devices", "devices": devices})
        ws.send_json({"type": "heartbeat"})
        assert ws.receive_json()["type"] == "heartbeat_ack"

    first = descriptor()
    other = {**first, "id": "lab:other", "online": False}
    with TestClient(make_app(tmp_path)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            hello(ws, [first, other])
            assert counts(client) == (1, 2)
            publish(ws, [{**first, "online": False}, other])
            assert counts(client) == (0, 2)
            publish(ws, [first])
            assert counts(client) == (1, 2)
        assert counts(client) == (0, 2)
    with TestClient(make_app(tmp_path)) as restarted:
        login(restarted)
        assert counts(restarted) == (0, 2)


def test_offline_device_inventory_survives_coordinator_restart(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            hello(ws)
            acquired, _ = acknowledged_request(client, ws, "post", "/api/devices/lab:esp/control")
            old_epoch = acquired.json()["epoch"]
    with TestClient(make_app(tmp_path)) as client:
        login(client)
        devices = client.get("/api/devices").json()["devices"]
        assert len(devices) == 1 and devices[0]["id"] == "lab:esp"
        assert devices[0]["online"] is False and devices[0]["controller"] is None
        assert devices[0]["last_seq"] == 0
        assert client.post("/api/devices/lab:esp/control").status_code == 503
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            hello(ws)
            acquired, _ = acknowledged_request(client, ws, "post", "/api/devices/lab:esp/control")
            assert acquired.json()["epoch"] > old_epoch


def test_caught_up_replay_cursor_does_not_repeat_historical_gap(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            hello(ws)
            for seq in (1, 3):
                ws.send_json(
                    {
                        "type": "serial",
                        "record": dict(
                            device_id="lab:esp",
                            stream_id="stream-a",
                            seq=seq,
                            timestamp="2026-10-11T00:00:00Z",
                            direction="rx",
                            text="x",
                        ),
                    }
                )
            ws.send_json({"type": "heartbeat"})
            ws.receive_json()
            assert client.get("/api/devices/lab:esp/logs?after=1&stream_id=stream-a").json()["gap"] is True
            assert client.get("/api/devices/lab:esp/logs?after=3&stream_id=stream-a").json()["gap"] is False


def test_expiry_scan_does_not_revoke_lease_renewed_while_another_send_waits(tmp_path):
    import asyncio
    import contextlib
    from virtualdevice.server.coordinator import Agent, Coordinator
    from virtualdevice.server.config import Settings
    from virtualdevice.server.store import Store

    async def run():
        store = Store(str(tmp_path / "maintenance.sqlite"))
        user = store.ensure_user("operator@example.test", "Operator", "operator")
        token = store.new_session(user["id"], 60)
        coord = Coordinator(Settings(), store)
        blocked, proceed = asyncio.Event(), asyncio.Event()

        class Socket:
            async def send_json(self, frame):
                if frame["device_id"] == "lab:a":
                    blocked.set()
                    await proceed.wait()
                else:
                    coord.ack(agent, dict(command_id=frame["command_id"], ok=True, message="applied"))

        agent = Agent("lab", "Lab", True, Socket())
        coord.agents["lab"] = agent
        for device_id in ("lab:a", "lab:b"):
            coord.devices[device_id] = {
                **descriptor(),
                "id": device_id,
                "agent_id": "lab",
                "last_seen": None,
                "latest_telemetry": {},
            }
            coord.locks[device_id] = asyncio.Lock()
            coord.leases[device_id] = dict(
                token=token, user_id=user["id"], name=user["name"], epoch=1, expires=time.time() - 1
            )
        maintenance = asyncio.create_task(coord.maintenance())
        await asyncio.wait_for(blocked.wait(), 2)
        renewal = asyncio.create_task(coord.control("lab:b", token, user))
        await asyncio.sleep(0)
        proceed.set()
        try:
            result = await asyncio.wait_for(renewal, 2)
            assert result["device"]["controller"] is not None
            assert coord.leases["lab:b"]["epoch"] == result["epoch"]
        finally:
            maintenance.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await maintenance
            store.close()

    asyncio.run(run())
