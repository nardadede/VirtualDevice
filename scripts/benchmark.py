#!/usr/bin/env python3
"""Bounded loopback load experiment using an isolated real coordinator and synthetic serial source."""
from __future__ import annotations

import argparse
import asyncio
from contextlib import AsyncExitStack
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid

import httpx
import uvicorn
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

ROOT = Path(__file__).resolve().parents[1]


def percentile(values, fraction):
    if not values:
        return None
    ordered = sorted(values)
    index = (len(ordered) - 1) * fraction
    lower = int(index)
    upper = min(lower + 1, len(ordered) - 1)
    return round(ordered[lower] + (ordered[upper] - ordered[lower]) * (index - lower), 3)


def observer_result(sequences, expected, ages, elapsed):
    delivered = {seq for seq in sequences if 1 <= seq <= expected}
    return {
        "unique_records": len(delivered), "missing_records": expected - len(delivered),
        "duplicate_records": len(sequences) - len(set(sequences)),
        "observed_records_per_second": round(len(delivered) / max(elapsed, 0.001), 3),
        "arrival_age_ms": {"p50": percentile(ages, .5), "p95": percentile(ages, .95), "samples": len(ages)},
    }


async def profile(origin, token, rate, seconds, viewers, payload_bytes):
    count = round(rate * seconds)
    device_id, stream = "load-source:serial", str(uuid.uuid4())
    ws_origin = origin.replace("http://", "ws://", 1)
    async with AsyncExitStack() as stack:
        agent = await stack.enter_async_context(connect(ws_origin + "/ws/agent/load-source",
                            additional_headers={"Authorization": "Bearer " + token}, compression=None))
        await agent.send(json.dumps({"type": "hello", "protocol": 1, "name": "Synthetic load generator",
            "simulated": True, "jobs": [], "devices": [{"id": device_id, "name": "Synthetic serial source",
            "port": "SYNTHETIC", "board": "Protocol load generator", "online": True, "simulated": True,
            "baudrate": 115200, "flash_supported": False, "flash_offset": None, "stream_id": stream,
            "last_seq": 0}]}))
        welcome = json.loads(await asyncio.wait_for(agent.recv(), 5))
        if welcome.get("type") != "welcome":
            raise RuntimeError("Synthetic source was not accepted")
        clients, sockets = [], []
        for _ in range(viewers):
            client = await stack.enter_async_context(httpx.AsyncClient(base_url=origin, headers={"Origin": origin}))
            login = await client.post("/api/auth/demo", json={"role": "viewer"})
            login.raise_for_status()
            clients.append(client)
            ws = await stack.enter_async_context(connect(ws_origin + "/ws/browser", origin=origin,
                additional_headers={"Cookie": f'vd_session={client.cookies.get("vd_session")}'}, compression=None))
            await ws.recv()
            await ws.send(json.dumps({"type": "subscribe", "device_id": device_id, "stream_id": stream, "after": 0}))
            while json.loads(await asyncio.wait_for(ws.recv(), 5)).get("type") != "replay":
                pass
            sockets.append(ws)
        sequences = [[] for _ in sockets]
        ages = [[] for _ in sockets]
        errors = [None for _ in sockets]
        start = time.monotonic()

        async def read(index, ws):
            try:
                async for raw in ws:
                    event = json.loads(raw)
                    if event.get("type") != "serial":
                        continue
                    record = event["record"]
                    if record["stream_id"] != stream:
                        continue
                    sequences[index].append(record["seq"])
                    sent = datetime.fromisoformat(record["timestamp"]).timestamp()
                    ages[index].append(max(0, (time.time() - sent) * 1000))
                    if record["seq"] >= count:
                        return
            except ConnectionClosed as exc:
                errors[index] = f"WebSocket closed: {exc.code}"

        async def heartbeat():
            while True:
                await agent.send('{"type":"heartbeat"}')
                await asyncio.sleep(5)

        readers = [asyncio.create_task(read(i, ws)) for i, ws in enumerate(sockets)]
        heart = asyncio.create_task(heartbeat())
        try:
            for seq in range(1, count + 1):
                await asyncio.sleep(max(0, start + seq / rate - time.monotonic()))
                text = (f"{seq:010d}:" + "0123456789abcdefghijklmnopqrstuvwxyz" * (payload_bytes // 36 + 1))[:payload_bytes]
                await agent.send(json.dumps({"type": "serial", "record": {
                    "device_id": device_id, "stream_id": stream, "seq": seq,
                    "timestamp": datetime.now(timezone.utc).isoformat(), "direction": "rx", "text": text,
                }}))
            sent_elapsed = time.monotonic() - start
            _, pending = await asyncio.wait(readers, timeout=5)
            elapsed = time.monotonic() - start
            for task in pending:
                task.cancel()
            await asyncio.gather(*readers, return_exceptions=True)
            observations = [observer_result(seq, count, age, elapsed) for seq, age in zip(sequences, ages)]
            for item, error in zip(observations, errors):
                item["connection_error"] = error
            return {"target_records_per_second": rate, "duration_requested_seconds": seconds,
                "sent_records": count, "sent_payload_bytes": count * payload_bytes,
                "send_seconds": round(sent_elapsed, 3), "delivery_seconds": round(elapsed, 3),
                "achieved_send_rate": round(count / sent_elapsed, 3),
                "all_records_delivered": all(o["missing_records"] == 0 and not o["connection_error"] for o in observations),
                "observers": observations}
        finally:
            heart.cancel()
            for task in readers:
                task.cancel()
            await asyncio.gather(heart, *readers, return_exceptions=True)
            for client in clients:
                await client.post("/api/auth/logout")


def serve(port):
    server = uvicorn.Server(uvicorn.Config(
        "virtualdevice.server.app:app", host="127.0.0.1", port=port, log_level="warning",
        timeout_graceful_shutdown=3,
    ))

    def stop_after_parent_exits():
        os.read(sys.stdin.fileno(), 1)
        server.should_exit = True

    threading.Thread(target=stop_after_parent_exits, daemon=True).start()
    server.run()


def stop_service(service):
    # Closing the private pipe lets the real Python process release its log,
    # SQLite database and socket before the Windows venv launcher returns.
    service.stdin.close()
    try:
        service.wait(timeout=8)
        return
    except subprocess.TimeoutExpired:
        pass

    if service.poll() is not None:
        return
    if os.name == "nt":
        taskkill = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "taskkill.exe"
        subprocess.run([taskkill, "/PID", str(service.pid), "/T", "/F"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False)
    else:
        service.kill()
    service.wait(timeout=5)


def run(args):
    with tempfile.TemporaryDirectory(prefix="virtualdevice-load-") as directory:
        directory = Path(directory)
        with socket.socket() as port_socket:
            port_socket.bind(("127.0.0.1", 0))
            port = port_socket.getsockname()[1]
        origin = f"http://127.0.0.1:{port}"
        token = secrets.token_urlsafe(32)
        environment = {**os.environ, "VD_DATABASE": str(directory / "server.sqlite3"),
            "VD_DEMO": "true", "VD_SECURE_COOKIES": "false", "VD_ALLOWED_ORIGINS": origin,
            "VD_AGENT_KEYS": json.dumps({"load-source": token}), "VD_ADMIN_EMAIL": "load@localhost",
            "VD_ADMIN_PASSWORD": secrets.token_urlsafe(32)}
        profiles = []
        # Separate service per profile also isolates login rate limiting and buffers.
        for rate in args.rates:
            with (directory / "server.log").open("w") as log:
                service = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--serve-port", str(port)],
                    cwd=ROOT, env=environment, stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT)
                try:
                    deadline = time.monotonic() + 15
                    while time.monotonic() < deadline:
                        if service.poll() is not None:
                            raise RuntimeError("Isolated coordinator exited; load experiment could not start")
                        try:
                            if httpx.get(origin + "/api/health", timeout=.5).status_code == 200:
                                break
                        except httpx.HTTPError:
                            pass
                        time.sleep(.1)
                    else:
                        raise TimeoutError("Isolated coordinator startup timed out")
                    profiles.append(asyncio.run(profile(origin, token, rate, args.seconds, args.viewers, args.payload_bytes)))
                finally:
                    stop_service(service)
        return {"captured_at": datetime.now(timezone.utc).isoformat(), "platform": platform.platform(),
            "python": platform.python_version(), "simulated": True, "transport": "loopback WebSocket, compression disabled",
            "source": "Synthetic protocol source; excludes serial driver and physical UART",
            "payload_bytes_per_record": args.payload_bytes, "viewers": args.viewers, "profiles": profiles,
            "maximum_capacity_established": False,
            "interpretation": "Finite tested rates only, not maximum capacity or a physical serial benchmark. Arrival age includes coordinator/browser queues."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rates", default="50,250,1000")
    parser.add_argument("--seconds", type=float, default=5)
    parser.add_argument("--viewers", type=int, default=2)
    parser.add_argument("--payload-bytes", type=int, default=128)
    parser.add_argument("--output", type=Path, default=Path("artifacts/load-benchmark.json"))
    parser.add_argument("--serve-port", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.serve_port is not None:
        serve(args.serve_port)
        return
    try:
        args.rates = [int(rate) for rate in args.rates.split(",")]
        if not 1 <= len(args.rates) <= 8 or any(not 1 <= rate <= 5000 for rate in args.rates):
            raise ValueError("Use 1..8 rates, each 1..5000 records/s")
        if not 1 <= args.seconds <= 60 or max(args.rates) * args.seconds > 100000:
            raise ValueError("Use 1..60 seconds and at most 100000 records per profile")
        if not 1 <= args.viewers <= 4 or not 16 <= args.payload_bytes <= 4096:
            raise ValueError("Use 1..4 viewers and 16..4096 payload bytes")
        result = run(args)
    except (ValueError, RuntimeError, OSError, httpx.HTTPError, subprocess.TimeoutExpired) as exc:
        parser.exit(1, f"Benchmark failed: {exc}\n")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
