import asyncio
import base64
import contextlib
import hashlib
import secrets
import time
from collections import deque
from dataclasses import dataclass, field

from fastapi import HTTPException, WebSocketDisconnect

from virtualdevice.heartbeat import DEFAULT_HEARTBEAT_INTERVAL, DEFAULT_HEARTBEAT_TIMEOUT
from virtualdevice.minima_image import MINIMA_BOARD, MINIMA_SIZE, MINIMA_SUFFIX, validate_minima_image
from virtualdevice.micro_image import MICRO_BOARD, MICRO_SUFFIX, decode_micro_hex, is_micro_hex
from virtualdevice.uno_image import HEX_LIMIT, UNO_BOARD, is_sketch_hex
from .experiments import Experiments
from .heartbeat import HeartbeatSettings
from .models import Descriptor, FirmwareMetadata, Record
from .store import timestamp


PING_TIMEOUT = 4.0
DEFAULT_HEARTBEAT_SETTINGS = HeartbeatSettings(
    interval_seconds=DEFAULT_HEARTBEAT_INTERVAL, timeout_seconds=DEFAULT_HEARTBEAT_TIMEOUT
)
MAX_RETAINED_CARDS_PER_AGENT = 128
MAX_RETAINED_CARDS_TOTAL = 1024
DEVICE_FRAMES = {"device": ("device", "id"), "firmware": ("job", "device_id"), "serial": ("record", "device_id")}
ACCESS_AUDIT_EVENTS = {
    "card_access_updated", "agent_pairing_revoked", "agent_pairing_emergency_revoked", "agent_deleted", "member_invited",
    "member_invitation_renewed", "member_role_changed", "member_activated",
}
CARD_SERIAL_EVENTS = {
    "ready": "card_serial_ready",
    "port_busy": "card_serial_port_busy",
    "access_denied": "card_serial_access_denied",
    "serial_error": "card_serial_error",
    "bootloader": "card_serial_bootloader",
    "unavailable": "card_serial_unavailable",
}


class DispatchDenied(HTTPException):
    """The operation was rejected before the Agent could receive it."""


class InventoryQuotaExceeded(ValueError):
    """The Agent is attempting to register new cards beyond retained capacity."""


@dataclass
class PingObservation:
    after: int
    wake: asyncio.Event = field(default_factory=asyncio.Event)
    tx_seq: int | None = None
    pong: bool = False
    gap: bool = False
    interrupted: bool = False

    def interrupt(self):
        self.interrupted = True
        self.wake.set()

    def observe(self, record, *, gap):
        if self.interrupted or record["seq"] <= self.after:
            return
        if record["direction"] == "tx":
            self.tx_seq = record["seq"] if record["text"] == "ping" else None
            self.pong = False
            self.gap = False
        elif self.tx_seq is not None and gap:
            self.gap = True
        elif self.tx_seq is not None and record["direction"] == "rx" and record["text"] == "pong":
            self.pong = True
        else:
            return
        self.wake.set()

    async def wait_for_reply(self, expected_tx, deadline):
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout_at(deadline):
                while not self.interrupted and not (self.tx_seq == expected_tx and (self.pong or self.gap)):
                    self.wake.clear()
                    await self.wake.wait()


def firmware_format(device):
    if device["board"] == MICRO_BOARD and not device["simulated"]:
        return MICRO_SUFFIX, HEX_LIMIT
    if device["board"] == UNO_BOARD and not device["simulated"]:
        return ".hex", HEX_LIMIT
    if device["board"] == MINIMA_BOARD and not device["simulated"]:
        return MINIMA_SUFFIX, MINIMA_SIZE
    return ".bin", 4 * 1024 * 1024


def card_connection_transition(device, previous):
    port = device["port"]
    state = device.get("serial_state")
    was_present = previous is not None and previous[0] != "not_present"
    if state is None:
        # An older Agent's offline flag alone does not confirm physical absence.
        if port.startswith(("dfu://", "caterina://")):
            state = "bootloader"
        elif device["online"]:
            state = "ready"
        elif was_present:
            state = "unavailable"
        else:
            return previous, ()
    if state in {"programming", "recovery_required"} or (state == "opening" and was_present):
        # Opening retries and programmer-owned ports have separate transient status.
        return previous, ()
    observation = (state, port)
    if observation == previous:
        return previous, ()
    if state == "not_present":
        return observation, ("card_not_detected",) if was_present else ()
    events = [] if was_present else ["card_detected"]
    if state in CARD_SERIAL_EVENTS:
        events.append(CARD_SERIAL_EVENTS[state])
    return observation, events


@dataclass(eq=False)
class Browser:
    websocket: object
    token: str
    queue: asyncio.Queue
    subscriptions: set = field(default_factory=set)


@dataclass
class Agent:
    id: str
    name: str
    simulated: bool
    websocket: object
    connection_id: str = field(default_factory=lambda: secrets.token_hex(16))
    seen: float = field(default_factory=time.monotonic)
    send_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    heartbeat_settings_supported: bool = False
    advertised_heartbeat_interval: int | None = None


class Coordinator:
    def __init__(self, settings, store):
        self.settings, self.store = settings, store
        stored_heartbeat = store.heartbeat_settings()
        self._heartbeat_settings = HeartbeatSettings.model_validate(stored_heartbeat) if stored_heartbeat else None
        self.experiments = Experiments(store.db)
        self.announced_sequences = {}
        self.card_connections = {}
        self.devices, self.agents, self.agent_info = {}, {}, {}
        self.last_welcomed_connection_ids = {}
        self.locks, self.leases, self.logs, self.gaps = {}, {}, {}, {}
        self.revoked_controls = {}
        self.browsers, self.pending = set(), {}
        self.ping_observations = {}
        for device in store.devices():
            agent_name = device.pop("_agent_name", device["agent_id"])
            connection = device.pop("_connection_observation", None)
            if connection is not None:
                self.card_connections[device["id"]] = tuple(connection)
            self.announced_sequences[device["id"]] = device.get("last_seq", 0)
            device.update(online=False, last_seq=0, latest_telemetry={})
            device_id = device["id"]
            self.devices[device_id] = device
            self.locks[device_id] = asyncio.Lock()
            self.logs[device_id] = deque(maxlen=settings.log_capacity)
            self.gaps[device_id] = 1
            self.store.next_epoch(device_id)
            self.agent_info.setdefault(
                device["agent_id"],
                dict(
                    id=device["agent_id"],
                    name=agent_name,
                    online=False,
                    last_seen=device["last_seen"],
                    simulated=device["simulated"],
                ),
            )
        self.jobs = {job["id"]: job for job in store.jobs()}
        self.job_report_versions = {}
        self.flash_locks = {}
        for job in self.jobs.values():
            if job["status"] in {"queued", "running", "unknown"}:
                self.flash_locks[job["device_id"]] = job["id"]
                self.update_job(
                    job, "unknown", job["progress"], "Coordinator restarted; awaiting Agent reconciliation"
                )

    def broadcast(self, frame, device_id=None):
        for browser in list(self.browsers):
            if device_id is not None and device_id not in browser.subscriptions:
                continue
            user = self.store.session(browser.token)
            if user and self.browser_frame(user, frame) is not None:
                self.enqueue_browser(browser, frame)

    def enqueue_browser(self, browser, frame):
        try:
            browser.queue.put_nowait(frame)
        except asyncio.QueueFull:
            self.browsers.discard(browser)
            asyncio.create_task(self.close_socket(browser.websocket, 1013))

    def can_manage_access(self, user):
        if user["role"] != "operator":
            return False
        if self.settings.demo_mode:
            return user["email"] in {self.settings.admin_email.lower(), "operator@demo.local"}
        workspace = self.store.workspace()
        return workspace is not None and workspace["admin_id"] == user["id"]

    def card_scope(self, user):
        if self.can_manage_access(user):
            return None
        return self.store.card_access(user["id"])

    def require_card_access(self, device_id, user, operator=False):
        scope = self.card_scope(user)
        role = user["role"] if scope is None else scope.get(device_id)
        if role is None or device_id not in self.devices:
            raise HTTPException(404, "Device not found")
        if operator and (role != "operator" or user["role"] != "operator"):
            raise HTTPException(403, "Operator role required")

    def active_operator(self, device_id, token):
        user = self.store.session(token)
        if not user:
            raise HTTPException(401, "Login session expired or revoked")
        self.require_card_access(device_id, user, operator=True)
        return user

    def device_for(self, user, device_id):
        self.require_card_access(device_id, user)
        return self.scoped_device(self.get(device_id), user, self.card_scope(user))

    @staticmethod
    def scoped_device(device, user, scope):
        if scope is None:
            return device
        role = "viewer" if user["role"] == "viewer" else scope[device["id"]]
        return {**device, "access": role}

    def visible_devices(self, user):
        scope = self.card_scope(user)
        return dict(
            restricted=scope is not None,
            devices=[
                self.scoped_device(self.get(device_id), user, scope)
                for device_id in self.devices if scope is None or device_id in scope
            ],
        )

    def access_accounts(self):
        return [user for user in self.store.users() if not user["disabled"] and not self.can_manage_access(user)]

    def account_policy(self, user):
        scope = self.card_scope(user)
        return {
            **{field: user[field] for field in ("id", "email", "name", "role")},
            "restricted": scope is not None,
            "grants": [
                {"device_id": device_id, "role": "viewer" if user["role"] == "viewer" else role}
                for device_id, role in sorted((scope or {}).items())
            ],
        }

    def update_card_policy(self, user_id, policy, manager):
        user = next((user for user in self.access_accounts() if user["id"] == user_id), None)
        if user is None:
            raise HTTPException(404, "Account not found")
        grants = {}
        for grant in policy.grants:
            if grant.device_id not in self.devices:
                raise HTTPException(422, "Erişim listesindeki kart bulunamadı.")
            if grant.device_id in grants:
                raise HTTPException(422, "Bir karta yalnızca bir erişim düzeyi atanabilir.")
            if grant.role == "operator" and user["role"] != "operator":
                raise HTTPException(422, "İzleyici hesabına kart kontrolü verilemez.")
            grants[grant.device_id] = grant.role
        if grants and not policy.restricted:
            raise HTTPException(422, "Kart izinleri yalnızca kart bazında erişim seçildiğinde kaydedilebilir.")
        scope = grants if policy.restricted else None
        self.store.set_card_access(user_id, scope)
        if scope is not None:
            self.revoke_member_control(user_id, scope)
        for browser in list(self.browsers):
            viewer = self.store.session(browser.token)
            if viewer and viewer["id"] == user_id:
                if scope is not None:
                    browser.subscriptions.intersection_update(scope)
                self.enqueue_browser(browser, dict(type="snapshot", access_changed=True))
        self.audit("card_access_updated", None, manager["name"], f"{user['email']} hesabının kart erişimi güncellendi")
        return self.account_policy(user)

    def revoke_member_control(self, user_id, retained_grants):
        for device_id, lease in list(self.leases.items()):
            if lease["user_id"] == user_id and retained_grants.get(device_id) != "operator":
                self.leases.pop(device_id)
                self.revoked_controls[device_id] = self.store.next_epoch(device_id)
                self.changed(device_id)
                self.audit("control_released", device_id, lease["name"],
                           "Kart erişimi değiştiği için kontrol bırakıldı")

    def activity_for(self, user, limit):
        scope = self.card_scope(user)
        return self.store.activity(limit, lambda event: self.visible_event(user, scope, event))

    def visible_event(self, user, scope, event):
        if event.get("kind") in ACCESS_AUDIT_EVENTS:
            return self.can_manage_access(user)
        return scope is None or event.get("device_id") in scope

    def browser_frame(self, user, frame):
        kind = frame["type"]
        if kind == "snapshot":
            return {**frame, **self.visible_devices(user)}
        scope = self.card_scope(user)
        if kind == "activity":
            return frame if self.visible_event(user, scope, frame["event"]) else None
        if scope is None:
            return frame
        device_id = frame.get("device_id")
        if kind in DEVICE_FRAMES:
            section, field = DEVICE_FRAMES[kind]
            device_id = frame[section][field]
        if device_id is not None and device_id not in scope:
            return None
        if kind == "device":
            return {**frame, "device": self.scoped_device(frame["device"], user, scope)}
        return frame

    async def close_socket(self, websocket, code):
        # A previous await can race a peer disconnect or another close path.
        # Stale/slow sockets must not terminate or indefinitely block maintenance.
        with contextlib.suppress(OSError, RuntimeError, TimeoutError, WebSocketDisconnect):
            await asyncio.wait_for(websocket.close(code=code), self.settings.ack_timeout)

    def audit(self, kind, device_id, actor, message):
        self.broadcast(dict(type="activity", event=self.store.audit(kind, device_id, actor, message)))

    def get(self, device_id):
        if device_id not in self.devices:
            raise HTTPException(404, "Device not found")
        device = dict(self.devices[device_id])
        lease = self.leases.get(device_id)
        device["controller"] = (
            dict(
                user_id=lease["user_id"],
                name=lease["name"],
                epoch=lease["epoch"],
                expires_at=timestamp(lease["expires"]),
            )
            if lease
            else None
        )
        device["status"] = (
            (
                "flashing"
                if self.jobs[self.flash_locks[device_id]]["status"] in {"queued", "running"}
                else "recovering"
            )
            if device_id in self.flash_locks
            else ("offline" if not device["online"] else "in_use" if lease else "available")
        )
        return device

    def list_agents(self, user=None):
        scope = self.card_scope(user) if user is not None else None
        agents = {
            agent_id: {**info, "device_count": 0, "registered_device_count": 0}
            for agent_id, info in self.agent_info.items()
        }
        for device in self.devices.values():
            if scope is not None and device["id"] not in scope:
                continue
            agent = agents[device["agent_id"]]
            agent["registered_device_count"] += 1
            if agent["online"] and device["online"]:
                agent["device_count"] += 1
        return [agent for agent in agents.values() if scope is None or agent["registered_device_count"]]

    def delete_offline_agent(self, agent_id, user):
        pairing = self.store.paired_agent(agent_id)
        if pairing is None or agent_id in self.settings.agent_keys:
            raise HTTPException(404, "Silinebilir bilgisayar bulunamadı.")
        if agent_id in self.agents:
            raise HTTPException(409, "Silmek için bilgisayarın çevrimdışı olması gerekir.")
        device_ids = {device["id"] for device in self.devices.values() if device["agent_id"] == agent_id}
        if device_ids.intersection(self.flash_locks):
            raise HTTPException(409, "Bu bilgisayarda tamamlanmamış bir yazılım işlemi var.")
        self.store.delete_paired_agent(agent_id, device_ids)
        self.agent_info.pop(agent_id, None)
        self.last_welcomed_connection_ids.pop(agent_id, None)
        for device_id in device_ids:
            self.invalidate(device_id)
            for state in (self.devices, self.locks, self.logs, self.gaps, self.announced_sequences, self.card_connections):
                state.pop(device_id, None)
        for browser in self.browsers:
            browser.subscriptions.difference_update(device_ids)
        self.broadcast(dict(type="snapshot", access_changed=True))
        self.audit("agent_deleted", None, user["name"], pairing["name"])

    def changed(self, device_id):
        self.broadcast(dict(type="device", device=self.get(device_id)))

    def validate_inventory(self, agent_id, payload):
        if not isinstance(payload, list) or len(payload) > 128:
            raise ValueError("Invalid inventory")
        devices = [Descriptor.model_validate(item).model_dump() for item in payload]
        if len({d["id"] for d in devices}) != len(devices) or any(
            not d["id"].startswith(agent_id + ":") for d in devices
        ):
            raise ValueError("Device ownership mismatch")
        new_cards = sum(device["id"] not in self.devices for device in devices)
        if new_cards:
            retained = sum(device["agent_id"] == agent_id for device in self.devices.values())
            if (retained + new_cards > MAX_RETAINED_CARDS_PER_AGENT
                    or len(self.devices) + new_cards > MAX_RETAINED_CARDS_TOTAL):
                raise InventoryQuotaExceeded("Retained card quota exceeded")
        return devices

    def inventory(self, agent, descriptors):
        ids = {d["id"] for d in descriptors}
        observe_connection = self.last_welcomed_connection_ids.get(agent.id) == agent.connection_id
        for device_id, existing in self.devices.items():
            if existing["agent_id"] == agent.id and device_id not in ids:
                if not existing["online"] and existing.get("serial_state") == "not_present":
                    continue
                existing["online"] = False
                existing["serial_state"] = "not_present"
                self.invalidate(device_id)
                self.save_card(existing, agent, observe_connection=observe_connection)
                self.changed(device_id)
        for descriptor in descriptors:
            device_id = descriptor["id"]
            self.announced_sequences[device_id] = descriptor["last_seq"]
            old = self.devices.get(device_id)
            if old is None:
                self.locks[device_id] = asyncio.Lock()
                self.logs[device_id] = deque(maxlen=self.settings.log_capacity)
                self.store.next_epoch(device_id)
            elif old["stream_id"] != descriptor["stream_id"]:
                self.logs[device_id].clear()
                self.gaps[device_id] = 0
                self.invalidate(device_id)
            last_seq = old["last_seq"] if old and old["stream_id"] == descriptor["stream_id"] else 0
            self.devices[device_id] = {
                **descriptor,
                "agent_id": agent.id,
                "last_seq": last_seq,
                "latest_telemetry": old["latest_telemetry"]
                if old and old["stream_id"] == descriptor["stream_id"]
                else {},
                "last_seen": timestamp(),
            }
            if not descriptor["online"]:
                self.invalidate(device_id)
            self.save_card(self.devices[device_id], agent, observe_connection=observe_connection, first_seen=old is None)
            self.changed(device_id)

    def save_card(self, device, agent, *, observe_connection=False, first_seen=False):
        connection = self.card_connections.get(device["id"])
        kinds = ()
        if observe_connection:
            connection, kinds = card_connection_transition(device, connection)
        events = self.store.save_device(
            {**device, "_agent_name": agent.name, "_connection_observation": connection},
            connection_events=kinds,
            first_seen=first_seen,
        )
        if connection is not None:
            self.card_connections[device["id"]] = connection
        for event in events:
            self.broadcast(dict(type="activity", event=event))

    def invalidate(self, device_id):
        self.revoked_controls.pop(device_id, None)
        observation = self.ping_observations.get(device_id)
        if observation:
            observation.interrupt()
        if device_id in self.leases:
            self.leases.pop(device_id, None)
            self.store.next_epoch(device_id)

    def disconnect(self, agent, *, reason="Agent disconnected"):
        if self.agents.get(agent.id) is not agent:
            return
        self.agents.pop(agent.id, None)
        self.agent_info[agent.id]["online"] = False
        for device_id, device in self.devices.items():
            if device["agent_id"] != agent.id:
                continue
            device["online"] = False
            self.save_card(device, agent)
            self.invalidate(device_id)
            if device_id in self.flash_locks:
                job = self.jobs[self.flash_locks[device_id]]
                self.update_job(
                    job, "unknown", job["progress"], "Agent disconnected; programming result uncertain"
                )
            self.changed(device_id)
        for command_id, (owner, future) in list(self.pending.items()):
            if owner is agent and not future.done():
                future.set_exception(
                    HTTPException(
                        504, "Agent disconnected; operation outcome uncertain. Do not retry automatically."
                    )
                )
        if self.last_welcomed_connection_ids.get(agent.id) == agent.connection_id:
            self.audit("agent_disconnected", None, agent.name, reason)

    def heartbeat_settings(self) -> HeartbeatSettings:
        return self._heartbeat_settings or DEFAULT_HEARTBEAT_SETTINGS

    def update_heartbeat(self, settings: HeartbeatSettings) -> HeartbeatSettings:
        self.store.set_heartbeat_settings(settings.interval_seconds, settings.timeout_seconds)
        self._heartbeat_settings = settings
        return settings

    def _advertise_heartbeat(self, agent, frame):
        if agent.heartbeat_settings_supported:
            settings = self.heartbeat_settings()
            agent.advertised_heartbeat_interval = settings.interval_seconds
            frame["heartbeat"] = settings.model_dump()
        return frame

    def heartbeat_ack(self, agent):
        return self._advertise_heartbeat(agent, {"type": "heartbeat_ack"})

    def _heartbeat_timeout(self, agent):
        if self._heartbeat_settings is None:
            return self.settings.heartbeat_timeout
        policy = self._heartbeat_settings
        interval = agent.advertised_heartbeat_interval
        if interval is not None and interval > policy.interval_seconds:
            # The Agent still uses the interval from its most recent welcome or
            # ACK. Allow headroom for its next heartbeat to fetch the new policy.
            return max(policy.timeout_seconds, 2 * interval)
        return policy.timeout_seconds

    async def attach(self, agent, descriptors, jobs):
        if agent.id in self.agents:
            raise ValueError("Agent already connected")
        if not isinstance(jobs, list) or len(jobs) > 1000:
            raise ValueError("Invalid job journal")
        # Validate job frames before making any state changes.
        for report in jobs:
            self.validate_job_report(agent.id, report, hello=True)
        self.agents[agent.id] = agent
        self.agent_info[agent.id] = dict(
            id=agent.id,
            name=agent.name,
            online=True,
            last_seen=timestamp(),
            simulated=agent.simulated,
        )
        for descriptor in descriptors:
            self.invalidate(descriptor["id"])
        self.inventory(agent, descriptors)
        reported_ids = {r["job_id"] for r in jobs}
        for device_id, job_id in self.flash_locks.copy().items():
            if device_id.startswith(agent.id + ":") and job_id not in reported_ids:
                self.update_job(
                    self.jobs[job_id],
                    "unknown",
                    self.jobs[job_id]["progress"],
                    "In-flight job missing from Agent journal; explicit recovery required",
                )
        for report in jobs:
            self.job_report(agent.id, report, reconciliation=True)
        resume = {
            device_id: dict(stream_id=device["stream_id"], after=device["last_seq"])
            for device_id, device in self.devices.items()
            if device["agent_id"] == agent.id
        }
        await agent.websocket.send_json(
            self._advertise_heartbeat(agent, dict(type="welcome", connection_id=agent.connection_id, resume=resume))
        )
        if self.agents.get(agent.id) is not agent:
            raise ValueError("Superseded Agent connection")
        reconnecting = agent.id in self.last_welcomed_connection_ids
        self.last_welcomed_connection_ids[agent.id] = agent.connection_id
        if reconnecting:
            self.audit("agent_reconnected", None, agent.name, "Agent reconnected")
        else:
            self.audit("agent_connected", None, agent.name, "Agent connected")
        for device in self.devices.values():
            if device["agent_id"] == agent.id:
                self.save_card(device, agent, observe_connection=True)

    async def send(self, agent, frame, *, operator_token=None, fence=False):
        async with agent.send_lock:
            if self.agents.get(agent.id) is not agent:
                raise RuntimeError("Agent disconnected before dispatch")
            if operator_token is not None:
                try:
                    self.active_operator(frame["device_id"], operator_token)
                except HTTPException as exc:
                    raise DispatchDenied(exc.status_code, exc.detail) from exc
                if self.store.epoch(frame["device_id"]) != frame["epoch"]:
                    raise DispatchDenied(409, "Control epoch changed before dispatch")
            if fence and self.store.epoch(frame["device_id"]) != frame["epoch"]:
                return
            async with asyncio.timeout(self.settings.ack_timeout):
                await agent.websocket.send_json({**frame, "connection_id": agent.connection_id})

    async def receipt(self, device_id, frame, *, deadline=None, operator_token=None):
        device = self.get(device_id)
        agent = self.agents.get(device["agent_id"])
        idle_recovery = (
            frame.get("type") == "control"
            and frame.get("active") is False
            and frame.get("verify_idle") is True
        ) or (frame.get("type") == "rollback" and frame.get("confirm_hardware_idle") is True)
        # A quarantined port intentionally stays offline. Its authenticated Agent must still
        # receive the explicit inactive/idle-verification fence before it can clear quarantine.
        if not agent or (not device["online"] and not idle_recovery):
            raise HTTPException(503, "Agent or device offline")
        command_id = secrets.token_hex(16)
        frame["command_id"] = command_id
        future = asyncio.get_running_loop().create_future()
        self.pending[command_id] = (agent, future)
        try:
            async with asyncio.timeout_at(deadline):
                await self.send(agent, frame, operator_token=operator_token)
                result = await asyncio.wait_for(future, self.settings.ack_timeout)
            if self.agents.get(agent.id) is not agent or (
                not self.devices[device_id]["online"] and not idle_recovery
            ):
                raise HTTPException(504, "Agent changed during operation; outcome uncertain")
            response = dict(command_id=command_id, ok=result["ok"], message=result["message"])
            if frame.get("trace_serial") and "serial_write" in result:
                response["serial_write"] = result["serial_write"]
            return response
        except (TimeoutError, OSError, RuntimeError) as exc:
            raise HTTPException(
                504, "Agent acknowledgement timed out; outcome uncertain. Do not retry automatically."
            ) from exc
        finally:
            self.pending.pop(command_id, None)

    def ack(self, agent, payload):
        command_id = payload.get("command_id")
        if (
            not isinstance(command_id, str)
            or not isinstance(payload.get("ok"), bool)
            or not isinstance(payload.get("message", ""), str)
        ):
            raise ValueError("Invalid acknowledgement")
        pending = self.pending.get(command_id)
        if pending and pending[0] is agent and not pending[1].done():
            result = dict(ok=payload["ok"], message=payload.get("message", "")[:2048])
            proof = payload.get("serial_write")
            if (isinstance(proof, dict) and isinstance(proof.get("stream_id"), str)
                    and 0 < len(proof["stream_id"]) <= 128 and type(proof.get("seq")) is int and proof["seq"] > 0):
                result["serial_write"] = {"stream_id": proof["stream_id"], "seq": proof["seq"]}
            pending[1].set_result(result)

    def require_owner(self, device_id, token, epoch):
        self.get(device_id)
        lease = self.leases.get(device_id)
        user = self.store.session(token)
        if (
            not lease
            or lease["token"] != token
            or lease["epoch"] != epoch
            or lease["expires"] <= time.time()
            or not user
        ):
            raise DispatchDenied(409, "Control lease is expired or belongs to another session/epoch")
        self.require_card_access(device_id, user, operator=True)
        if device_id in self.flash_locks:
            raise HTTPException(409, "Firmware operation locks this device")
        return lease

    async def control(self, device_id, token, user):
        self.get(device_id)
        async with self.locks[device_id]:
            user = self.active_operator(device_id, token)
            if device_id in self.flash_locks:
                raise HTTPException(409, "Firmware operation awaits completion or recovery")
            lease = self.leases.get(device_id)
            has_active_lease = lease is not None and lease["expires"] > time.time()
            if has_active_lease and lease["token"] != token:
                raise HTTPException(409, "Another login session controls this device")
            epoch = self.store.next_epoch(device_id)
            expires = time.time() + self.settings.lease_seconds
            lease = dict(token=token, user_id=user["id"], name=user["name"], epoch=epoch, expires=expires)
            self.leases[device_id] = lease
            try:
                result = await self.receipt(
                    device_id,
                    dict(
                        type="control",
                        device_id=device_id,
                        epoch=epoch,
                        active=True,
                        expires_at_ms=int(expires * 1000),
                    ),
                    operator_token=token,
                )
                if not result["ok"]:
                    raise HTTPException(409, result["message"])
                if self.leases.get(device_id) is not lease or not self.store.session(token):
                    raise HTTPException(409, "Session or connection changed during control acquisition")
            except BaseException:
                if self.leases.get(device_id) is lease:
                    self.invalidate(device_id)
                self.changed(device_id)
                raise
            if not has_active_lease:
                self.audit("control_acquired", device_id, user["name"], "Control acquired")
            self.changed(device_id)
            return dict(epoch=epoch, expires_at=timestamp(expires), device=self.device_for(user, device_id))

    async def release(self, device_id, token, actor, logout=False):
        self.get(device_id)
        async with self.locks[device_id]:
            if not logout:
                self.active_operator(device_id, token)
            lease = self.leases.get(device_id)
            if not lease or lease["token"] != token:
                if logout:
                    return
                raise HTTPException(409, "This session does not control the device")
            if device_id in self.flash_locks and not logout:
                raise HTTPException(409, "Cannot release during firmware programming")
            self.leases.pop(device_id, None)
            epoch = self.store.next_epoch(device_id)
            self.changed(device_id)
            if self.get(device_id)["online"]:
                result = await self.receipt(
                    device_id,
                    dict(type="control", device_id=device_id, epoch=epoch, active=False, expires_at_ms=0),
                )
                if not result["ok"]:
                    raise HTTPException(409, result["message"])
            self.audit("control_released", device_id, actor, "Control released")

    async def command(self, device_id, token, user, payload, kind="command"):
        self.get(device_id)
        async with self.locks[device_id]:
            return await self._command_locked(device_id, token, user, payload, kind)

    async def _command_locked(self, device_id, token, user, payload, kind, *, deadline=None):
        lease = self.require_owner(device_id, token, payload["epoch"])
        device = self.devices[device_id]
        if kind == "reset" and not device["simulated"] and not device["flash_supported"]:
            raise HTTPException(409, "Hardware reset requires a configured board profile")
        text = payload["text"] if kind == "command" else "Kartı sıfırla"
        actor = user["name"]
        run_id = self.experiments.record(device_id, "command", text, actor)
        write_window = self.settings.ack_timeout
        if deadline is not None:
            write_window = min(write_window, deadline - asyncio.get_running_loop().time())
        frame = dict(type=kind, device_id=device_id, **payload,
                     expires_at_ms=int(min(lease["expires"], time.time() + write_window) * 1000))
        try:
            result = await self.receipt(device_id, frame, deadline=deadline, operator_token=token)
        except HTTPException as exc:
            if run_id:
                self.experiments.record(device_id, "command", f"Agent yanıtı alınamadı · {exc.detail}",
                                        actor, expected_id=run_id)
            raise
        if run_id:
            outcome = "Agent onayı" if result["ok"] else "Agent reddetti"
            self.experiments.record(device_id, "command", f"{outcome} · {result['message']}",
                                    actor, expected_id=run_id)
        self.audit(kind, device_id, user["name"], result["message"])
        return result

    async def connection_test(self, device_id, token, user, epoch):
        self.get(device_id)
        async with self.locks[device_id]:
            self.active_operator(device_id, token)
            device = self.devices[device_id]
            if device["port"].lower().startswith("dfu://"):
                raise HTTPException(409, "Kart DFU yükleme modunda. Seri yanıt testi için kartın uygulama moduna dönmesini bekle.")
            if device["port"].lower().startswith("caterina://"):
                raise HTTPException(409, "Kart Caterina yükleme modunda. Seri yanıt testi için uygulama moduna dönmesini bekle.")
            cursor = max(device["last_seq"], self.announced_sequences.get(device_id, 0))
            observation = PingObservation(cursor)
            self.ping_observations[device_id] = observation
            deadline = asyncio.get_running_loop().time() + PING_TIMEOUT
            try:
                result = await self._command_locked(device_id, token, user,
                    dict(text="ping", line_ending="lf", epoch=epoch, trace_serial=True), "command", deadline=deadline)
                if not result["ok"]:
                    raise HTTPException(409, result["message"])
                proof = result.get("serial_write")
                if proof is None:
                    return dict(status="inconclusive", message="Agent bu yazmanın seri kayıt numarasını bildirmedi. Kartın bağlı olduğu bilgisayarda güncel Agent sürümünü çalıştır.")
                if proof["stream_id"] != device["stream_id"] or proof["seq"] <= cursor:
                    return dict(status="inconclusive", message="Agent onayı güncel seri akışla eşleşmedi. Kartın bağlantısını kontrol et.")
                await observation.wait_for_reply(proof["seq"], deadline)
                if observation.interrupted or observation.gap or observation.tx_seq != proof["seq"]:
                    return dict(status="inconclusive", message="Seri kayıt üzerinden test doğrulanamadı. Kartın bağlantısını kontrol et.")
                if observation.pong:
                    return dict(status="responded", message="Gönderilen ping komutundan sonra karttan pong geldi.")
                return dict(status="no_reply", message="Ping gönderildi. Dört saniye içinde pong alınmadı. Karttaki yazılımın ping komutunu desteklediğini kontrol et.")
            finally:
                self.ping_observations.pop(device_id, None)

    def serial(self, agent, payload, *, replayed=False):
        if not isinstance(replayed, bool):
            raise ValueError("Invalid Agent replay marker")
        record = Record.model_validate(payload).model_dump(exclude_none=True)
        device_id = record["device_id"]
        if device_id not in self.devices or self.devices[device_id]["agent_id"] != agent.id:
            raise ValueError("Serial ownership mismatch")
        device = self.devices[device_id]
        if record["stream_id"] != device["stream_id"]:
            raise ValueError("Serial stream mismatch")
        if record["seq"] <= device["last_seq"]:
            return
        gap = record["seq"] > device["last_seq"] + 1
        if gap:
            self.gaps[device_id] = record["seq"] - 1
        elif device["last_seq"] == 0 and record["seq"] == 1:
            # A complete Agent replay recovered records lost when this coordinator restarted.
            self.gaps[device_id] = 0
        device["last_seq"] = record["seq"]
        device["last_seen"] = timestamp()
        if record.get("telemetry"):
            device["latest_telemetry"] = record["telemetry"]
        self.logs[device_id].append(record)
        observation = self.ping_observations.get(device_id)
        if observation and not replayed and self.agents.get(agent.id) is agent:
            observation.observe(record, gap=gap)
        self.experiments.serial(record, replayed)
        frame = dict(type="serial", record=record)
        if replayed:
            frame["replayed"] = True
        self.broadcast(frame, device_id)

    def replay(self, device_id, after=0, stream_id=None, limit=500):
        device = self.get(device_id)
        records = list(self.logs[device_id])
        oldest = records[0]["seq"] if records else 0
        mismatch = stream_id is not None and stream_id != device["stream_id"]
        selected = [r for r in records if mismatch or r["seq"] > after]
        gap = (
            mismatch
            or (after > device["last_seq"])
            or bool(oldest and after < oldest - 1)
            or after < self.gaps.get(device_id, 0)
        )
        return dict(
            records=selected[:limit],
            stream_id=device["stream_id"],
            oldest_seq=oldest,
            latest_seq=device["last_seq"],
            gap=gap,
        )

    def update_job(self, job, status, progress, message, **metadata):
        previous = (job["status"], job.get("integrity"), job.get("rollback_status"))
        if status == "unknown" and ("phase" in job or "phase" in metadata):
            metadata["phase"] = "recovery_required"
        job.update(status=status, progress=progress, message=message[:2048], updated_at=timestamp())
        job.update(metadata)
        self.store.save_job(job)
        state = (status, job.get("integrity"), job.get("rollback_status"))
        if state != previous and (status in {"succeeded", "failed", "unknown"} or state[2] == "running"):
            self.experiments.firmware(job)
        self.broadcast(dict(type="firmware", job=dict(job)))

    def validate_job_report(self, agent_id, payload, hello=False):
        if not isinstance(payload, dict):
            raise ValueError("Invalid job report")
        if not isinstance(payload.get("device_id"), str) or not payload["device_id"].startswith(
            agent_id + ":"
        ):
            raise ValueError("Firmware ownership mismatch")
        if not isinstance(payload.get("job_id"), str) or len(payload["job_id"]) > 128:
            raise ValueError("Invalid job id")
        if payload.get("status") not in {"running", "succeeded", "failed", "unknown"}:
            raise ValueError("Invalid job status")
        progress = payload.get("progress")
        if not isinstance(progress, (int, float)) or isinstance(progress, bool) or not 0 <= progress <= 100:
            raise ValueError("Invalid firmware progress")
        if not isinstance(payload.get("message"), str):
            raise ValueError("Invalid firmware message")
        metadata = FirmwareMetadata.model_validate(payload).model_dump(exclude_unset=True)
        if metadata and payload["status"] == "succeeded" and metadata.get("integrity") != "verified":
            raise ValueError("Firmware success requires explicit read-back verification")
        rollback_status = metadata.get("rollback_status")
        if rollback_status == "succeeded" and payload["status"] != "failed":
            raise ValueError("Restoration success must retain the requested update's failed status")
        if rollback_status in {"running", "failed"} and payload["status"] in {"succeeded", "failed"}:
            raise ValueError("An unfinished restoration cannot release the firmware lock")
        return metadata

    @staticmethod
    def pending_backup(job):
        return bool(job.get("backup_sha256")) and job.get("rollback_status") not in {"succeeded", "unavailable"}

    def job_report(self, agent_id, payload, *, reconciliation=False):
        metadata = self.validate_job_report(agent_id, payload)
        job = self.jobs.get(payload["job_id"])
        if not job:
            return
        if job["device_id"] != payload["device_id"] or not job["device_id"].startswith(agent_id + ":"):
            raise ValueError("Job/device ownership mismatch")
        if job["status"] in {"succeeded", "failed"}:
            return
        backup_hash = job.get("backup_sha256")
        complete_backup_evidence = (
            bool(backup_hash)
            and metadata.get("backup_sha256") == backup_hash
            and set(FirmwareMetadata.model_fields).issubset(metadata)
        )
        if backup_hash:
            supplied_hash = metadata.get("backup_sha256")
            if supplied_hash is not None and supplied_hash != backup_hash:
                raise ValueError("Firmware backup identity changed for the same job")
            if supplied_hash is None:
                metadata.pop("backup_sha256", None)
            if (
                not complete_backup_evidence
                and metadata.get("rollback_status") in {"none", "unavailable"}
            ):
                metadata.pop("rollback_status", None)
        # Old queued upload status must not free a newly started restoration.
        # An authenticated hello is a fresh journal snapshot, before new requests.
        if (
            not reconciliation
            and job.get("rollback_status") == "running"
            and metadata.get("rollback_status") not in {"running", "succeeded", "failed"}
        ):
            return
        # A partial diagnostic cannot prove that a transaction with a saved backup
        # finished safely. Both disposition changes and completion require all
        # validated fields plus an explicit, non-null matching backup hash.
        if (
            self.pending_backup(job)
            and payload["status"] in {"succeeded", "failed"}
            and not complete_backup_evidence
        ):
            return
        self.update_job(job, payload["status"], payload["progress"], payload["message"], **metadata)
        self.job_report_versions[job["id"]] = self.job_report_versions.get(job["id"], 0) + 1
        if payload["status"] in {"succeeded", "failed"}:
            if self.flash_locks.get(job["device_id"]) == job["id"]:
                self.flash_locks.pop(job["device_id"], None)
            self.audit("firmware_" + payload["status"], job["device_id"], agent_id, payload["message"])
        if job["device_id"] in self.devices:
            self.changed(job["device_id"])

    async def flash(self, device_id, token, user, epoch, filename, content):
        self.get(device_id)
        async with self.locks[device_id]:
            lease = self.require_owner(device_id, token, epoch)
            if not self.devices[device_id]["flash_supported"]:
                raise HTTPException(409, "Firmware programming not configured for this device")
            suffix, limit = firmware_format(self.devices[device_id])
            if len(filename) > 128 or not filename.lower().endswith(suffix):
                raise HTTPException(422, f"Upload a {suffix} image with a bounded filename")
            if suffix == ".hex" and not is_sketch_hex(filename):
                raise HTTPException(422, "Upload the Uno sketch .hex without its bootloader")
            if suffix == MICRO_SUFFIX and not is_micro_hex(filename):
                raise HTTPException(422, "Upload the Arduino Micro sketch without its bootloader")
            if not content:
                raise HTTPException(422, "Firmware is empty")
            if len(content) > limit:
                raise HTTPException(413, f"Firmware exceeds this board's upload limit of {limit} bytes")
            try:
                if suffix == MINIMA_SUFFIX:
                    validate_minima_image(content)
                elif suffix == MICRO_SUFFIX:
                    decode_micro_hex(content)
            except ValueError as error:
                raise HTTPException(422, str(error)) from error
            if (
                not self.devices[device_id]["online"]
                or self.devices[device_id]["agent_id"] not in self.agents
            ):
                raise HTTPException(503, "Agent or device offline")
            job = dict(
                id=secrets.token_hex(16),
                device_id=device_id,
                filename=filename,
                size=len(content),
                sha256=hashlib.sha256(content).hexdigest(),
                status="queued",
                progress=0,
                message="Awaiting Agent receipt",
                created_at=timestamp(),
                updated_at=timestamp(),
                simulated=self.devices[device_id]["simulated"],
                phase="preparing",
                integrity="pending",
                rollback_status="none",
                backup_sha256=None,
            )
            self.jobs[job["id"]] = job
            self.flash_locks[device_id] = job["id"]
            self.store.save_job(job)
            self.experiments.firmware(job, user["name"])
            self.broadcast(dict(type="firmware", job=dict(job)))
            self.changed(device_id)
            self.audit("firmware_queued", device_id, user["name"], filename)
            try:
                result = await self.receipt(
                    device_id,
                    dict(
                        type="flash",
                        device_id=device_id,
                        epoch=epoch,
                        job_id=job["id"],
                        filename=filename,
                        sha256=job["sha256"],
                        content_b64=base64.b64encode(content).decode(),
                        expires_at_ms=int(
                            min(lease["expires"], time.time() + self.settings.ack_timeout) * 1000
                        ),
                    ),
                    operator_token=token,
                )
                if job["status"] in {"succeeded", "failed"}:
                    pass
                elif not result["ok"]:
                    if self.pending_backup(job):
                        self.update_job(job, "unknown", job["progress"], result["message"])
                    else:
                        self.update_job(job, "failed", 0, result["message"], phase="completed")
                        self.flash_locks.pop(device_id, None)
                elif job["status"] == "queued":
                    self.update_job(job, "running", 0, result["message"])
            except DispatchDenied:
                self.update_job(job, "failed", 0, "Card access changed before Agent dispatch", phase="completed")
                self.flash_locks.pop(device_id, None)
                self.changed(device_id)
                self.audit("firmware_dispatch_denied", device_id, user["name"], job["message"])
                raise
            except HTTPException as exc:
                if job["status"] not in {"succeeded", "failed"}:
                    self.update_job(job, "unknown", job["progress"], exc.detail)
            self.changed(device_id)
            return dict(job)

    async def rollback(self, device_id, job_id, token, confirm_minima_reset=False, confirm_micro_same_board=False):
        self.get(device_id)
        async with self.locks[device_id]:
            user = self.active_operator(device_id, token)
            job = self.jobs.get(job_id)
            if (
                self.flash_locks.get(device_id) != job_id
                or not job
                or job["device_id"] != device_id
                or job["status"] != "unknown"
                or job.get("rollback_status") not in {"ready", "failed"}
                or not job.get("backup_sha256")
            ):
                raise HTTPException(409, "Only the current uncertain job with an available backup may be restored")
            if self.devices[device_id]["agent_id"] not in self.agents:
                raise HTTPException(503, "Agent offline")
            device = self.devices[device_id]
            minima = device["board"] == MINIMA_BOARD and not device["simulated"]
            micro = device["board"] == MICRO_BOARD and not device["simulated"]
            if minima and confirm_minima_reset is not True:
                raise HTTPException(422, "Confirm that programming stopped and you pressed RESET twice on the Minima")
            if micro and confirm_micro_same_board is not True:
                raise HTTPException(422, "Yedeğin alındığı Arduino Micro kartının aynı USB yuvasına bağlı olduğunu doğrulayın.")
            epoch = self.store.next_epoch(device_id)
            self.leases.pop(device_id, None)
            previous_rollback = job["rollback_status"]
            report_version = self.job_report_versions.get(job_id, 0)
            self.update_job(job, "running", job["progress"], "Awaiting Agent restoration receipt",
                            phase="rolling_back", rollback_status="running")
            self.changed(device_id)
            self.audit("firmware_rollback_requested", device_id, user["name"], "Operator confirmed hardware idle and requested restoration")
            try:
                result = await self.receipt(device_id, dict(
                    type="rollback", device_id=device_id, job_id=job_id, epoch=epoch,
                    confirm_hardware_idle=True, expires_at_ms=int((time.time() + self.settings.ack_timeout) * 1000),
                    **({"confirm_minima_reset": True} if minima else {}),
                    **({"confirm_micro_same_board": True} if micro else {}),
                ), operator_token=token)
                if job["status"] not in {"succeeded", "failed"}:
                    if not result["ok"] and self.job_report_versions.get(job_id, 0) == report_version:
                        self.update_job(job, "unknown", job["progress"], result["message"],
                                        rollback_status=previous_rollback)
                    elif result["ok"] and self.job_report_versions.get(job_id, 0) == report_version:
                        self.update_job(job, "running", job["progress"], result["message"])
            except DispatchDenied:
                self.update_job(job, "unknown", job["progress"], "Card access changed before Agent dispatch",
                                rollback_status=previous_rollback)
                self.changed(device_id)
                self.audit("firmware_dispatch_denied", device_id, user["name"], job["message"])
                raise
            except HTTPException as exc:
                if job["status"] not in {"succeeded", "failed"}:
                    self.update_job(job, "unknown", job["progress"], exc.detail)
            self.changed(device_id)
            return dict(job)

    async def recover(self, device_id, job_id, token):
        self.get(device_id)
        async with self.locks[device_id]:
            user = self.active_operator(device_id, token)
            if self.flash_locks.get(device_id) != job_id or self.jobs[job_id]["status"] != "unknown":
                raise HTTPException(409, "Only the matching uncertain job may be explicitly resolved")
            if self.pending_backup(self.jobs[job_id]):
                raise HTTPException(409, "A pending firmware backup requires restoration; it cannot be cleared")
            epoch = self.store.next_epoch(device_id)
            result = await self.receipt(
                device_id,
                dict(
                    type="control",
                    device_id=device_id,
                    epoch=epoch,
                    active=False,
                    verify_idle=True,
                    job_id=job_id,
                    expires_at_ms=0,
                ),
                operator_token=token,
            )
            if not result["ok"]:
                raise HTTPException(409, result["message"])
            self.leases.pop(device_id, None)
            job = self.jobs[job_id]
            if job["status"] not in {"succeeded", "failed"} and self.pending_backup(job):
                raise HTTPException(409, "Agent reported a pending backup; explicit restoration is required")
            if job["status"] not in {"succeeded", "failed"}:
                self.update_job(job, "failed", job["progress"], "Manually resolved; previous outcome unknown")
                audit_message = "Operator confirmed hardware idle; Agent verified no local operation. Previous outcome unknown."
            else:
                # Job reconciliation may arrive while the idle fence is waiting for its ACK.
                # That authoritative terminal result is stronger than a manual unknown resolution.
                audit_message = (
                    "Agent verified idle; preserved authoritative "
                    + job["status"]
                    + " result received during recovery."
                )
            self.flash_locks.pop(device_id, None)
            self.audit(
                "firmware_manual_recovery",
                device_id,
                user["name"],
                audit_message,
            )
            self.changed(device_id)
            return dict(self.jobs[job_id])

    async def fence_control(self, device_id, epoch):
        agent = self.agents.get(self.devices[device_id]["agent_id"])
        if agent:
            try:
                await self.send(
                    agent,
                    dict(
                        type="control",
                        device_id=device_id,
                        epoch=epoch,
                        active=False,
                        expires_at_ms=0,
                        command_id=secrets.token_hex(16),
                    ),
                    fence=True,
                )
            except (OSError, RuntimeError, TimeoutError):
                self.disconnect(agent)

    async def maintenance(self):
        while True:
            await asyncio.sleep(0.5)
            now = time.time()
            heartbeat_now = time.monotonic()
            for agent in list(self.agents.values()):
                heartbeat_timeout = self._heartbeat_timeout(agent)
                if heartbeat_now - agent.seen > heartbeat_timeout:
                    self.disconnect(agent, reason=f"Heartbeat timeout (no Agent messages for {heartbeat_timeout:g} seconds)")
                    await self.close_socket(agent.websocket, 1011)
            for device_id, lease in list(self.leases.items()):
                # A previous send can yield to renewal; never revoke its replacement lease.
                if self.leases.get(device_id) is not lease:
                    continue
                if lease["expires"] <= now or not self.store.session(lease["token"]):
                    # Fence immediately; local expiry is authoritative even if release ACK is lost.
                    self.leases.pop(device_id, None)
                    epoch = self.store.next_epoch(device_id)
                    self.changed(device_id)
                    await self.fence_control(device_id, epoch)
            for device_id, epoch in list(self.revoked_controls.items()):
                if self.revoked_controls.get(device_id) != epoch:
                    continue
                # Start a fence only after operations already issued to the card settle.
                if self.locks[device_id].locked() or device_id in self.flash_locks:
                    continue
                self.revoked_controls.pop(device_id)
                await self.fence_control(device_id, epoch)
            for browser in list(self.browsers):
                if not self.store.session(browser.token):
                    self.browsers.discard(browser)
                    await self.close_socket(browser.websocket, 4401)
