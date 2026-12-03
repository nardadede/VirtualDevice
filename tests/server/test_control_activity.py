from fastapi.testclient import TestClient

from test_server import acknowledged_request, descriptor, hello, login, make_app
from virtualdevice.server.config import Settings
from virtualdevice.server.coordinator import Agent, Coordinator
from virtualdevice.server.store import Store


def test_control_history_records_session_changes_without_repeating_renewals(tmp_path):
    control = "/api/devices/lab:esp/control"
    with TestClient(make_app(tmp_path)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            hello(ws)
            epochs = []
            for _ in range(3):
                response, frame = acknowledged_request(client, ws, "post", control)
                assert response.status_code == 200
                assert frame["active"] and frame["epoch"] == response.json()["epoch"]
                epochs.append(frame["epoch"])
            assert epochs[0] < epochs[1] < epochs[2]
            released, _ = acknowledged_request(client, ws, "delete", control)
            assert released.status_code == 200
            login(client)
            acquired, _ = acknowledged_request(client, ws, "post", control)
            assert acquired.status_code == 200

            events = client.get("/api/activity").json()["events"]
            assert [
                e["kind"] for e in reversed(events)
                if e["device_id"] == "lab:esp" and e["kind"].startswith("control_")
            ] == [
                "control_acquired", "control_released", "control_acquired",
            ]


async def test_reacquiring_expired_control_in_same_session_records_a_fresh_acquisition(tmp_path):
    store = Store(str(tmp_path / "expired.sqlite"))
    try:
        user = store.ensure_user("operator@example.test", "Operator", "operator")
        token = store.new_session(user["id"], 60)
        coord = Coordinator(Settings(), store)

        class Socket:
            async def send_json(self, frame):
                if "command_id" in frame:
                    coord.ack(agent, {"command_id": frame["command_id"], "ok": True})

        agent = Agent("lab", "Lab", True, Socket())
        await coord.attach(agent, [descriptor()], [])
        await coord.control("lab:esp", token, user)
        await coord.control("lab:esp", token, user)
        coord.leases["lab:esp"]["expires"] = 0
        await coord.control("lab:esp", token, user)
        events = [e for e in store.activity(100) if e["kind"] == "control_acquired"]
        assert len(events) == 2
    finally:
        store.close()
