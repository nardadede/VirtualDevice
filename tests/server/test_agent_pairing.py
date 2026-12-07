from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import re
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from test_server import descriptor
from virtualdevice.server.app import create_app
from virtualdevice.server.config import Settings


ISSUE = "/api/agent-pairings"
REDEEM = ISSUE + "/redeem"
INSTALLATION = "/api/agent-installation"
INSTALLER = "/api/agent-installer"
LOCAL = "http://127.0.0.1:8000"
PUBLIC = "https://lab.example"


def local_app(tmp_path, **options):
    return create_app(Settings(database_path=str(tmp_path / "server.sqlite"), demo_mode=True, **options))


def sign_in(client, role="operator"):
    response = client.post("/api/auth/demo", json={"role": role})
    assert response.status_code == 200
    return response.json()["user"]


def local_client(app, **options):
    return TestClient(app, base_url=LOCAL, client=("127.0.0.1", 50001), **options)


def test_settings_accept_blank_static_keys_for_pairing_only_installations(monkeypatch):
    monkeypatch.setenv("VD_AGENT_KEYS", "")
    assert Settings.from_env().agent_keys == {}
    monkeypatch.setenv("VD_AGENT_KEYS", '{"lab":"legacy-key"}')
    assert Settings.from_env().agent_keys == {"lab": "legacy-key"}


def register(client):
    response = client.post(ISSUE, json={})
    assert response.status_code == 201
    assert response.headers["Cache-Control"] == "no-store"
    body = response.json()
    assert re.fullmatch(r"[A-Za-z0-9_-]{22}", body["code"])
    assert 0 < (datetime.fromisoformat(body["expires_at"]) - datetime.now(timezone.utc)).total_seconds() <= 301
    return body["code"]


def test_pairing_one_winner_persists_hashed_credentials_and_authenticates_websocket(tmp_path):
    with local_client(local_app(tmp_path)) as client:
        assert client.post(ISSUE, json={}).status_code == 401
        sign_in(client)
        code = register(client)
        client.cookies.clear()
        with ThreadPoolExecutor(max_workers=2) as workers:
            replies = list(workers.map(lambda _: client.post(REDEEM, json={"code": code, "name": "Makey PC"}), range(2)))
        assert sorted(reply.status_code for reply in replies) == [201, 400]
        reply = next(reply for reply in replies if reply.status_code == 201)
        assert reply.headers["Cache-Control"] == "no-store"
        identity = reply.json()
        assert re.fullmatch(r"[A-Za-z0-9_-]{1,64}", identity["agent_id"])
        assert len(identity["token"]) >= 40

    with sqlite3.connect(tmp_path / "server.sqlite") as db:
        saved = "\n".join(db.iterdump())
    assert code not in saved and identity["token"] not in saved

    with local_client(local_app(tmp_path)) as client:
        assert client.post(REDEEM, json={"code": code, "name": "Makey PC"}).status_code == 400
        endpoint = f"ws://127.0.0.1:8000/ws/agent/{identity['agent_id']}"
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(endpoint, headers={"Authorization": "Bearer invalid"}):
                pass
        sign_in(client)
        with client.websocket_connect(endpoint, headers={"Authorization": "Bearer " + identity["token"]}) as socket:
            socket.send_json(dict(type="hello", protocol=1, name="Ignored local alias", devices=[], jobs=[], simulated=False))
            assert socket.receive_json()["type"] == "welcome"
            agent, = client.get("/api/agents").json()["agents"]
            assert (agent["id"], agent["name"], agent["online"]) == (identity["agent_id"], "Makey PC", True)


def test_viewer_can_pair_own_computer_with_read_only_card_access(tmp_path):
    app = local_app(tmp_path)
    with local_client(app) as client:
        viewer = sign_in(client, "viewer")
        app.state.store.set_card_access(viewer["id"], {})
        code = register(client)
        paired = client.post(REDEEM, json={"code": code, "name": "İzleyici PC"})
        assert paired.status_code == 201
        identity = paired.json()
        agent_id = identity["agent_id"]
        card = {**descriptor(), "id": f"{agent_id}:board"}
        endpoint = f"ws://127.0.0.1:8000/ws/agent/{agent_id}"
        with client.websocket_connect(endpoint, headers={"Authorization": "Bearer " + identity["token"]}) as socket:
            socket.send_json(dict(type="hello", protocol=1, name="PC", devices=[card], jobs=[], simulated=False))
            assert socket.receive_json()["type"] == "welcome"
            assert app.state.store.card_access(viewer["id"]) == {card["id"]: "viewer"}
            assert [device["id"] for device in client.get("/api/devices").json()["devices"]] == [card["id"]]
            assert client.post(f"/api/devices/{card['id']}/control", json={}).status_code == 403
            app.state.store.set_card_access(viewer["id"], {})
        with client.websocket_connect(endpoint, headers={"Authorization": "Bearer " + identity["token"]}) as socket:
            socket.send_json(dict(type="hello", protocol=1, name="PC", devices=[card], jobs=[], simulated=False))
            assert socket.receive_json()["type"] == "welcome"
            assert app.state.store.card_access(viewer["id"]) == {}


def test_manager_can_delete_only_an_offline_paired_computer(tmp_path):
    with local_client(local_app(tmp_path)) as client:
        sign_in(client)
        identity = client.post(REDEEM, json={"code": register(client), "name": "Old PC"}).json()
        agent_id = identity["agent_id"]
        card = {**descriptor(), "id": f"{agent_id}:board"}
        endpoint = f"ws://127.0.0.1:8000/ws/agent/{agent_id}"
        headers = {"Authorization": "Bearer " + identity["token"]}
        with client.websocket_connect(endpoint, headers=headers) as socket:
            socket.send_json(dict(type="hello", protocol=1, name="PC", devices=[card], jobs=[], simulated=False))
            assert socket.receive_json()["type"] == "welcome"
            assert client.delete(f"/api/agents/{agent_id}").status_code == 409
        sign_in(client, "viewer")
        assert client.delete(f"/api/agents/{agent_id}").status_code == 403
        sign_in(client)
        assert client.delete(f"/api/agents/{agent_id}").status_code == 204
        assert client.get("/api/agents").json()["agents"] == []
        assert client.get("/api/devices").json()["devices"] == []
        with pytest.raises(WebSocketDisconnect) as closed:
            with client.websocket_connect(endpoint, headers=headers):
                pass
        assert closed.value.code == 4401
    with local_client(local_app(tmp_path)) as client:
        sign_in(client)
        assert client.get("/api/agents").json()["agents"] == []
        assert client.get("/api/devices").json()["devices"] == []


def test_manager_can_revoke_pairing_and_disconnect_agent(tmp_path):
    with local_client(local_app(tmp_path)) as client:
        sign_in(client)
        identity = client.post(REDEEM, json={"code": register(client), "name": "Lab PC"}).json()
        agent_id = identity["agent_id"]
        revoke = f"/api/agents/{agent_id}/pairing"
        agent, = client.get("/api/agents").json()["agents"]
        assert (agent["id"], agent["online"], agent["paired"], agent["revoked"]) == (
            agent_id, False, True, False,
        )
        sign_in(client, "viewer")
        assert client.delete(revoke).status_code == 403
        sign_in(client)
        assert client.delete("/api/agents/not-paired/pairing").status_code == 404
        headers = {"Authorization": "Bearer " + identity["token"]}
        with client.websocket_connect(f"ws://127.0.0.1:8000/ws/agent/{agent_id}", headers=headers) as socket:
            socket.send_json(dict(type="hello", protocol=1, name="Agent", simulated=False, devices=[]))
            assert socket.receive_json()["type"] == "welcome"
            assert client.delete(revoke).status_code == 204
            with pytest.raises(WebSocketDisconnect) as disconnect:
                socket.receive_json()
            assert disconnect.value.code == 4401
            agent, = client.get("/api/agents").json()["agents"]
            assert (agent["online"], agent["revoked"]) == (False, True)
            assert client.delete(revoke).status_code == 204
            events = client.get("/api/activity").json()["events"]
            assert sum(event["kind"] == "agent_pairing_revoked" for event in events) == 1
            assert [event["message"] for event in events if event["kind"] == "agent_disconnected"] == [
                "Agent pairing revoked"
            ]

    with local_client(local_app(tmp_path)) as client:
        with pytest.raises(WebSocketDisconnect) as disconnect:
            with client.websocket_connect(f"ws://127.0.0.1:8000/ws/agent/{agent_id}", headers=headers):
                pass
        assert disconnect.value.code == 4401


def test_pairing_revoked_during_handshake_cannot_attach(tmp_path):
    with local_client(local_app(tmp_path)) as client:
        sign_in(client)
        identity = client.post(REDEEM, json={"code": register(client), "name": "Lab PC"}).json()
        agent_id = identity["agent_id"]
        headers = {"Authorization": "Bearer " + identity["token"]}
        with client.websocket_connect(f"ws://127.0.0.1:8000/ws/agent/{agent_id}", headers=headers) as socket:
            assert client.delete(f"/api/agents/{agent_id}/pairing").status_code == 204
            socket.send_json(dict(type="hello", protocol=1, name="Agent", simulated=False, devices=[]))
            with pytest.raises(WebSocketDisconnect) as disconnect:
                socket.receive_json()
            assert disconnect.value.code == 4401


def test_agent_pairing_cannot_be_revoked_with_unfinished_firmware(tmp_path):
    app = local_app(tmp_path)
    with local_client(app) as client:
        sign_in(client)
        identity = client.post(REDEEM, json={"code": register(client), "name": "Lab PC"}).json()
        agent_id = identity["agent_id"]
        app.state.coordinator.flash_locks[agent_id + ":COM3"] = "unfinished-job"
        response = client.delete(f"/api/agents/{agent_id}/pairing")
        assert response.status_code == 409
        assert response.json()["detail"] == "pairing_has_unfinished_firmware"
        agent, = client.get("/api/agents").json()["agents"]
        assert not agent["revoked"]


def test_emergency_revocation_fences_agent_and_preserves_unfinished_backup(tmp_path):
    app = local_app(tmp_path)
    backup_hash = "a" * 64
    with local_client(app) as client:
        sign_in(client)
        identity = client.post(REDEEM, json={"code": register(client), "name": "Lab PC"}).json()
        agent_id = identity["agent_id"]
        device_id = agent_id + ":COM3"
        pairing_path = f"/api/agents/{agent_id}/pairing"
        emergency = pairing_path + "/emergency-revoke"
        headers = {"Authorization": "Bearer " + identity["token"]}
        endpoint = f"ws://127.0.0.1:8000/ws/agent/{agent_id}"
        with client.websocket_connect(endpoint, headers=headers) as socket:
            socket.send_json(dict(type="hello", protocol=1, name="Agent", simulated=False,
                                  devices=[{**descriptor(), "id": device_id, "simulated": False}]))
            assert socket.receive_json()["type"] == "welcome"
            job = dict(id="running-job", device_id=device_id, filename="lab.bin", status="running",
                       progress=20, message="Writing", phase="writing", integrity="pending",
                       rollback_status="ready", backup_sha256=backup_hash, simulated=False,
                       size=128, sha256="b" * 64, created_at=datetime.now(timezone.utc).isoformat())

            def store_running_job():
                coordinator = app.state.coordinator
                coordinator.jobs[job["id"]] = job
                app.state.store.save_job(job)
                coordinator.flash_locks[device_id] = job["id"]

            client.portal.call(store_running_job)
            assert client.delete(pairing_path).status_code == 409
            sign_in(client, "viewer")
            assert client.post(emergency).status_code == 403
            sign_in(client)
            assert client.post(emergency).status_code == 204
            with pytest.raises(WebSocketDisconnect) as disconnect:
                socket.receive_json()
            assert disconnect.value.code == 4401
            assert client.get("/api/devices/" + device_id).json()["status"] == "recovering"
            assert client.post(emergency).status_code == 204
            events = client.get("/api/activity").json()["events"]
            assert sum(event["kind"] == "agent_pairing_emergency_revoked" for event in events) == 1

    with local_client(local_app(tmp_path)) as client:
        sign_in(client)
        persisted, = client.get("/api/devices/" + device_id + "/firmware").json()["jobs"]
        assert (persisted["status"], persisted["phase"], persisted["backup_sha256"], persisted["rollback_status"]) == (
            "unknown", "recovery_required", backup_hash, "ready",
        )
        with pytest.raises(WebSocketDisconnect) as disconnect:
            with client.websocket_connect(endpoint, headers=headers):
                pass
        assert disconnect.value.code == 4401


def test_expired_and_disabled_issuer_codes_cannot_be_redeemed(tmp_path, monkeypatch):
    now = time.time()
    with local_client(local_app(tmp_path)) as client:
        operator = sign_in(client)
        expired = register(client)
        monkeypatch.setattr(time, "time", lambda: now + 301)
        assert client.post(REDEEM, json={"code": expired, "name": "Computer"}).status_code == 400
        monkeypatch.undo()
        code = register(client)
        with sqlite3.connect(tmp_path / "server.sqlite") as db:
            db.execute("UPDATE users SET disabled=1 WHERE id=?", (operator["id"],))
        assert client.post(REDEEM, json={"code": code, "name": "Computer"}).status_code == 400


def test_pairing_transport_and_origin_guard(tmp_path):
    with TestClient(local_app(tmp_path), base_url=LOCAL, client=("203.0.113.7", 50001)) as client:
        sign_in(client)
        assert client.get(INSTALLATION).json()["pairing_enabled"] is False
        assert client.get(INSTALLER).status_code == 403
        assert client.post(ISSUE, json={}).status_code == 403
        assert client.post(REDEEM, json={"code": "a" * 22, "name": "Computer"}).status_code == 403

    settings = Settings(database_path=str(tmp_path / "production.sqlite"), admin_password="test-password",
                        secure_cookies=True, allowed_origins=[PUBLIC])
    with TestClient(create_app(settings), base_url=PUBLIC) as client:
        response = client.post("/api/auth/login", json={"email": settings.admin_email, "password": "test-password"})
        assert response.status_code == 200
        assert client.get(INSTALLATION).json()["pairing_enabled"]
        assert client.post(ISSUE, json={}, headers={"Origin": "https://untrusted.example"}).status_code == 403
        code = register(client)
        client.cookies.clear()
        enrollment = client.post(REDEEM, json={"code": code, "name": "Computer"})
        assert enrollment.status_code == 201
        identity = enrollment.json()
        path = "/ws/agent/" + identity["agent_id"]
        headers = {"Authorization": "Bearer " + identity["token"]}
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("ws://lab.example" + path, headers=headers):
                pass
        with client.websocket_connect("wss://lab.example" + path, headers=headers) as socket:
            socket.send_json(dict(type="hello", protocol=1, name="Computer", devices=[], jobs=[], simulated=False))
            assert socket.receive_json()["type"] == "welcome"


def test_installer_capability_and_authentication(tmp_path):
    installer = tmp_path / "test-download.exe"
    with local_client(local_app(tmp_path, agent_installer=str(installer))) as client:
        assert client.get(INSTALLATION).status_code == 401
        assert client.get(INSTALLER).status_code == 401
        sign_in(client, "viewer")
        assert client.get(INSTALLATION).json() == {"installer_available": False, "pairing_enabled": True}
        assert client.get(INSTALLER).status_code == 404
        installer.write_bytes(b"installer fixture")
        assert client.get(INSTALLATION).json()["installer_available"]
        response = client.get(INSTALLER)
        assert response.content == b"installer fixture"
        assert response.headers["Content-Disposition"] == 'attachment; filename="VirtualDevice-Agent-Setup.exe"'
