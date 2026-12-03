from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.testclient import TestClient

from test_server import descriptor, hello
from virtualdevice.server.app import create_app
from virtualdevice.server.companies import create_company_site
from virtualdevice.server.config import Settings
from virtualdevice.server.store import Store, password_matches


OWNER = {"workspace_name": "Ölçüm Ekibi", "name": "Yönetici", "email": "test@example.test",
         "password": "owner-test-password"}


def create_site(tmp_path, active):
    def child_factory(settings, *, shared_tunnel):
        @asynccontextmanager
        async def lifespan(application):
            database = Path(settings.database_path)
            assert database not in active
            store = Store(settings.database_path)
            active[database] = shared_tunnel
            application.state.store = store
            try:
                yield
            finally:
                active.pop(database)
                store.close()

        child = FastAPI(lifespan=lifespan)

        @child.get("/api/inspect")
        async def inspect(request: Request):
            store = child.state.store
            owner = store.user(OWNER["email"])
            workspace = store.workspace()
            return dict(prefix=request.scope["state"].get("vd_workspace_prefix"), root=request.scope["root_path"],
                        path=request.url.path, raw=request.scope["raw_path"].decode(), workspace=workspace,
                        valid_owner=bool(owner and password_matches(OWNER["password"], owner["password"])),
                        agent_keys=settings.agent_keys)

        @child.websocket("/ws/browser")
        async def browser(websocket: WebSocket):
            await websocket.accept()
            await websocket.send_text(websocket.scope["state"]["vd_workspace_prefix"])
            await websocket.close()

        return child

    return create_company_site(Settings(database_path=str(tmp_path / "base.sqlite3"), frontend_dir=str(tmp_path),
                                        agent_keys={"legacy": "secret"}, allowed_origins=["https://lab.example.test"]),
                               child_factory)


def test_company_site_reopens_an_isolated_store_and_per_workspace_websocket(tmp_path):
    (tmp_path / "index.html").write_text("company directory", encoding="utf-8")
    active = {}
    with TestClient(create_site(tmp_path, active), base_url="https://lab.example.test") as client:
        assert client.get("/").text == "company directory"
        assert client.get("/api/meta").json()["company_directory"] is True
        response = client.post("/api/companies", json=OWNER)
        assert response.status_code == 201
        first = response.json()
        second = client.post("/api/companies", json={**OWNER, "workspace_name": "Başka ekip"}).json()
        assert first["slug"] != second["slug"]
        assert client.get("/api/companies/" + first["slug"]).json()["workspace_url"] == first["workspace_url"]

        a, b = [client.get(entry["workspace_url"] + "api/inspect").json() for entry in (first, second)]
        assert a["workspace"]["name"] == OWNER["workspace_name"]
        assert b["workspace"]["name"] == "Başka ekip"
        assert a["workspace"]["admin_id"] != b["workspace"]["admin_id"]
        assert a["prefix"] == a["root"] == first["workspace_url"].rstrip("/")
        assert a["path"] == a["raw"] == "/api/inspect"
        assert a["valid_owner"] and b["valid_owner"]
        assert a["agent_keys"] == b["agent_keys"] == {}
        assert client.get("/api/inspect").json()["agent_keys"] == {"legacy": "secret"}
        assert len(set(active.values())) == 1
        with client.websocket_connect(first["workspace_url"] + "ws/browser") as socket:
            assert socket.receive_text() == a["prefix"]

    assert not active
    with TestClient(create_site(tmp_path, active), base_url="https://lab.example.test") as client:
        assert client.get(first["workspace_url"] + "api/inspect").json() == a
        assert client.get("/api/companies/does-not-exist").status_code == 404
        assert client.get("/s/does-not-exist/").status_code == 404
    assert not active


def test_company_registration_requires_safe_transport_and_validated_input(tmp_path):
    site = create_site(tmp_path, {})
    with TestClient(site, base_url="http://lab.example.test") as client:
        assert client.post("/api/companies", json=OWNER).status_code == 403
    with TestClient(site, base_url="https://lab.example.test") as client:
        forbidden = client.post("/api/companies", json=OWNER, headers={"Origin": "https://other.example.test"})
        assert forbidden.status_code == 403
        invalid = client.post("/api/companies", json={**OWNER, "password": "short"})
        assert invalid.status_code == 422
        assert "short" not in invalid.text
        body = {**OWNER, "password": "x" * 25000}
        assert client.post("/api/companies", json=body).status_code == 413


def test_company_credentials_invitations_and_agent_cards_stay_in_their_workspace(tmp_path):
    origin = "https://lab.example.test"
    headers = {"Origin": origin}
    settings = Settings(database_path=str(tmp_path / "company-site.sqlite3"),
                        allowed_origins=[origin], secure_cookies=True)
    second_password = "separate-owner-test-password"
    owner_a = {"email": OWNER["email"], "password": OWNER["password"]}
    owner_b = {"email": OWNER["email"], "password": second_password}
    with TestClient(create_company_site(settings, create_app), base_url=origin) as client:
        first = client.post("/api/companies", json=OWNER).json()["workspace_url"]
        second = client.post("/api/companies", json={**OWNER, "workspace_name": "İkinci ekip",
                                                      "password": second_password}).json()["workspace_url"]
        admin_a = client.post(first + "api/auth/login", json=owner_a).json()["user"]
        assert admin_a["can_manage_access"]
        assert client.get(second + "api/auth/me").status_code == 401
        assert client.post(second + "api/auth/login", json=owner_a).status_code == 401
        admin_b = client.post(second + "api/auth/login", json=owner_b).json()["user"]
        assert admin_b["id"] != admin_a["id"]

        invitation = client.post(first + "api/members", headers=headers, json={
            "email": "member@example.test", "name": "Takım üyesi", "role": "viewer",
        })
        assert invitation.status_code == 201
        invite_url = urlsplit(invitation.json()["invitation_url"])
        assert (invite_url.scheme, invite_url.netloc, invite_url.path) == ("https", "lab.example.test", first)
        activation = {"token": invite_url.fragment.removeprefix("uye-daveti="), "password": "member-test-password"}
        assert client.get(second + "api/members").json()["members"] == []
        assert client.post(second + "api/auth/activate", json=activation).status_code == 400
        assert client.post(first + "api/auth/activate", json=activation).status_code == 200
        assert client.get(first + "api/members").status_code == 403
        assert client.get(second + "api/auth/me").json()["user"]["id"] == admin_b["id"]

        assert client.post(first + "api/auth/login", json=owner_a).status_code == 200
        code = client.post(first + "api/agent-pairings").json()["code"]
        pairing = {"code": code, "name": "Atölye bilgisayarı"}
        assert client.post(second + "api/agent-pairings/redeem", json=pairing).status_code == 400
        agent = client.post(first + "api/agent-pairings/redeem", json=pairing).json()
        board = {**descriptor(), "id": agent["agent_id"] + ":esp"}
        socket_path = "ws/agent/" + agent["agent_id"]
        agent_headers = {"Authorization": "Bearer " + agent["token"]}
        ws_origin = "wss://lab.example.test"
        with pytest.raises(WebSocketDisconnect) as denied:
            with client.websocket_connect(ws_origin + second + socket_path, headers=agent_headers):
                pytest.fail("The second workspace accepted the first workspace's Agent.")
        assert denied.value.code == 4401
        with client.websocket_connect(ws_origin + first + socket_path, headers=agent_headers) as socket:
            assert hello(socket, [board])["type"] == "welcome"
            assert [item["id"] for item in client.get(first + "api/devices").json()["devices"]] == [board["id"]]
            assert client.get(second + "api/devices").json()["devices"] == []
            assert client.get(second + "api/devices/" + board["id"]).status_code == 404
            with client.websocket_connect(ws_origin + second + "ws/browser", headers=headers) as browser:
                assert browser.receive_json()["devices"] == []
                browser.send_json({"type": "subscribe", "device_id": board["id"]})
                browser.send_json({"type": "ping"})
                assert browser.receive_json()["type"] == "pong"
