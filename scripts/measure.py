#!/usr/bin/env python3
"""Measure observed serial traffic and reconnects; never send device commands."""

from __future__ import annotations

import argparse
import asyncio
from collections import deque
from datetime import datetime, timezone
import getpass
import json
import os
from pathlib import Path
import time
from urllib.parse import urlsplit

import httpx
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed


class Metrics:
    def __init__(self):
        self.records = 0
        self.bytes = 0
        self.duplicates = 0
        self.recovered = 0
        self.browser_recovered = 0
        self.agent_replayed = 0
        self.missing = 0
        self.stream_resets = 0
        self.clock_skew = 0
        self.stream = None
        self.seq = 0
        self.ages = deque(maxlen=10000)
        self.reconnect_ms = []
        self.gap_notifications = 0
        self.unavailable_since = None
        self.device_intervals = deque(maxlen=1000)

    def device_status(self, online, received_at, monotonic_at):
        if not online and self.unavailable_since is None:
            self.unavailable_since = (received_at, monotonic_at)
        elif online and self.unavailable_since is not None:
            wall, monotonic = self.unavailable_since
            self.device_intervals.append({
                "unavailable_at": datetime.fromtimestamp(wall, timezone.utc).isoformat(),
                "available_at": datetime.fromtimestamp(received_at, timezone.utc).isoformat(),
                "unavailable_ms": round((monotonic_at - monotonic) * 1000, 3),
            })
            self.unavailable_since = None

    def record(self, record, received_at, replay=False, agent_replay=False):
        stream = record["stream_id"]
        seq = int(record["seq"])
        if stream != self.stream:
            self.stream_resets += self.stream is not None
            self.stream, self.seq = stream, 0
        if seq <= self.seq:
            self.duplicates += 1
            return
        if self.seq and seq > self.seq + 1:
            self.missing += seq - self.seq - 1
        self.seq = seq
        self.records += 1
        self.bytes += len(record.get("text", "").encode("utf-8"))
        self.recovered += bool(replay or agent_replay)
        self.browser_recovered += bool(replay)
        self.agent_replayed += bool(agent_replay)
        try:
            timestamp = datetime.fromisoformat(record["timestamp"].replace("Z", "+00:00"))
            if timestamp.tzinfo is None:
                return
            age = (received_at - timestamp.timestamp()) * 1000
            if age < 0:
                self.clock_skew += 1
            else:
                self.ages.append(age)
        except (KeyError, TypeError, ValueError):
            pass

    def summary(self, elapsed):
        ages = sorted(self.ages)

        def percentile(fraction):
            if not ages:
                return None
            index = (len(ages) - 1) * fraction
            lower = int(index)
            upper = min(lower + 1, len(ages) - 1)
            return round(ages[lower] + (ages[upper] - ages[lower]) * (index - lower), 3)

        return {
            "elapsed_seconds": round(elapsed, 3),
            "unique_records": self.records,
            "duplicates": self.duplicates,
            "recovered_records": self.recovered,
            "browser_recovered_records": self.browser_recovered,
            "agent_replayed_records": self.agent_replayed,
            "missing_sequences": self.missing,
            "stream_resets": self.stream_resets,
            "gap_notifications": self.gap_notifications,
            "clock_skew_samples": self.clock_skew,
            "records_per_second": round(self.records / max(elapsed, 0.001), 3),
            "payload_bytes_per_second": round(self.bytes / max(elapsed, 0.001), 3),
            "arrival_age_ms": {"p50": percentile(0.5), "p95": percentile(0.95), "samples": len(ages)},
            "reconnect_ms": self.reconnect_ms,
            "device_unavailable_intervals": list(self.device_intervals),
            "device_currently_unavailable": self.unavailable_since is not None,
            "interpretation": (
                "Observed payload rate, not maximum capacity. Arrival age includes buffering and replay; "
                "cross-computer values require synchronized clocks. Recovery provenance distinguishes "
                "browser replay after reconnection from Agent buffer replay. reconnect_ms measures browser "
                "WebSocket handshake recovery; device intervals measure observed availability, including failure "
                "detection and USB state, not raw network reconnection alone. Last 10000 age samples and 1000 intervals retained."
            ),
        }


async def measure(args):
    origin = args.url.rstrip("/")
    parts = urlsplit(origin)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.path or parts.query or parts.fragment or parts.username:
        raise ValueError("Use a server origin, for example https://devices.example.com")
    if parts.scheme == "http" and parts.hostname not in ("127.0.0.1", "localhost", "::1") and not args.allow_insecure:
        raise ValueError("Remote measurements require HTTPS (or explicit --allow-insecure for a lab experiment)")
    async with httpx.AsyncClient(base_url=origin, headers={"Origin": origin}, timeout=15) as client:
        if args.demo:
            login = await client.post("/api/auth/demo", json={"role": "viewer"})
        else:
            password = os.environ.get(args.password_env) or getpass.getpass("Password: ")
            login = await client.post("/api/auth/login", json={"email": args.email, "password": password})
        login.raise_for_status()
        devices_result = await client.get("/api/devices")
        devices_result.raise_for_status()
        devices = devices_result.json()["devices"]
        available = [d for d in devices if d["online"] and (not args.device or d["id"] == args.device)]
        if not available:
            raise ValueError("No matching online device; use --device with an ID from /api/devices")
        device = available[0]
        cookie = "; ".join(f"{key}={value}" for key, value in client.cookies.items())
        ws_url = ("wss" if parts.scheme == "https" else "ws") + "://" + parts.netloc + "/ws/browser"
        metrics = Metrics()
        metrics.stream, metrics.seq = device["stream_id"], device["last_seq"]
        start = time.monotonic()
        deadline = start + args.duration
        disconnected_at = None
        connections = 0
        while time.monotonic() < deadline:
            try:
                async with connect(ws_url, additional_headers={"Cookie": cookie}, origin=origin,
                                   close_timeout=2, open_timeout=min(5, max(0.1, deadline-time.monotonic()))) as ws:
                    await ws.send(json.dumps({"type": "subscribe", "device_id": device["id"],
                                              "after": metrics.seq, "stream_id": metrics.stream}))
                    connections += 1
                    if disconnected_at is not None:
                        metrics.reconnect_ms.append(round((time.monotonic() - disconnected_at) * 1000, 3))
                        disconnected_at = None
                    while time.monotonic() < deadline:
                        try:
                            payload = await asyncio.wait_for(ws.recv(), timeout=min(5, max(0.01, deadline - time.monotonic())))
                        except TimeoutError:
                            await ws.send(json.dumps({"type": "ping"}))
                            continue
                        event = json.loads(payload)
                        now = time.time()
                        if event.get("type") == "serial" and event["record"]["device_id"] == device["id"]:
                            metrics.record(event["record"], now, agent_replay=event.get("replayed") is True)
                        elif event.get("type") == "replay":
                            metrics.gap_notifications += bool(event.get("gap"))
                            for record in event.get("records", []):
                                metrics.record(record, now, replay=connections > 1)
                        elif event.get("type") == "device" and event["device"]["id"] == device["id"]:
                            metrics.device_status(event["device"]["online"], now, time.monotonic())
                        elif event.get("type") == "snapshot":
                            for current in event.get("devices", []):
                                if current["id"] == device["id"]:
                                    metrics.device_status(current["online"], now, time.monotonic())
            except (OSError, ConnectionClosed, TimeoutError):
                if disconnected_at is None:
                    disconnected_at = time.monotonic()
                await asyncio.sleep(min(0.5, max(0, deadline-time.monotonic())))
        result = {
            "captured_at": datetime.now(timezone.utc).isoformat(),
            "device_id": device["id"], "simulated": device["simulated"],
            "connections": connections, **metrics.summary(time.monotonic() - start),
        }
        try:
            await client.post("/api/auth/logout")
        except httpx.HTTPError:
            # A final outage must not discard the evidence already collected.
            result["logout_completed"] = False
        else:
            result["logout_completed"] = True
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--email", default="")
    parser.add_argument("--password-env", default="VD_MEASURE_PASSWORD")
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--device")
    parser.add_argument("--duration", type=float, default=30)
    parser.add_argument("--output", type=Path, default=Path("artifacts/measurement.json"))
    parser.add_argument("--allow-insecure", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.duration <= 3600:
        parser.error("duration must be between 1 and 3600 seconds")
    if not args.demo and not args.email:
        parser.error("use --email or --demo")
    try:
        result = asyncio.run(measure(args))
    except (ValueError, httpx.HTTPError, OSError) as exc:
        parser.exit(1, f"Measurement failed: {exc}\n")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
