# Independent PDF audit follow-up review

Date: 2026-10-11. Baseline: `b87c50f`; reviewed concurrent working-tree follow-up changes and new files. Read the Agent, server and frontend audit follow-up reports and actual implementation/tests. **Three additional P2 defects were independently reproduced, corrected by the owners, and independently verified as resolved. No unresolved actionable finding remains in this bounded follow-up review.** No production source was edited by this reviewer. Reproducers use temporary fake port names, OS locks and harmless code; no physical serial port was opened or programmed.

## Confirmed findings (resolved after independent rereview)

### Resolved P2: Missing-journal recovery acknowledged without reconciling the shared port marker

Original location: `virtualdevice/agent/runtime.py`, `_control`, where `recover_programming` was called only for `recovery_job` found in the local journal.

A forced Agent interruption leaves a durable `programming.json`. If its journal is unavailable and the same Agent reconnects with a replacement state directory, the server still has the unknown job. An exact, explicit `verify_idle` recovery returned success for that missing local job without checking/removing its matching physical-port marker. The server then cleared the job lock, leaving the port blocked and eliminating the UI recovery action.

Independent reproducer: `.venv/Scripts/python.exe tmp/review_marker_recovery.py`. At discovery it returned `ok: True` with `persistent_port_marker=True`, followed by `Serial port firmware outcome is unknown`. This executes the actual `Agent.handle`, `SerialAdapter` recovery and `PortLock` with an unopened fake port. The marker is cleaned up afterward.

Correction requested: reconcile the exact physical-port marker before acknowledging either known-journal or missing-journal manual recovery. A different marker job must reject the acknowledgement; absence of both journal and marker may acknowledge only idle state without inventing a result.

### Resolved P2: POSIX unplugging changes the identity used to find a persisted programming marker

Original location: `virtualdevice/agent/port_lock.py`, `port_identity`, and `SerialAdapter.recover_programming`.

For an attached character device, identity uses `st_rdev`; after unplug it falls back to the canonical pathname. Concrete sequence: restart the original Agent with the USB device present so discovery creates a quarantined device without opening it; then unplug it and request explicit recovery. Reconstructing the port lock under the pathname identity misses the old marker. Recovery can return success while the original marker survives, so replugging finds a blocked port after the journal and server job were resolved.

Independent reproducer: `.venv/Scripts/python.exe tmp/review_port_identity.py`. A `Path.stat` double changes from character-device metadata to FileNotFoundError; actual port identity, marker and adapter recovery code run. Output at discovery showed `device:987654321` becoming a pathname, successful recovery with the original marker still present, then `REPLUG STILL BLOCKED`. This is a deterministic exercise of the POSIX identity algorithm on Windows, not a claim of executing Linux USB unplug/replug.

Correction requested: retain the original stable identity, or fail closed when that identity cannot be established during recovery and require the board to be reattached before clearing the marker. Do not silently resolve using a different empty lock directory.

### Resolved P2: Firmware merge loses timestamp precision and can restore an older running state

Original location: `frontend/src/model.ts`, `mergeJobs` timestamp comparison.

The server emits ISO timestamps with microseconds. `Date.parse` truncates them to milliseconds. A delayed HTTP history item at `.123100` therefore compares equal to an already received terminal item at `.123900`; the `>=` condition replaces the newer succeeded/failed job with the older running item. Back-to-back progress and completion can occur within one millisecond, leaving the UI showing an active job after completion until a later refresh.

Independent reproduction imported the actual TypeScript module with Node's type stripping, then called `mergeJobs([succeeded at 2026-10-11T00:00:01.123900+00:00], [running at 2026-10-11T00:00:01.123100+00:00])`. The returned job was `running` at `.123100`.

Correction requested: preserve the complete precision of the canonical server timestamps (or parse fractional seconds without truncation) and add a same-millisecond stale-history regression.

## Reviewed without an additional actionable finding

- Machine-wide ownership acquisition and retention across serial close/programmer/reopen, fail-closed permission errors, canonical aliases, durable interruption markers.
- Shielded subprocess creation, cancellation cleanup, process termination checks and pipe draining after a progress callback fails.
- Startup cleanup and state-directory ownership release.
- Recovery session/role revalidation after the device lock, malformed bodies/credentials/frames, telemetry overflow handling, bounded socket close and maintenance continuity.
- Frontend mounted-session/connection generations, control observation fencing, stale release/renewal handling, stream resets, exact-job recovery attestation and replay telemetry updates.

This is a bounded follow-up correctness review; it does not certify physical firmware operation, a deployed Linux/Caddy installation, actual two-machine use, network impairment results, or maximum hardware serial throughput. Root owns final complete-suite/build/browser and PDF acceptance evidence.

## Verification status

- Initial independent frontend execution: `npm test`, **39 passed** in four files.
- Initial focused Python execution during the owner's in-progress regression: **38 passed, 1 failed**. The failure was the new POSIX missing-device recovery test reproducing the second finding above; it was not counted as a pass. The fixed-source rerun is recorded below.

## Final correction verification

1. **Missing-journal marker reconciliation:** `_control` now calls `recover_programming(request["job_id"])` before epoch mutation/ACK for both known unknown jobs and permitted missing-journal recovery. Wrong physical marker jobs reject acknowledgement. Independent rerun of the original `tmp/review_marker_recovery.py` now reports `ok: True` and `persistent_port_marker=False`; the subsequent idle check no longer fails.
2. **Absent POSIX identity:** recovery that must acquire a new port lock requires the original device to be present; unavailable identity raises before the marker/journal are changed. A regression first asserts a character-device `device:` identity, then removes the stat identity, verifies recovery is rejected with quarantine and unknown outcome retained, then simulates reattachment and verifies exact recovery plus serial-double reopening. This closes the concrete absent-device fallback. Actual Linux USB behavior remains unexecuted.
3. **Firmware timestamp ordering:** `compareTimestamps` compares milliseconds plus the remaining microseconds, retaining timezone parsing. On an exact tie, an existing terminal result cannot be replaced by an active result. The original direct actual-module reproduction now returns `succeeded` at `.123900`, retaining the newer result. Added regressions cover submillisecond stale results, timezone/precision equivalence and exact ties.

Independent final focused Python execution:

```text
.venv/Scripts/python.exe -m pytest tests/agent/test_port_lock.py tests/agent/test_flash.py tests/agent/test_client.py tests/server/test_audit_followup.py -q
39 passed, 1 warning in 10.83s
```

The warning is the existing upstream Starlette/httpx TestClient deprecation. This selected run exercises actual competing processes, durable marker recovery, cancelled launches/pipe cleanup, WebSocket startup/replay and the server follow-up regressions. Root performs the complete suite after all parallel edits settle.

Independent final frontend execution in `frontend/`:

```text
npm test
Test Files 5 passed (5)
Tests 42 passed (42)
Duration 1.79s
```

The actual application module was also imported directly with Node type stripping for the original microsecond reproduction; its corrected result was checked independently of the owner's test assertions. No application code or another owner's files were modified by this reviewer.
