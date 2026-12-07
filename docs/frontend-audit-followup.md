# Frontend proposal audit follow-up

Audit date: 2026-10-11. Baseline: `b87c50f`. Scope: `frontend/**`, compared with all three pages of the supplied proposal (`tmp/proposal.txt`) and `docs/PROTOCOL.md`. Existing visual design is preserved. No physical hardware, TLS deployment, cross-computer operation, or Linux network impairment is certified by this frontend audit.

## Proposal coverage

| Proposal item | Frontend implementation and evidence | Boundary |
| --- | --- | --- |
| §1 Single web interface for remote development boards | React console, inventory, selected workspace, Agent page, activity and setup help | Physical serial access is the Agent's responsibility |
| §1 Different compatible serial boards | Generic serial monitor and explicitly configured ESP32 firmware profile are distinguished; unsupported upload/reset controls are disabled | Additional board programmers remain optional; no STM32 flashing claim |
| §2 Device discovery, online/offline changes | HTTP inventory plus authoritative WebSocket snapshot/device updates, name/port/Agent search and status filtering | Real USB detection/unplug is tested outside this frontend scope |
| §2 TCP WebSocket, sequence recovery, heartbeat | Cookie-authenticated `/ws/browser`, `ws`/`wss` derived from page scheme, bounded terminal/telemetry buffers, sequence cursors, deduplicated replay, reconnect backoff and heartbeat timeout | Encryption depends on deployment; no frontend-only TLS claim |
| §2 Sign-in and session numbers | Login/demo gating, HTTP 401 and WebSocket session invalidation, acknowledged local epochs required for command controls | Server/Agent enforce authorization and stale-command rejection |
| §3 Multiple observers / one controller | All users can read; viewer actions remain disabled; operator control requires online device, live browser transport, current acknowledged epoch and unexpired lease | Browser unit tests do not prove cross-process mutual exclusion; root integration/browser tests cover simultaneous users |
| §3 Sensor readings separated from raw serial | Numeric telemetry cards and selectable recent-history charts, finite-value filtering, raw terminal preserved | Values are reported raw; no inferred physical units or sensor calibration |
| §3 Remote upload and temporary exclusive lock | `.bin`/nonempty/4-MiB checks, configured offset, explicit simulation labels, progress/history/hash display, lock-aware controls | Hardware programmer verification is outside browser scope |
| §4 Recover available logs after interruption | Resume uses last accepted stream/sequence; duplicates are discarded; missing ranges and process stream changes are visible | Retention is bounded; unavailable records are not claimed recovered |
| §4 Old commands must not run after reconnect | Disconnect discards local lease acknowledgements; command and reset requests are never automatically retried | Agent fencing remains authoritative |
| §4 Interrupted upload reconciliation | Firmware history is refreshed after reconnect; unknown-result recovery requires an operator, connected Agent and job-specific hardware-idle attestation | Manual recovery is never displayed as successful programming |
| §5 React UI, authentication, initial MVP | Implemented frontend pathways above, including LF/CRLF/no-ending serial commands and log download | Linux/Python/PySerial and hardware choice are outside frontend ownership |
| §5 Optional virtual COM, extra tools, ROS 2 | Not added | Consistent with optional proposal scope |
| §6 Real-board demonstration and network metrics | Compact measured browser recovery diagnostics were added to the serial footer | Real hardware, `tc netem`, throughput, delay and reconnect-time experiments remain separate evidence requirements |

## Confirmed bugs fixed

Each defect below was reproduced with a failing behavioral regression before its fix. Tests mount the actual React hook or workspace component and substitute only the external HTTP/WebSocket boundaries.

1. A delayed initial HTTP inventory overwrote newer WebSocket telemetry. HTTP refreshes now respect connection generations and live inventory revisions.
2. A reconnect snapshot could remove the selected device while leaving its nonexistent ID selected. Selection now falls back to a surviving device or the empty state.
3. Late firmware history and upload acknowledgements could downgrade newer job results. Job merges keep the newest `updated_at` for each job.
4. Reconnecting with an unchanged device selection left missed firmware results and activity absent indefinitely. Reconnect now refreshes both and merges live events without dropping them.
5. A late HTTP 401 from an unmounted console could sign out a replacement login. Unauthorized callbacks now belong to the mounted session lifetime.
6. A failed control release could restore its old epoch after the browser disconnected. Release success/failure paths now respect connection and request revisions.
7. A late failure from an old renewal could clear a newly acquired lease. Renewal failures now apply only to the operation that is still current.
8. The serial toolbar displayed LIVE from cached device state during a browser reconnect. It now presents the browser connection state and keeps command entry disabled.
9. The hardware-idle checkbox could remain accepted when a different unknown job became active. Attestation is now bound to the exact job ID.
10. Replay updated the chart/terminal but not the latest telemetry cards. Accepted replay records now update device telemetry too.
11. A delayed control acknowledgement could overwrite later serial measurements. Device snapshot merges preserve newer same-stream serial fields.
12. A delayed acquisition acknowledgement could revive an offline device and stale lease in the UI after an Agent disconnect event. Responses are checked against subsequently observed device/control state.
13. A delayed renewal acknowledgement could revive an expired lease after its release broadcast. The same observation fence rejects that obsolete response.
14. An empty stream restart announcement left old-stream chart samples visible. Device/snapshot stream reconciliation now clears those samples immediately and records the restart.
15. Malformed HTTP 200 responses became successful `null` results and crashed consumers. The API boundary now raises an explicit unreadable-response error and never retries the action.

## Modest proposal-aligned improvement

The existing serial status area now shows three measured diagnostics, without protocol changes:

- **Recovered records:** unique replay records after a previously accepted positive sequence cursor in the same stream. Initial history, duplicates, live frames and the first history batch of a restarted stream are excluded. Reopening a previously watched device can also recover records.
- **Sequence gaps:** observed jumps in accepted sequence numbers, counted as missing ranges rather than guessed missing-message totals. A server gap flag still produces a warning even when the browser cannot count its range.
- **Stream resets:** observed changes of the device stream identifier since this console opened.

Recovery/gap counters belong to the current device stream and reset with that stream. Stream-reset totals belong to the current console session. Clearing the terminal removes displayed records and its current gap banner but retains cursors, charts and diagnostic counters. The status tooltip explains the measurements. These are not transport-latency, physical-loss-rate or benchmark claims.

## Verification

- `npm test`: **39 passed**, four files; baseline was 16 tests. New coverage includes the races above, diagnostic counting and actual serial form submission for none/LF/CRLF, preserving exact command text and never automatically resending an uncertain command.
- `npm run lint`: passed without warnings/errors.
- `npm run build`: TypeScript and Vite production build passed.
- Installed `@testing-library/react` and `jsdom` as development dependencies, with lockfile. `npm install --package-lock-only` audit reported zero vulnerabilities. Node engine minimum is now 22.13 to match jsdom; existing Node 24/26 branches remain accepted.
- Final local production JavaScript at this checkpoint: `frontend/dist/assets/index-BegfU5MA.js`.
- Real browser interaction, responsive screenshots and accessibility verification are owned by the root integration pass. The React/jsdom results above do not substitute for them.

Follow-up integration checkpoint: an independent reproduction found that `Date.parse` lost firmware timestamp microseconds. Root added precision-preserving comparison and terminal-state tie handling, with three additional regressions. The complete frontend suite now has **42 tests across five files**; lint/build and four real Chromium acceptance tests pass. Final production bundle: `index-rSZ7FQ81.js`. See `docs/VERIFICATION.md` for the consolidated results.
