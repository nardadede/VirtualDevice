# Firmware Rollback Implementation Plan

> **For agentic workers:** Use superpowers:subagent-driven-development or superpowers:executing-plans to implement task-by-task; prior user authorization selects autonomous execution.

**Goal:** Protect ESP32 serial updates with durable backup, explicit read-back integrity and honest rollback/recovery outcomes.

**Architecture:** Host-assisted application-partition transaction in the Agent; additive job metadata; authenticated recovery endpoint and console. Network disconnect does not cancel local work; process/hardware interruption remains quarantined until safe restoration.

**Tech Stack:** Existing Python/FastAPI/PySerial/esptool/SQLite, React/TypeScript, pytest and Playwright.

**Spec:** docs/superpowers/specs/2026-10-19-firmware-rollback-design.md

## Global constraints

- Use exact additive field and enum names in the spec; do not change existing terminal status meanings.
- Physical board accesses are not authorized by test fixtures; use simulated devices and bounded fake programmer subprocesses.
- Preserve upload SHA-256, current connection/epoch/deadline fences, lifetime port lock and crash quarantine.
- No success from return code alone; no data-region or boot-selection writes; no automatic startup restore.
- Do not claim A/B OTA, boot health or power-fail guarantees.

## Review focus

- Same serial path with a different chip must reject restore (Agent identity tests).
- Disk failure before/after manifest commit must never cause an unbacked write (Agent persistence tests).
- Partition offset/length, overlap, checksum and OTA selector must be validated (Agent partition tests).
- Lost receipt or stale terminal snapshot must not unlock an ongoing restore (server/network tests).
- Old job selection/checkbox and late HTTP responses must not target another job (frontend tests).

### Task 1: Agent transaction and persistence

Files: virtualdevice/agent/{adapters,runtime,journal,port_lock}.py; focused new firmware transaction/backup module(s); tests/agent/test_rollback.py.

Produces exact new metadata and rollback frame semantics in the spec. Existing adapter.flash(data,progress) stays usable; transaction-specific operations may be added without weakening low-level process cleanup.

- [x] Add and observe failing tests for backup/write/verify/restore ordering, corruption, partition selection, identity, cancellation, restart and retry.
- [x] Implement durable bounded backup store and fail-closed partition validation.
- [x] Implement physical and simulated transactions, progress metadata and explicit recovery.
- [x] Run .venv/Scripts/python.exe -m pytest tests/agent -q; all pass.

### Task 2: Server protocol and authorization

Files: virtualdevice/server/{coordinator,app,models}.py and tests/server/test_server_rollback.py. Consumes Task 1 metadata and produces the rollback POST endpoint.

- [x] Add failing tests for metadata validation/persistence/reconnect, exact job ownership, revoked session, unsupported/duplicate restore, late ACK and pending-backup resolve rejection.
- [x] Implement additive job fields, authenticated rollback dispatch and lock-safe state transitions.
- [x] Run .venv/Scripts/python.exe -m pytest tests/server -q; all pass.

### Task 3: Console

Files: frontend/src/{Workspace,model,useLab}.* and tests. Consumes the shared metadata and endpoint unchanged.

- [x] Add failing tests for phase/integrity/rollback rendering, safe retry controls and job-bound attestation.
- [x] Implement clear status labels and restoration action with no false hardware/boot claims.
- [x] Run npm test, npm run lint, npm run build in frontend; all pass.

### Task 4: Integration, review and delivery

Files: tests/integration/test_firmware_transactions.py, qa/tests, examples/firmware, docs/PROTOCOL.md, docs/FIRMWARE-RECOVERY.md, relevant existing guides.

- [x] Add network tests: disconnect during flash, failed verification with automatic restoration, restart and explicit retry; observe failures before integration is complete.
- [x] Run full Python, frontend and real Chromium acceptance suites; inspect desktop/mobile recovery UI.
- [x] Independent review of transaction state, destructive-write guards, authority and evidence limits; fix verified findings.
- [x] Update documentation/results, package build and diff checks; commit only task files and leave a working local demo.
