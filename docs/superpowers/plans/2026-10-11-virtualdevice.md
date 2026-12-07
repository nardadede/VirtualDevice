# VirtualDevice Implementation Plan

> **For agentic workers:** Use the subagent development and verification workflow. Steps are tracked below. The user's explicit autonomous request supersedes interactive approval gates.

**Goal:** Deliver a runnable, tested remote serial laboratory implementing the proposal's first version.
**Architecture:** FastAPI/SQLite coordinator, separate Python serial Agents, React console. Real and simulated Agents use the same versioned WebSocket protocol.
**Tech Stack:** Python 3.11+, FastAPI, PySerial, websockets, esptool, React, TypeScript, Vite, pytest, Playwright.
**Spec:** `docs/superpowers/specs/2026-10-11-virtualdevice-design.md`; exact interfaces: `docs/PROTOCOL.md`.

## Global constraints

- Never claim hardware tests passed without physical hardware evidence.
- Single coordinator worker, fixed ownership per task; no shared-file edits or commits by workers.
- No queued command retries, shell execution for firmware, default production secrets, or unlabeled simulated measurements.
- 4 MiB firmware, 4 KiB command, 30s control lease, 10s heartbeat/30s timeout, bounded buffers.

## Review focus

1. Two users race for one device, including two sessions of the same account.
2. Old commands arrive after release/reconnect/restart or after timeout.
3. Firmware continues while the network drops and only a verified result unlocks the device.
4. A real serial device disappears or produces malformed/oversized data.
5. Browser session expiry, slow observers, missed records and mobile UI do not silently mislead users.

## Task 1: Coordinator

Files: `virtualdevice/server/**`, `tests/server/**`. Interfaces: all HTTP/browser WS endpoints and server side of Agent protocol.

- [x] Write failing tests for login/viewer denial, exclusive leases and epoch fencing, replay/dedup/gap, Agent authentication and ownership, firmware upload limits/locking/result reconciliation, logout and inactivity.
- [x] Implement settings, SQLite store, auth, bounded connection broker, device coordination, API and static serving.
- [x] Run `pytest tests/server -q` and report measured results plus limitations.

## Task 2: Agent and hardware bridge

Files: `virtualdevice/agent/**`, `tests/agent/**`. Interfaces: Agent CLI and Agent WS messages in protocol.

- [x] Write failing tests for bounded replay, serial parsing, stale and duplicate commands, digest validation, subprocess arguments, flash/reconnect journaling and offline control invalidation.
- [x] Implement simulator and serial adapters, port discovery, async client, fencing, local spool, flash operation/journal and CLI.
- [x] Run `pytest tests/agent -q`; never open real serial ports in ordinary tests.

## Task 3: Web console

Files: `frontend/**`. Interfaces: same-origin browser API and WebSocket protocol.

- [x] Write behavioral tests for replay deduplication, ownership/controls and telemetry handling.
- [x] Build responsive login, inventory, workspace terminal/telemetry/firmware, agents/activity/help screens. No hardcoded fake live status or fabricated metrics.
- [x] Run frontend type check, test and production build. Prepare browser tests for real integration by root.

## Task 4: Integration and delivery

Files: `pyproject.toml`, `virtualdevice/__init__.py`, `scripts/**`, `tests/integration/**`, `examples/**`, `deploy/**`, `.github/**`, docs and launchers.

- [x] Install isolated dependencies and establish runnable demo launcher with generated Agent secrets and loopback binding.
- [x] Write actual network tests before integration: two Agents, two browser sessions, command receipts, stale epoch, firmware and replay.
- [x] Add production deployment/TLS example, real ESP32 demo source, Linux impairment instructions and metrics harness.
- [x] Run whole test suites, package build, browser interaction/screenshots desktop/mobile, independent review and verified fixes.
- [x] Record evidence and exact hardware/deployment checks not executed. Leave local console available and provide concise Turkish usage.
