# Server proposal audit follow-up

Reviewed the actual `virtualdevice/server` implementation against all server-relevant paragraphs in `tmp/proposal.txt` (the three-page proposal extract) and `docs/PROTOCOL.md`. The prior implementation report was used only after code review; its test claims were not accepted as current evidence. Changes are limited to server code, server tests, and this report.

## Confirmed defects and corrections

Every defect below was reproduced with a failing regression before its fix.

| Finding | Reproduction and impact | Correction | Proposal mapping |
| --- | --- | --- | --- |
| Recovery outlived login revocation | An authenticated recovery waited for a device operation lock, its session was revoked, and it still sent `verify_idle` to the Agent. The regression received 504 instead of 401 because the unauthorized request reached the Agent. | Pass the session token into recovery; re-read the session and operator role after obtaining the lock, before advancing epoch or sending a frame. | p.1 §2 users/access rights; p.2 §4 old control and firmware recovery |
| Multipart label bypassed ordinary request-size limit | A 65,537-byte login body labelled multipart was consumed by request validation and returned 422, bypassing the documented 64 KiB cap. | Only the actual multipart firmware upload route receives the larger transfer allowance. Other mutation bodies remain bounded regardless of caller-supplied content type. | p.1 §2 authenticated central server; robustness supporting p.2 §4 |
| Browser binary frame escaped protocol handling | A binary frame raised `KeyError('text')` instead of closing the malformed connection normally. The Agent path already handled this case. | Browser input handling closes with protocol code 4400. A paired Agent test preserves its existing behavior. | p.1–2 §2 WebSocket communication; p.2 §4 connection handling |
| Extreme sensor integer escaped validation | A valid JSON integer `10**400` in telemetry raised `OverflowError` inside `math.isfinite`, escaping the protocol handler. | Convert overflow into a validation error; close only the malformed Agent connection with 4400 and store no invalid record. | p.2 §3 separate structured sensor readings |
| Stale socket close stopped coordinator maintenance | A peer closing between a maintenance snapshot and its close call raised Starlette's ordinary already-closed `RuntimeError`. The task terminated, so a later expired lease remained exposed. Separate Agent and browser reproductions failed. | Bound socket-close duration and contain expected disconnect/closed-socket errors. Maintenance continues expiring other leases; the helper also covers slow-consumer and logout close paths. | p.1–2 §2 heartbeat/session handling; p.2 §3 single controller; p.2 §4 recovery |
| Malformed Agent authorization escaped handshake rejection | A non-ASCII Authorization value raised `TypeError` in string `compare_digest` before the handler's exception boundary. | Constant-time byte comparison rejects incorrect credentials with 4401 instead of an endpoint exception. | p.1–2 §2 authentication |

The recovery change is internal: `Coordinator.recover(device_id, job_id, token)` replaces its prior user-object argument. No HTTP payload or response changes.

## Measurement improvement

At root-worker request, Agent serial frames may include an optional outer `replayed: true`. The server validates the marker as a boolean and forwards it only on the corresponding live browser serial event. `SerialRecord`, stored logs and browser replay history retain their existing shape. Ordinary serial events remain unchanged. This enables p.3 §6 measurements to separate Agent reconnection recovery from browser replay and new traffic. Tests first failed for missing forwarding and invalid-marker acceptance, then passed after implementation. The root worker owns actual measurement collection and reporting.

## Paragraph-level assessment

| Proposal location | Server assessment and current evidence |
| --- | --- |
| p.1 §1 ¶1–2: shared remote board access, monitoring, permitted commands, firmware | Authenticated list/detail/log/command/reset/firmware routes exist. Permissions and acknowledged operations are exercised through FastAPI and WebSocket clients. |
| p.1 §1 ¶3: compatible board families and selected initial board | Device descriptors are model-independent. Server upload availability follows the Agent's configured profile. Actual STM32 support is not established by this audit. |
| p.1 §2 ¶1: web/server/Agent split and access rights | Cookie-backed user sessions, local account creation/disable CLI, viewer/operator authorization and separate Agent keys are implemented. Disabled sessions are rejected; recovery now rechecks after queueing. |
| p.1 §2 ¶2: discovery and unplugging | Authenticated full inventories update known devices and offline state. Agent ownership is checked. Durable descriptors restore offline after restart. Physical discovery belongs to the hardware worker. |
| p.1 §2 ¶3 continuing onto p.2: WebSockets, sequence recovery, heartbeats, old-session fencing, login, encryption | Bounded replay, stream IDs, deduplication, gap reporting, heartbeat timeout and durable epochs are implemented and tested. Encryption depends on the deployment's TLS termination and secure-cookie configuration; these server tests do not establish deployed HTTPS/WSS. |
| p.2 §3 ¶1: availability/in-use/offline, several watchers, one controller | Existing racing-session tests confirm one successful lease and one conflict. Added test connects two independent viewer sessions and verifies both receive the identical sensor record while control remains forbidden to viewers. Physical-port exclusivity belongs to the Agent. |
| p.2 §3 ¶2: raw serial and separate sensor data | Serial records include validated structured telemetry and update latest device telemetry. Extreme numeric validation is now contained. |
| p.2 §3 ¶3: selected-board firmware and temporary lock | Nonempty `.bin`, 4 MiB cap, hash calculation, configured-profile eligibility, exclusive lock, persistent job and ACK/terminal-status distinction exist. Current tests exercise rejection, uncertainty, recovery and completion races. Actual programming is outside this server audit. |
| p.2 §4 ¶1: retain recent messages, replay available records, admit losses | Server logs and browser queues are bounded; sequence/stream changes and buffer eviction expose gaps. Agent retained serial history is requested after coordinator restart. In-memory server logs alone are not durable and no zero-loss claim is made. |
| p.2 §4 ¶2: obsolete commands and uncertain firmware | Session/epoch ownership is checked under the operation lock; control changes use newer persisted epochs. Firmware remains locked after disconnect/missing journal/restart until matching reconciliation or explicit idle recovery. Terminal result arriving during recovery/ACK timeout is preserved. |
| p.2 §5: Python/FastAPI/React, Linux, two-computer hardware proof, optional extensions | FastAPI server scope is present. Linux deployment, two real computers, real board/firmware proof and optional integrations require evidence outside this worker. |
| p.3 §6: real demonstration, competing users, network impairment metrics | Server behavior tests cover competing users and reconnection invariants. Optional replay metadata improves recovery attribution. No real board, Linux `tc netem`, TLS deployment or maximum serial-rate measurement was performed by this worker. |

## Verification

- `.venv/Scripts/python.exe -m pytest tests/server -q --tb=short`: **42 passed** in 14.73 seconds after all fixes and the measurement marker. The suite was 31 tests before this follow-up; 11 new parameterized cases were added.
- `.venv/Scripts/python.exe -m ruff check virtualdevice/server tests/server`: **passed**.
- One existing upstream warning remains: Starlette deprecates its HTTPX TestClient integration. This is not counted as a test failure or hidden.
- `.venv/Scripts/python.exe -m pytest -q --tb=short`: **112 passed**, no skipped tests, one upstream warning, in 61.33 seconds. This includes the concurrent workers' changes available when the suite was collected; root owns final consolidated verification after all edits.

The coordinator remains a single-process service; multi-worker Uvicorn is unsupported. This audit establishes server behavior under the tested simulated/ASGI conditions, not physical firmware reliability or production network performance.
