# VirtualDevice design

Source: `C:\Users\Nurettin Arda Dede\Desktop\VirtualDevice Project Proposal.pdf`, 3 pages, reviewed 2026-10-11.

## Intent and scope

Build the proposal's complete first working version: share serial development boards attached to multiple computers through an authenticated web application. Several observers may read; exactly one authorized operator controls a device. Include serial discovery, telemetry, firmware programming for an explicitly configured ESP32, bounded replay, fencing of old commands, heartbeat/reconnection, and measurable diagnostics.

The user explicitly requested autonomous implementation without questions. Technical decisions and execution are delegated to the implementation team. No further design approval gate is required. Optional virtual COM ports, ROS 2 and additional flash tools are outside the proposal's first version.

## Architecture and choices

- Python 3.11+ monorepo (`virtualdevice` package), FastAPI single-process coordinator, SQLite persistence, separate asyncio/PySerial Agent processes.
- React + TypeScript + Vite application; compiled frontend served by FastAPI on the same origin. No external cloud account is required.
- A single-server architecture is chosen over Redis/microservices to keep installation and correctness manageable. Multiple agents are supported; multiple coordinator workers are explicitly unsupported.
- Server authenticates people using password hashes and opaque HttpOnly cookie sessions. Operator and viewer roles; initial operator account configured locally. Agent authentication uses a separate key per agent ID.
- TLS terminates at a provided Caddy reverse proxy. Remote Agents require `wss://`; plain `ws://` is permitted only for loopback or an explicit development override.
- Device control is a time-bounded lease with a monotonic durable epoch and per-request ID. Acquisition, release, expiry, reconnect, and restart fence previous commands. A synchronized connection ID prevents frames from a previous WebSocket connection executing later.
- Commands are never automatically retried. Receipt, success, failure and uncertain completion are distinct. Server waits for Agent acknowledgement before reporting success.
- Agent owns each port, continues bounded serial buffering during network loss, and replays using `(stream_id, seq)`. New process means new stream ID and a visible reset; buffer eviction means a visible gap.
- Firmware upload transfers all bytes before programming, verifies SHA-256, takes an exclusive device lock, stops serial access, runs esptool without a shell, and resumes serial afterward. Active/result jobs are journaled to disk. Network loss does not cancel a local flash; uncertain results retain the server lock until authoritative reconciliation.
- Firmware is enabled only on explicitly configured ESP32 ports. Generic serial discovery does not guess hardware identity. Initial real profile is a user-configured app image offset (default 0x10000, requiring an existing compatible bootloader/partition table); show the chosen offset in UI. No chip erase, forced compatibility override or arbitrary process arguments.
- Clearly labeled simulator Agents run through the same network protocol and backend as real hardware. Simulated firmware accepts a `VD-SIM` image only; real hardware rejects it. Simulated values must never be described as hardware measurements.

## Product experience

An intentional lab console: dark navy navigation rail, soft neutral workspace, teal status and controls, clear monospace serial terminal. Login, device inventory and selection, live workspace, telemetry chart, firmware upload/history, activity trail, and connection diagnostics. Responsive at mobile widths. Empty, disconnected, loading and failure states are explicit. Controls show the current holder and disable actions without ownership. Search, filtering, terminal pause/clear/export and time range controls must work.

## Limits and validation

4 MiB maximum firmware; 4 KiB serial command; bounded logs and queues; 30-second renewable control lease; 10-second Agent heartbeat with 30-second inactivity timeout; rate-limited login. Persist users, sessions, device epochs, audits and firmware jobs in SQLite. Recent serial output is an in-memory bounded buffer on both server and Agent.

Acceptance: real-network tests cover two Agents, two operators racing, viewer denial, old epochs, logout, reconnect replay/gaps, disconnected Agent, firmware success/failure/reconciliation, malformed inputs and bounded queues. Browser tests cover login, inventory, live serial, command, telemetry, firmware, role restrictions and narrow layout. Linux `tc netem` and physical two-computer/ESP32 procedures ship as reproducible instructions, with unexecuted checks explicitly marked.

## References checked

- https://fastapi.tiangolo.com/advanced/websockets/
- https://pyserial.readthedocs.io/en/latest/pyserial_api.html
- https://docs.espressif.com/projects/esptool/en/latest/esp32/esptool/basic-commands.html

## Delivery

Local runnable source, dependency locks, startup scripts for Windows and Linux, Docker/Caddy setup, CI, automated tests, demo firmware for the simulator, ESP32 example source, architecture/protocol documentation and an evidence-bounded verification report. No external publication or hardware modification is part of this build session.
