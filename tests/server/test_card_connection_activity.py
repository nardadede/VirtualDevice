from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from test_server import descriptor, login, make_app
from virtualdevice.server.coordinator import Agent


AGENT_HEADERS = {"Authorization": "Bearer secret"}


def card(state, **changes):
    return {**descriptor(), "simulated": False, "online": state == "ready", "serial_state": state, **changes}


def heartbeat(socket):
    socket.send_json({"type": "heartbeat"})
    assert socket.receive_json()["type"] == "heartbeat_ack"


def hello(socket, *cards):
    socket.send_json({"type": "hello", "protocol": 1, "name": "Lab", "simulated": False, "devices": cards})
    assert socket.receive_json()["type"] == "welcome"
    heartbeat(socket)


def inventory(socket, *cards):
    socket.send_json({"type": "devices", "devices": cards})
    heartbeat(socket)


def history(client):
    events = client.get("/api/activity").json()["events"]
    return [event for event in reversed(events) if event["kind"].startswith(("card_detected", "card_not_detected", "card_serial_"))]


def transitions(client):
    return [(event["kind"], event["message"]) for event in history(client)]


def test_card_history_records_distinct_reports_in_order(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers=AGENT_HEADERS) as agent:
            hello(agent, card("opening"))
            inventory(agent, card("port_busy"))
            inventory(agent, card("port_busy", last_seq=4))
            inventory(agent, card("opening"))
            inventory(agent, card("port_busy"))
            inventory(agent, card("access_denied"))
            inventory(agent, card("serial_error"))
            inventory(agent, card("bootloader", port="caterina://COM4"))
            inventory(agent, card("ready", port="COM4"))
            inventory(agent, card("programming", port="COM4"))
            inventory(agent, card("recovery_required", port="COM4"))
            inventory(agent, card("ready", port="COM4"))
            inventory(agent, card("not_present", port="COM4"))
            inventory(agent)
            inventory(agent, card("ready", port="COM5"))
            assert transitions(client) == [
                ("card_detected", "COM3"),
                ("card_serial_port_busy", "COM3"),
                ("card_serial_access_denied", "COM3"),
                ("card_serial_error", "COM3"),
                ("card_serial_bootloader", "caterina://COM4"),
                ("card_serial_ready", "COM4"),
                ("card_not_detected", "COM4"),
                ("card_detected", "COM5"),
                ("card_serial_ready", "COM5"),
            ]
            assert all(event["actor"] == "Lab" and event["device_id"] == "lab:esp" for event in history(client))


def test_card_history_keeps_last_observation_across_disconnect_and_restart(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers=AGENT_HEADERS) as agent:
            hello(agent, card("ready"))
        first = [("card_detected", "COM3"), ("card_serial_ready", "COM3")]
        assert transitions(client) == first
        with client.websocket_connect("/ws/agent/lab", headers=AGENT_HEADERS) as agent:
            hello(agent, card("ready", stream_id="stream-b"))
            assert transitions(client) == first

    with TestClient(make_app(tmp_path)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers=AGENT_HEADERS) as agent:
            hello(agent, card("ready", stream_id="stream-c"))
            assert transitions(client) == first
            inventory(agent)
            inventory(agent)
            assert transitions(client) == [*first, ("card_not_detected", "COM3")]

    with TestClient(make_app(tmp_path)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers=AGENT_HEADERS) as agent:
            hello(agent)
            assert transitions(client) == [*first, ("card_not_detected", "COM3")]
            inventory(agent, card("ready"))
            assert transitions(client) == [*first, ("card_not_detected", "COM3"), *first]


def test_legacy_agent_only_records_connection_facts_it_provides(tmp_path):
    online = descriptor()
    offline = {**online, "online": False}
    loader = {**offline, "port": "caterina://COM8"}
    with TestClient(make_app(tmp_path)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers=AGENT_HEADERS) as agent:
            hello(agent, offline)
            assert not history(client)
            inventory(agent, online)
            inventory(agent, offline)
            inventory(agent, offline)
            inventory(agent, loader)
            assert transitions(client) == [
                ("card_detected", "COM3"), ("card_serial_ready", "COM3"),
                ("card_serial_unavailable", "COM3"), ("card_serial_bootloader", "caterina://COM8"),
            ]


def test_card_history_does_not_audit_failed_agent_welcome(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app) as client:
        login(client)
        coordinator = app.state.coordinator
        failed_socket = SimpleNamespace(send_json=AsyncMock(side_effect=OSError("socket closed")))
        agent = Agent("lab", "Lab", False, failed_socket)
        with pytest.raises(OSError):
            client.portal.call(coordinator.attach, agent, [card("ready")], [])
        client.portal.call(coordinator.disconnect, agent)
        assert not history(client)
        with client.websocket_connect("/ws/agent/lab", headers=AGENT_HEADERS) as accepted:
            hello(accepted, card("ready"))
            assert transitions(client) == [("card_detected", "COM3"), ("card_serial_ready", "COM3")]


def test_card_history_and_live_events_respect_card_permissions(tmp_path):
    origin = {"Origin": "http://testserver"}
    first = card("ready")
    second = card("ready", id="lab:other", port="COM4")
    with TestClient(make_app(tmp_path)) as client:
        viewer = login(client, "viewer")
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers=AGENT_HEADERS) as agent:
            hello(agent, first, second)
            updated = client.put(f"/api/card-access/{viewer['id']}", json={
                "restricted": True, "grants": [{"device_id": first["id"], "role": "viewer"}],
            })
            assert updated.status_code == 200
            login(client, "viewer")
            with client.websocket_connect("/ws/browser", headers=origin) as browser:
                assert browser.receive_json()["type"] == "snapshot"
                inventory(agent, card("access_denied", id=second["id"], port=second["port"]), card("port_busy"))
                browser.send_json({"type": "ping"})
                activity = []
                while (frame := browser.receive_json())["type"] != "pong":
                    if frame["type"] == "activity":
                        activity.append(frame["event"])
                assert [(event["device_id"], event["kind"]) for event in activity] == [
                    (first["id"], "card_serial_port_busy"),
                ]
                assert {event["device_id"] for event in history(client)} == {first["id"]}
