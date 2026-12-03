import asyncio
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from virtualdevice.server.card_access import CardAccessUpdate

from test_server import acknowledged_request, descriptor, hello, login, make_app


FIRST = "/api/devices/lab:esp"
SECOND = "/api/devices/lab:other"
AGENT_HEADERS = {"Authorization": "Bearer secret"}


def account(app, email, role):
    return app.state.store.ensure_user(email, "Test Account", role, "test-password")


def sign_in(client, who):
    response = client.post("/api/auth/login", json={"email": who["email"], "password": "test-password"})
    assert response.status_code == 200
    return response.json()["user"]


def put_policy(client, user, *grants, restricted=True):
    return client.put(
        f"/api/card-access/{user['id']}",
        json={"restricted": restricted, "grants": [{"device_id": d, "role": role} for d, role in grants]},
    )


def use_cookie(client, token):
    client.cookies.set("vd_session", token, domain="testserver.local", path="/")


def test_card_policy_filters_routes_agents_and_activity_and_survives_restart(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app) as client:
        admin = login(client)
        assert admin["can_manage_access"] is True
        admin_cookie = client.cookies.get("vd_session")
        operator = account(app, "operator@example.test", "operator")
        viewer = account(app, "viewer@example.test", "viewer")
        with client.websocket_connect("/ws/agent/lab", headers=AGENT_HEADERS) as agent:
            hello(agent, [descriptor(), {**descriptor(), "id": "lab:other"}])
            app.state.coordinator.audit("command", "lab:esp", "someone", "visible test event")
            app.state.coordinator.audit("command", "lab:other", "someone", "hidden test event")
            assert put_policy(client, operator, ("lab:esp", "viewer")).status_code == 200
            assert put_policy(client, viewer, ("lab:esp", "operator")).status_code == 422
            assert put_policy(client, operator, ("lab:esp", "viewer"), ("lab:missing", "operator")).status_code == 422
            listed = client.get("/api/card-access").json()["users"]
            assert admin["id"] not in {person["id"] for person in listed}
            policy = next(person for person in listed if person["id"] == operator["id"])
            assert policy["restricted"] is True and policy["grants"] == [{"device_id": "lab:esp", "role": "viewer"}]

            assert sign_in(client, operator)["can_manage_access"] is False
            assert client.get("/api/card-access").status_code == 403
            assert put_policy(client, operator, restricted=False).status_code == 403
            devices = client.get("/api/devices").json()["devices"]
            assert [(d["id"], d["access"]) for d in devices] == [("lab:esp", "viewer")]
            assert client.get(FIRST).json()["access"] == "viewer"
            assert client.post(FIRST + "/control").status_code == 403
            for suffix in ("", "/logs", "/firmware", "/experiments", "/experiments/test"):
                assert client.get(SECOND + suffix).status_code == 404
            for suffix, payload in (
                ("/control", {}),
                ("/commands", {"epoch": 1, "text": "ping"}),
                ("/connection-test", {"epoch": 1}),
                ("/reset", {"epoch": 1}),
                ("/firmware", {}),
                ("/firmware/test/resolve", {"confirm_hardware_idle": True}),
                ("/firmware/test/rollback", {"confirm_hardware_idle": True}),
                ("/experiments", {}),
                ("/experiments/test/notes", {"text": "observation"}),
                ("/experiments/test/finish", {}),
            ):
                assert client.post(SECOND + suffix, json=payload).status_code == 404
            assert client.delete(SECOND + "/control").status_code == 404
            (pc,) = client.get("/api/agents").json()["agents"]
            assert pc["device_count"] == pc["registered_device_count"] == 1
            (event,) = client.get("/api/activity?limit=1").json()["events"]
            assert event["message"] == "visible test event"
            assert "hidden test event" not in client.get("/api/activity").text

            use_cookie(client, admin_cookie)
            assert put_policy(client, viewer).status_code == 200
            sign_in(client, viewer)
            assert client.get("/api/devices").json()["devices"] == []
            assert client.get("/api/agents").json()["agents"] == []

    with TestClient(make_app(tmp_path)) as client:
        sign_in(client, operator)
        assert [(d["id"], d["access"]) for d in client.get("/api/devices").json()["devices"]] == [
            ("lab:esp", "viewer")
        ]
        login(client)
        assert put_policy(client, operator, restricted=False).status_code == 200
        sign_in(client, operator)
        assert {d["id"] for d in client.get("/api/devices").json()["devices"]} == {"lab:esp", "lab:other"}


def test_live_policy_change_removes_subscriptions_and_hides_queued_frames(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app) as client:
        admin = login(client)
        operator = account(app, "operator@example.test", "operator")
        with client.websocket_connect("/ws/agent/lab", headers=AGENT_HEADERS) as agent:
            hello(agent, [descriptor(), {**descriptor(), "id": "lab:other"}])
            assert put_policy(client, operator, ("lab:esp", "operator")).status_code == 200
            sign_in(client, operator)
            with client.websocket_connect("/ws/browser", headers={"Origin": "http://testserver"}) as browser:
                snapshot = browser.receive_json()
                assert [(d["id"], d["access"]) for d in snapshot["devices"]] == [("lab:esp", "operator")]
                browser.send_json({"type": "subscribe", "device_id": "lab:esp"})
                assert browser.receive_json()["type"] == "replay"

                async def enqueue_then_revoke():
                    coord = app.state.coordinator
                    (connected,) = coord.browsers
                    connected.queue.put_nowait({"type": "firmware", "job": {"device_id": "lab:esp"}})
                    coord.update_card_policy(
                        operator["id"],
                        CardAccessUpdate(restricted=True, grants=[{"device_id": "lab:other", "role": "viewer"}]),
                        admin,
                    )

                client.portal.call(enqueue_then_revoke)
                update = browser.receive_json()
                assert update["type"] == "snapshot"
                assert update["access_changed"]
                assert [(d["id"], d["access"]) for d in update["devices"]] == [("lab:other", "viewer")]

                browser.send_json({"type": "subscribe", "device_id": "lab:esp"})
                browser.send_json({"type": "ping"})
                assert browser.receive_json()["type"] == "pong"
                browser.send_json({"type": "subscribe", "device_id": "lab:other"})
                assert browser.receive_json()["type"] == "replay"

@pytest.mark.parametrize("operation", ["commands", "firmware"])
def test_reauthorization_blocks_operation_waiting_for_agent_send_lock(tmp_path, operation):
    app = make_app(tmp_path, ack_timeout=0.5)
    with TestClient(app) as client:
        login(client)
        admin_cookie = client.cookies.get("vd_session")
        operator = account(app, "operator@example.test", "operator")
        with client.websocket_connect("/ws/agent/lab", headers=AGENT_HEADERS) as socket:
            hello(socket)
            assert put_policy(client, operator, ("lab:esp", "operator")).status_code == 200
            sign_in(client, operator)
            operator_cookie = client.cookies.get("vd_session")
            lease, _ = acknowledged_request(client, socket, "post", FIRST + "/control")
            coord = app.state.coordinator
            send_lock = coord.agents["lab"].send_lock
            epoch = lease.json()["epoch"]
            arguments = (
                {"json": {"epoch": epoch, "text": "must not send"}} if operation == "commands"
                else {"data": {"epoch": epoch}, "files": {"file": ("image.bin", b"VD-SIM\n{}")}}
            )
            request = client.build_request(
                "POST", FIRST + "/" + operation, headers={"Cookie": f"vd_session={operator_cookie}"}, **arguments,
            )
            client.portal.call(send_lock.acquire)
            with ThreadPoolExecutor(max_workers=1) as pool:
                queued = pool.submit(client.send, request)

                async def await_admission():
                    async with asyncio.timeout(2):
                        while not coord.pending and not queued.done():
                            await asyncio.sleep(0)

                try:
                    client.portal.call(await_admission)
                    assert not queued.done()
                    use_cookie(client, admin_cookie)
                    assert put_policy(client, operator, ("lab:esp", "viewer")).status_code == 200
                finally:
                    client.portal.call(send_lock.release)
                assert queued.result(timeout=3).status_code == 403
                if operation == "firmware":
                    (job,) = client.get(FIRST + "/firmware").json()["jobs"]
                    assert job["status"] == "failed" and coord.flash_locks == {}


def test_revoking_access_releases_lease_and_fences_read_after_in_flight_command(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app) as client:
        login(client)
        admin_cookie = client.cookies.get("vd_session")
        operator = account(app, "operator@example.test", "operator")
        with client.websocket_connect("/ws/agent/lab", headers=AGENT_HEADERS) as agent:
            hello(agent)
            assert put_policy(client, operator, ("lab:esp", "operator")).status_code == 200
            sign_in(client, operator)
            lease, _ = acknowledged_request(client, agent, "post", FIRST + "/control")
            old_epoch = lease.json()["epoch"]
            with ThreadPoolExecutor(max_workers=1) as pool:
                started = pool.submit(
                    client.post, FIRST + "/commands", json={"epoch": old_epoch, "text": "already sent"}
                )
                command = agent.receive_json()
                assert command["type"] == "command"
                use_cookie(client, admin_cookie)
                assert put_policy(client, operator).status_code == 200
                assert client.get(FIRST).json()["controller"] is None
                agent.send_json({
                    "type": "ack", "command_id": command["command_id"], "ok": True, "message": "finished command",
                })
                response = started.result(timeout=3)
                assert response.status_code == 404 and "finished command" not in response.text
                events = client.get("/api/activity").json()["events"]
                assert any(event["kind"] == "command" and event["message"] == "finished command" for event in events)

                takeover = pool.submit(client.post, FIRST + "/control")
                while True:
                    control = agent.receive_json()
                    assert control["type"] == "control" and control["epoch"] > old_epoch
                    if control["active"]:
                        break
                agent.send_json({
                    "type": "ack", "command_id": control["command_id"], "ok": True, "message": "new lease",
                })
                assert takeover.result(timeout=3).json()["epoch"] == control["epoch"]
