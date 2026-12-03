"""Regression cases found by tracing proposal requirements through live server paths."""

import asyncio
import contextlib
import threading
import time

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from test_server import acknowledged_request, descriptor, hello, login, make_app


@pytest.mark.parametrize("operation", ["control", "commands", "reset", "firmware"])
@pytest.mark.parametrize("invalidation", ["role", "revoked", "expired"])
def test_queued_operator_request_rechecks_authority_before_contacting_agent(tmp_path, operation, invalidation):
    app = make_app(tmp_path, ack_timeout=0.05)
    with TestClient(app) as client:
        user = login(client)
        token = client.cookies.get("vd_session")
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            hello(ws)
            arguments = {}
            if operation != "control":
                acquired, _ = acknowledged_request(client, ws, "post", "/api/devices/lab:esp/control")
                epoch = acquired.json()["epoch"]
                arguments = {"json": {"epoch": epoch}}
                if operation == "commands":
                    arguments["json"]["text"] = "ping"
                elif operation == "firmware":
                    arguments = {"data": {"epoch": epoch}, "files": {"file": ("image.bin", b"VD-SIM\n{}")}}
            lock = app.state.coordinator.locks["lab:esp"]
            client.portal.call(lock.acquire)
            responses = []
            worker = threading.Thread(target=lambda: responses.append(
                client.post(f"/api/devices/lab:esp/{operation}", **arguments)
            ))
            worker.start()

            async def invalidate_queued_request():
                async with asyncio.timeout(2):
                    while not lock._waiters:
                        await asyncio.sleep(0)
                with app.state.store.db:
                    if invalidation == "role":
                        app.state.store.db.execute("UPDATE users SET role='viewer' WHERE id=?", (user["id"],))
                    elif invalidation == "revoked":
                        app.state.store.revoke(token)
                    else:
                        app.state.store.db.execute("UPDATE sessions SET expires=0 WHERE token=?", (token,))

            try:
                client.portal.call(invalidate_queued_request)
            finally:
                client.portal.call(lock.release)
                worker.join(2)
            assert not worker.is_alive()
            expected = 403 if invalidation == "role" else 401 if operation == "control" else 409
            assert responses[0].status_code == expected
            assert app.state.coordinator.jobs == {}
            ws.send_json({"type": "heartbeat"})
            assert ws.receive_json()["type"] == "heartbeat_ack"


def test_queued_manual_recovery_rechecks_revoked_login_before_contacting_agent(tmp_path):
    app = make_app(tmp_path, ack_timeout=0.05)
    with TestClient(app) as client:
        login(client)
        token = client.cookies.get("vd_session")
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            hello(ws)
            acquired, _ = acknowledged_request(client, ws, "post", "/api/devices/lab:esp/control")
            uploaded = client.post(
                "/api/devices/lab:esp/firmware",
                data={"epoch": acquired.json()["epoch"]},
                files={"file": ("image.bin", b"VD-SIM\n{}")},
            )
            assert uploaded.json()["status"] == "unknown"
            ws.receive_json()
            lock = app.state.coordinator.locks["lab:esp"]
            client.portal.call(lock.acquire)
            responses = []
            worker = threading.Thread(
                target=lambda: responses.append(
                    client.post(
                        f"/api/devices/lab:esp/firmware/{uploaded.json()['id']}/resolve",
                        json={"confirm_hardware_idle": True},
                    )
                )
            )
            worker.start()

            async def wait_for_recovery():
                async with asyncio.timeout(2):
                    while not lock._waiters:
                        await asyncio.sleep(0)

            try:
                client.portal.call(wait_for_recovery)
                client.portal.call(app.state.store.revoke, token)
            finally:
                client.portal.call(lock.release)
                worker.join(2)
            assert not worker.is_alive()
            assert responses[0].status_code == 401
            ws.send_json({"type": "heartbeat"})
            assert ws.receive_json()["type"] == "heartbeat_ack"


def test_non_upload_multipart_cannot_bypass_body_limit(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        response = client.post(
            "/api/auth/login",
            content=b"x" * 65537,
            headers={"Content-Type": "multipart/form-data; boundary=unused"},
        )
        assert response.status_code == 413
        assert client.get("/api/health").status_code == 200


@pytest.mark.parametrize("surface", ["agent", "browser"])
def test_binary_websocket_frame_is_rejected_without_endpoint_exception(tmp_path, surface):
    with TestClient(make_app(tmp_path)) as client:
        login(client)
        path = "/ws/agent/lab" if surface == "agent" else "/ws/browser"
        headers = {"Authorization": "Bearer secret"} if surface == "agent" else {"Origin": "http://testserver"}
        with client.websocket_connect(path, headers=headers) as ws:
            if surface == "agent":
                hello(ws)
            else:
                ws.receive_json()
            ws.send_bytes(b"{}")
            with pytest.raises(WebSocketDisconnect) as failure:
                ws.receive_json()
            assert failure.value.code == 4400
        assert client.get("/api/health").status_code == 200


def test_extreme_integer_telemetry_is_rejected_as_protocol_error(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            hello(ws)
            ws.send_json(
                {
                    "type": "serial",
                    "record": dict(
                        device_id="lab:esp",
                        stream_id="stream-a",
                        seq=1,
                        timestamp="2026-10-11T00:00:00Z",
                        direction="rx",
                        text="invalid numeric sensor output",
                        telemetry={"temperature": 10**400},
                    ),
                }
            )
            with pytest.raises(WebSocketDisconnect) as failure:
                ws.receive_json()
            assert failure.value.code == 4400
        assert client.get("/api/health").status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize("surface", ["agent", "browser"])
async def test_already_closed_socket_does_not_stop_other_lease_expiry(tmp_path, surface):
    from virtualdevice.server.config import Settings
    from virtualdevice.server.coordinator import Agent, Browser, Coordinator
    from virtualdevice.server.store import Store

    attempted = asyncio.Event()

    class AlreadyClosedSocket:
        async def close(self, code):
            attempted.set()
            raise RuntimeError('Cannot call "send" once a close message has been sent.')

    store = Store(str(tmp_path / "maintenance.sqlite"))
    coordinator = Coordinator(Settings(), store)
    if surface == "browser":
        coordinator.browsers.add(Browser(AlreadyClosedSocket(), "revoked-token", asyncio.Queue(maxsize=1)))
    else:
        coordinator.agents["lab"] = Agent("lab", "Lab", True, AlreadyClosedSocket(), seen=0)
        coordinator.agent_info["lab"] = {"online": True}
    maintenance = asyncio.create_task(coordinator.maintenance())
    try:
        await asyncio.wait_for(attempted.wait(), 2)
        user = store.ensure_user("owner@example.test", "Owner", "operator")
        token = store.new_session(user["id"], 60)
        coordinator.devices["lab:esp"] = {
            **descriptor(), "agent_id": "lab", "last_seen": None, "latest_telemetry": {}
        }
        coordinator.leases["lab:esp"] = dict(
            token=token, user_id=user["id"], name=user["name"], epoch=1, expires=time.time() - 1
        )
        await asyncio.sleep(0.6)
        assert coordinator.get("lab:esp")["controller"] is None
        assert not maintenance.done()
    finally:
        maintenance.cancel()
        with contextlib.suppress(asyncio.CancelledError, RuntimeError):
            await maintenance
        store.close()


def test_agent_replay_marker_reaches_live_subscribers_without_changing_records(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            hello(ws)
            with client.websocket_connect("/ws/browser", headers={"Origin": "http://testserver"}) as browser:
                assert browser.receive_json()["type"] == "snapshot"
                browser.send_json({"type": "subscribe", "device_id": "lab:esp"})
                assert browser.receive_json()["type"] == "replay"
                for seq, metadata in [(1, {"replayed": True}), (2, {})]:
                    record = dict(
                        device_id="lab:esp", stream_id="stream-a", seq=seq,
                        timestamp="2026-10-11T00:00:00Z", direction="rx", text="temperature",
                        telemetry={"temperature": 23},
                    )
                    ws.send_json({"type": "serial", "record": record, **metadata})
                    delivered = browser.receive_json()
                    assert delivered == {"type": "serial", "record": record, **metadata}
                replay = client.get("/api/devices/lab:esp/logs").json()
                assert len(replay["records"]) == 2
                assert all("replayed" not in record for record in replay["records"])


def test_agent_replay_marker_requires_boolean_before_storing_record(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            hello(ws)
            ws.send_json({"type": "serial", "replayed": "true", "record": dict(
                device_id="lab:esp", stream_id="stream-a", seq=1,
                timestamp="2026-10-11T00:00:00Z", direction="rx", text="x",
            )})
            # A heartbeat after the malformed serial frame makes the old behavior
            # observable immediately instead of waiting for a connection timeout.
            ws.send_json({"type": "heartbeat"})
            with pytest.raises(WebSocketDisconnect) as failure:
                ws.receive_json()
            assert failure.value.code == 4400
        assert client.get("/api/devices/lab:esp/logs").json()["records"] == []


def test_non_ascii_agent_credential_is_rejected_without_handshake_exception(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        with pytest.raises(WebSocketDisconnect) as failure:
            with client.websocket_connect("/ws/agent/lab", headers={b"Authorization": b"Bearer \xff"}):
                pass
        assert failure.value.code == 4401
        assert client.get("/api/health").status_code == 200


def test_independent_viewer_sessions_receive_the_same_serial_record(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        login(client, "viewer")
        first_cookie = client.cookies.get("vd_session")
        login(client, "viewer")
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as ws:
            hello(ws)
            with (
                client.websocket_connect("/ws/browser", headers={
                    "Origin": "http://testserver", "Cookie": "vd_session=" + first_cookie,
                }) as first,
                client.websocket_connect("/ws/browser", headers={"Origin": "http://testserver"}) as second,
            ):
                for browser in (first, second):
                    assert browser.receive_json()["type"] == "snapshot"
                    browser.send_json({"type": "subscribe", "device_id": "lab:esp"})
                    assert browser.receive_json()["type"] == "replay"
                record = dict(
                    device_id="lab:esp", stream_id="stream-a", seq=1,
                    timestamp="2026-10-11T00:00:00Z", direction="rx", text="temperature",
                    telemetry={"temperature": 23},
                )
                ws.send_json({"type": "serial", "record": record})
                assert first.receive_json() == {"type": "serial", "record": record}
                assert second.receive_json() == {"type": "serial", "record": record}
                assert client.post("/api/devices/lab:esp/control").status_code == 403
