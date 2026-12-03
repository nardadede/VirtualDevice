import asyncio
import time
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from test_server import hello, login, make_app
from virtualdevice.server.coordinator import Agent
from virtualdevice.server.store import Store


def connection_events(client):
    events = client.get("/api/activity").json()["events"]
    return [event for event in reversed(events) if event["kind"].startswith("agent_")]


def test_duplicate_agent_connection_has_a_diagnostic_without_credentials(tmp_path, caplog):
    with TestClient(make_app(tmp_path)) as client:
        headers = {"Authorization": "Bearer secret"}
        with client.websocket_connect("/ws/agent/lab", headers=headers) as original:
            welcome = hello(original)
            with pytest.raises(WebSocketDisconnect) as rejected:
                with client.websocket_connect("/ws/agent/lab", headers=headers):
                    pass
            assert rejected.value.code == 4409
            original.send_json({"type": "heartbeat"})
            assert original.receive_json() == {"type": "heartbeat_ack", "connection_id": welcome["connection_id"]}
    assert "duplicate_session" in caplog.text
    assert "Bearer secret" not in caplog.text


@pytest.mark.parametrize(
    ("close_code", "reason"),
    [
        (1000, "WebSocket closed (code 1000)"),
        (1012, "WebSocket service restart (code 1012)"),
        (4410, "Agent reported heartbeat acknowledgement timeout"),
        (None, "Heartbeat timeout (no Agent messages for 30 seconds)"),
    ],
    ids=["socket_closed", "service_restart", "agent_ack_timeout", "heartbeat_timeout"],
)
def test_disconnect_and_reconnect_record_one_event_per_transition(tmp_path, close_code, reason):
    app = make_app(tmp_path)
    with TestClient(app) as client:
        login(client, "viewer")
        endpoint = "/ws/agent/lab"
        headers = {"Authorization": "Bearer secret"}
        with client.websocket_connect(endpoint, headers=headers) as first:
            assert hello(first)["type"] == "welcome"
            old_agent = app.state.coordinator.agents["lab"]
            if close_code is None:
                client.portal.call(setattr, old_agent, "seen", time.monotonic() - 31)
                with pytest.raises(WebSocketDisconnect) as closed:
                    first.receive_json()
                assert closed.value.code == 1011
            else:
                first.close(code=close_code, reason="peer-supplied text")
        with client.websocket_connect(endpoint, headers=headers) as second:
            assert hello(second)["type"] == "welcome"
            client.portal.call(app.state.coordinator.disconnect, old_agent)
            events = connection_events(client)
            assert [event["kind"] for event in events] == [
                "agent_connected", "agent_disconnected", "agent_reconnected",
            ]
            assert events[1]["message"] == reason
            assert all(event["actor"] == "Lab" and event["device_id"] is None for event in events)
            times = [datetime.fromisoformat(event["timestamp"]) for event in events]
            assert times == sorted(times)
            assert client.get("/api/agents").json()["agents"][0]["online"]


def test_heartbeat_survives_wall_clock_jump(tmp_path, monkeypatch):
    wall_offset = 0
    monkeypatch.setattr(
        "virtualdevice.server.coordinator.time",
        SimpleNamespace(time=lambda: time.time() + wall_offset, monotonic=time.monotonic),
    )
    with TestClient(make_app(tmp_path, heartbeat_timeout=5)) as client:
        login(client, "viewer")
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            welcome = hello(ws)
            assert welcome["type"] == "welcome"
            wall_offset = 3600
            client.portal.call(asyncio.sleep, 0.6)
            assert client.get("/api/agents").json()["agents"][0]["online"]
            ws.send_json({"type": "heartbeat"})
            assert ws.receive_json() == {"type": "heartbeat_ack", "connection_id": welcome["connection_id"]}
            assert [event["kind"] for event in connection_events(client)] == ["agent_connected"]


def test_heartbeat_refreshes_the_inactivity_timer(tmp_path, monkeypatch):
    offset = 0
    clock = SimpleNamespace(time=time.time, monotonic=lambda: time.monotonic() + offset)
    monkeypatch.setattr("virtualdevice.server.coordinator.time", clock)
    monkeypatch.setattr("virtualdevice.server.app.time", clock)

    with TestClient(make_app(tmp_path, heartbeat_timeout=10)) as client:
        login(client, "viewer")
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            assert hello(ws)["type"] == "welcome"
            offset = 6
            ws.send_json({"type": "heartbeat"})
            assert ws.receive_json()["type"] == "heartbeat_ack"
            offset = 12
            client.portal.call(asyncio.sleep, 0.6)
            assert client.get("/api/agents").json()["agents"][0]["online"]
            offset = 18
            client.portal.call(asyncio.sleep, 0.6)
            assert not client.get("/api/agents").json()["agents"][0]["online"]
            with pytest.raises(WebSocketDisconnect) as closed:
                ws.receive_json()
            assert closed.value.code == 1011


def test_invalid_frame_has_a_safe_disconnect_reason(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        login(client, "viewer")
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            assert hello(ws)["type"] == "welcome"
            ws.send_json({"type": "unexpected peer data"})
            with pytest.raises(WebSocketDisconnect) as closed:
                ws.receive_json()
            assert closed.value.code == 4400
        connected, disconnected = connection_events(client)
        assert connected["kind"] == "agent_connected"
        assert disconnected["kind"] == "agent_disconnected"
        assert disconnected["message"] == "Invalid Agent protocol frame"


def test_heartbeat_ack_send_timeout_has_its_own_disconnect_reason(tmp_path, monkeypatch):
    async def unavailable(_):
        await asyncio.Event().wait()

    with TestClient(make_app(tmp_path, ack_timeout=0.05)) as client:
        login(client, "viewer")
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            assert hello(ws)["type"] == "welcome"
            agent = client.app.state.coordinator.agents["lab"]
            monkeypatch.setattr(agent.websocket, "send_json", unavailable)
            ws.send_json({"type": "heartbeat"})
            with pytest.raises(WebSocketDisconnect) as closed:
                ws.receive_json()
            assert closed.value.code == 4400
        assert connection_events(client)[-1]["message"] == "Agent WebSocket operation timed out"


async def test_lifespan_shutdown_records_its_disconnect_reason(tmp_path):
    app = make_app(tmp_path)
    socket = SimpleNamespace(send_json=AsyncMock(), close=AsyncMock())
    async with app.router.lifespan_context(app):
        await app.state.coordinator.attach(Agent("lab", "Lab", True, socket), [], [])

    store = Store(app.state.settings.database_path)
    try:
        disconnected, connected = store.activity(2)
        assert connected["kind"] == "agent_connected"
        assert disconnected["kind"] == "agent_disconnected"
        assert disconnected["message"] == "Server shutdown"
    finally:
        store.close()


def test_failed_welcome_does_not_create_connection_history(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app) as client:
        login(client, "viewer")
        coordinator = app.state.coordinator
        failed_socket = SimpleNamespace(send_json=AsyncMock(side_effect=OSError("socket closed")))
        agent = Agent("lab", "Lab", True, failed_socket)
        with pytest.raises(OSError):
            client.portal.call(coordinator.attach, agent, [], [])
        client.portal.call(coordinator.disconnect, agent)
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            hello(ws)
            assert [event["kind"] for event in connection_events(client)] == ["agent_connected"]
