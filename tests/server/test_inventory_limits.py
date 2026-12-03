import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from test_server import descriptor, hello, login
from virtualdevice.server.app import create_app
from virtualdevice.server.config import Settings


def app_with_agents(tmp_path):
    return create_app(Settings(database_path=str(tmp_path / "server.sqlite"), demo_mode=True,
                               agent_keys={"lab": "secret", "other": "other-secret"}))


def card(device_id):
    return {**descriptor(), "id": device_id}


def test_retained_card_quota_keeps_history_and_allows_known_cards(tmp_path, monkeypatch):
    monkeypatch.setattr("virtualdevice.server.coordinator.MAX_RETAINED_CARDS_PER_AGENT", 2, raising=False)
    headers = {"Authorization": "Bearer secret"}
    with TestClient(app_with_agents(tmp_path)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers=headers) as agent:
            assert hello(agent, [card("lab:read"), card("lab:write")])["type"] == "welcome"
            agent.send_json({"type": "devices", "devices": []})
            agent.send_json({"type": "heartbeat"})
            assert agent.receive_json()["type"] == "heartbeat_ack"
            assert all(not card["online"] for card in client.get("/api/devices").json()["devices"])

    with TestClient(app_with_agents(tmp_path)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers=headers) as agent:
            with pytest.raises(WebSocketDisconnect) as closed:
                hello(agent, [card("lab:replacement")])
            assert closed.value.code == 4408
        assert {card["id"] for card in client.get("/api/devices").json()["devices"]} == {"lab:read", "lab:write"}
        with client.websocket_connect("/ws/agent/lab", headers=headers) as agent:
            assert hello(agent, [card("lab:read")])["type"] == "welcome"
            assert client.get("/api/devices/lab:read").json()["online"]
        with client.websocket_connect("/ws/agent/other", headers={"Authorization": "Bearer other-secret"}) as other:
            assert hello(other, [card("other:card")])["type"] == "welcome"


def test_server_card_quota_applies_to_live_inventory(tmp_path, monkeypatch):
    monkeypatch.setattr("virtualdevice.server.coordinator.MAX_RETAINED_CARDS_TOTAL", 2, raising=False)
    with TestClient(app_with_agents(tmp_path)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as lab:
            assert hello(lab, [card("lab:card")])["type"] == "welcome"
            with client.websocket_connect("/ws/agent/other", headers={"Authorization": "Bearer other-secret"}) as other:
                assert hello(other, [card("other:card")])["type"] == "welcome"
                other.send_json({"type": "devices", "devices": [
                    card("other:card"), card("other:new"),
                ]})
                other.send_json({"type": "heartbeat"})
                with pytest.raises(WebSocketDisconnect) as closed:
                    other.receive_json()
                assert closed.value.code == 4408
                assert client.get("/api/devices/other:new").status_code == 404
                assert client.get("/api/devices/lab:card").json()["online"]
            events = client.get("/api/activity").json()["events"]
            assert [event["message"] for event in events if event["kind"] == "agent_disconnected"] == [
                "Retained card quota exceeded"
            ]

