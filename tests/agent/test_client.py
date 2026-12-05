import asyncio
import base64
import hashlib
import json
import socket
import time
from http import HTTPStatus

import pytest
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosedError

from virtualdevice.agent import client as agent_transport
from virtualdevice.agent.client import AgentClient, AgentConnectionRejected
from virtualdevice.agent.config import AgentConfig
from virtualdevice.agent.runtime import Agent
from virtualdevice.agent.journal import FlashJournal


@pytest.mark.asyncio
@pytest.mark.parametrize("reject_at_handshake", [False, True])
async def test_desktop_agent_stops_after_pairing_rejection(tmp_path, caplog, reject_at_handshake):
    attempts = 0
    private_reason = "private-network-response"

    def process_request(socket, request):
        nonlocal attempts
        attempts += 1
        if reject_at_handshake:
            return socket.respond(HTTPStatus.FORBIDDEN, private_reason)

    async def coordinator(socket):
        await socket.recv()
        await socket.send(json.dumps({"type": "welcome", "connection_id": "active", "resume": {}}))
        await socket.close(code=4401, reason=private_reason)

    async with serve(coordinator, "127.0.0.1", 0, process_request=process_request) as server:
        port = server.sockets[0].getsockname()[1]
        agent = Agent(AgentConfig(server=f"ws://127.0.0.1:{port}", agent_id="paired-lab",
                                  name="Lab", token="key", state_dir=tmp_path))
        with pytest.raises(AgentConnectionRejected):
            await asyncio.wait_for(AgentClient(agent, stop_on_rejection=True).run(), 3)
        assert attempts == 1
        assert not agent.running and agent.connection_id is None
    assert ("http_status=403" if reject_at_handshake else "close_code=4401") in caplog.text
    assert private_reason not in caplog.text


async def test_dns_failure_logs_error_number_and_sets_retry_status(tmp_path, caplog, monkeypatch):
    attempted, stop = asyncio.Event(), asyncio.Event()

    def fail_lookup(*args, **kwargs):
        attempted.set()
        raise socket.gaierror(11001, "private-dns-details")

    monkeypatch.setattr(agent_transport, "connect", fail_lookup)
    agent = Agent(AgentConfig(server="ws://127.0.0.1:8000", agent_id="lab", name="Lab",
                              token="secret-token", state_dir=tmp_path))
    client = AgentClient(agent)
    task = asyncio.create_task(client.run(stop))
    try:
        await asyncio.wait_for(attempted.wait(), 3)
    finally:
        stop.set()
        await asyncio.wait_for(task, 3)
    assert "dns_lookup_failed errno=11001" in caplog.text
    assert "DNS" in client.reconnect_status
    assert "private-dns-details" not in caplog.text and "secret-token" not in caplog.text


@pytest.mark.parametrize("failure", ["http", "heartbeat", "normal_close", "abnormal_close"])
async def test_transient_connection_failure_logs_distinct_diagnostics(tmp_path, caplog, failure):
    stop = asyncio.Event()
    closed_codes = []
    diagnostic = {
        "http": "http_status=503",
        "heartbeat": "heartbeat_timeout",
        "normal_close": "close_code=1000",
        "abnormal_close": "close_code=1011",
    }[failure]

    def process_request(ws, request):
        if failure == "http":
            return ws.respond(HTTPStatus.SERVICE_UNAVAILABLE, "private-response-body")

    async def coordinator(ws):
        await ws.recv()
        await ws.send('{"type":"welcome","connection_id":"active","resume":{}}')
        if failure in {"normal_close", "abnormal_close"}:
            await ws.close(code=1000 if failure == "normal_close" else 1011, reason="private-close-text")
        else:
            await ws.wait_closed()
            closed_codes.append(ws.close_code)

    async with serve(coordinator, "127.0.0.1", 0, process_request=process_request) as server:
        port = server.sockets[0].getsockname()[1]
        agent = Agent(AgentConfig(server=f"ws://127.0.0.1:{port}", agent_id="lab", name="Lab",
                                  token="secret-token", state_dir=tmp_path))
        client = AgentClient(agent, heartbeat_interval=0.03, heartbeat_timeout=0.09, stop_on_rejection=True)
        task = asyncio.create_task(client.run(stop))
        try:
            async with asyncio.timeout(2):
                while diagnostic not in caplog.text:
                    await asyncio.sleep(0.01)
            assert not task.done()
            assert client.reconnect_status
        finally:
            stop.set()
            await asyncio.wait_for(task, 3)
    assert "private-response-body" not in caplog.text and "private-close-text" not in caplog.text
    if failure == "heartbeat":
        assert closed_codes == [4410]


async def test_heartbeat_ack_reschedules_a_pending_slow_heartbeat(tmp_path):
    stop = asyncio.Event()
    capability = asyncio.get_running_loop().create_future()
    welcome_policy = asyncio.get_running_loop().create_future()
    heartbeat = asyncio.Event()

    async def coordinator(ws):
        hello = json.loads(await ws.recv())
        capability.set_result(hello.get("heartbeat_settings_supported"))
        await ws.send(json.dumps({"type": "welcome", "connection_id": "active", "resume": {},
                                  "heartbeat": {"interval_seconds": 30, "timeout_seconds": 90}}))
        # The inventory snapshot precedes the heartbeat task. Give the task time
        # to start its original 30-second wait before advertising the update.
        await ws.recv()
        welcome_policy.set_result((client.heartbeat_interval, client.heartbeat_timeout))
        await asyncio.sleep(0.05)
        await ws.send(json.dumps({"type": "heartbeat_ack", "connection_id": "active",
                                  "heartbeat": {"interval_seconds": 5, "timeout_seconds": 30}}))
        async for raw in ws:
            if json.loads(raw)["type"] == "heartbeat":
                heartbeat.set()

    async with serve(coordinator, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        agent = Agent(AgentConfig(server=f"ws://127.0.0.1:{port}", agent_id="lab", name="Lab",
                                  token="test-key", state_dir=tmp_path))
        client = AgentClient(agent)
        task = asyncio.create_task(client.run(stop))
        try:
            assert await asyncio.wait_for(capability, 2) is True
            assert await asyncio.wait_for(welcome_policy, 2) == (30, 90)
            await asyncio.wait_for(heartbeat.wait(), 7)
            assert (client.heartbeat_interval, client.heartbeat_timeout) == (5, 30)
        finally:
            stop.set()
            await asyncio.wait_for(task, 3)


async def test_reconnecting_to_legacy_server_restores_local_heartbeat_policy(tmp_path):
    stop = asyncio.Event()
    legacy_heartbeat = asyncio.Event()
    connections = 0

    async def coordinator(ws):
        nonlocal connections
        connections += 1
        await ws.recv()
        welcome = {"type": "welcome", "connection_id": str(connections), "resume": {}}
        if connections == 1:
            welcome["heartbeat"] = {"interval_seconds": 20, "timeout_seconds": 60}
            await ws.send(json.dumps(welcome))
            await ws.recv()
            await ws.close()
            return
        await ws.send(json.dumps(welcome))
        async for raw in ws:
            if json.loads(raw)["type"] == "heartbeat":
                legacy_heartbeat.set()

    async with serve(coordinator, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        agent = Agent(AgentConfig(server=f"ws://127.0.0.1:{port}", agent_id="lab", name="Lab",
                                  token="test-key", state_dir=tmp_path))
        client = AgentClient(agent, heartbeat_interval=0.02, heartbeat_timeout=1)
        task = asyncio.create_task(client.run(stop))
        try:
            await asyncio.wait_for(legacy_heartbeat.wait(), 5)
            assert (client.heartbeat_interval, client.heartbeat_timeout) == (0.02, 1)
        finally:
            stop.set()
            await asyncio.wait_for(task, 3)


@pytest.mark.asyncio
async def test_real_websocket_handshake_replay_controls_and_heartbeat(tmp_path):
    received = []
    complete = asyncio.Event()
    stop = asyncio.Event()

    async def coordinator(ws):
        assert ws.request.headers["Authorization"] == "Bearer test-key"
        hello = json.loads(await ws.recv())
        assert hello["type"] == "hello" and len(hello["devices"]) == 2
        device_id = hello["devices"][0]["id"]
        await ws.send(json.dumps({"type": "welcome", "connection_id": "session-1", "resume": {device_id: {"stream_id": "old", "after": 0}}}))
        common = {"connection_id": "session-1", "device_id": device_id, "epoch": 1, "expires_at_ms": int(time.time() * 1000) + 10000}
        await ws.send(json.dumps({"type": "control", "command_id": "lease", "active": True, **common}))
        await ws.send(json.dumps({"type": "command", "command_id": "ping", "text": "ping", "line_ending": "lf", **common}))
        async for raw in ws:
            message = json.loads(raw)
            received.append(message)
            if message["type"] == "heartbeat":
                await ws.send('{"type":"heartbeat_ack"}')
            if any(m.get("command_id") == "ping" and m.get("ok") for m in received) and any(m["type"] == "heartbeat" for m in received):
                complete.set()

    async with serve(coordinator, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        agent = Agent(AgentConfig(server=f"ws://127.0.0.1:{port}", agent_id="test", name="Test", token="test-key", simulate=True, state_dir=tmp_path))
        client = AgentClient(agent, heartbeat_interval=0.1, heartbeat_timeout=1)
        task = asyncio.create_task(client.run(stop))
        try:
            await asyncio.wait_for(complete.wait(), 5)
        finally:
            stop.set()
            await asyncio.wait_for(task, 5)
    assert any(m["type"] == "gap" for m in received)
    assert any(m["type"] == "serial" for m in received)
    assert agent.connection_id is None


@pytest.mark.asyncio
async def test_disconnected_reader_keeps_buffering_and_queue_is_bounded(tmp_path):
    agent = Agent(AgentConfig(server="ws://127.0.0.1:8000", agent_id="test", name="Test", token="test-key", simulate=True, state_dir=tmp_path, buffer_capacity=3, queue_capacity=2))
    await agent.start()
    try:
        agent.connected("connection")
        device = agent.devices["test:sim-esp32"]
        for _ in range(5):
            agent.record(device, "rx", "test")
        assert agent.events.qsize() == 2 and agent.congested.is_set()
        agent.disconnected()
        before = device.buffer.last_seq
        await asyncio.sleep(0.8)
        assert device.buffer.last_seq > before
        assert len(device.buffer.records) <= 3
    finally:
        await agent.stop()


@pytest.mark.asyncio
async def test_flash_continues_across_actual_network_reconnect(tmp_path):
    reconnect_hello = asyncio.Future()
    stop = asyncio.Event()
    connections = 0
    data = b'VD-SIM\n{"name":"Reconnected","version":"3"}'

    async def coordinator(ws):
        nonlocal connections
        connections += 1
        hello = json.loads(await ws.recv())
        device_id = hello["devices"][0]["id"]
        connection_id = f"connection-{connections}"
        await ws.send(json.dumps({"type": "welcome", "connection_id": connection_id, "resume": {}}))
        if connections == 1:
            common = {"connection_id": connection_id, "device_id": device_id, "epoch": 1, "expires_at_ms": int(time.time() * 1000) + 10000}
            await ws.send(json.dumps({"type": "control", "command_id": "lease", "active": True, **common}))
            await ws.send(json.dumps({"type": "flash", "command_id": "flash", "job_id": "network-job", "filename": "network.bin", "sha256": hashlib.sha256(data).hexdigest(), "content_b64": base64.b64encode(data).decode(), **common}))
            async for raw in ws:
                message = json.loads(raw)
                if message.get("command_id") == "flash":
                    assert message["ok"]
                    await ws.close()
                    return
        else:
            if not reconnect_hello.done():
                reconnect_hello.set_result(hello)
            async for raw in ws:
                message = json.loads(raw)
                if message["type"] == "heartbeat":
                    await ws.send('{"type":"heartbeat_ack"}')

    async with serve(coordinator, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        agent = Agent(AgentConfig(server=f"ws://127.0.0.1:{port}", agent_id="lab", name="Lab", token="key", simulate=True, state_dir=tmp_path))
        task = asyncio.create_task(AgentClient(agent, heartbeat_interval=0.1, heartbeat_timeout=2).run(stop))
        try:
            hello = await asyncio.wait_for(reconnect_hello, 5)
            assert hello["jobs"][0]["job_id"] == "network-job"
            assert hello["jobs"][0]["status"] in ("running", "succeeded")
            assert not agent.devices["lab:sim-esp32"].active
        finally:
            stop.set()
            await asyncio.wait_for(task, 5)
        assert agent.devices["lab:sim-esp32"].adapter.version == "3"


@pytest.mark.asyncio
async def test_socket_close_invalidates_control_while_command_waits_for_serial_lock(tmp_path):
    closed = asyncio.Event()
    stop = asyncio.Event()
    agent = None
    async def coordinator(ws):
        hello = json.loads(await ws.recv())
        device_id = hello["devices"][0]["id"]
        await ws.send(json.dumps({"type":"welcome", "connection_id":"connection", "resume":{}}))
        common = {"connection_id":"connection", "device_id":device_id, "epoch":1, "expires_at_ms":int(time.time()*1000)+10000}
        await ws.send(json.dumps({"type":"control", "command_id":"lease", "active":True, **common}))
        async for raw in ws:
            message = json.loads(raw)
            if message.get("command_id") == "lease":
                await agent.devices[device_id].lock.acquire()
                await ws.send(json.dumps({"type":"command", "command_id":"blocked", "text":"led on", "line_ending":"lf", **common}))
                await asyncio.sleep(0.02)
                await ws.close()
                closed.set()
                return
    async with serve(coordinator, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        agent = Agent(AgentConfig(server=f"ws://127.0.0.1:{port}", agent_id="lab", name="Lab", token="key", simulate=True, state_dir=tmp_path))
        task = asyncio.create_task(AgentClient(agent, heartbeat_interval=5).run(stop))
        try:
            await asyncio.wait_for(closed.wait(), 3)
            await asyncio.sleep(0.03)
            assert agent.connection_id is None
            assert not agent.devices["lab:sim-esp32"].active
        finally:
            agent.devices["lab:sim-esp32"].lock.release()
            stop.set()
            await asyncio.wait_for(task, 5)


@pytest.mark.asyncio
async def test_flash_completion_between_hello_and_welcome_is_resnapshotted(tmp_path):
    release, stop, received = asyncio.Event(), asyncio.Event(), asyncio.Event()
    frames = []
    agent = None
    async def coordinator(ws):
        hello = json.loads(await ws.recv())
        assert hello["jobs"][0]["status"] == "running"
        release.set()
        await asyncio.gather(*list(agent.flash_tasks))
        assert agent.journal.jobs["job"]["status"] == "succeeded"
        await ws.send(json.dumps({"type":"welcome", "connection_id":"new", "resume":{}}))
        async for raw in ws:
            message = json.loads(raw)
            frames.append(message)
            if message["type"] == "heartbeat":
                await ws.send('{"type":"heartbeat_ack"}')
                received.set()
    async with serve(coordinator, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        agent = Agent(AgentConfig(server=f"ws://127.0.0.1:{port}", agent_id="lab", name="Lab", token="key", simulate=True, state_dir=tmp_path))
        device = agent.devices["lab:sim-esp32"]
        write_application = device.adapter.write_application
        async def gated_write(identity, data, restoring=False):
            await release.wait()
            await write_application(identity, data, restoring)
        device.adapter.write_application = gated_write
        agent.connected("old")
        common = {"connection_id":"old", "device_id":device.id, "epoch":1, "expires_at_ms":int(time.time()*1000)+10000}
        await agent.handle({"type":"control", "command_id":"lease", "active":True, **common})
        data = b'VD-SIM\n{"name":"Demo","version":"2"}'
        assert (await agent.handle({"type":"flash", "command_id":"flash", "job_id":"job", "filename":"a.bin", "sha256":hashlib.sha256(data).hexdigest(), "content_b64":base64.b64encode(data).decode(), **common}))["ok"]
        agent.disconnected()
        task = asyncio.create_task(AgentClient(agent, heartbeat_interval=0.05).run(stop))
        try:
            await asyncio.wait_for(received.wait(), 3)
        finally:
            stop.set()
            await task
    assert any(f["type"] == "flash_status" and f["status"] == "succeeded" for f in frames)
    assert any(f["type"] == "devices" and f["devices"][0]["online"] for f in frames)


@pytest.mark.asyncio
async def test_discovery_startup_failure_releases_agent_state_ownership(tmp_path, monkeypatch):
    agent = Agent(AgentConfig(server="ws://127.0.0.1", agent_id="lab", name="Lab", token="key", state_dir=tmp_path))

    def failed_discovery(*args):
        raise OSError("Discovery failed")

    monkeypatch.setattr("virtualdevice.agent.runtime.discover_ports", failed_discovery)
    try:
        with pytest.raises(OSError, match="Discovery failed"):
            await AgentClient(agent).run()
        # A service can restart in the same interpreter after its startup error.
        restarted = FlashJournal(tmp_path, "lab")
        restarted.close()
        assert not agent.running
    finally:
        await agent.stop()


@pytest.mark.asyncio
async def test_replay_marks_recovered_frames_without_changing_records(tmp_path):
    agent = Agent(AgentConfig(server="ws://127.0.0.1", agent_id="lab", name="Lab", token="key",
                              simulate=True, state_dir=tmp_path))
    received = []

    class Socket:
        async def send(self, raw):
            received.append(json.loads(raw))

    try:
        device = agent.devices["lab:sim-esp32"]
        agent.record(device, "rx", "buffered offline")
        original = dict(device.buffer.records[0])
        await AgentClient(agent)._replay(Socket(), {device.id: {"stream_id": device.buffer.stream_id, "after": 0}})
        replayed = [frame for frame in received if frame["type"] == "serial"]
        assert len(replayed) == 1 and replayed[0].get("replayed") is True
        assert replayed[0]["record"] == original
        agent.connected("new")
        agent.record(device, "rx", "live")
        live = await agent.events.get()
        assert live.get("replayed") is not True
    finally:
        await agent.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("blocked_command", [False, True])
async def test_missing_application_heartbeat_ack_fences_live_transport(tmp_path, blocked_command):
    """A working WebSocket pong cannot substitute for coordinator health."""
    closed, stop = asyncio.Event(), asyncio.Event()
    transport_live = asyncio.Event()
    command = None
    agent = None

    async def coordinator(ws):
        nonlocal command
        hello = json.loads(await ws.recv())
        device_id = hello["devices"][0]["id"]
        await ws.send(json.dumps({"type": "welcome", "connection_id": "silent", "resume": {}}))
        common = {"connection_id": "silent", "device_id": device_id, "epoch": 1,
                  "expires_at_ms": int(time.time() * 1000) + 10000}
        await ws.send(json.dumps({"type": "control", "command_id": "lease", "active": True, **common}))
        with pytest.raises(ConnectionClosedError) as closure:
            async for raw in ws:
                message = json.loads(raw)
                if message.get("command_id") == "lease":
                    assert message["ok"]
                    if blocked_command:
                        await agent.devices[device_id].lock.acquire()
                        command = {"type": "command", "command_id": "blocked", "text": "led on",
                                   "line_ending": "lf", **common}
                        await ws.send(json.dumps(command))
                    pong = await ws.ping()
                    await asyncio.wait_for(pong, 1)
                    transport_live.set()
                # Deliberately withhold application heartbeat ACKs while continuing
                # to receive frames and respond to WebSocket control frames.
        assert closure.value.rcvd and closure.value.rcvd.code == 4410
        closed.set()

    async with serve(coordinator, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        agent = Agent(AgentConfig(server=f"ws://127.0.0.1:{port}", agent_id="lab", name="Lab", token="key",
                                  simulate=True, state_dir=tmp_path))
        device = agent.devices["lab:sim-esp32"]
        task = asyncio.create_task(AgentClient(agent, heartbeat_interval=0.03, heartbeat_timeout=0.15).run(stop))
        try:
            await asyncio.wait_for(transport_live.wait(), 2)
            assert device.active
            await asyncio.wait_for(closed.wait(), 2)
            assert agent.connection_id is None
            assert not device.active
            if command:
                device.lock.release()
                assert not (await agent.handle(command))["ok"]
                assert not device.adapter.led
        finally:
            stop.set()
            if device.lock.locked():
                device.lock.release()
            await asyncio.wait_for(task, 5)
