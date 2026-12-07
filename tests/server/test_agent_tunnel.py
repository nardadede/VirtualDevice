import asyncio
import json
import signal
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import httpx
import pytest
import uvicorn
from fastapi import FastAPI, Request, WebSocket
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

from virtualdevice.server import agent_tunnel

PUBLIC_HOST = "pilot-reading-lab.trycloudflare.com"
PAIRED_PATH = "/ws/agent/paired-0123456789abcdef01234567"
REDEEM_PATH = "/api/agent-pairings/redeem"
EDGE_HEADERS = {"Host": PUBLIC_HOST, "X-Forwarded-Proto": "https", "CF-Connecting-IP": "203.0.113.42"}


@pytest.fixture
def tunnel_app():
    async def reject_lifespan(_):
        pytest.fail("The secondary listener must not own the main app lifespan")
        yield

    app = FastAPI(lifespan=reject_lifespan)

    @app.post(REDEEM_PATH)
    async def redeem(request: Request):
        return {
            "scheme": request.url.scheme,
            "peer": request.client.host if request.client else None,
            "body": await request.json(),
            "managed": getattr(request.state, "vd_agent_tunnel", False),
        }

    @app.websocket("/ws/agent/{agent_id}")
    async def agent(websocket: WebSocket):
        if websocket.headers.get("Authorization") != "Bearer enrolled":
            await websocket.close(code=4401)
            return
        await websocket.accept()
        await websocket.send_text(websocket.url.scheme)
        await websocket.receive()

    @app.get("/{unrestricted:path}")
    async def unrestricted():
        return {"should_be_public": False}

    return app


@pytest.fixture
def connector(monkeypatch):
    # The subprocess, its pipes and the origin socket are real. Only Cloudflare's
    # network registration is replaced with deterministic output from a child.
    launch = asyncio.create_subprocess_exec
    details = {"children": [], "before_launch": None}
    details["script"] = f"""
import sys, time
print('2026-11-28T10:08:09Z INF | https://{PUBLIC_HOST} |', flush=True)
print('2026-11-28T10:08:09Z INF Registered tunnel connection connIndex=0', flush=True)
time.sleep(60)
"""

    async def launch_fake(executable, *args, **kwargs):
        assert executable == sys.executable
        assert args[:2] == ("tunnel", "--url")
        assert args[2].startswith("http://127.0.0.1:")
        assert Path(args[args.index("--config") + 1]).read_text().strip() == "{}"
        assert "--no-autoupdate" in args
        assert "TUNNEL_TOKEN" not in kwargs["env"]
        assert "VD_ADMIN_PASSWORD" not in kwargs["env"]
        details["origin"] = args[2]
        if details["before_launch"] is not None:
            await details["before_launch"].wait()
        child = await launch(executable, "-u", "-c", details["script"], **kwargs)
        details["children"].append(child)
        return child

    monkeypatch.setenv("TUNNEL_TOKEN", "other-tunnel")
    monkeypatch.setenv("VD_ADMIN_PASSWORD", "test-admin-secret")
    monkeypatch.setattr(agent_tunnel.asyncio, "create_subprocess_exec", launch_fake)
    return details


async def wait_for_state(tunnel, expected):
    async with asyncio.timeout(5):
        while (status := tunnel.status())["state"] != expected:
            await asyncio.sleep(0.01)
    return status


async def test_unavailable_tunnel_has_no_public_target(tunnel_app):
    tunnel = agent_tunnel.AgentTunnel(tunnel_app, None)
    assert tunnel.status() == {
        "available": False, "state": "stopped", "url": None, "expires_at": None, "message": None,
    }
    with pytest.raises(agent_tunnel.AgentTunnelUnavailable):
        await tunnel.start(1)
    assert await tunnel.stop() == tunnel.status()


async def test_tunnel_routes_only_pairing_and_paired_websocket(tunnel_app, connector):
    tunnel = agent_tunnel.AgentTunnel(tunnel_app, sys.executable)
    try:
        assert (await tunnel.start(1))["state"] == "starting"
        with pytest.raises(agent_tunnel.AgentTunnelAlreadyActive):
            await tunnel.start(1)
        status = await wait_for_state(tunnel, "running")
        assert status["url"] == f"https://{PUBLIC_HOST}"
        expires_at = datetime.fromisoformat(status["expires_at"])
        assert expires_at.utcoffset().total_seconds() == 0
        assert 55 < (expires_at - datetime.now(timezone.utc)).total_seconds() <= 60
        with pytest.raises(agent_tunnel.AgentTunnelAlreadyActive):
            await tunnel.start(1)

        async with httpx.AsyncClient(base_url=connector["origin"], trust_env=False) as client:
            body = {"code": "test-code", "name": "Agent"}
            response = await client.post(REDEEM_PATH, headers=EDGE_HEADERS, json=body)
            assert response.status_code == 200
            assert response.json() == {"scheme": "https", "peer": "203.0.113.42", "body": body, "managed": True}
            for method, path, headers in (
                ("GET", "/", EDGE_HEADERS),
                ("GET", "/api/agent-installer", EDGE_HEADERS),
                ("GET", "/api/agents", EDGE_HEADERS),
                ("GET", REDEEM_PATH, EDGE_HEADERS),
                ("POST", "/api/agent-pairings", EDGE_HEADERS),
                ("POST", REDEEM_PATH + "/", EDGE_HEADERS),
                ("POST", "/api/agent-pairings/%72edeem", EDGE_HEADERS),
                ("POST", REDEEM_PATH, {**EDGE_HEADERS, "X-Forwarded-Proto": "http"}),
                ("POST", REDEEM_PATH, {**EDGE_HEADERS, "Host": "localhost"}),
            ):
                assert (await client.request(method, path, headers=headers)).status_code == 404

        # websockets derives Host from the URI while the explicit host/port
        # connection options send that handshake to the real loopback listener.
        _, port = connector["origin"].rsplit(":", 1)
        options = {"host": "127.0.0.1", "port": int(port), "proxy": None}
        headers = {"X-Forwarded-Proto": "https", "Authorization": "Bearer enrolled"}
        for path, auth, status_code in (
            ("/ws/browser", headers, 404),
            ("/ws/agent/static", headers, 404),
            (PAIRED_PATH, {"X-Forwarded-Proto": "https"}, 403),
        ):
            with pytest.raises(InvalidStatus) as denied:
                async with connect(f"ws://{PUBLIC_HOST}{path}", additional_headers=auth, **options):
                    pytest.fail("The listener upgraded a disallowed WebSocket")
            assert denied.value.response.status_code == status_code
        async with connect(f"ws://{PUBLIC_HOST}{PAIRED_PATH}", additional_headers=headers, **options) as ws:
            assert await ws.recv() == "wss"
            assert (await tunnel.stop())["state"] == "stopped"
            await asyncio.wait_for(ws.wait_closed(), timeout=2)
    finally:
        await tunnel.stop()
    assert len(connector["children"]) == 1
    assert connector["children"][0].returncode is not None
    with pytest.raises(OSError):
        await asyncio.open_connection("127.0.0.1", int(port))


async def test_shared_tunnel_serves_one_agent_card_to_two_browser_accounts(tmp_path, connector):
    from test_server import descriptor
    from virtualdevice.server.app import create_app
    from virtualdevice.server.companies import create_company_site
    from virtualdevice.server.config import Settings

    password = "test-password-strong"
    admin_email, viewer_email = "admin@example.test", "viewer@example.test"
    site = f"https://{PUBLIC_HOST}"
    prefix = "/s/yerel"
    (tmp_path / "index.html").write_text("<title>VirtualDevice</title>", encoding="utf-8")
    app = create_company_site(Settings(
        database_path=str(tmp_path / "panel.sqlite3"), frontend_dir=str(tmp_path),
        admin_email=admin_email, admin_password=password, cloudflared_executable=sys.executable,
    ), create_app)

    async def receive_type(socket, frame_type):
        async with asyncio.timeout(4):
            while True:
                frame = json.loads(await socket.recv())
                if frame["type"] == frame_type:
                    return frame

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8000"
        ) as admin:
            assert (await admin.post(prefix + "/api/auth/login", json={"email": admin_email, "password": password})).is_success
            tunnel_path = prefix + "/api/settings/tunnel"
            assert (await admin.post(tunnel_path, json={"duration_minutes": 10 ** 20})).status_code == 422
            started = await admin.post(tunnel_path, json={"duration_minutes": None, "share_panel": True})
            assert started.status_code == 202
            async with asyncio.timeout(5):
                while True:
                    status = (await admin.get(tunnel_path)).json()
                    if status["state"] == "running":
                        break
                    await asyncio.sleep(0.01)
            assert status["panel_url"] == status["url"] == site + prefix
            assert status["expires_at"] is None
            assert (await admin.patch(tunnel_path, json={"duration_minutes": 5})).status_code == 409
            code = (await admin.post(prefix + "/api/agent-pairings")).json()["code"]
            invited = await admin.post(prefix + "/api/members",
                                       json={"name": "Viewer", "email": viewer_email, "role": "viewer"})
            assert invited.status_code == 201
            link = invited.json()["invitation_url"]
            assert link.startswith(site + prefix + "/#uye-daveti=")
            invitation_code = link.split("=", 1)[1]

        async with httpx.AsyncClient(base_url=connector["origin"], headers=EDGE_HEADERS, trust_env=False) as edge:
            assert (await edge.get("/api/meta")).json()["company_directory"] is True
            assert (await edge.get(prefix + "/")).text == "<title>VirtualDevice</title>"
            assert (await edge.get(prefix + "/api/devices")).status_code == 401
            foreign = await edge.post(prefix + "/api/auth/login", headers={"Origin": "https://other.example"},
                                      json={"email": admin_email, "password": password})
            assert foreign.status_code == 403
            paired = await edge.post(prefix + REDEEM_PATH, json={"code": code, "name": "Remote computer"})
            assert paired.status_code == 201
            agent_id, token = paired.json()["agent_id"], paired.json()["token"]

            login = await edge.post(prefix + "/api/auth/login", headers={"Origin": site},
                                    json={"email": admin_email, "password": password})
            register = await edge.post(prefix + "/api/auth/activate", headers={"Origin": site},
                                       json={"token": invitation_code, "password": "viewer-password"})
            assert login.status_code == 200
            assert register.status_code == 200
            viewer = register.json()["user"]
            assert viewer["role"] == "viewer"
            cookies = []
            for response in (login, register):
                assert "secure" in response.headers["set-cookie"].lower()
                cookies.append(f'vd_session_yerel={response.cookies["vd_session_yerel"]}')
            assert cookies[0] != cookies[1]
            admin_headers = {"Cookie": cookies[0], "Origin": site}
            viewer_headers = {"Cookie": cookies[1], "Origin": site}
            heartbeat_path = prefix + "/api/settings/heartbeat"
            pairing_path = f"{prefix}/api/agents/{agent_id}/pairing"
            heartbeat = {"interval_seconds": 5, "timeout_seconds": 30}
            for method, path, body in (
                ("GET", heartbeat_path, None),
                ("PUT", heartbeat_path, heartbeat),
                ("DELETE", pairing_path, None),
                ("POST", pairing_path + "/emergency-revoke", None),
            ):
                anonymous = await edge.request(method, path, headers={"Origin": site}, json=body)
                assert anonymous.status_code == 401, (method, path, anonymous.text)
                denied = await edge.request(method, path, headers=viewer_headers, json=body)
                assert denied.status_code == 403, (method, path, denied.text)

            assert (await edge.put(heartbeat_path, headers=admin_headers, json=heartbeat)).json() == heartbeat
            assert (await edge.get(heartbeat_path, headers=admin_headers)).json() == heartbeat
            tunnel_path = prefix + "/api/settings/tunnel"
            remote_status = (await edge.get(tunnel_path, headers=admin_headers)).json()
            assert remote_status["available"] is False and remote_status["url"] is None
            for method in ("POST", "PATCH", "DELETE"):
                response = await edge.request(method, tunnel_path, headers=admin_headers, json={"duration_minutes": 5})
                assert response.status_code == 404

            _, port = connector["origin"].rsplit(":", 1)
            options = {"host": "127.0.0.1", "port": int(port), "proxy": None}
            proto = {"X-Forwarded-Proto": "https"}
            agent_headers = {**proto, "Authorization": f"Bearer {token}"}
            board = {**descriptor(), "id": f"{agent_id}:card"}
            async with (
                connect(f"ws://{PUBLIC_HOST}{prefix}/ws/agent/{agent_id}", additional_headers=agent_headers, **options) as agent,
                connect(f"ws://{PUBLIC_HOST}{prefix}/ws/browser", origin=site,
                        additional_headers={**proto, "Cookie": cookies[0]}, **options) as browser_one,
                connect(f"ws://{PUBLIC_HOST}{prefix}/ws/browser", origin=site,
                        additional_headers={**proto, "Cookie": cookies[1]}, **options) as browser_two,
            ):
                await agent.send(json.dumps(dict(type="hello", protocol=1, name="Remote computer", simulated=True,
                                                 devices=[board], jobs=[])))
                await receive_type(agent, "welcome")
                hidden = await edge.get(prefix + "/api/devices", headers={"Cookie": cookies[1]})
                assert hidden.json() == {"restricted": True, "devices": []}
                grant = await edge.put(f'{prefix}/api/card-access/{viewer["id"]}',
                                       headers={"Cookie": cookies[0], "Origin": site},
                                       json={"restricted": True, "grants": [{"device_id": board["id"], "role": "viewer"}]})
                assert grant.status_code == 200
                for cookie in cookies:
                    devices = await edge.get(prefix + "/api/devices", headers={"Cookie": cookie})
                    assert [row["id"] for row in devices.json()["devices"]] == [board["id"]]
                control = await edge.post(f'{prefix}/api/devices/{quote(board["id"], safe="")}/control',
                                          headers={"Cookie": cookies[1], "Origin": site})
                assert control.status_code == 403
                for browser in (browser_one, browser_two):
                    await browser.send(json.dumps(dict(type="subscribe", device_id=board["id"], after=0)))
                    await receive_type(browser, "replay")
                record = dict(device_id=board["id"], stream_id=board["stream_id"], seq=1,
                              timestamp=datetime.now(timezone.utc).isoformat(), direction="rx", text="pong")
                await agent.send(json.dumps(dict(type="serial", record=record)))
                for browser in (browser_one, browser_two):
                    assert (await receive_type(browser, "serial"))["record"]["text"] == "pong"

            removed = await edge.delete(pairing_path, headers=admin_headers)
            assert removed.status_code == 204
            code = (await edge.post(prefix + "/api/agent-pairings", headers=admin_headers)).json()["code"]
            spare = await edge.post(prefix + REDEEM_PATH, json={"code": code, "name": "Spare computer"})
            assert spare.status_code == 201
            emergency_path = f'{prefix}/api/agents/{spare.json()["agent_id"]}/pairing/emergency-revoke'
            assert (await edge.post(emergency_path, headers=admin_headers)).status_code == 204
            pairings = (await edge.get(prefix + "/api/agents", headers=admin_headers)).json()["agents"]
            assert {row["id"] for row in pairings if row["revoked"]} == {agent_id, spare.json()["agent_id"]}


async def test_tunnel_expires_and_closes_its_listener(tunnel_app, connector):
    tunnel = agent_tunnel.AgentTunnel(tunnel_app, sys.executable)
    try:
        await tunnel.start(0.01)
        await wait_for_state(tunnel, "running")
        status = await wait_for_state(tunnel, "stopped")
        assert status["url"] is None and status["expires_at"] is None
        with pytest.raises(OSError):
            await asyncio.open_connection("127.0.0.1", int(connector["origin"].rsplit(":", 1)[1]))
    finally:
        await tunnel.stop()
    assert connector["children"][0].returncode is not None


async def test_unlimited_tunnel_forwards_without_a_deadline_until_stopped(tunnel_app, connector):
    tunnel = agent_tunnel.AgentTunnel(tunnel_app, sys.executable)
    try:
        await tunnel.start(None, share_panel=True)
        status = await wait_for_state(tunnel, "running")
        assert status["expires_at"] is None
        assert status["url"] == status["panel_url"] == f"https://{PUBLIC_HOST}"
        with pytest.raises(agent_tunnel.AgentTunnelNotRunning):
            await tunnel.extend(5)
        async with httpx.AsyncClient(base_url=connector["origin"], trust_env=False) as client:
            response = await client.post(REDEEM_PATH, headers=EDGE_HEADERS, json={})
            assert response.status_code == 200
            assert response.json()["managed"] is True
            assert (await client.get("/", headers=EDGE_HEADERS)).status_code == 200
            assert (await client.get("/private", headers=EDGE_HEADERS)).status_code == 404
    finally:
        assert (await tunnel.stop())["state"] == "stopped"
    assert connector["children"][0].returncode is not None
    with pytest.raises(OSError):
        await asyncio.open_connection("127.0.0.1", int(connector["origin"].rsplit(":", 1)[1]))


async def test_stopping_during_subprocess_launch_reaps_the_spawned_child(tunnel_app, connector):
    connector["before_launch"] = asyncio.Event()
    tunnel = agent_tunnel.AgentTunnel(tunnel_app, sys.executable)
    try:
        await tunnel.start(1)
        async with asyncio.timeout(5):
            while "origin" not in connector:
                await asyncio.sleep(0.01)
        stop = asyncio.create_task(tunnel.stop())
        await asyncio.sleep(0)
        with pytest.raises(agent_tunnel.AgentTunnelAlreadyActive):
            await tunnel.start(1)
        stop.cancel()
        with pytest.raises(asyncio.CancelledError):
            await stop
        connector["before_launch"].set()
        await wait_for_state(tunnel, "stopped")
        assert connector["children"][0].returncode is not None
    finally:
        connector["before_launch"].set()
        await tunnel.stop()


async def test_tunnel_waits_for_edge_registration_before_forwarding(tmp_path, tunnel_app, connector):
    register = tmp_path / "edge-ready"
    connector["script"] = f"""
import time
from pathlib import Path
print('x' * 65000 + ' | https://other.trycloudflare.com |', flush=True)
print('INF | https://{PUBLIC_HOST} |', flush=True)
while not Path({str(register)!r}).is_file():
    time.sleep(0.02)
print('INF Registered tunnel connection connIndex=0', flush=True)
time.sleep(60)
"""
    tunnel = agent_tunnel.AgentTunnel(tunnel_app, sys.executable)
    try:
        await tunnel.start(1)
        async with asyncio.timeout(5):
            while not connector["children"]:
                await asyncio.sleep(0.01)
        async with httpx.AsyncClient(base_url=connector["origin"], trust_env=False) as client:
            response = await client.post(REDEEM_PATH, headers=EDGE_HEADERS, json={})
            assert response.status_code == 404
        assert tunnel.status()["state"] == "starting" and tunnel.status()["url"] is None
        register.touch()
        assert (await wait_for_state(tunnel, "running"))["url"] == f"https://{PUBLIC_HOST}"
    finally:
        await tunnel.stop()


async def test_extension_preserves_the_url_and_replaces_the_expiry(tunnel_app, connector):
    tunnel = agent_tunnel.AgentTunnel(tunnel_app, sys.executable)
    with pytest.raises(agent_tunnel.AgentTunnelNotRunning):
        await tunnel.extend(5)
    try:
        await tunnel.start(0.01)
        initial = await wait_for_state(tunnel, "running")
        extended = await tunnel.extend(180)
        assert extended["url"] == initial["url"]
        assert (
            datetime.fromisoformat(extended["expires_at"]) - datetime.fromisoformat(initial["expires_at"])
        ).total_seconds() == pytest.approx(10800, abs=0.02)
        with pytest.raises(agent_tunnel.AgentTunnelDurationExceeded):
            await tunnel.extend(10 ** 400)
        await asyncio.sleep(0.7)
        assert tunnel.status() == extended
        assert len(connector["children"]) == 1
    finally:
        await tunnel.stop()


async def test_main_server_shutdown_stops_the_active_connector(tmp_path, connector):
    from virtualdevice.server.app import create_app
    from virtualdevice.server.config import Settings

    app = create_app(Settings(database_path=str(tmp_path / "server.sqlite"), cloudflared_executable=sys.executable))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_config=None))
    task = asyncio.create_task(server.serve())
    try:
        async with asyncio.timeout(5):
            while not server.started:
                await asyncio.sleep(0.01)
        original_handler = signal.getsignal(signal.SIGINT)
        manager = app.state.agent_tunnel
        await manager.start(1)
        await wait_for_state(manager, "running")
        assert signal.getsignal(signal.SIGINT) == original_handler
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, timeout=5)
    assert manager.status()["state"] == "stopped"
    assert connector["children"][0].returncode is not None
    with pytest.raises(OSError):
        await asyncio.open_connection("127.0.0.1", int(connector["origin"].rsplit(":", 1)[1]))


@pytest.mark.parametrize("untrusted", [
    "https://pilot.trycloudflare.com.attacker.example",
    "https://pilot.trycloudflare.com:443",
    "https://pilot.trycloudflare.com/path",
    "https://pilot.trycloudflare.com@attacker.example",
    "http://pilot.trycloudflare.com",
    "https://-pilot.trycloudflare.com",
])
async def test_tunnel_never_publishes_invalid_connector_urls(tunnel_app, connector, untrusted):
    connector["script"] = f"""
print('INF | {untrusted} |', flush=True)
print('INF Registered tunnel connection connIndex=0', flush=True)
print('internal-credential', flush=True)
"""
    tunnel = agent_tunnel.AgentTunnel(tunnel_app, sys.executable)
    try:
        await tunnel.start(1)
        status = await wait_for_state(tunnel, "error")
        assert status["url"] is None and status["expires_at"] is None
        assert untrusted not in status["message"] and "internal-credential" not in status["message"]
    finally:
        await tunnel.stop()
