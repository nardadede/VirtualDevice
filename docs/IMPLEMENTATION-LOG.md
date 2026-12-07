# Implementation ledger

Plan: docs/superpowers/plans/2026-10-11-virtualdevice.md

2026-10-11: Proposal extracted and page 2 visually inspected. Empty local workspace, no Git repository or detected Windows serial ports. Prior project decisions consulted; physical hardware remains unverified.

Ruling: User requested autonomous delivery without questions; proceed through design and plan using technical judgment. Work locally; no publication or physical device programming.
Ruling: Independent implementations can run concurrently in separately owned directories; shared interface is docs/PROTOCOL.md. Root owns integration and packaging.

| Tasks | Interface check | Result |
| --- | --- | --- |
| 1 / 2 | Agent authentication, welcome/resume, fenced commands, ACK, firmware journal | Single shared protocol; each message and state defined |
| 1 / 3 | HTTP, cookie auth, browser events and models | Shared endpoint and payload names; no frontend-only backend |
| 1 / 4 | Settings/create_app, env vars, static hosting | Root bootstraps known settings contract |
| 2 / 4 | Agent CLI and simulator image | Exact CLI and simulator format defined |
| 3 / 4 | Build output, same-origin routing | frontend/dist, Vite proxy for development |
| 1 | Tests and implementation | Auth/lease/replay/firmware ownership cases aligned |
| 2 | Tests and implementation | Adapter and journaling cases aligned |
| 3 | Tests and implementation | Real connection state and responsive behavior aligned |
| 4 | Tests and implementation | Network/browser/hardware evidence boundaries aligned |

2026-10-11 final verification: 88 Python tests passed (50.54s), 16 frontend tests passed, 4 Chromium acceptance tests passed (26.0s). Ruff, ESLint, TypeScript/Vite build, Python package build and Compose config validation passed. No skipped tests counted as success. One upstream Starlette/httpx deprecation warning remains.

Independent review: three original findings corrected (hello/welcome completion race, duplicate state process mutation, false firmware finality after Agent termination). Scoped rereview found and closed missing-journal manual-recovery regression. 13 focused reviewer tests passed; no unresolved findings within that review scope. The orphan-child mechanism is contained by unknown/quarantine/manual verification; it is not claimed to be process-tree termination.

Browser validation used real service/Agent processes and Chromium at desktop/mobile widths. Terminal, telemetry, firmware, roles, lease renewal and browser disconnection were exercised. Axe found no violations in the selected WCAG tags on the tested workspace. Final screenshots copied to artifacts/browser/.

Delivery: local demo restarted on 127.0.0.1:8000 using final code, two separate simulated Agents/four devices. Source, pinned dependencies, one-command startup, account CLI, deployment examples, ESP32 source and measurement harness are included. docs/VERIFICATION.md is the final evidence index. Hardware, actual two-computer Linux/netem, container execution, external TLS and hosted CI remain explicitly unverified. Docker engine was unavailable; Compose parsing alone passed.

## Proposal comparison and follow-up audit — 2026-10-11

User requested an autonomous item-by-item PDF comparison, fixes for omissions/bugs, and restrained proposal-aligned improvements. The three-page source was read again and mapped to 33 distinct requirements in `docs/PDF-COMPLIANCE.md`, keeping software evidence separate from physical acceptance and optional extensions.

Parallel Agent, server and frontend audits reproduced and corrected ownership, programming cancellation/quarantine, session revocation, malformed-input handling and delayed HTTP/WebSocket state races. A separate reviewer independently reproduced three further issues: missing-journal recovery bypassed a durable port marker, absent POSIX device identity selected a different lock, and JavaScript millisecond parsing discarded firmware timestamp precision. All three corrections were rerun against the original reproductions. Component reports preserve their own intermediate test checkpoints.

Root integration added a real private-CA HTTPS/WSS acceptance test, an isolated two-observer protocol-load benchmark, explicit Agent-versus-browser replay provenance and device availability intervals, a real GPIO34 ADC firmware example, Linux shared-lock service configuration and native namespace/netem experiment tooling. Native Linux execution remains unverified. The CI evidence exporter was checked with a temporary fixture; it exports measurements/counters only, excluding private SQLite files and diagnostic logs.

Final Python suite: **118 passed, 58.15s**, no skipped tests; one existing upstream Starlette/httpx warning. Frontend: **42 passed**, lint and TypeScript/Vite build passed. Chromium: **4 passed, 26.2s**, including desktop/mobile accessibility and real process/network interactions. Ruff and Python source/wheel build passed. Fresh screenshots were inspected and copied to `artifacts/browser/`. The demo was restarted on port 8000 with the corrected code; four simulated devices and live data were verified in the in-app browser.

Both ESP32 sketches cross-compiled successfully using stable Arduino CLI 1.5.1 and core 3.3.12. The real application binaries passed the production Agent validator; their generated bootloader and merged binaries were rejected. Compiled partitions and source/image SHA-256 values were recorded in `artifacts/firmware-build.json`. No physical port was opened and no physical flash/boot was performed. The final documentation-only independent check found no omitted mandatory PDF requirement or material contradiction in the 33-row matrix.

Finite protocol load profiles (50, 250, 1000 records/s for 5s, 128-byte payload, two observers) delivered every expected record without observed gaps/duplicates. This excludes physical UART and is not a maximum-capacity result. The current low-rate live measurement and benchmark JSON files are in `artifacts/`. Latest firmware compilation evidence, environment limits and remaining hardware/Linux acceptance are maintained in `docs/VERIFICATION.md`.

## Firmware integrity and rollback — 2026-10-19

Implemented the user's additional recovery requirement as a host-assisted ESP32 application-partition transaction: durable identity-bound backup before writing, SHA-256 flash readback before boot, verified automatic restoration on known-idle write/readback failure, and explicit same-job restoration after uncertain process/USB/power interruption. Network loss alone does not cancel local work. No bootloader A/B OTA, application health or physical power-loss guarantee is claimed.

Additive protocol fields expose phase, integrity, rollback status and backup hash. An authenticated operator endpoint requires a fresh exact-job hardware-idle attestation; pending backups cannot be bypassed through generic manual resolution. Simulator state survives restart and supports bounded write/verify/rollback fault injection. Documentation and the PDF matrix distinguish the new user request from the original proposal.

Independent review reproduced partial-terminal and two-step null-hash backup-disposition races. A shared complete-backup-evidence predicate now protects both transitions; original reproductions retain the recovery lock. Legacy journal migration, directory durability, cancellation/marker crash windows and misleading UI copy were also corrected. See `docs/firmware-rollback-review.md`.

Final frozen code: **257 Python tests passed (125.47s), 60 frontend tests, 5 Chromium tests (32.9s)**; Ruff, frontend lint/build, isolated source/wheel packaging and diff/link checks passed. Existing compiled Arduino images and full-partition padded backups passed the new parser; no recompilation or hardware access this turn. Desktop/mobile recovery screenshots were inspected. The local demo was restarted on port 8000 with the final source/build and confirmed two online Agents/four simulated devices. Native in-app UI automation was unavailable (kernel asset path error); the real Chromium suite and HTTP checks supplied the current UI/runtime evidence. Physical hardware, USB/power loss and Linux-host behavior remain unverified.

## Final item-by-item proposal audit — 2026-10-19

Re-read and visually checked all three original PDF pages; the unchanged source hash is recorded in `artifacts/final-audit-evidence.json`. Reviewed all six sections against 33 requirements and added direct source/test links to every matrix row. Statuses remain evidence-bounded: 18 software-verified, 12 partial, two missing physical acceptance, one optional. No mandatory requirement was omitted in the independent final review.

Reproduced and fixed two production races: authorization after waiting for the device lock now reads the current role/session, and stale Agent-list HTTP responses are fenced by browser connection generation and request revision. Added 12 server authorization cases, two real loopback application-heartbeat timeout tests and seven browser heartbeat/reconnect/poll tests. Independent review reran 32 focused Python tests and 19 hook tests without a remaining actionable finding.

Final frozen production source: **271 Python tests passed (130.84s), 67 frontend tests, five Chromium tests (34.5s)**. Ruff, frontend lint/build, standard isolated source/wheel build, Compose parsing, Bash syntax/help and diff/link checks passed. The 21 Python modules in the built wheel byte-match current sources. Current frontend asset is `index-DISZ6mBF.js`. Desktop/mobile screenshots were inspected; recovery remains exercised by the real-process Chromium suite.

Fresh two-observer finite load profiles delivered all 250/1250/5000 expected records at 50/250/1000 records/s without observed gaps or duplicates; this is loopback protocol evidence, not hardware or maximum-capacity evidence. Previous Arduino source/image hashes still match and real application/full-partition backup images pass the current parser. No physical port was opened and no firmware was recompiled this turn. Final demo was restarted and checked over HTTP with two online simulated Agents/four devices and the current JS asset. Hardware, two physical computers, native Linux/ARM/netem, Docker runtime, external deployment and hosted CI remain explicitly unverified.

## Hardware compatibility and first-use readiness — 2026-10-19

User asked for supported boards and assurance before connecting hardware. Reviewed official Espressif board/reset/serial/partition documentation and installed esptool5.5.0/Arduino3.3.12 behavior. Recommended ESP32-DevKitC-32E/WROOM-32E/4MB as the physical acceptance target; documented that the current demo only starts simulators and serial-only compatibility is conditional for other families.

Found and fixed two concrete blockers: application revision incompatibility previously passed because esptool only warns away from bootloader offsets; probe now supplies validated major/full revision evidence and prepare_update rejects incompatible images before flash reads or writes, preserving historical backup identity. Stock Arduino upload writes active boot_app0 metadata, incompatible with the erased-OTA-only route; added explicit sketch-local factory profiles instead of weakening the OTA guard. Both profiles reserve the upload gap and select a 2MiB factory partition on 4MB flash.

Final full Python suite **295 passed, 133.41s**, zero failed/skipped; Agent **131 passed**. Ruff, links, diff and standard Python package build passed; 21 wheel modules match current source. Independent revision review compared 13,824 combinations with installed esptool and found no mismatch; independent factory review checked Arduino selection precedence and exact bootloader factory behavior. Both examples genuinely recompiled with pinned Arduino tools; production preparation and full-backup image checks passed against actual merged-file bytes with simulated revision evidence. No physical port was opened, reset, or flashed; serial enumeration found none. Evidence: `artifacts/hardware-readiness.json`. Frontend and browser suites were unchanged and not rerun during this hardware-focused follow-up.
