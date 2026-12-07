# Frontend implementation

Delivered a React 19 + strict TypeScript + Vite console, using the same-origin API and authenticated browser WebSocket defined in `docs/PROTOCOL.md`.

- Email/password login, opt-in operator/viewer demo login exposed only when `/api/meta` enables demo, logout and session-expiry handling.
- Responsive device inventory/search/status filters and selected-device workspace; Agents, Activity and Get started screens.
- Actual serial records, simulator/hardware labels, pause/resume, clear, bounded display and downloadable retained logs; UTF-8 command validation and explicit LF/CRLF/no-ending commands; Agent-confirmed reset.
- Session-specific acquired epochs, 10-second renewals and lease countdown; viewer/offline/flashing/recovery restrictions. Reconnect invalidates local ownership. Pending renewals cannot re-enable ownership after an explicit release or connection change.
- Backoff/jitter reconnect, ping heartbeat, sequence replay/deduplication, visible gaps/stream resets; 1,000 retained serial records and 600 finite telemetry samples per visited device. At most 300 terminal rows rendered.
- Accessible SVG chart with dynamic reported metric fields and 1/5/10-minute filters; no invented hardware measurements or unsupported units.
- Firmware .bin validation, 4 MiB cap, configured offset, multipart upload, actual job progress/outcomes/SHA-256/history. Unknown-job recovery uses explicit hardware-idle checkbox and the operator-only resolve endpoint; response is a `FirmwareJob`.
- Production build, favicon, development proxy to `127.0.0.1:8000`, dependency lock and scripts for dev/build/typecheck/test/lint. Node 22.12+ supported; dependencies checked against live npm metadata.

Verification: `npm run typecheck`, `npm test` (16 tests), `npm run lint`, and `npm run build` executed. Model tests were observed failing before replay/control/telemetry implementations; API boundary tests cover 401 preservation, malformed 503/no retry and browser-controlled multipart headers. Root-added recovery eligibility test is preserved.

Browser accessibility correction: the existing Playwright test first exposed invalid tablist children and low text contrast. Tablist now contains only tab buttons, reset is a sibling, and tabs implement roving focus with ArrowLeft/ArrowRight/Home/End. Icon-only mobile navigation, brand and reset have explicit accessible names. Foreground colors retain their hues with stronger contrast on the light workspace and dark rail/terminal; chart labels and login captions also use readable colors. `npm test -- --grep "desktop and phone"` from `qa` passed against a separate real demo server on port 8766: axe reported zero WCAG A/AA violations at 1440 and 390 pixels, and neither width produced document overflow. Desktop and mobile full-page screenshots were visually inspected. Other browser/device integration verification remains owned by the root task.

Interface extension: operator-only `POST /api/devices/{id}/firmware/{job_id}/resolve` with `{confirm_hardware_idle:true}` as coordinated with the server. Otherwise no protocol deviations. Browser charts are a bounded recent window, not durable historical analytics. Google Fonts enhance typography when reachable; installed sans/monospace fallbacks remain usable offline.
