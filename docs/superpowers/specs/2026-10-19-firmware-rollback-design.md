# Firmware integrity and rollback

User request: add integrity checks and rollback when firmware loading loses its connection. Prior authorization to implement autonomously remains applicable; no further approval gate is introduced. This changes Agent persistence, programming, the protocol and the console, so it is an architectural change within the existing ESP32 scope.

## Selected behavior

The existing fully buffered upload SHA-256 and ESP32 image validation remain. Before a physical write, read and validate the actual partition table at 0x8000, select the explicitly configured application partition and check the upload fits. Support classic ESP32 direct serial programming: factory app, or ota_0 with erased OTA selection metadata and no factory app. Reject an active/custom OTA selection rather than rewriting boot metadata. Reject overlapping, malformed, encrypted or unsupported partitions. No bootloader, partition table, OTA selector, NVS or other data writes.

Back up the complete selected application partition, require a valid previous ESP32 application image, bind the backup to the chip MAC, device ID, configured offset, partition/table identity and job ID, and persist it atomically with SHA-256 before any destructive write. Re-read the saved bytes before use. Retain bounded backup storage; never evict an unresolved job. No backup or uncertain metadata means no firmware write.

Keep the board in bootloader mode throughout backup/write/read-back. After writing, read back exactly the uploaded bytes and compare SHA-256. Reset into the application only after verification. On a known-idle write or verification failure automatically restore the previous complete partition and read it back again before reporting rollback success. Report the requested update as failed even when rollback succeeded. Integrity does not establish firmware boot health.

Network loss alone never cancels an already accepted local transaction. Local programming/verification/rollback completes independently and the journal reconciles at reconnect. Interrupted browser uploads never start a write. Agent termination or a failed restore leaves unknown/quarantine with durable backup; do not automatically write on process startup because a previous programmer may still be running. Once the Agent is online, an operator can attest the external programmer is stopped and explicitly retry restoration. Revalidate chip identity, partition layout, backup hash, matching job, current connection, fresh epoch and request deadline first. Missing USB/power cannot be repaired until hardware returns. Never advertise host-assisted restoration as power-fail-safe A/B OTA or validated boot rollback.

## Shared additive protocol

Existing job status values remain queued/running/succeeded/failed/unknown. Optional new fields on journal, hello jobs, flash_status, HTTP jobs and browser firmware events:

- phase: preparing | backing_up | writing | verifying | rolling_back | completed | recovery_required
- integrity: pending | verified | failed (new uploaded image read-back result)
- rollback_status: none | ready | running | succeeded | failed | unavailable
- backup_sha256: null or 64 lowercase hex characters

New transaction reports always carry these fields. Migrated historical journal entries retain legacy provenance and omit the fields on the wire. Legacy reports without fields remain readable and must never be displayed as verified read-back. status=succeeded on new reports requires integrity=verified. Restoring previous firmware ends status=failed, rollback_status=succeeded; failed restoration ends unknown/recovery_required and keeps the flash lock. Partial metadata must not erase previously known backup evidence. A pending backup requires all four metadata fields and its matching non-null hash in an authoritative terminal report before unlocking; partial reports cannot downgrade its disposition to none/unavailable.

POST /api/devices/{id}/firmware/{job_id}/rollback with {confirm_hardware_idle:true}: operator-only, online Agent (quarantined device may be offline), exact currently locked unknown job, backup available (ready/failed and non-null hash). Recheck session/role after taking the device lock. Invalidate any lease with a fresh epoch. Send type=rollback, device_id, job_id, epoch, confirm_hardware_idle=true, expires_at_ms, command_id, connection_id. Await receipt; return job with 202. Do not lose a terminal result that arrives before ACK; an uncertain receipt retains quarantine. Existing manual resolve must refuse bypassing a pending restorable backup. No endpoint to restore an arbitrary historical successful job.

Agent rollback starts asynchronously only for exact unknown journal job, idle local operation, matching durable backup and marker, current connection, newer epoch, unexpired request and explicit attestation. It must acquire the physical port without clearing its matching persistent marker; reject another owner or marker. Same task/port lifetime protections as programming. Simulator follows the same durable transaction states, clearly labelled simulated.

## UI and verification

Show phase, flash-byte integrity, rollback outcome and backup hash without calling the backup a proven-working version. Unknown jobs with backup expose Restore previous firmware using the existing idle attestation. Ordinary clear-lock recovery remains for legacy/no-backup unknown jobs. Disable writes while restoring and reconcile events/history after reconnect.

Tests first: backup-before-write ordering, corrupt backup/table/identity/oversize failures, read-back mismatch, restoration success/failure, cancelled subprocess, process restart, no premature reset, revoked sessions, cross-device job rejection, stale rollback requests, lost ACK and network loss. Include actual subprocess/network and Chromium flows with simulation; no physical port access. Real hardware, USB/power interruption, encrypted flash and A/B OTA are not verified by simulation.

References: https://docs.espressif.com/projects/esptool/en/latest/esp32/esptool/advanced-options.html ; https://docs.espressif.com/projects/esptool/en/latest/esp32/esptool/basic-commands.html ; https://docs.espressif.com/projects/esp-idf/en/stable/esp32/api-reference/system/ota.html
