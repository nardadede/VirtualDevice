# VirtualDevice protocol v1

This is the shared implementation contract. All JSON timestamps are UTC ISO 8601, unless a field explicitly ends in `_ms` (Unix epoch milliseconds). IDs are bounded opaque strings. Field names below are authoritative. Additional diagnostic fields are allowed. HTTP errors use `{ "detail": "Human-readable explanation" }`.

## Company directory and workspace routes

The company directory serves `/api/meta` with `company_directory:true` and `legacy_workspace_available`. `POST /api/companies` accepts `{workspace_name,name,email,password}` and returns `{slug,workspace_url}` with status 201. The account becomes the administrator of the new workspace. `GET /api/companies/{slug}` resolves a company code to `{slug,name,workspace_url}`.

Prefix the workspace API and WebSocket routes below with `/s/{slug}` in a company workspace. The browser and Agent use the same workspace prefix. The browser sends the site origin without the prefix and the workspace session cookie is scoped to that workspace. The local demo uses unprefixed routes.

## Browser HTTP API

- `GET /api/health` -> `{status:"ok",version:string}` (no auth).
- `GET /api/meta` -> `{demo_mode:bool,version:string,workspace_name:string|null,workspace_setup_available:bool}` (no auth).
- `POST /api/auth/login` `{email,password}` -> `{user:User}`. Sets the HttpOnly/SameSite=Strict session cookie. The name is `vd_session_{slug}` in a company workspace and `vd_session` on the unprefixed routes.
- `POST /api/auth/activate` `{token,password}` -> `{user:User}` and starts a session. The single-use invitation token is valid for 24 hours and belongs to one workspace.
- `POST /api/auth/demo` `{role:"operator"|"viewer"}` -> `{user:User}` in demo mode ONLY; same cookie. Demo login UI is available only if meta.demo_mode.
- `GET /api/auth/me` -> `{user:User}` or 401.
- `POST /api/auth/logout` -> `{ok:true}`; revoke session and held leases.
- `GET /api/members` -> `{members:Member[]}`. `POST /api/members` `{name,email,role}` -> `{member,invitation_url}`, 201. The invitation lets the invited member choose a password. A new account starts with an empty restricted card policy.
- `PATCH /api/members/{id}/role` `{role}` -> `{member}`. `POST /api/members/{id}/invitation` -> `{invitation_url}`, 201, for a pending account. The new invitation invalidates the old one. Member management requires the workspace administrator. Changing an active member’s role ends their existing sessions and releases their card control.
- `GET /api/devices` -> `{devices:Device[],restricted:bool}`, filtered by the current user's card access.
- `GET /api/devices/{id}` -> `Device`.
- `POST /api/devices/{id}/control` -> `{epoch:int,expires_at:string,device:Device}`. Operator only. Acquires/renews lease belonging to this login session; 409 if another session controls; requires online Agent confirmation.
- `DELETE /api/devices/{id}/control` -> `{ok:true,device:Device}`; own lease only. Reject release while flashing.
- `POST /api/devices/{id}/commands` `{epoch:int,text:string,line_ending:"none"|"lf"|"crlf"}` -> `{command_id,ok:bool,message:string}`. Await Agent receipt/result. 409 for wrong epoch/owner, 403 for viewer, 503 offline, 504 uncertain timeout. No retry.
- `POST /api/devices/{id}/connection-test` takes `{epoch:int}` from the operator who controls the board. It sends one LF-terminated `ping` and returns `{status,message}`. A fresh `pong` after the confirmed transmit record on the same serial stream gives `responded`. An intact stream with no matching reply by the four-second deadline gives `no_reply`. A missing transmit record, stream interruption or older Agent without transmit evidence gives `inconclusive`. Command authorization and uncertain-write errors follow the ordinary command route.
- `POST /api/devices/{id}/reset` `{epoch:int}` -> same command result. The server rejects reset on physical serial-only ports with HTTP 409.
- `GET /api/devices/{id}/logs?after=0&stream_id=...&limit=500` -> `{records:SerialRecord[],stream_id:string,oldest_seq:int,latest_seq:int,gap:bool}`. Max limit 2000.
- `GET /api/devices/{id}/firmware` -> `{jobs:FirmwareJob[]}`.
- `POST /api/devices/{id}/firmware` multipart `file` and `epoch` -> `FirmwareJob`, 202. Send a nonempty .bin up to 4 MiB for the ESP32, STM32 and simulator profiles. A physical Arduino Uno R4 Minima requires a raw `.uno-r4-minima.bin` sketch linked at 0x4000 (maximum 245,760 bytes). A physical Arduino Uno R3 requires a sketch-only Intel HEX .hex file up to 128 KiB of text. Bootloader exports containing `with_bootloader` or `with-bootloader` are rejected. The server computes SHA-256 and forwards the basename and original bytes. The Agent validates the target, format and application address range. A serial-only port returns HTTP 409 before dispatch.
- `POST /api/devices/{id}/firmware/{job_id}/resolve` `{confirm_hardware_idle:true}` -> updated `FirmwareJob`. Operator-only explicit recovery for an unknown job, online Agent required. New inactive control epoch with `verify_idle:true` must receive ACK proving no Agent operation is active. Audit records manual resolution and the prior outcome remains unknown; do not portray it as a verified programming result.
- `POST /api/devices/{id}/firmware/{job_id}/rollback` `{confirm_hardware_idle:true}` -> `FirmwareJob`, 202. For a physical Uno R4 Minima the request must also include the Boolean `confirm_minima_reset:true` after the operator has double-pressed RESET with programming idle. Operator-only restoration of the current locked unknown job with a ready/failed durable backup; connected Agent required, serial device may be quarantined/offline. Revalidate the login after taking the device lock, invalidate any lease with a newer epoch and dispatch exactly once. ACK means accepted, not restored. A pending backup prevents the generic `resolve` route from clearing the lock.
- `GET /api/activity?limit=100` -> `{events:Activity[]}` newest first.
- `GET /api/agents` -> `{agents:[{id,name,online,last_seen,device_count,registered_device_count,simulated}]}`. The counts reflect the cards visible to the current user. Managers also receive paired Agent rows with `paired:true` and `revoked:bool`.
- `DELETE /api/agents/{id}/pairing` -> 204 for a revoked pairing. Managers can revoke paired Agents, including offline ones. An unfinished firmware operation returns 409 with `pairing_has_unfinished_firmware`.
- `POST /api/agents/{id}/pairing/emergency-revoke` -> 204. Managers can immediately invalidate a paired Agent's key and close its connection even with an unfinished firmware operation. The server retains the job and backup metadata. A firmware write may continue locally. The server records `agent_pairing_emergency_revoked` for administrators.
- `GET /api/card-access` -> `{users:CardPolicy[]}`. `PUT /api/card-access/{user_id}` takes `{restricted:bool,grants:[{device_id,role}]}` and returns `{user:CardPolicy}`. Both routes require an access manager. `CardPolicy` contains the account identity and the same policy fields. An empty restricted policy gives the user no cards. Grant roles are `viewer` and `operator`, bounded by the account role.

`User`: `{id,email,name,role:"operator"|"viewer",can_manage_access:bool}`.
`Member`: `{id,email,name,role:"operator"|"viewer",invitation_pending:bool,disabled:bool}`.

Operator authorization is re-read after acquiring the per-device lock for control, commands, reset, firmware upload and recovery. A login/role accepted before waiting does not authorize dispatch after revocation, expiry or demotion. Browser Agent-availability HTTP responses are fenced by connection generation and request order so delayed polls cannot overwrite a newer refresh.

`Device`: `{id,agent_id,name,port,board,online:bool,status:"available"|"in_use"|"flashing"|"offline"|"recovering",simulated:bool,baudrate:int,flash_supported:bool,flash_offset:int|null,controller:{user_id,name,epoch,expires_at}|null,stream_id:string|null,last_seq:int,latest_telemetry:{[key:string]:number},last_seen:string|null}`.

Devices in a restricted account's response include its effective `access` role. A device outside the account's scope returns 404.

Use `flash_supported` and `flash_offset` from the selected device for programming controls. A classic ESP32 accepts an ESP32 application .bin at its configured application partition. For STM32 NUCLEO-F446RE, supply a raw Cortex-M application linked at `0x08000000`, up to 512 KiB, named `*.nucleo-f446re.bin`. The suffix declares the intended board. On the Uno R3 the start address is zero, and the application occupies the first 32,256 bytes of ATmega328P flash.

For `board="Arduino Micro"`, upload application-only Intel HEX named `*.micro.ino.hex` (up to 128 KiB of text, application addresses 0 through 28,671). The Agent associates the board with its USB socket through `--auto-boards` or the exact `--board micro=location:…` option printed by its diagnostic command. The inventory can show a `caterina://` port while the sketch terminal is offline. Manual rollback requires Boolean `confirm_micro_same_board:true` together with `confirm_hardware_idle:true` in the HTTP request and the dispatched rollback frame. This records the operator’s confirmation that the original Micro is at its registered USB socket.

`SerialRecord`: `{device_id,stream_id,seq:int,timestamp:string,direction:"rx"|"tx"|"system",text:string,telemetry?:{[key:string]:number}}`.

`FirmwareJob`: `{id,device_id,filename,size,sha256,status:"queued"|"running"|"succeeded"|"failed"|"unknown",progress:0..100,message,created_at,updated_at,simulated:bool}`.

`size` and `sha256` always describe the uploaded file. For an Uno sketch these refer to the original Intel HEX text, including its line endings. The Agent checks that transfer hash, decodes the addressed records and fills gaps and the unused tail with `0xFF`. It compares the 32,256-byte application image with a flash readback for `integrity`; the backup digest covers the full previous 32,256-byte application region. The bootloader occupies the remaining 512 bytes and is outside the application transaction.

Additive firmware transaction fields in API jobs, Agent journal/hello snapshots and `flash_status`:

- `phase`: `preparing|backing_up|writing|verifying|rolling_back|completed|recovery_required`.
- `integrity`: `pending|verified|failed`, for the **new uploaded image's flash readback**, not application boot health.
- `rollback_status`: `none|ready|running|succeeded|failed|unavailable`.
- `backup_sha256`: null or the lowercase 64-hex digest of the **entire previous application partition**.

New transactions send all four fields. Migrated historical journal entries retain legacy provenance and omit these fields on the wire. Legacy reports remain readable, but are never presented as having verified readback. Omitted metadata must not erase existing backup evidence. New-style `succeeded` requires `integrity=verified`. A pending backup requires all four fields and an explicit matching non-null backup hash before a terminal report can release its lock, including during hello reconciliation. Partial reports cannot downgrade the backup to none/unavailable. A successful restore is `status=failed,phase=completed,rollback_status=succeeded`: the requested update failed. A failed/unresolved restore is `status=unknown,phase=recovery_required,rollback_status=failed`, with the backup retained. Stale ordinary upload completion reports cannot finish an active restoration; authenticated fresh Agent journal reconciliation remains authoritative.

`Activity`: `{id,timestamp,kind,device_id:string|null,actor:string,message:string}`.

The first completed Agent connection in a coordinator run emits `agent_connected`. Losing that connection emits `agent_disconnected` once. A later completed connection for the same Agent ID emits `agent_reconnected`. A new control grant emits `control_acquired`. Renewing the same active session advances the epoch without another acquisition event.

Agent inventory can emit card events `card_detected`, `card_not_detected`, `card_serial_ready`, `card_serial_port_busy`, `card_serial_access_denied`, `card_serial_error`, `card_serial_bootloader` and `card_serial_unavailable`. These carry the card ID as `device_id`, the Agent name as `actor` and the reported port as `message`. The events use the current user's card access rules. Repeated inventory and a network disconnect alone do not create card events.

## Browser WebSocket

`/ws/browser` authenticates with the session cookie and checks the Origin allowlist. The server starts with `{type:"snapshot",devices:Device[],restricted:bool}`. A card access change sends a new snapshot with `access_changed:true`. The browser subscribes with `{type:"subscribe",device_id,after:int,stream_id:string|null}`. The server sends `{type:"replay",device_id,records:SerialRecord[],stream_id,gap,oldest_seq,latest_seq}` and then live `{type:"serial",record:SerialRecord}` frames for that subscription. Device, firmware and activity frames are filtered by the current user's access. The browser sends `{type:"ping"}` every 10 seconds and receives `{type:"pong",timestamp}`. Slow consumers receive code 1013 and can reconnect and recover by sequence. Sessions are revalidated and revoked on logout.

## Agent WebSocket

Connect `/ws/agent/{agent_id}` with `Authorization: Bearer <per-agent-key>`. No URL secrets. Agent uses `websockets.asyncio.client.connect(..., additional_headers=..., max_size=8*1024*1024)`. Server's uvicorn max WS size must be at least 8 MiB.

Agent first sends:
```
{type:"hello",protocol:1,name:"Lab host",simulated:bool,devices:[{
 id:"agent-id:port-key",name:"ESP32 Bench",port:"COM3",board:"ESP32",online:true,
 simulated:false,baudrate:115200,flash_supported:false,flash_offset:null,
 stream_id:"random UUID per agent process and device",last_seq:0
}],jobs:[{job_id,device_id,status,progress,message}]}
```
Device IDs MUST start with agent_id + `:`. Server must reject mismatched ownership.

The server limits retained card identities to 128 per Agent and 1024 per workspace. An inventory that would exceed either quota by registering new identities is rejected before changing inventory. The Agent connection closes with code `4408`. Reports containing only previously registered cards remain valid, including with legacy databases already over quota.

New Agent descriptors can include `serial_state` for the connection wizard. Values are `ready`, `opening`, `not_present`, `access_denied`, `port_busy`, `serial_error`, `bootloader`, `programming` and `recovery_required`. Older Agents can omit the field.

Server responds `{type:"welcome",connection_id:"random",resume:{"device-id":{stream_id:string|null,after:int}}}`. Agent invalidates all old local control on every connection and sets the connection ID. Agent then replays buffered serial records after requested seq; on stream mismatch replay all retained. Send `{type:"gap",device_id,stream_id,oldest_seq,latest_seq}` if cursor is older than buffer or stream changed. Replay serial frames with original sequence values. Server deduplicates.

An Agent that sends `heartbeat_settings_supported:true` in its hello receives `heartbeat:{interval_seconds:int,timeout_seconds:int}` in its welcome and each heartbeat acknowledgement. It applies a new interval on receipt. The defaults are 10 and 30 seconds. A legacy hello keeps the original welcome and acknowledgement format. A server without this extension accepts the hello and uses the original heartbeat interval.

Agent -> server:
- `{type:"heartbeat"}` at the configured interval; server replies `{type:"heartbeat_ack"}` with the optional settings above.
- `{type:"devices",devices:[descriptor...]}` full current inventory, including offline known devices; discovery every ~3s. Does NOT reset existing stream/lease on identical inventory.
- `{type:"serial",record:SerialRecord,replayed?:bool}`. `replayed:true` is emitted only for an Agent buffer replay, never ordinary live output. The coordinator forwards this provenance on the live browser event; stored records and later browser replay retain the original Record schema. Metrics distinguish Agent replay from browser reconnect recovery.
- `{type:"ack",command_id,ok:bool,message:string}`. For a diagnostic command with `trace_serial:true`, the Agent includes `serial_write:{stream_id,seq}` in its successful acknowledgement. This identifies the specific transmitted line even when earlier serial records are still in transit.
- `{type:"flash_status",job_id,device_id,status:"running"|"succeeded"|"failed"|"unknown",progress,message}`.

Server -> Agent frames (all include `connection_id`):
- `{type:"control",device_id,epoch:int,active:bool,expires_at_ms:int,command_id}`. Active expires locally; release has a strictly newer epoch. Reject epochs older than local. ACK after applying.
  Optional `verify_idle:true` and bounded `job_id` are used with inactive control for manual recovery only: ACK only when no local flash task/operation is active. An existing job must be the exact unknown journal/device match. An absent journal entry may receive a local-idle ACK only when the device is not quarantined and has no local unknown jobs; this ACK never certifies the previous programming result or clears another job. This frame may reach a quarantined offline serial device through its connected Agent. It clears only the specified unknown job after the operator's hardware-idle attestation.
- `{type:"command",device_id,epoch:int,command_id,text:string,line_ending:"none"|"lf"|"crlf",expires_at_ms:int}`. Check current connection, epoch equality, active unexpired lease, request deadline, no active firmware. Deduplicate command_id in bounded cache. Reject stale/deadline without executing. ACK after serial write; partial write is failure.
- `{type:"reset",device_id,epoch,command_id,expires_at_ms}`. Same checks. A classic ESP32 and an Arduino Uno R3 use their serial reset circuits. A NUCLEO-F446RE uses its bound ST-LINK probe. A simulator logs a boot message.
- `{type:"flash",device_id,epoch,command_id,job_id,filename,sha256,content_b64,expires_at_ms}`. Same fence checks before starting, reject unsupported/nonempty/overlimit/hash mismatch. Acquire per-device exclusive lock and persist job before ACK. Async task continues over network reconnect. ACK means started; only flash_status succeeded means completion. Once started, lease expiry doesn't cancel flash, but it prevents unrelated future commands.
- `{type:"rollback",device_id,epoch,command_id,job_id,confirm_hardware_idle:true,expires_at_ms}`. For a physical Minima the Coordinator forwards the explicit `confirm_minima_reset:true` attestation. Check the current connection, a strictly newer inactive epoch, deadline, exact unknown journal/device/port-marker identity, durable backup and no active task. Do not replay. ACK starts asynchronous local restoration. Recheck backup SHA-256 and card/partition identity before writing. Only verified full-partition readback may report rollback success; failure keeps the recovery lock.

On network loss: Agent invalidates controls immediately, keeps reading/buffering serial, reconnects with exponential backoff+jitter. Never replay control/commands/flash requests. Flash continues and status is included in the next hello. After welcome, send a fresh inventory/journal snapshot to close the hello/welcome race. An OS process-lifetime lock protects the state directory before journal mutation or device access. A process restart marks a formerly running job **unknown**, quarantines its serial device, and does not reopen/read/control/program it until explicit hardware-idle recovery: a forcibly terminated Agent can leave an external programmer process alive. The operator must verify that programmer has stopped. Agent sends terminal status only after serial reopening attempt; failed reopen is exposed by inventory offline and explicit message. Server retains flash lock while offline/unknown and reconciles only matching job IDs and owner. Missing in-flight journal entries likewise remain unknown pending explicit resolution.

Firmware transactions persist the previous bytes before updating the target. On a classic ESP32, the Agent reads the chip identity and partition table, checks the factory or erased initial OTA selection, and backs up the entire application partition. On a NUCLEO-F446RE, the profile reserves all 512 KiB of internal flash for a single application. Its backup covers that full region. The Agent verifies the new image by reading the programmed bytes and comparing SHA-256. For rollback, the Agent matches the backup to the target identity and compares the entire restored region with the saved SHA-256. A write or readback failure triggers one automatic restore when the programmer is known idle. An interrupted operation can be recovered explicitly after reconnection. See [firmware recovery](FIRMWARE-RECOVERY.md).

## Configuration and packaging

Server settings (`virtualdevice.server.config.Settings`, dataclass or equivalent): `database_path` (str), `agent_keys` (dict[str,str]), `demo_mode` (bool), `secure_cookies` (bool), `allowed_origins` (list[str]), `admin_email` (str), `admin_password` (str), `frontend_dir` (str). `create_app(settings: Settings | None = None)` in `virtualdevice.server.app`; global `app` for uvicorn. Environment: `VD_DATABASE`, `VD_AGENT_KEYS` JSON, `VD_DEMO`, `VD_SECURE_COOKIES`, `VD_ALLOWED_ORIGINS` comma-separated, `VD_ADMIN_EMAIL`, `VD_ADMIN_PASSWORD`, `VD_FRONTEND_DIR`. Defaults local data path, no agent keys, demo false, no default password. Bootstrap operator only when password supplied; demo accounts when demo true. Admin CLI optional, document actual command.

In real mode, `--auto-boards` selects the supported Arduino Micro, Uno R3 and Uno R4 Minima programming profiles from unambiguous USB identities as boards arrive. For explicit bindings, pass one `--board` per known USB serial number, for example `--board esp32=USB_SERIAL --board nucleo-f446re=STLINK_SERIAL --board uno-r3=UNO_SERIAL --board uno-r4-minima=MINIMA_UID`. Replace the placeholders with the respective USB bridge serial, onboard ST-LINK serial, or the Minima MCU’s 32 hexadecimal UID characters. A bound board keeps its profile when its port name changes. Ports can optionally be filtered with `--ports COM3,COM4`. Unbound ports provide general serial access. Existing single-port ESP32 installations can keep `--flash-port COM3 --flash-offset 0x10000`. Set the serial rate with `--baudrate` (default 115200). Plaintext connections to a remote server require the explicit development option `--allow-insecure`.

The simulator CLI is `python -m virtualdevice.agent --server ws://127.0.0.1:8000 --id lab-alpha --name "Lab Alpha" --token-env VD_AGENT_TOKEN --simulate --state-dir .local/agent-alpha`. It creates two devices per Agent, an ESP32 simulator and a generic serial monitor. Both emit temperature/humidity JSON every 0.5–1 s and handle `help`, `ping`, `status`, `led on` and `led off`. Simulator firmware uses a .bin containing `VD-SIM\n` plus JSON `{name,version}`. Real mode uses the same server, identity, token and isolated state directory options with the hardware bindings above. Keep Agent tokens out of logs.

Simulator-only fault injection extends the JSON with `simulate_failure:"write"|"verify"|"rollback"` and integer `simulate_delay_ms` between 0 and 1000 per stage. Simulated current firmware persists across Agent restarts; explicit recovery is a new attempt and is not permanently poisoned by the upload's injected failure. Real serial Agents reject simulator images.

## Ownership

Server agent owns `virtualdevice/server/**`, `tests/server/**`.
Hardware agent owns `virtualdevice/agent/**`, `tests/agent/**`.
Frontend agent owns `frontend/**`.
Root owns package root, pyproject, scripts, docs, deployment, integration tests and final corrections. No one edits another task's files without coordination.
