# Independent implementation review

Reviewed 2026-10-11, against the uncommitted working implementation (base documentation commit c0baec1). Read-only review except this report and harmless reproducers under `tmp/`. Scoped independent rereview completed after the owners applied corrections. **All three original findings are resolved on the inspected implementation. No unresolved actionable finding remains in this rereview scope.** The original findings below are retained as historical evidence.

## Original confirmed findings (all resolved)

### Resolved P1: An Agent restart declares firmware finished while its child process can survive

Location: `virtualdevice/agent/journal.py:24`, with `virtualdevice/agent/adapters.py:150-152` and `168-171`.

A forced parent-process termination bypasses the Python exception cleanup that kills esptool. On Windows, the subprocess survives the Agent. The next Agent unconditionally changes a journalled running job to terminal `failed`; the coordinator accepts that report and removes the firmware lock. This treats an unknown, potentially still-active operation as complete. Ordinary cancellation cleanup does not cover process death.

Evidence from the reviewed implementation: `.venv/Scripts/python.exe tmp/review_orphan.py` ran the then-current `SerialAdapter.flash` subprocess path with harmless Python child arguments, terminated its parent, then reopened the journal. The command applies to that implementation. Output:

```text
Restarted journal status: failed
esptool-path harmless child survives parent termination: True
```

No real serial port is opened; the exact child PID is cleaned up by the reproducer. Preserve interrupted jobs as `unknown` until explicit hardware-idle recovery, or implement and verify child-process lifetime containment. Do not report terminal completion just because the parent restarted. The manual-recovery message and documentation must require checking for a surviving flasher if containment is not implemented.

### Resolved P2: Firmware completion during the reconnect handshake is never reconciled

Location: `virtualdevice/agent/client.py:34-40`; `Agent.connected` clears the queue, while `publish` drops events when there is no connection ID.

If a flash is still running when `hello` is serialized, then finishes before `welcome` arrives, its terminal status and reopened-port inventory are dropped. The server sees only the old running journal snapshot. Subsequent heartbeats do not resynchronize jobs, so the firmware lock remains indefinitely until another reconnect; manual recovery is unavailable while its status stays `running`. Simulator inventory can also stay offline because it has no periodic discovery loop.

Evidence: `.venv/Scripts/python.exe tmp/review_repro.py` holds the flash behind an event, receives a real WebSocket hello with `running`, lets the flash finish before sending welcome, and observes a healthy heartbeat session with no terminal status:

```text
HANDSHAKE hello=running, local terminal=succeeded, delivered terminal= []
```

After welcome, send a fresh inventory and journal snapshot, with ordering that also preserves transitions occurring during replay. Add a regression that deliberately completes firmware between hello and welcome.

### Resolved P2: A duplicate Agent launch mutates the live process's firmware journal

Location: `virtualdevice/agent/journal.py:10-24`.

The journal checks Agent identity but does not lock the state directory for a process lifetime. A second Agent using the same ID and state directory opens the same database and changes the first process's running jobs to failed before the coordinator rejects its duplicate WebSocket. A reconnect from the first process can now falsely publish that failure; the coordinator will ignore its eventual success because terminal jobs are immutable.

Evidence: the second portion of `tmp/review_repro.py` opens two journals for the same identity, keeping the first open with a running job. The first journal immediately observes:

```text
status: failed
message: Agent process interrupted firmware programming; inspect device before retrying
```

Acquire an OS-backed exclusive state-directory lock before any database recovery or serial access, hold it throughout Agent lifetime, and reject the second launch without mutation. A different Agent identity must remain rejected as before.

## Final scoped rereview and evidence

Independently reread the changed Agent runtime, client, journal, new state lock, coordinator receipt/recovery path, matching tests, implementation report, and recovery UI/documentation.

- **Orphan/false-terminal finding resolved by uncertainty and quarantine.** Startup now preserves interrupted jobs as unknown and creates quarantine before discovery/readers. Both simulator and real-device construction apply it; the read loop and control fence prohibit access. Normal release cannot remove it. Exact matching, inactive, explicit recovery confirms no local operation and persists the manually abandoned result while retaining the prior outcome as unverified. Other unknown jobs on that device retain quarantine. The coordinator can send this narrowly defined recovery fence through a connected Agent while its serial device remains offline. The original harmless-child reproducer now reports `Restarted journal status: unknown` and `esptool-path harmless child survives parent termination: True`. This verifies truthful handling, **not** child-process termination. The UI and deployment documentation explicitly require the operator to stop surviving programmers and verify hardware idle.
- **Handshake finding resolved.** Immediately after connection setup, the client captures inventory and journal synchronously, then sends that snapshot directly before serial replay. Transitions after the capture enter the bounded queue; transitions between hello and welcome are reconstructed from the journal. The real-WebSocket regression deliberately completes firmware before welcome and verifies both succeeded status and reopened inventory arrive.
- **Duplicate-process finding resolved.** The process lifetime OS lock is acquired before SQLite or device access and is noninheritable. Actual-process tests reject a second live owner without modifying its running job, then verify ownership release after close and abrupt process death. Windows uses bounded retry for kernel cleanup after termination.

The first rereview found one regression in the exact-job guard: a server-side unknown job absent from the Agent journal could not be manually resolved. The owner corrected this narrowly: a bounded absent ID is accepted only for inactive idle verification when that device has no local quarantine or unknown job. Wrong-device/known-nonunknown jobs remain rejected, and missing IDs never clear existing quarantine. No programming outcome is fabricated for the absent job. The independent `tmp/review_missing_job.py` reproducer changed from rejected ACK to `ok: True`; the actual-process integration confirms server control remains blocked until explicit resolution, then can be acquired.

Final independent focused run:

```text
.venv/Scripts/python.exe -m pytest tests/agent/test_state_lock.py tests/agent/test_recovery.py tests/agent/test_client.py tests/integration/test_network.py::test_interrupted_firmware_quarantines_port_until_explicit_recovery tests/integration/test_network.py::test_unknown_firmware_with_missing_agent_journal_can_be_manually_resolved -q
13 passed in 7.75s
```

An intermediate run had 12 passes and one assertion failure solely because the new integration expected the word `unverified` while the server correctly said `previous outcome unknown`; after the owner corrected that expectation, all 13 passed. No test failure is represented as a pass. The earlier 77-test full-suite result below refers to the earlier snapshot; root owns the final complete-suite/build/browser verification.
## Additional frontend issue communicated during review

`frontend/src/useLab.ts` originally handled serial frames only in `streams`, while `Workspace.tsx:29,127` rendered latest values from `devices[].latest_telemetry`. A viewer of a simulator could therefore see indefinitely stale latest-value cards despite live chart samples. This was sent to the frontend owner; by the subsequent inspection, the serial handler had been updated to call `updateDeviceFromSerial`. Browser confirmation and the owner's regression tests remain with the root/frontend QA work.

## Scope and limits

Inspected the complete server coordinator, HTTP/WebSocket handlers, models, SQLite store, Agent runtime, serial/flash adapters, transport, buffer, configuration and journal; relevant server/Agent/integration tests; frontend live-state and workspace rendering; demo supervisor, setup/launch scripts, measurement script, Docker/Caddy and service configuration, and CI workflow. Checked the shared protocol and design scope.

No additional actionable finding was established for lost start ACK versus terminal firmware status, durable coordinator locks and matching-job reconciliation, stale connection/epoch/deadline checks, session-specific ownership, ordinary serial-worker cancellation, replay sequence gaps, or bounded outbound queues. This is an evidence-limited code review, not physical-hardware certification. Physical ESP32 programming, multi-computer network impairment, hosted CI, and Docker execution were not performed by this reviewer. Harmless local subprocess and real-WebSocket reproducers were executed as described above.

Independent full-suite result: `.venv/Scripts/python.exe -m pytest -q` completed with **77 passed, 1 warning in 44.06s**. The warning is the installed Starlette TestClient/httpx deprecation. No production source was modified by this reviewer.
