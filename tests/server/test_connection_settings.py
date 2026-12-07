import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from virtualdevice.server import app as server
from virtualdevice.server.config import Settings


LOCAL = "http://127.0.0.1:8000"
HEARTBEAT = "/api/settings/heartbeat"
TUNNEL = "/api/settings/tunnel"
DEFAULT_HEARTBEAT = {"interval_seconds": 10, "timeout_seconds": 30}
CUSTOM_HEARTBEAT = {"interval_seconds": 12, "timeout_seconds": 45}
ADMIN = "admin@example.test"
PASSWORD = "test-connection-settings-password"


def settings(tmp_path, **options):
    return Settings(database_path=str(tmp_path / "server.sqlite"), admin_email=ADMIN,
                    admin_password=PASSWORD, **options)


def local_client(app):
    return TestClient(app, base_url=LOCAL, client=("127.0.0.1", 50001))


def login(client, email=ADMIN):
    response = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200


def hello(socket, **capabilities):
    socket.send_json(dict(type="hello", protocol=1, name="Lab PC", devices=[], simulated=True, **capabilities))
    welcome = socket.receive_json()
    assert welcome["type"] == "welcome"
    return welcome


def test_heartbeat_settings_permissions_persistence_and_live_delivery(tmp_path):
    config = settings(tmp_path, agent_keys={"lab": "test-key"})
    app = server.create_app(config)
    with local_client(app) as client:
        assert client.get(HEARTBEAT).status_code == 401
        app.state.store.ensure_user("viewer@example.test", "Viewer", "viewer", PASSWORD)
        login(client, "viewer@example.test")
        assert client.get(HEARTBEAT).status_code == 403
        assert client.put(HEARTBEAT, json=CUSTOM_HEARTBEAT).status_code == 403
        login(client)
        assert client.get(HEARTBEAT).json() == DEFAULT_HEARTBEAT
        assert client.put(HEARTBEAT, json={"interval_seconds": 20, "timeout_seconds": 55}).status_code == 422
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer test-key"}) as socket:
            assert hello(socket, heartbeat_settings_supported=True)["heartbeat"] == DEFAULT_HEARTBEAT
            assert client.put(HEARTBEAT, json=CUSTOM_HEARTBEAT).json() == CUSTOM_HEARTBEAT
            socket.send_json({"type": "heartbeat"})
            assert socket.receive_json()["heartbeat"] == CUSTOM_HEARTBEAT

    with local_client(server.create_app(config)) as client:
        login(client)
        assert client.get(HEARTBEAT).json() == CUSTOM_HEARTBEAT
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer test-key"}) as socket:
            welcome = hello(socket)
            assert "heartbeat" not in welcome
            socket.send_json({"type": "heartbeat"})
            assert socket.receive_json() == {"type": "heartbeat_ack", "connection_id": welcome["connection_id"]}


def test_tunnel_start_stop_is_restricted_to_authenticated_local_administrator(tmp_path, monkeypatch):
    class FakeTunnel:
        def __init__(self, application, executable):
            self.state = "stopped"

        def status(self):
            return {"available": True, "state": self.state, "url": None, "expires_at": None, "message": None}

        async def start(self, duration_minutes, *, share_panel=False):
            assert duration_minutes == 180
            assert share_panel is False
            self.state = "starting"
            return self.status()

        async def extend(self, duration_minutes):
            assert duration_minutes == 140
            self.state = "running"
            return self.status()

        async def stop(self):
            self.state = "stopped"
            return self.status()

    monkeypatch.setattr(server, "AgentTunnel", FakeTunnel, raising=False)
    app = server.create_app(settings(tmp_path))
    with local_client(app) as client:
        assert client.get(TUNNEL).status_code == 401
        app.state.store.ensure_user("viewer@example.test", "Viewer", "viewer", PASSWORD)
        login(client, "viewer@example.test")
        assert client.post(TUNNEL, json={"duration_minutes": 30}).status_code == 403
        login(client)
        assert client.get(TUNNEL).json()["available"] is True
        assert client.post(TUNNEL, json={"duration_minutes": 30}, headers={"Origin": "https://other.example"}).status_code == 403
        for duration in (4, True, "30"):
            assert client.post(TUNNEL, json={"duration_minutes": duration}).status_code == 422
        assert client.post(TUNNEL, json={}).status_code == 422
        response = client.post(TUNNEL, json={"duration_minutes": 180})
        assert response.status_code == 202
        assert response.json()["state"] == "starting"
        assert client.patch(TUNNEL, json={"duration_minutes": "15"}).status_code == 422
        assert client.patch(TUNNEL, json={"duration_minutes": None}).status_code == 422
        assert client.patch(TUNNEL, json={"duration_minutes": 140}).json()["state"] == "running"
        assert client.delete(TUNNEL).json()["state"] == "stopped"

    with TestClient(app, base_url="https://lab.example", client=("203.0.113.7", 50001)) as client:
        login(client)
        assert client.get(TUNNEL).json()["available"] is False
        assert client.post(TUNNEL, json={"duration_minutes": 30}).status_code == 403
        assert client.patch(TUNNEL, json={"duration_minutes": 15}).status_code == 403
        assert client.delete(TUNNEL).status_code == 403


def test_managed_tunnel_websocket_requires_paired_credentials(tmp_path):
    agent_id = "paired-" + "a" * 24
    app = server.create_app(settings(tmp_path, agent_keys={agent_id: "test-key"}))

    async def tunnel_ingress(scope, receive, send):
        if scope["type"] == "websocket":
            scope = {**scope, "state": {"vd_agent_tunnel": True}}
        await app(scope, receive, send)

    headers = {"Authorization": "Bearer test-key"}
    with local_client(app) as client:
        with client.websocket_connect(f"/ws/agent/{agent_id}", headers=headers) as socket:
            hello(socket)
    with local_client(tunnel_ingress) as client:
        with pytest.raises(WebSocketDisconnect) as disconnected:
            with client.websocket_connect(f"/ws/agent/{agent_id}", headers=headers):
                pass
        assert disconnected.value.code == 4401
