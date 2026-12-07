# Coordinator implementation report

Implemented `virtualdevice/server` and `tests/server`; no other worker's source files changed. All browser HTTP routes, authenticated browser WebSocket, per-Agent authenticated WebSocket, SQLite users/sessions/epochs/jobs/activity, bounded serial replay/subscriber queues, static frontend serving, and local account administration are available.

## Verification

- `.venv/Scripts/python.exe -m pytest tests/server -q`: **31 passed** in 8.37 seconds after quarantine-recovery review fixes. The only warning is Starlette's upstream deprecation of its HTTPX TestClient integration; the application does not emit warnings.
- `.venv/Scripts/python.exe -m ruff check virtualdevice/server tests/server`: **passed**.
- Final complete project run: **84 passed** in 38.14 seconds after quarantine-recovery and recovery-terminal-result fixes. The root worker owns consolidated delivery results. One transient concurrent-development run had two measurement-tool tests fail because root had written the RED tests before creating `scripts/measure.py`; both later passed and no failure was omitted from this report.
- Coordinator tests cover authenticated cookie sessions, real password login, disabled accounts, bootstrap password preservation, CLI provisioning, same-account session isolation and concurrent acquisition, operator/viewer permissions, Agent-key/identity ownership, bad Origins, acknowledgement timeout and success, release/expiry fencing, heartbeat disconnection, logout/socket revocation, deduplication/stream gaps/telemetry, bounded serial logs/slow subscriber queues, firmware upload limits/exclusive locking/reconnect and restart reconciliation/manual recovery, malformed frames, HTTP size/validation errors, and static route traversal.
- No physical ports, real ESP32 programming, WAN/TLS deployment, or Linux network impairment were exercised by this worker. Root has separately reported real-network tests against simulated Agent subprocesses; that remains root's evidence to consolidate.

## Interfaces and operational details

Protocol v1 in `docs/PROTOCOL.md` is implemented. `Settings` also supports bounded test/operational tuning: `lease_seconds=30`, `ack_timeout=5`, `heartbeat_timeout=30`, `session_seconds=86400`, `log_capacity=2000`, and `browser_queue_size=256`. Normal environment configuration remains exactly the documented names. Application lifespan owns SQLite and coordinator resources; `app.state.store`, `app.state.coordinator`, and `app.state.settings` are available for integration diagnostics during the lifespan. Importing the global ASGI `app` does not create a database until startup.

Device operation locks are separate from acknowledgement processing. Successful acquisition, release, serial command and reset require an Agent ACK; commands are never retried. Agent disconnection, server restart or missing Agent journal entries retain uncertain firmware locks. A flash ACK confirms startup only; terminal `flash_status` or an authenticated matching journal result determines completion. Lost ACK/disconnection produces an `unknown` job instead of an assumed failure or unlocked device. Duplicate Agent identities are rejected while the prior connection remains active; Agent reconnect/backoff must wait for its old connection to close or heartbeat timeout.

Root review found and the worker corrected a terminal-result-versus-lost-ACK race: an authoritative `succeeded`/`failed` result now wins even when the receipt times out or a late contradictory ACK arrives. Device descriptor inventory is durable; restart restores devices and Agent diagnostics offline, removes all controllers, increments durable epochs, resets in-memory replay cursors, and requests complete retained Agent replay. Gap diagnostics are cursor-sensitive: clients that have caught up do not keep reporting an old sequence loss.

A further reproduced expiry race is protected: when an expiry scan yields while sending one device's revoke, it checks lease identity before handling other entries from its earlier snapshot. A concurrent renewal therefore cannot be revoked using the stale lease entry. The regression uses the real coordinator and ACK handling with controlled socket scheduling.

Additional recovery route agreed with root: `POST /api/devices/{device_id}/firmware/{job_id}/resolve` with JSON `{"confirm_hardware_idle": true}`. Operator role, connected authenticated Agent and exactly the device's unknown locked job are required. It issues a newer inactive `control` frame with `verify_idle:true` and that exact `job_id`, and awaits Agent ACK. The Agent must reject the ACK when a firmware task/device operation lock is active, and validate the matching unknown local job before clearing quarantine. The result is marked `failed` for history display with the explicit message **Manually resolved; previous outcome unknown** and a separate manual-recovery audit; it does not claim the previous programming outcome is known. If authoritative terminal status arrives while the idle ACK is pending, its actual status/message is preserved instead.

An interrupted Agent process may leave an esptool child alive. Operator attestation therefore must include checking/stopping any surviving programmer process and confirming hardware is idle; a new Agent cannot infer that from its own idle task list. A quarantined serial descriptor stays offline intentionally. Only this exact inactive/idle-recovery operation may bypass descriptor `online:false`, while the authenticated Agent must exist and remain the same connection before and after ACK. Normal acquisition, reset, commands and flash retain all original online/lease checks. Recovery does not fabricate an online descriptor: the Agent must reopen serial and report its actual inventory before normal control becomes available.

Local administration uses the configured `VD_DATABASE`:

```
python -m virtualdevice.server.users create --email person@example.test --name Person --role viewer --password-env VD_NEW_PASSWORD
python -m virtualdevice.server.users list
python -m virtualdevice.server.users disable --email person@example.test
```

Omit `--password-env` for a hidden password prompt. Create refuses existing accounts and never overwrites passwords. Disable preserves the account/audit identity while rejecting subsequent login and revoking stored sessions; online controls/browser sockets are fenced by normal session revalidation. No web administration surface was added.

HTTP errors have human-readable `detail` strings. Raw browser mutation Origins are checked if supplied; browser WebSocket Origin is mandatory and must exactly match the allowlist. JSON request bodies are capped at 64 KiB; firmware multipart transfer is capped at 4 MiB plus bounded multipart overhead, and the actual file is capped at exactly 4 MiB/nonempty/.bin. Passwords and Agent keys are never returned in public payloads.

## Limits

This is intentionally a single coordinator process; multiple Uvicorn workers are unsupported. SQLite jobs are durable; recent serial buffers are in memory and visible gaps occur after coordinator restart or eviction. Audit history is bounded to 10,000 entries; the firmware history endpoint returns the latest 100 jobs. Recovery requires an explicit operator attestation plus the Agent's live idle verification; automatic recovery on uncertain network state is prohibited.
