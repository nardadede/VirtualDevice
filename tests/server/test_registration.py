from urllib.parse import urlsplit

import pytest
from fastapi import WebSocketDisconnect
from fastapi.testclient import TestClient

from test_server import acknowledged_request, hello
from virtualdevice.server.app import create_app
from virtualdevice.server.config import Settings


OWNER = {"workspace_name": "Kart Laboratuvarı", "name": "Yönetici", "email": "owner@example.test",
         "password": "owner-password"}
MEMBER = {"name": "Ekip Üyesi", "email": "member@example.test", "role": "viewer"}
LOCAL_ORIGIN = "http://127.0.0.1"


def make_app(tmp_path, **settings):
    return create_app(Settings(database_path=str(tmp_path / "server.sqlite"), allowed_origins=[LOCAL_ORIGIN],
                               **settings))


def local_client(app):
    return TestClient(app, base_url=LOCAL_ORIGIN, client=("127.0.0.1", 50000))


def login(client, account):
    return client.post("/api/auth/login", json={k: account[k] for k in ("email", "password")})


def invite_code(result):
    return urlsplit(result.json()["invitation_url"]).fragment.removeprefix("uye-daveti=")


def test_only_local_first_admin_can_register_and_remains_admin_after_restart(tmp_path):
    app = make_app(tmp_path)
    with local_client(app) as client:
        assert client.get("/api/meta").json()["workspace_setup_available"] is True
        assert client.post("/api/auth/register", json={**OWNER, "role": "viewer"}).status_code == 422
        response = client.post("/api/auth/register", json=OWNER)
        assert response.status_code == 201
        admin = response.json()["user"]
        assert admin["can_manage_access"] is True
        assert client.get("/api/meta").json()["workspace_setup_available"] is False
        assert client.post("/api/auth/register", json={**OWNER, "email": "next@example.test"}).status_code == 409
        assert client.patch(f'/api/members/{admin["id"]}/role', json={"role": "viewer"}).status_code == 404

    with local_client(make_app(tmp_path, admin_email="different@example.test", admin_password="replacement")) as client:
        assert login(client, OWNER).json()["user"] == admin
        assert login(client, {"email": "different@example.test", "password": "replacement"}).status_code == 401


def test_registration_is_unavailable_from_remote_https_and_demo(tmp_path):
    for mode, status in ((True, 404), (False, 403)):
        with TestClient(make_app(tmp_path, demo_mode=mode), base_url="https://testserver") as client:
            assert client.get("/api/meta").json()["workspace_setup_available"] is False
            assert client.post("/api/auth/register", json=OWNER).status_code == status


def test_admin_invites_a_member_with_a_role_and_only_member_sets_password(tmp_path):
    app = make_app(tmp_path, admin_email=OWNER["email"], admin_password=OWNER["password"])
    with local_client(app) as client:
        assert client.get("/api/members").status_code == 401
        assert login(client, OWNER).json()["user"]["can_manage_access"] is True
        invited = client.post("/api/members", json=MEMBER)
        assert invited.status_code == 201
        member = invited.json()["member"]
        assert member["invitation_pending"] is True and member["role"] == "viewer"
        assert client.get("/api/members").json() == {"members": [member]}
        assert client.post("/api/members", json={**MEMBER, "email": MEMBER["email"].upper()}).status_code == 409
        assert client.post("/api/members", json={**MEMBER, "role": "administrator"}).status_code == 422
        path = f'/api/members/{member["id"]}'
        changed = client.patch(path + "/role", json={"role": "operator"})
        assert changed.json()["member"]["role"] == "operator"
        renewal = client.post(path + "/invitation")
        assert renewal.status_code == 201
        assert client.post("/api/auth/logout").is_success
        activation = {"token": invite_code(renewal), "password": "member-password"}
        assert client.post("/api/auth/activate", json={**activation, "token": invite_code(invited)}).status_code == 400
        activated = client.post("/api/auth/activate", json=activation)
        assert activated.status_code == 200
        assert activated.json()["user"]["role"] == "operator"
        assert activated.json()["user"]["can_manage_access"] is False
        assert client.get("/api/devices").json() == {"restricted": True, "devices": []}
        assert client.get("/api/members").status_code == 403
        assert client.post("/api/members", json=MEMBER).status_code == 403
        assert client.patch(path + "/role", json={"role": "operator"}).status_code == 403
        assert client.post("/api/auth/activate", json=activation).status_code == 400
        assert client.post("/api/auth/logout").is_success
        assert login(client, {"email": MEMBER["email"], "password": activation["password"]}).is_success


def test_demoting_an_active_operator_revokes_the_session_and_fences_the_card(tmp_path):
    app = make_app(tmp_path, admin_email=OWNER["email"], admin_password=OWNER["password"],
                   agent_keys={"lab": "lab-key"})
    with local_client(app) as client:
        assert login(client, OWNER).is_success
        admin_headers = {"Cookie": f'vd_session={client.cookies.get("vd_session")}'}
        invitation = client.post("/api/members", json={**MEMBER, "role": "operator"})
        member = invitation.json()["member"]
        activation = {"token": invite_code(invitation), "password": "member-password"}
        assert client.post("/api/auth/activate", json=activation).is_success
        member_headers = {"Cookie": f'vd_session={client.cookies.get("vd_session")}'}
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer lab-key"}) as agent:
            hello(agent)
            policy = {"restricted": True, "grants": [{"device_id": "lab:esp", "role": "operator"}]}
            assert client.put(f'/api/card-access/{member["id"]}', json=policy, headers=admin_headers).is_success
            control, _ = acknowledged_request(client, agent, "post", "/api/devices/lab:esp/control", headers=member_headers)
            assert control.is_success
            assert client.post("/api/agent-pairings", headers=member_headers).is_success
            with client.websocket_connect("/ws/browser", headers={**member_headers, "Origin": LOCAL_ORIGIN}) as browser:
                assert browser.receive_json()["type"] == "snapshot"
                response = client.patch(f'/api/members/{member["id"]}/role', json={"role": "viewer"}, headers=admin_headers)
                assert response.status_code == 200
                assert app.state.store.card_access(member["id"]) == {"lab:esp": "viewer"}
                assert "lab:esp" not in app.state.coordinator.leases
                assert client.get("/api/auth/me", headers=member_headers).status_code == 401
                with pytest.raises(WebSocketDisconnect) as closed:
                    browser.receive_json()
                assert closed.value.code == 4401


def test_old_admin_is_adopted_when_panel_did_not_keep_bootstrap_password(tmp_path):
    settings = {"admin_email": "sunum@example.test"}
    app = make_app(tmp_path, **settings)
    with local_client(app):
        legacy = app.state.store.ensure_user(settings["admin_email"], "Legacy Admin", "operator", OWNER["password"])
    with local_client(make_app(tmp_path, **settings)) as client:
        user = login(client, {"email": legacy["email"], "password": OWNER["password"]}).json()["user"]
        assert user["can_manage_access"] is True
        assert client.get("/api/meta").json()["workspace_setup_available"] is False
