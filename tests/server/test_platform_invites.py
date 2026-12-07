import sqlite3
from contextlib import closing
from urllib.parse import urlsplit

from fastapi.testclient import TestClient

from virtualdevice.server.app import create_app
from virtualdevice.server.companies import create_company_site
from virtualdevice.server.config import Settings
from virtualdevice.server.store import password_hash


SITE = "https://lab.example.test"
HEADERS = {"Origin": SITE}
ADMIN = {"email": "site-admin@example.test", "password": "platform-test-password"}
OWNER = {"workspace_name": "Robotik Ekibi", "workspace_code": "kart-atolyesi",
         "name": "Ada", "email": "ada@example.test", "password": "owner-password"}


def platform(tmp_path):
    return TestClient(create_company_site(Settings(
        database_path=str(tmp_path / "site.sqlite3"), frontend_dir=str(tmp_path),
        allowed_origins=[SITE], platform_admin_email=ADMIN["email"],
        platform_admin_hash=password_hash(ADMIN["password"]),
    ), create_app), base_url=SITE)


def invite(client):
    response = client.post("/api/platform/invitations", headers=HEADERS, json={"email": OWNER["email"]})
    assert response.status_code == 201
    item = response.json()
    token = urlsplit(item["invitation_url"]).fragment.split("=", 1)[1]
    return item["id"], token


def test_company_creation_requires_bound_single_use_invitation(tmp_path):
    with platform(tmp_path) as client:
        assert client.post("/api/companies", headers=HEADERS, json=OWNER).status_code == 403
        assert client.get("/api/platform/invitations").status_code == 401
        assert client.post("/api/platform/login", headers=HEADERS, json=ADMIN).status_code == 200
        cookie = client.cookies.get("vd_platform_session")
        _, token = invite(client)
        assert token not in client.get("/api/platform/invitations").text
        details = client.post("/api/platform/invitations/details", headers=HEADERS, json={"token": token})
        assert details.json() == {"email": OWNER["email"]}
        assert details.headers["cache-control"] == "no-store"
        assert client.post("/api/platform/invitations/accept", headers=HEADERS,
                           json={**OWNER, "email": "other@example.test", "token": token}).status_code == 400
        response = client.post("/api/platform/invitations/accept", headers=HEADERS, json={**OWNER, "token": token})
        assert response.status_code == 201
        assert client.post("/api/platform/invitations/details", headers=HEADERS,
                           json={"token": token}).status_code == 400
        assert response.json()["slug"] == "kart-atolyesi"
        workspace = response.json()["workspace_url"]
        assert client.get("/api/platform/companies").json() == {"companies": [{
            "code": response.json()["slug"], "name": OWNER["workspace_name"],
            "owner_email": OWNER["email"], "workspace_url": workspace, "can_delete": True,
        }]}
        assert client.post("/api/platform/invitations", headers=HEADERS,
                           json={"email": OWNER["email"].upper()}).status_code == 409
        assert client.post("/api/platform/invitations/accept", headers=HEADERS,
                           json={**OWNER, "token": token}).status_code == 400
        assert client.get(workspace + "api/auth/me").status_code == 401
        assert client.post(workspace + "api/auth/login", headers=HEADERS,
                           json={k: OWNER[k] for k in ("email", "password")}).json()["user"]["can_manage_access"]
        assert client.cookies.get("vd_platform_session") == cookie
        client.cookies.delete("vd_platform_session", path="/api/platform")
        assert client.get("/api/platform/invitations").status_code == 401
        assert client.get("/api/platform/companies").status_code == 401


def test_existing_company_is_listed_and_cannot_be_invited_again(tmp_path):
    settings = Settings(database_path=str(tmp_path / "site.sqlite3"), frontend_dir=str(tmp_path), allowed_origins=[SITE])
    with TestClient(create_company_site(settings, create_app), base_url=SITE) as client:
        existing = client.post("/api/companies", headers=HEADERS, json=OWNER)
        assert existing.status_code == 201
    with closing(sqlite3.connect(tmp_path / "site.sqlite3.companies" / "directory.sqlite3")) as registry:
        registry.execute("ALTER TABLE companies DROP COLUMN owner_email")
        registry.commit()
    with platform(tmp_path) as client:
        assert client.post("/api/platform/login", headers=HEADERS, json=ADMIN).status_code == 200
        [company] = client.get("/api/platform/companies").json()["companies"]
        assert company["code"] == existing.json()["slug"]
        assert company["owner_email"] == OWNER["email"]
        assert client.post("/api/platform/invitations", headers=HEADERS, json={"email": OWNER["email"]}).status_code == 409


def test_company_code_conflict_does_not_consume_invite(tmp_path):
    with platform(tmp_path) as client:
        assert client.post("/api/platform/login", headers=HEADERS, json=ADMIN).status_code == 200
        _, token = invite(client)
        assert client.post("/api/platform/invitations/accept", headers=HEADERS,
                           json={**OWNER, "token": token}).status_code == 201
        other = {**OWNER, "email": "other@example.test"}
        issued = client.post("/api/platform/invitations", headers=HEADERS, json={"email": other["email"]})
        token = urlsplit(issued.json()["invitation_url"]).fragment.split("=", 1)[1]
        for code, status in [("../gecersiz", 422), ("yerel", 409), ("KART-ATOLYESI", 409)]:
            assert client.post("/api/platform/invitations/accept", headers=HEADERS,
                               json={**other, "workspace_code": code, "token": token}).status_code == status
        response = client.post("/api/platform/invitations/accept", headers=HEADERS,
                               json={**other, "workspace_code": " Lab-2 ", "token": token})
        assert response.status_code == 201
        assert response.json()["slug"] == "lab-2"


def test_revoked_invitation_and_cross_origin_platform_mutation_are_rejected(tmp_path):
    with platform(tmp_path) as client:
        assert client.post("/api/platform/login", headers=HEADERS, json=ADMIN).status_code == 200
        item, token = invite(client)
        assert client.delete(f"/api/platform/invitations/{item}", headers={"Origin": "https://other.test"}).status_code == 403
        assert client.delete(f"/api/platform/invitations/{item}", headers=HEADERS).status_code == 204
        assert client.post("/api/platform/invitations/details", headers=HEADERS,
                           json={"token": token}).status_code == 400
        assert client.post("/api/platform/invitations/accept", headers=HEADERS,
                           json={**OWNER, "token": token}).status_code == 400
        assert client.post("/api/platform/logout", headers=HEADERS).status_code == 204
        assert client.get("/api/platform/invitations").status_code == 401


def test_platform_admin_can_delete_invitation_and_archive_company(tmp_path):
    with platform(tmp_path) as client:
        assert client.post("/api/platform/login", headers=HEADERS, json=ADMIN).status_code == 200
        item, token = invite(client)
        assert client.delete(f"/api/platform/invitations/{item}/record", headers=HEADERS).status_code == 204
        assert client.get("/api/platform/invitations").json() == {"invitations": []}
        assert client.post("/api/platform/invitations/accept", headers=HEADERS,
                           json={**OWNER, "token": token}).status_code == 400
        accepted_item, token = invite(client)
        company = client.post("/api/platform/invitations/accept", headers=HEADERS, json={**OWNER, "token": token})
        code = company.json()["slug"]
        assert client.delete(f"/api/platform/invitations/{accepted_item}/record", headers=HEADERS).status_code == 204
        assert client.get(f"/api/companies/{code}").status_code == 200
        assert client.post(f"/s/{code}/api/auth/login", headers=HEADERS,
                           json={k: OWNER[k] for k in ("email", "password")}).status_code == 200
        assert client.delete(f"/api/platform/companies/{code}", headers={"Origin": "https://other.test"}).status_code == 403
        with client.websocket_connect(f"wss://lab.example.test/s/{code}/ws/browser", headers=HEADERS) as socket:
            assert client.delete(f"/api/platform/companies/{code}", headers=HEADERS).status_code == 204
            frame = socket.receive()
            while frame["type"] == "websocket.send":
                frame = socket.receive()
            assert frame["type"] == "websocket.close"
            assert frame["code"] == 4404
        assert client.get(f"/api/companies/{code}").status_code == 404
        assert client.get(f"/s/{code}/api/auth/me").status_code == 404
        assert client.get("/api/platform/companies").json() == {"companies": []}
        assert client.post("/api/platform/invitations", headers=HEADERS, json={"email": OWNER["email"]}).status_code == 201
    assert (tmp_path / "site.sqlite3.companies" / code / "workspace.sqlite3").is_file()
    with platform(tmp_path) as client:
        assert client.get(f"/api/companies/{code}").status_code == 404
        assert client.delete(f"/api/platform/companies/{code}", headers=HEADERS).status_code == 401
