import asyncio
import contextlib
import hashlib
import hmac
import ipaddress
import logging
import re
import time
from collections import OrderedDict, deque
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from virtualdevice import __version__ as VERSION
from virtualdevice.heartbeat import AGENT_HEARTBEAT_ACK_TIMEOUT_CODE

from .agent_tunnel import (
    AgentTunnel, AgentTunnelAlreadyActive, AgentTunnelDurationExceeded, AgentTunnelNotRunning,
    AgentTunnelUnavailable,
)
from .card_access import CardAccessUpdate
from .companies import create_company_site
from .config import Settings
from .coordinator import Agent, Browser, Coordinator, DispatchDenied, InventoryQuotaExceeded, firmware_format
from .heartbeat import HeartbeatSettings
from .members import MemberActivation, MemberCreate, MemberRoleUpdate, Members
from .models import (
    AgentPairing, Command, DemoLogin, Epoch, ExperimentNote, Login, Recovery, Registration, TunnelRequest, TunnelStart,
)
from .store import Store, password_hash, password_matches, timestamp

LOGGER = logging.getLogger(__name__)
AGENT_PAIRING_SECONDS = 300
AGENT_INSTALLER_NAME = "VirtualDevice-Agent-Setup.exe"
TUNNEL_LOCAL_ONLY = "Geçici tünel, parola korumalı yerel panelde kullanılabilir."
TUNNEL_TOOL_MISSING = "Cloudflare tünel aracı bu bilgisayarda bulunamadı."


def public_user(user, can_manage_access):
    return {**{k: user[k] for k in ("id", "email", "name", "role")}, "can_manage_access": can_manage_access}


def loopback(address):
    try:
        return ipaddress.ip_address(address).is_loopback
    except ValueError:
        return False


def create_app(settings: Settings | None = None, *, shared_tunnel: AgentTunnel | None = None):
    settings = settings or Settings.from_env()
    login_attempts = OrderedDict()
    registration_attempts = OrderedDict()
    invitation_attempts = OrderedDict()
    pairing_issues = OrderedDict()
    pairing_attempts = OrderedDict()
    agent_installer = Path(settings.agent_installer).resolve()

    @asynccontextmanager
    async def lifespan(application):
        store = Store(settings.database_path)
        if settings.admin_password and (settings.demo_mode or store.workspace() is None):
            store.ensure_user(settings.admin_email, "Administrator", "operator", settings.admin_password)
        if not settings.demo_mode and store.workspace() is None:
            existing = store.user(settings.admin_email)
            if existing and existing["role"] == "operator" and existing["password"] and not existing["disabled"]:
                store.adopt_workspace("Mevcut çalışma alanı", existing["id"])
        if settings.demo_mode:
            store.ensure_user("operator@demo.local", "Demo Operator", "operator")
            store.ensure_user("viewer@demo.local", "Demo Viewer", "viewer")
        # Equalize password work for nonexistent accounts.
        application.state.dummy_password = password_hash("unusable-account-placeholder")
        coordinator = Coordinator(settings, store)
        application.state.store, application.state.coordinator = store, coordinator
        application.state.members = Members(store)
        tunnel = shared_tunnel if shared_tunnel is not None else AgentTunnel(application, settings.resolve_cloudflared())
        application.state.agent_tunnel = tunnel
        maintenance = asyncio.create_task(coordinator.maintenance())
        try:
            yield
        finally:
            if shared_tunnel is None:
                try:
                    await tunnel.stop()
                except Exception as exc:
                    LOGGER.warning("Managed Agent tunnel shutdown failed (%s)", type(exc).__name__)
            maintenance.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await maintenance
            for agent in list(coordinator.agents.values()):
                coordinator.disconnect(agent, reason="Server shutdown")
                with contextlib.suppress(Exception):
                    await agent.websocket.close(code=1001)
            for browser in list(coordinator.browsers):
                with contextlib.suppress(Exception):
                    await browser.websocket.close(code=1001)
            store.close()

    application = FastAPI(title="VirtualDevice", version=VERSION, lifespan=lifespan)
    application.state.settings = settings

    def origin_allowed(connection):
        origin = connection.headers.get("origin")
        panel_origin = connection.scope.get("state", {}).get("vd_panel_origin")
        return origin == panel_origin if panel_origin else origin in settings.allowed_origins

    def secure_session_cookie(request):
        return settings.secure_cookies or bool(request.scope.get("state", {}).get("vd_panel_origin"))

    def workspace_prefix(connection):
        return connection.scope.get("state", {}).get("vd_workspace_prefix", "")

    def session_cookie(connection):
        prefix = workspace_prefix(connection)
        return (f"vd_session_{prefix.rsplit('/', 1)[-1]}", prefix + "/") if prefix else ("vd_session", "/")

    @application.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        errors = exc.errors()
        message = errors[0]["msg"] if errors else "Invalid request"
        return JSONResponse({"detail": "Invalid request: " + message}, status_code=422)

    @application.middleware("http")
    async def origin_guard(request, call_next):
        origin = request.headers.get("origin")
        if (
            request.method in {"POST", "PUT", "PATCH", "DELETE"}
            and origin
            and not origin_allowed(request)
        ):
            return JSONResponse({"detail": "Origin not allowed"}, status_code=403)
        length = request.headers.get("content-length")
        if length is not None:
            try:
                declared = int(length)
                if declared < 0:
                    raise ValueError
            except ValueError:
                return JSONResponse({"detail": "Invalid Content-Length"}, status_code=400)
        # Only the firmware route has a larger multipart cap. A caller-supplied
        # Content-Type must not bypass the normal body limit on JSON routes.
        firmware_upload = (
            request.method == "POST"
            and re.fullmatch(r"/api/devices/[^/]+/firmware", request.url.path) is not None
            and "multipart/form-data" in request.headers.get("content-type", "").lower()
        )
        if (
            request.method in {"POST", "PUT", "PATCH"}
            and not firmware_upload
        ):
            total = 0
            chunks = []
            async for chunk in request.stream():
                total += len(chunk)
                if total > 65536:
                    return JSONResponse({"detail": "Request body exceeds 64 KiB"}, status_code=413)
                chunks.append(chunk)
            request._body = b"".join(chunks)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    def coordinator():
        return application.state.coordinator

    def authenticate(request, operator=False):
        token = request.cookies.get(session_cookie(request)[0], "")
        user = application.state.store.session(token)
        if not user:
            raise HTTPException(401, "Sign in required")
        if operator and user["role"] != "operator":
            raise HTTPException(403, "Operator role required")
        return token, user

    def authenticate_device(request, device_id, operator=False):
        token, user = authenticate(request, operator)
        coordinator().require_card_access(device_id, user, operator)
        return token, user

    @contextmanager
    def device_action(request, device_id):
        credentials = authenticate_device(request, device_id, operator=True)
        try:
            yield credentials
        except DispatchDenied:
            raise
        except HTTPException:
            authenticate_device(request, device_id)
            raise
        else:
            # A hardware request already sent can finish after its caller loses card access.
            authenticate_device(request, device_id)

    def access_manager(request):
        _, user = authenticate(request)
        if not coordinator().can_manage_access(user):
            raise HTTPException(403, "Access administrator role required")
        return user

    def member_manager(request):
        user = access_manager(request)
        if settings.demo_mode:
            raise HTTPException(404, "Üye yönetimi normal çalışma alanında kullanılabilir.")
        return user

    def rate_limit(request, registry=login_attempts, *, action="login", limit=10, key=None):
        if key is None:
            key = request.client.host if request.client else "unknown"
        now = time.monotonic()
        attempts = registry.setdefault(key, deque())
        registry.move_to_end(key)
        while attempts and attempts[0] < now - 60:
            attempts.popleft()
        if len(attempts) >= limit:
            raise HTTPException(429, f"Too many {action} attempts; wait one minute")
        attempts.append(now)
        while len(registry) > 1000:
            registry.popitem(last=False)

    def local_connection(connection):
        host = connection.url.hostname
        client = connection.client
        return client is not None and loopback(client.host) and (host == "localhost" or loopback(host))

    def pairing_allowed(connection):
        return local_connection(connection) or (not settings.demo_mode and connection.url.scheme in {"https", "wss"})

    def tunnel_management_allowed(request):
        return not settings.demo_mode and local_connection(request)

    def require_tunnel_manager(request):
        access_manager(request)
        if not tunnel_management_allowed(request):
            raise HTTPException(403, TUNNEL_LOCAL_ONLY)
        return application.state.agent_tunnel

    def require_pairing_transport(request):
        if not pairing_allowed(request):
            raise HTTPException(403, "Uzak bilgisayar eşleştirmesi için HTTPS ve normal kullanıcı girişi gerekir.")

    def invitation_url(request, code):
        tunnel = application.state.agent_tunnel.status()
        origin = tunnel.get("panel_url") if tunnel["state"] == "running" else None
        if not origin:
            origin = request.headers.get("origin") if origin_allowed(request) else None
        if not origin:
            current_origin = str(request.base_url).removesuffix(workspace_prefix(request) + "/")
            origin = current_origin if current_origin in settings.allowed_origins else next(
                iter(settings.allowed_origins), current_origin,
            )
        return f"{origin}{workspace_prefix(request)}/#uye-daveti={code}"

    def workspace_tunnel_status(status, request):
        prefix = workspace_prefix(request)
        return {**status, **{key: status[key] + prefix for key in ("url", "panel_url") if status.get(key)}}

    def sign_in(request, response, user):
        if user.get("disabled"):
            raise HTTPException(401, "Account disabled")
        token = application.state.store.new_session(user["id"], settings.session_seconds)
        cookie, path = session_cookie(request)
        response.set_cookie(
            cookie,
            token,
            max_age=int(settings.session_seconds),
            httponly=True,
            secure=secure_session_cookie(request),
            samesite="strict",
            path=path,
        )
        coordinator().audit("login", None, user["name"], "Signed in")
        return {"user": public_user(user, coordinator().can_manage_access(user))}

    @application.get("/api/health")
    async def health():
        return {"status": "ok", "version": VERSION}

    @application.get("/api/meta")
    async def meta(request: Request):
        workspace = application.state.store.workspace()
        return {"demo_mode": settings.demo_mode, "version": VERSION,
                "workspace_name": workspace["name"] if workspace else None,
                "workspace_setup_available": not settings.demo_mode and local_connection(request) and workspace is None}

    @application.post("/api/auth/login")
    async def login(payload: Login, request: Request, response: Response):
        rate_limit(request)
        user = application.state.store.user(payload.email)
        valid = await asyncio.to_thread(
            password_matches,
            payload.password,
            user["password"] if user and user["password"] else application.state.dummy_password,
        )
        current = application.state.store.user(payload.email)
        if not valid or not user or not user["password"] or not current or user["password"] != current["password"]:
            raise HTTPException(401, "Email or password incorrect")
        return sign_in(request, response, current)

    @application.post("/api/auth/register", status_code=201)
    async def register(payload: Registration, request: Request, response: Response):
        if settings.demo_mode:
            raise HTTPException(404, "Registration disabled in demo mode")
        if not local_connection(request):
            raise HTTPException(403, "Mevcut çalışma alanının ilk kurulumu yerel bağlantı üzerinden yapılır.")
        store = application.state.store
        if store.workspace() is not None:
            raise HTTPException(409, "Bu çalışma alanında bir yönetici zaten var.")
        rate_limit(request, registration_attempts, action="registration", limit=5)
        if payload.email.endswith("@demo.local"):
            raise HTTPException(409, "Bu e-posta adresiyle yönetici hesabı oluşturulamıyor.")
        hashed_password = await asyncio.to_thread(password_hash, payload.password)
        user = store.create_workspace(payload.workspace_name, payload.email, payload.name, hashed_password)
        if user is None:
            raise HTTPException(409, "Bu çalışma alanı için yönetici hesabı oluşturulamadı.")
        return sign_in(request, response, user)

    @application.post("/api/auth/activate")
    async def activate_member(payload: MemberActivation, request: Request, response: Response):
        if settings.demo_mode:
            raise HTTPException(404, "Üye davetleri demo modunda kapalıdır.")
        if not pairing_allowed(request):
            raise HTTPException(403, "Uzak bağlantıda daveti açmak için HTTPS gerekir.")
        rate_limit(request, invitation_attempts, action="invitation activation", limit=8)
        hashed_password = await asyncio.to_thread(password_hash, payload.password)
        user = application.state.members.activate(payload.token, hashed_password)
        if user is None:
            raise HTTPException(400, "Davet süresi dolmuş, kullanılmış veya yeni bir bağlantıyla değiştirilmiş.")
        coordinator().audit("member_activated", None, user["name"], user["email"])
        return sign_in(request, response, user)

    @application.post("/api/auth/demo")
    async def demo(payload: DemoLogin, request: Request, response: Response):
        if not settings.demo_mode:
            raise HTTPException(404, "Demo sign in disabled")
        rate_limit(request)
        return sign_in(request, response, application.state.store.user(payload.role + "@demo.local"))

    @application.get("/api/auth/me")
    async def me(request: Request):
        _, user = authenticate(request)
        return {"user": public_user(user, coordinator().can_manage_access(user))}

    @application.post("/api/auth/logout")
    async def logout(request: Request, response: Response):
        token, user = authenticate(request)
        application.state.store.revoke(token)
        # Revocation fences HTTP immediately; uncertain firmware stays locked.
        for device_id, lease in list(coordinator().leases.items()):
            if lease["token"] == token:
                with contextlib.suppress(HTTPException):
                    await coordinator().release(device_id, token, user["name"], logout=True)
        for browser in list(coordinator().browsers):
            if browser.token == token:
                coordinator().browsers.discard(browser)
                await coordinator().close_socket(browser.websocket, 4401)
        cookie, path = session_cookie(request)
        response.delete_cookie(cookie, path=path, secure=secure_session_cookie(request), httponly=True, samesite="strict")
        coordinator().audit("logout", None, user["name"], "Signed out")
        return {"ok": True}

    @application.get("/api/devices")
    async def devices(request: Request):
        _, user = authenticate(request)
        return coordinator().visible_devices(user)

    @application.get("/api/devices/{device_id}")
    async def device(device_id: str, request: Request):
        _, user = authenticate(request)
        return coordinator().device_for(user, device_id)

    @application.get("/api/card-access")
    async def card_access(request: Request):
        access_manager(request)
        coord = coordinator()
        return {"users": [coord.account_policy(user) for user in coord.access_accounts()]}

    @application.put("/api/card-access/{user_id}")
    async def update_card_access(user_id: str, payload: CardAccessUpdate, request: Request):
        manager = access_manager(request)
        return {"user": coordinator().update_card_policy(user_id, payload, manager)}

    @application.get("/api/members")
    async def members(request: Request):
        admin = member_manager(request)
        return {"members": application.state.members.list(admin["id"])}

    @application.post("/api/members", status_code=201)
    async def invite_member(payload: MemberCreate, request: Request):
        admin = member_manager(request)
        result = application.state.members.create(name=payload.name, email=payload.email, role=payload.role)
        if result is None:
            raise HTTPException(409, "Bu e-posta adresiyle üye eklenemedi.")
        member, token, _ = result
        coordinator().audit("member_invited", None, admin["name"], member["email"])
        return {"member": member, "invitation_url": invitation_url(request, token)}

    @application.post("/api/members/{user_id}/invitation", status_code=201)
    async def renew_member_invitation(user_id: str, request: Request):
        admin = member_manager(request)
        result = application.state.members.renew(user_id, admin["id"])
        if result is None:
            raise HTTPException(404, "Bu üyenin yenilenebilecek bir daveti yok.")
        member, token, _ = result
        coordinator().audit("member_invitation_renewed", None, admin["name"], member["email"])
        return {"invitation_url": invitation_url(request, token)}

    @application.patch("/api/members/{user_id}/role")
    async def change_member_role(user_id: str, payload: MemberRoleUpdate, request: Request):
        admin = member_manager(request)
        result = application.state.members.change_role(user_id, payload.role, admin["id"])
        if result is None:
            raise HTTPException(404, "Rolü değiştirilebilecek üye bulunamadı.")
        member, changed = result
        if changed:
            coord = coordinator()
            coord.revoke_member_control(user_id, {})
            coord.audit("member_role_changed", None, admin["name"], f"{member['email']} · {member['role']}")
        return {"member": member}

    @application.post("/api/devices/{device_id}/control")
    async def control(device_id: str, request: Request):
        with device_action(request, device_id) as (token, user):
            return await coordinator().control(device_id, token, user)

    @application.delete("/api/devices/{device_id}/control")
    async def release(device_id: str, request: Request):
        with device_action(request, device_id) as (token, user):
            await coordinator().release(device_id, token, user["name"])
            return {"ok": True, "device": coordinator().device_for(user, device_id)}

    @application.post("/api/devices/{device_id}/commands")
    async def command(device_id: str, payload: Command, request: Request):
        with device_action(request, device_id) as (token, user):
            return await coordinator().command(device_id, token, user, payload.model_dump())

    @application.post("/api/devices/{device_id}/connection-test")
    async def connection_test(device_id: str, payload: Epoch, request: Request):
        with device_action(request, device_id) as (token, user):
            return await coordinator().connection_test(device_id, token, user, payload.epoch)

    @application.post("/api/devices/{device_id}/reset")
    async def reset(device_id: str, payload: Epoch, request: Request):
        with device_action(request, device_id) as (token, user):
            return await coordinator().command(device_id, token, user, payload.model_dump(), "reset")

    @application.get("/api/devices/{device_id}/logs")
    async def logs(
        device_id: str, request: Request, after: int = 0, stream_id: str | None = None, limit: int = 500
    ):
        authenticate_device(request, device_id)
        if after < 0 or not 1 <= limit <= 2000 or (stream_id is not None and len(stream_id) > 128):
            raise HTTPException(422, "Invalid replay cursor or limit")
        return coordinator().replay(device_id, after, stream_id, limit)

    @application.get("/api/devices/{device_id}/firmware")
    async def firmware(device_id: str, request: Request):
        authenticate_device(request, device_id)
        return {"jobs": application.state.store.jobs(device_id)[:100]}

    @application.get("/api/devices/{device_id}/experiments")
    async def experiments(device_id: str, request: Request):
        authenticate_device(request, device_id)
        return {"experiments": coordinator().experiments.list(device_id)}

    @application.post("/api/devices/{device_id}/experiments", status_code=201)
    async def start_experiment(device_id: str, request: Request):
        _, user = authenticate_device(request, device_id, operator=True)
        coord = coordinator()
        device = coord.get(device_id)
        cursor = max(device["last_seq"], coord.announced_sequences.get(device_id, 0))
        return {"experiment": coord.experiments.start(device, user["name"], cursor)}

    @application.get("/api/devices/{device_id}/experiments/{experiment_id}")
    async def experiment(device_id: str, experiment_id: str, request: Request,
                         limit: int | None = Query(None, ge=1, le=200)):
        authenticate_device(request, device_id)
        return coordinator().experiments.report(device_id, experiment_id, limit)

    @application.post("/api/devices/{device_id}/experiments/{experiment_id}/notes", status_code=201)
    async def experiment_note(device_id: str, experiment_id: str, payload: ExperimentNote, request: Request):
        _, user = authenticate_device(request, device_id)
        return {"event": coordinator().experiments.note(device_id, experiment_id, user["name"], payload.text)}

    @application.post("/api/devices/{device_id}/experiments/{experiment_id}/finish")
    async def finish_experiment(device_id: str, experiment_id: str, request: Request):
        _, user = authenticate_device(request, device_id, operator=True)
        return {"experiment": coordinator().experiments.finish(device_id, experiment_id, user["name"])}

    @application.post("/api/devices/{device_id}/firmware", status_code=202)
    async def upload(device_id: str, request: Request):
        with device_action(request, device_id) as (token, user):
            return await upload_firmware(device_id, request, token, user)

    async def upload_firmware(device_id, request, token, user):
        # Cap transfer before multipart parsing to bound disk/memory, even chunked uploads.
        _, file_limit = firmware_format(coordinator().get(device_id))
        multipart_limit = file_limit + 65536
        if int(request.headers.get("content-length", "0")) > multipart_limit:
            raise HTTPException(413, "Firmware upload exceeds this board's size limit")
        total = 0
        chunks = []
        async for chunk in request.stream():
            total += len(chunk)
            if total > multipart_limit:
                raise HTTPException(413, "Firmware upload exceeds this board's size limit")
            chunks.append(chunk)
        request._body = b"".join(chunks)
        request._stream_consumed = False
        async with request.form(max_files=1, max_fields=1, max_part_size=multipart_limit) as form:
            file = form.get("file")
            if not file or not hasattr(file, "read"):
                raise HTTPException(422, "Firmware file required")
            try:
                epoch = int(form.get("epoch", ""))
            except (ValueError, TypeError) as exc:
                raise HTTPException(422, "Valid epoch required") from exc
            filename = Path(str(file.filename).replace("\\", "/")).name
            content = await file.read(file_limit + 1)
            if len(content) > file_limit:
                raise HTTPException(413, "Firmware upload exceeds this board's size limit")
        return await coordinator().flash(device_id, token, user, epoch, filename, content)

    @application.post("/api/devices/{device_id}/firmware/{job_id}/resolve")
    async def recover(device_id: str, job_id: str, payload: Recovery, request: Request):
        with device_action(request, device_id) as (token, _):
            return await coordinator().recover(device_id, job_id, token)

    @application.post("/api/devices/{device_id}/firmware/{job_id}/rollback", status_code=202)
    async def rollback(device_id: str, job_id: str, payload: Recovery, request: Request):
        with device_action(request, device_id) as (token, _):
            return await coordinator().rollback(
                device_id, job_id, token, confirm_minima_reset=payload.confirm_minima_reset,
                confirm_micro_same_board=payload.confirm_micro_same_board,
            )

    @application.get("/api/activity")
    async def activity(request: Request, limit: int = 100):
        _, user = authenticate(request)
        if not 1 <= limit <= 1000:
            raise HTTPException(422, "Invalid activity limit")
        return {"events": coordinator().activity_for(user, limit)}

    @application.get("/api/agents")
    async def agents(request: Request):
        _, user = authenticate(request)
        coord = coordinator()
        agents_by_id = {agent["id"]: agent for agent in coord.list_agents(user)}
        if coord.can_manage_access(user):
            for pairing in application.state.store.paired_agents():
                agent_id = pairing["id"]
                if agent_id in settings.agent_keys:
                    continue
                row = agents_by_id.setdefault(agent_id, dict(
                    id=agent_id, name=pairing["name"], online=False, last_seen=None,
                    simulated=False, device_count=0, registered_device_count=0,
                ))
                row.update(paired=True, revoked=bool(pairing["revoked"]))
        return {"agents": list(agents_by_id.values())}

    @application.get("/api/settings/heartbeat")
    async def get_heartbeat_settings(request: Request):
        access_manager(request)
        return coordinator().heartbeat_settings()

    @application.delete("/api/agents/{agent_id}", status_code=204)
    async def delete_agent(agent_id: str, request: Request):
        user = access_manager(request)
        coordinator().delete_offline_agent(agent_id, user)

    @application.put("/api/settings/heartbeat")
    async def save_heartbeat_settings(payload: HeartbeatSettings, request: Request):
        access_manager(request)
        return coordinator().update_heartbeat(payload)

    @application.get("/api/settings/tunnel")
    async def tunnel_status(request: Request):
        access_manager(request)
        if not tunnel_management_allowed(request):
            return dict(available=False, state="stopped", url=None, expires_at=None, message=TUNNEL_LOCAL_ONLY)
        status = application.state.agent_tunnel.status()
        if not status["available"] and not status["message"]:
            status["message"] = TUNNEL_TOOL_MISSING
        return workspace_tunnel_status(status, request)

    @application.post("/api/settings/tunnel", status_code=202)
    async def start_tunnel(payload: TunnelStart, request: Request):
        tunnel = require_tunnel_manager(request)
        try:
            return workspace_tunnel_status(await tunnel.start(payload.duration_minutes, share_panel=payload.share_panel),
                                           request)
        except AgentTunnelUnavailable as exc:
            raise HTTPException(503, TUNNEL_TOOL_MISSING) from exc
        except AgentTunnelAlreadyActive as exc:
            raise HTTPException(409, "Geçici tünel zaten çalışıyor veya başlatılıyor.") from exc
        except AgentTunnelDurationExceeded as exc:
            raise HTTPException(422, str(exc)) from exc

    @application.patch("/api/settings/tunnel")
    async def extend_tunnel(payload: TunnelRequest, request: Request):
        tunnel = require_tunnel_manager(request)
        try:
            return workspace_tunnel_status(await tunnel.extend(payload.duration_minutes), request)
        except AgentTunnelNotRunning as exc:
            raise HTTPException(409, str(exc)) from exc
        except AgentTunnelDurationExceeded as exc:
            raise HTTPException(422, str(exc)) from exc

    @application.delete("/api/settings/tunnel")
    async def stop_tunnel(request: Request):
        return await require_tunnel_manager(request).stop()

    @application.delete("/api/agents/{agent_id}/pairing", status_code=204)
    @application.post("/api/agents/{agent_id}/pairing/emergency-revoke", status_code=204)
    async def revoke_agent_pairing(agent_id: str, request: Request):
        _, user = authenticate(request)
        coord = coordinator()
        if not coord.can_manage_access(user):
            raise HTTPException(403, "Access manager required")
        store = application.state.store
        pairing = store.paired_agent(agent_id)
        if pairing is None or agent_id in settings.agent_keys:
            raise HTTPException(404, "Pairing not found")
        if pairing["revoked"]:
            return Response(status_code=204)
        emergency = request.method == "POST"
        if not emergency and any(device_id.startswith(agent_id + ":") for device_id in coord.flash_locks):
            raise HTTPException(409, "pairing_has_unfinished_firmware")
        store.revoke_paired_agent(agent_id)
        agent = coord.agents.get(agent_id)
        if agent is not None:
            coord.disconnect(agent, reason="Agent pairing revoked")
        event = "agent_pairing_emergency_revoked" if emergency else "agent_pairing_revoked"
        coord.audit(event, None, user["name"], pairing["name"])
        if agent is not None:
            await coord.close_socket(agent.websocket, 4401)
        return Response(status_code=204)

    @application.get("/api/agent-installation")
    async def installation(request: Request):
        authenticate(request)
        enabled = pairing_allowed(request)
        return {"installer_available": enabled and agent_installer.is_file(), "pairing_enabled": enabled}

    @application.get("/api/agent-installer")
    async def download_agent(request: Request):
        authenticate(request)
        require_pairing_transport(request)
        if not agent_installer.is_file():
            raise HTTPException(404, "Windows Agent kurulum dosyası henüz hazır değil.")
        return FileResponse(agent_installer, filename=AGENT_INSTALLER_NAME, media_type="application/octet-stream")

    @application.post("/api/agent-pairings", status_code=201)
    async def issue_agent_pairing(request: Request):
        _, user = authenticate(request)
        require_pairing_transport(request)
        rate_limit(request, pairing_issues, action="pairing code creation", key=user["id"])
        code, expires = application.state.store.issue_agent_code(user["id"], AGENT_PAIRING_SECONDS)
        return {"code": code, "expires_at": datetime.fromtimestamp(expires, timezone.utc).isoformat()}

    @application.post("/api/agent-pairings/redeem", status_code=201)
    async def redeem_agent_pairing(payload: AgentPairing, request: Request):
        require_pairing_transport(request)
        rate_limit(request, pairing_attempts, action="pairing", limit=20)
        identity = application.state.store.redeem_agent_code(payload.code, payload.name)
        if identity is None:
            raise HTTPException(400, "Bağlantı kodu geçersiz, kullanılmış veya süresi dolmuş.")
        return identity

    @application.websocket("/ws/agent/{agent_id}")
    async def agent_socket(websocket: WebSocket, agent_id: str):
        managed_tunnel = websocket.scope.get("state", {}).get("vd_agent_tunnel") is True
        expected = None if managed_tunnel else settings.agent_keys.get(agent_id)
        authorization = websocket.headers.get("authorization", "")
        paired = None
        if expected is not None:
            authorized = expected and hmac.compare_digest(authorization.encode(), ("Bearer " + expected).encode())
        elif (re.fullmatch(r"paired-[0-9a-f]{24}", agent_id)
              and pairing_allowed(websocket)
              and re.fullmatch(r"Bearer [A-Za-z0-9_-]{43}", authorization)):
            paired = application.state.store.paired_agent(agent_id)
            authorized = paired is not None and not paired["revoked"] and hmac.compare_digest(
                hashlib.sha256(authorization[7:].encode()).hexdigest(), paired["token_hash"]
            )
        else:
            authorized = False
        if not authorized:
            await websocket.close(code=4401)
            return
        if agent_id in coordinator().agents:
            LOGGER.warning("Agent WebSocket rejected (reason=duplicate_session)")
            await websocket.close(code=4409)
            return
        await websocket.accept()
        agent = None
        disconnect_reason = "Agent disconnected"
        try:
            payload = await asyncio.wait_for(websocket.receive_json(), 10)
            if (
                not isinstance(payload, dict)
                or payload.get("type") != "hello"
                or payload.get("protocol") != 1
            ):
                raise ValueError("Protocol hello required")
            if (
                not isinstance(payload.get("name"), str)
                or not 1 <= len(payload["name"]) <= 128
                or not isinstance(payload.get("simulated"), bool)
            ):
                raise ValueError("Invalid Agent metadata")
            descriptors = coordinator().validate_inventory(agent_id, payload.get("devices"))
            if paired is not None:
                current = application.state.store.paired_agent(agent_id)
                if current is None or current["revoked"]:
                    await websocket.close(code=4401)
                    return
            agent = Agent(
                agent_id, paired["name"] if paired is not None else payload["name"], payload["simulated"], websocket,
                heartbeat_settings_supported=payload.get("heartbeat_settings_supported") is True,
            )
            await coordinator().attach(agent, descriptors, payload.get("jobs", []))
            while True:
                payload = await websocket.receive_json()
                if coordinator().agents.get(agent.id) is not agent:
                    raise ValueError("Superseded Agent connection")
                if not isinstance(payload, dict):
                    raise ValueError("Expected object frame")
                agent.seen = time.monotonic()
                coordinator().agent_info[agent.id]["last_seen"] = timestamp()
                kind = payload.get("type")
                if kind == "heartbeat":
                    await coordinator().send(agent, coordinator().heartbeat_ack(agent))
                elif kind == "devices":
                    descriptors = coordinator().validate_inventory(agent.id, payload.get("devices"))
                    coordinator().inventory(agent, descriptors)
                elif kind == "serial":
                    coordinator().serial(agent, payload.get("record"), replayed=payload.get("replayed", False))
                elif kind == "ack":
                    coordinator().ack(agent, payload)
                elif kind == "flash_status":
                    coordinator().job_report(agent.id, payload)
                elif kind == "gap":
                    device_id = payload.get("device_id")
                    if (
                        not isinstance(device_id, str)
                        or device_id not in coordinator().devices
                        or coordinator().devices[device_id]["agent_id"] != agent.id
                    ):
                        raise ValueError("Gap ownership mismatch")
                    if payload.get("stream_id") != coordinator().devices[device_id]["stream_id"]:
                        raise ValueError("Gap stream mismatch")
                    oldest = payload.get("oldest_seq")
                    latest = payload.get("latest_seq")
                    if (
                        not isinstance(oldest, int)
                        or isinstance(oldest, bool)
                        or oldest < 0
                        or not isinstance(latest, int)
                        or isinstance(latest, bool)
                        or latest < oldest
                    ):
                        raise ValueError("Invalid gap cursor")
                    coordinator().gaps[device_id] = max(coordinator().gaps.get(device_id, 0), oldest - 1)
                else:
                    raise ValueError("Unknown Agent frame")
        except WebSocketDisconnect as exc:
            disconnect_reason = "WebSocket closed"
            if exc.code == 1012:
                disconnect_reason = "WebSocket service restart (code 1012)"
            elif exc.code == AGENT_HEARTBEAT_ACK_TIMEOUT_CODE:
                disconnect_reason = "Agent reported heartbeat acknowledgement timeout"
            elif isinstance(exc.code, int):
                disconnect_reason = f"WebSocket closed (code {int(exc.code)})"
        except InventoryQuotaExceeded:
            disconnect_reason = "Retained card quota exceeded"
            with contextlib.suppress(RuntimeError, WebSocketDisconnect):
                await websocket.close(code=4408, reason=disconnect_reason)
        except (ValueError, ValidationError, TimeoutError, KeyError, TypeError) as exc:
            disconnect_reason = (
                "Agent WebSocket operation timed out" if isinstance(exc, TimeoutError) else "Invalid Agent protocol frame"
            )
            with contextlib.suppress(RuntimeError, WebSocketDisconnect):
                await websocket.close(code=4400)
        finally:
            if agent:
                coordinator().disconnect(agent, reason=disconnect_reason)

    @application.websocket("/ws/browser")
    async def browser_socket(websocket: WebSocket):
        token = websocket.cookies.get(session_cookie(websocket)[0], "")
        if not origin_allowed(websocket):
            await websocket.close(code=4403)
            return
        if not application.state.store.session(token):
            await websocket.close(code=4401)
            return
        await websocket.accept()
        coord = coordinator()
        browser = Browser(websocket, token, asyncio.Queue(maxsize=settings.browser_queue_size))
        coord.browsers.add(browser)

        async def write():
            while True:
                queued = await browser.queue.get()
                user = application.state.store.session(token)
                if not user:
                    await coord.close_socket(websocket, 4401)
                    return
                frame = coord.browser_frame(user, queued)
                if frame is not None:
                    await websocket.send_json(frame)

        writer = None
        try:
            browser.queue.put_nowait(dict(type="snapshot"))
            writer = asyncio.create_task(write())
            while True:
                payload = await websocket.receive_json()
                user = application.state.store.session(token)
                if not user:
                    await websocket.close(code=4401)
                    return
                if not isinstance(payload, dict):
                    raise ValueError("Object frame required")
                if payload.get("type") == "ping":
                    browser.queue.put_nowait(dict(type="pong", timestamp=timestamp()))
                elif payload.get("type") == "subscribe":
                    device_id, after, stream_id = (
                        payload.get("device_id"),
                        payload.get("after", 0),
                        payload.get("stream_id"),
                    )
                    if (
                        not isinstance(device_id, str)
                        or isinstance(after, bool)
                        or not isinstance(after, int)
                        or after < 0
                        or (
                            stream_id is not None and (not isinstance(stream_id, str) or len(stream_id) > 128)
                        )
                    ):
                        raise ValueError("Invalid subscription")
                    try:
                        coord.require_card_access(device_id, user)
                    except HTTPException as exc:
                        if exc.status_code != 404:
                            raise
                        browser.subscriptions.clear()
                        continue
                    replay = coord.replay(device_id, after, stream_id, settings.log_capacity)
                    # This has no await between replay and subscription, so live records cannot overtake replay.
                    browser.subscriptions = {device_id}
                    browser.queue.put_nowait(dict(type="replay", device_id=device_id, **replay))
                else:
                    raise ValueError("Unknown browser frame")
        except WebSocketDisconnect:
            pass
        except (ValueError, KeyError, HTTPException, asyncio.QueueFull):
            with contextlib.suppress(RuntimeError, WebSocketDisconnect):
                await websocket.close(code=4400)
        finally:
            coord.browsers.discard(browser)
            if writer:
                writer.cancel()
                with contextlib.suppress(asyncio.CancelledError, RuntimeError, WebSocketDisconnect):
                    await writer

    @application.get("/{path:path}", include_in_schema=False)
    async def frontend(path: str):
        if path.startswith(("api/", "ws/")):
            raise HTTPException(404, "Not found")
        directory = Path(settings.frontend_dir).resolve()
        candidate = (directory / path).resolve()
        if not candidate.is_relative_to(directory):
            raise HTTPException(404, "Not found")
        if candidate.is_file():
            return FileResponse(candidate)
        index = directory / "index.html"
        if index.is_file() and (not Path(path).suffix):
            return FileResponse(index)
        raise HTTPException(404, "Frontend not built; run the frontend build")

    return application


settings = Settings.from_env()
app = create_app(settings) if settings.demo_mode else create_company_site(settings, create_app)
