"""Real subprocess/network acceptance tests. These never access physical ports."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time

import httpx
import pytest
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus


ROOT = Path(__file__).resolve().parents[2]


def wait_until(check, timeout=20, description="condition"):
    end = time.monotonic() + timeout
    last = None
    while time.monotonic() < end:
        try:
            last = check()
            if last:
                return last
        except (httpx.HTTPError, OSError):
            pass
        time.sleep(0.1)
    raise AssertionError(f"Timed out waiting for {description}; last result: {last!r}")


class Lab:
    def __init__(self, directory):
        self.directory = directory
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.ws = f"ws://127.0.0.1:{self.port}"
        self.keys = {name: secrets.token_urlsafe(32) for name in ("lab-alpha", "lab-beta")}
        self.environment = {
            **os.environ,
            "PYTHONUNBUFFERED": "1",
            "VD_DATABASE": str(directory / "server.sqlite3"),
            "VD_AGENT_KEYS": json.dumps(self.keys),
            "VD_DEMO": "true",
            "VD_SECURE_COOKIES": "false",
            "VD_ALLOWED_ORIGINS": self.url,
            "VD_ADMIN_EMAIL": "admin@integration.test",
            "VD_ADMIN_PASSWORD": secrets.token_urlsafe(24),
            "VD_FRONTEND_DIR": str(ROOT / "frontend" / "dist"),
        }
        self.processes = []
        self.logs = []
        self.server = None
        self.agent_processes = {}

    def spawn(self, label, args, environment=None):
        log = (self.directory / f"{label}-{len(self.logs)}.log").open("w", encoding="utf-8")
        self.logs.append(log)
        process = subprocess.Popen(
            [sys.executable, *args], cwd=ROOT, env=environment or self.environment,
            stdout=log, stderr=subprocess.STDOUT,
        )
        self.processes.append(process)
        return process

    def start_server(self):
        self.server = self.spawn("server", [
            "-m", "uvicorn", "virtualdevice.server.app:app", "--host", "127.0.0.1",
            "--port", str(self.port), "--ws-max-size", "8388608", "--log-level", "warning",
        ])
        wait_until(lambda: httpx.get(self.url + "/api/health").status_code == 200,
                   description="coordinator startup")

    def start_agent(self, name, state_dir=None):
        process = self.spawn(name, [
            "-m", "virtualdevice.agent", "--server", self.ws, "--id", name,
            "--name", name.replace("-", " ").title(), "--token-env", "VD_AGENT_TOKEN",
            "--simulate", "--state-dir", str(state_dir or self.directory / name),
        ], {**self.environment, "VD_AGENT_TOKEN": self.keys[name]})
        self.agent_processes[name] = process
        return process

    @contextmanager
    def client(self, role="operator"):
        with httpx.Client(base_url=self.url, timeout=15, headers={"Origin": self.url}) as client:
            result = client.post("/api/auth/demo", json={"role": role})
            assert result.status_code == 200, result.text
            yield client

    def devices_ready(self, client):
        data = client.get("/api/devices").json().get("devices", [])
        return data if len(data) == 4 and all(d["online"] for d in data) else None

    def stop(self):
        for process in reversed(self.processes):
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(8)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(5)
        for log in self.logs:
            log.close()


@pytest.fixture
def lab(tmp_path_factory):
    instance = Lab(tmp_path_factory.mktemp("virtualdevice-network"))
    try:
        instance.start_server()
        for name in instance.keys:
            instance.start_agent(name)
        with instance.client() as client:
            wait_until(lambda: instance.devices_ready(client), description="two Agents/four devices")
        yield instance
    finally:
        instance.stop()


def flash_device(client):
    return next(d for d in client.get("/api/devices").json()["devices"] if d["flash_supported"])


def test_authentication_and_two_agent_discovery(lab):
    assert httpx.get(lab.url + "/api/devices").status_code == 401
    with lab.client() as client:
        devices = client.get("/api/devices").json()["devices"]
        assert len({d["agent_id"] for d in devices}) == 2
        assert all(d["simulated"] and d["online"] for d in devices)
        assert client.get("/api/agents").json()["agents"]
        wait_until(lambda: any(d["latest_telemetry"] for d in client.get("/api/devices").json()["devices"]),
                   description="real-network simulated telemetry")


def test_viewer_forbidden_and_same_account_sessions_are_exclusive(lab):
    with lab.client() as first, lab.client() as second, lab.client("viewer") as viewer:
        device = flash_device(first)
        path = f'/api/devices/{device["id"]}'
        assert viewer.post(path + "/control").status_code == 403
        a = first.post(path + "/control")
        assert a.status_code == 200, a.text
        epoch = a.json()["epoch"]
        try:
            assert second.post(path + "/control").status_code == 409
            assert second.post(path + "/commands", json={"epoch": epoch, "text": "ping", "line_ending": "lf"}).status_code in (403, 409)
            sent = first.post(path + "/commands", json={"epoch": epoch, "text": "ping", "line_ending": "lf"})
            assert sent.status_code == 200 and sent.json()["ok"], sent.text
            assert first.delete(path + "/control").status_code == 200
            b = second.post(path + "/control")
            assert b.status_code == 200 and b.json()["epoch"] > epoch, b.text
            stale = first.post(path + "/commands", json={"epoch": epoch, "text": "led on", "line_ending": "lf"})
            assert stale.status_code == 409
        finally:
            first.delete(path + "/control")
            second.delete(path + "/control")


async def receive_type(ws, kind, timeout=10):
    async with asyncio.timeout(timeout):
        while True:
            message = json.loads(await ws.recv())
            if message.get("type") == kind:
                return message


@pytest.mark.asyncio
async def test_authenticated_websocket_live_stream_and_replay(lab):
    with lab.client() as client:
        device = flash_device(client)
        cookie = "; ".join(f"{k}={v}" for k, v in client.cookies.items())
        options = {"additional_headers": {"Cookie": cookie}, "origin": lab.url}
        async with connect(lab.ws + "/ws/browser", **options) as ws:
            snapshot = await receive_type(ws, "snapshot")
            assert len(snapshot["devices"]) == 4
            await ws.send(json.dumps({"type": "subscribe", "device_id": device["id"], "after": 0, "stream_id": None}))
            replay = await receive_type(ws, "replay")
            live = (await receive_type(ws, "serial"))["record"]
            assert live["device_id"] == device["id"]
            assert live["seq"] > 0 and live["stream_id"]
            await ws.send(json.dumps({"type": "ping"}))
            assert (await receive_type(ws, "pong"))["timestamp"]
        await asyncio.sleep(1.2)
        async with connect(lab.ws + "/ws/browser", **options) as ws:
            await receive_type(ws, "snapshot")
            await ws.send(json.dumps({"type": "subscribe", "device_id": device["id"], "after": live["seq"], "stream_id": live["stream_id"]}))
            recovered = await receive_type(ws, "replay")
            seqs = [r["seq"] for r in recovered["records"]]
            assert seqs and min(seqs) > live["seq"]
            assert len(seqs) == len(set(seqs))
            assert replay["stream_id"] == recovered["stream_id"]


@pytest.mark.asyncio
async def test_websocket_rejects_foreign_origin_and_wrong_agent_key(lab):
    with lab.client() as client:
        cookie = "; ".join(f"{k}={v}" for k, v in client.cookies.items())
        with pytest.raises(InvalidStatus):
            async with connect(lab.ws + "/ws/browser", origin="https://evil.invalid", additional_headers={"Cookie": cookie}):
                pytest.fail("Foreign browser origin accepted")
    with pytest.raises(InvalidStatus):
        async with connect(lab.ws + "/ws/agent/lab-alpha", additional_headers={"Authorization": "Bearer invalid-key"}):
            pytest.fail("Unauthenticated Agent accepted")


def test_firmware_locks_device_and_only_agent_result_completes_it(lab):
    with lab.client() as client, lab.client() as other:
        device = flash_device(client)
        path = f'/api/devices/{device["id"]}'
        lease = client.post(path + "/control")
        assert lease.status_code == 200, lease.text
        epoch = lease.json()["epoch"]
        payload = b'VD-SIM\n{"name":"Network acceptance firmware","version":"2.0.0"}'
        upload = client.post(path + "/firmware", files={"file": ("acceptance.bin", payload, "application/octet-stream")}, data={"epoch": epoch})
        assert upload.status_code == 202, upload.text
        job = upload.json()
        assert job["sha256"] == hashlib.sha256(payload).hexdigest()
        assert job["simulated"] is True
        assert other.post(path + "/control").status_code == 409
        assert client.post(path + "/commands", json={"epoch": epoch, "text": "ping", "line_ending": "lf"}).status_code == 409
        def result():
            current = next(j for j in client.get(path + "/firmware").json()["jobs"] if j["id"] == job["id"])
            return current if current["status"] in ("succeeded", "failed") else None
        finished = wait_until(result, description="Agent firmware result")
        assert finished["status"] == "succeeded", finished
        assert finished["progress"] == 100
        client.delete(path + "/control")


def test_oversized_firmware_and_invalid_command_do_not_execute(lab):
    with lab.client() as client:
        device = flash_device(client)
        path = f'/api/devices/{device["id"]}'
        lease = client.post(path + "/control")
        assert lease.status_code == 200, lease.text
        epoch = lease.json()["epoch"]
        try:
            invalid = client.post(path + "/commands", json={"epoch": epoch, "text": "X" * 4097, "line_ending": "lf"})
            assert invalid.status_code in (413, 422)
            large = client.post(path + "/firmware", files={"file": ("large.bin", b"x" * (4 * 1024 * 1024 + 1))}, data={"epoch": epoch})
            assert large.status_code == 413
            empty = client.post(path + "/firmware", files={"file": ("empty.bin", b"")}, data={"epoch": epoch})
            assert empty.status_code in (400, 422)
        finally:
            client.delete(path + "/control")


def test_logout_releases_lease_and_revokes_cookie(lab):
    with lab.client() as client, lab.client() as other:
        device = flash_device(client)
        path = f'/api/devices/{device["id"]}'
        assert client.post(path + "/control").status_code == 200
        token = client.cookies.get("vd_session")
        assert client.post("/api/auth/logout").status_code == 200
        assert httpx.get(lab.url + "/api/devices", cookies={"vd_session": token}).status_code == 401
        lease = other.post(path + "/control")
        assert lease.status_code == 200, lease.text
        other.delete(path + "/control")


def test_coordinator_restart_recovers_agent_spool_and_fences_old_epoch(lab):
    with lab.client() as client:
        device = flash_device(client)
        path = f'/api/devices/{device["id"]}'
        lease = client.post(path + "/control")
        assert lease.status_code == 200, lease.text
        old_epoch = lease.json()["epoch"]
        before = client.get(path + "/logs").json()
        lab.server.terminate()
        lab.server.wait(8)
        # Simulator keeps reading while there is no coordinator to receive records.
        time.sleep(2.1)
        lab.start_server()
        with lab.client() as fresh:
            wait_until(lambda: lab.devices_ready(fresh), description="Agents reconnecting after server restart")
            after = fresh.get(path + "/logs", params={"after": before["latest_seq"], "stream_id": before["stream_id"]}).json()
            assert after["stream_id"] == before["stream_id"]
            assert after["records"]
            assert all(r["seq"] > before["latest_seq"] for r in after["records"])
            assert fresh.post(path + "/commands", json={"epoch": old_epoch, "text": "led on", "line_ending": "lf"}).status_code == 409
            new = fresh.post(path + "/control")
            assert new.status_code == 200 and new.json()["epoch"] > old_epoch, new.text
            fresh.delete(path + "/control")


def test_interrupted_firmware_quarantines_port_until_explicit_recovery(lab):
    with lab.client() as client:
        device = next(d for d in client.get("/api/devices").json()["devices"]
                      if d["agent_id"] == "lab-alpha" and d["flash_supported"])
        path = f'/api/devices/{device["id"]}'
        lease = client.post(path + "/control")
        assert lease.status_code == 200, lease.text
        upload = client.post(path + "/firmware", files={"file": (
            "interrupted.bin", b'VD-SIM\n{"name":"Interrupted","version":"3.0.0"}'
        )}, data={"epoch": lease.json()["epoch"]})
        assert upload.status_code == 202, upload.text
        job_id = upload.json()["id"]
        lab.agent_processes["lab-alpha"].kill()
        lab.agent_processes["lab-alpha"].wait(5)
        wait_until(lambda: client.get(path).json()["status"] == "recovering",
                   description="firmware uncertainty after process death")
        lab.start_agent("lab-alpha")
        wait_until(lambda: any(a["id"] == "lab-alpha" and a["online"]
                              for a in client.get("/api/agents").json()["agents"]),
                   description="restarted Agent online")
        state = client.get(path).json()
        assert state["status"] == "recovering" and state["online"] is False
        jobs = client.get(path + "/firmware").json()["jobs"]
        assert next(j for j in jobs if j["id"] == job_id)["status"] == "unknown"
        assert client.post(path + "/control").status_code == 409
        denied = client.post(path + f"/firmware/{job_id}/resolve", json={"confirm_hardware_idle": False})
        assert denied.status_code == 422
        resolved = client.post(path + f"/firmware/{job_id}/resolve", json={"confirm_hardware_idle": True})
        assert resolved.status_code == 200, resolved.text
        assert resolved.json()["status"] == "failed"
        assert "unverified" in resolved.json()["message"].lower()
        wait_until(lambda: client.get(path).json()["online"], description="serial reopened after explicit resolution")
        assert client.post(path + "/control").status_code == 200
        client.delete(path + "/control")


def test_unknown_firmware_with_missing_agent_journal_can_be_manually_resolved(lab):
    with lab.client() as client:
        device = next(d for d in client.get("/api/devices").json()["devices"]
                      if d["agent_id"] == "lab-alpha" and d["flash_supported"])
        path = f'/api/devices/{device["id"]}'
        lease = client.post(path + "/control")
        assert lease.status_code == 200, lease.text
        upload = client.post(path + "/firmware", files={"file": (
            "lost-journal.bin", b'VD-SIM\n{"name":"Missing journal","version":"3.0.0"}'
        )}, data={"epoch": lease.json()["epoch"]})
        assert upload.status_code == 202, upload.text
        job_id = upload.json()["id"]
        lab.agent_processes["lab-alpha"].kill()
        lab.agent_processes["lab-alpha"].wait(5)
        wait_until(lambda: client.get(path).json()["status"] == "recovering",
                   description="unknown firmware after Agent loss")
        # Retain the original files; a new directory models unavailable Agent state.
        lab.start_agent("lab-alpha", lab.directory / "replacement-agent-state")
        wait_until(lambda: client.get(path).json()["online"],
                   description="replacement Agent without firmware journal")
        assert client.get(path).json()["status"] == "recovering"
        assert client.post(path + "/control").status_code == 409
        result = client.post(path + f"/firmware/{job_id}/resolve", json={"confirm_hardware_idle": True})
        assert result.status_code == 200, result.text
        assert result.json()["status"] == "failed"
        assert "previous outcome unknown" in result.json()["message"].lower()
        acquired = client.post(path + "/control")
        assert acquired.status_code == 200, acquired.text
        client.delete(path + "/control")
