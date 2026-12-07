import asyncio
import ipaddress
import logging
import os
import re
import socket
import subprocess
from contextlib import ExitStack, nullcontext, suppress
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal, NotRequired, TypedDict

import uvicorn
from fastapi.responses import Response
from uvicorn.protocols.http.h11_impl import H11Protocol

LOGGER = logging.getLogger(__name__)
_LOOPBACK = "127.0.0.1"
_STARTUP_SECONDS = 30
_SHUTDOWN_SECONDS = 2
_LOG_LINE_BYTES = 8192
_PAIRING_PATH = "/api/agent-pairings/redeem"
_PAIRED_PATH = re.compile(r"/ws/agent/paired-[0-9a-f]{24}")
_PAIRING_REVOCATION = re.compile(r"/api/agents/paired-[0-9a-f]{24}/pairing(?P<emergency>/emergency-revoke)?")
_HEARTBEAT_SETTINGS = "/api/settings/heartbeat"
_WORKSPACE_PATH = re.compile(r"/s/[a-z0-9][a-z0-9-]{0,62}(?=/|$)")
_COMPANY_LOOKUP = re.compile(r"/api/companies/[a-z0-9][a-z0-9-]{0,62}")
_MEMBER_UPDATE = re.compile(r"/api/members/[a-f0-9]{24}/(role|invitation)")
_PANEL_FILES = re.compile(r"/(?:assets|fonts)/[A-Za-z0-9_-][A-Za-z0-9_.-]*")
_PANEL_GET = {
    "/", "/index.html", "/favicon.svg", "/lab-bench.webp",
    "/api/meta", "/api/health", "/api/auth/me", "/api/devices", "/api/activity", "/api/agents",
    "/api/card-access", "/api/agent-installation", "/api/agent-installer", "/api/members",
    _HEARTBEAT_SETTINGS, "/api/settings/tunnel",
}
_PANEL_POST = {"/api/auth/login", "/api/auth/logout", "/api/auth/activate", "/api/agent-pairings", "/api/members",
               "/api/companies"}
_QUICK_URL_LINE = re.compile(
    rb"(?:[^|\r\n]*\|[ \t]*)?"
    rb"(https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.trycloudflare\.com)"
    rb"(?:[ \t]*\|)?[ \t\r\n]*"
)
_CONNECTION_LINE = re.compile(rb"(?:\S+ )?INF Registered tunnel connection(?:\s|$)")
_CONNECTOR_ENV = {
    "SYSTEMROOT", "WINDIR", "PATH", "TMP", "TEMP", "TMPDIR", "LANG", "LC_ALL",
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR",
}


class AgentTunnelUnavailable(RuntimeError):
    pass


class AgentTunnelAlreadyActive(RuntimeError):
    pass


class AgentTunnelNotRunning(RuntimeError):
    pass


class AgentTunnelDurationExceeded(RuntimeError):
    pass


class AgentTunnelStatus(TypedDict):
    available: bool
    state: Literal["stopped", "starting", "running", "error"]
    url: str | None
    expires_at: str | None
    message: str | None
    panel_url: NotRequired[str]


def _expiry_timestamp(seconds: int | float):
    try:
        return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()
    except (OverflowError, ValueError) as exc:
        raise AgentTunnelDurationExceeded("Tünel süresi geçerli bir bitiş zamanı için çok büyük.") from exc


def _panel_request(scope, path):
    if scope["type"] == "websocket":
        return path == "/ws/browser"
    if scope["type"] != "http":
        return False
    method = scope["method"]
    if path.startswith("/api/devices/"):
        return method in {"GET", "POST", "DELETE"}
    if method == "GET":
        return path in _PANEL_GET or _PANEL_FILES.fullmatch(path) is not None or bool(_COMPANY_LOOKUP.fullmatch(path))
    member_action = _MEMBER_UPDATE.fullmatch(path)
    if member_action:
        return (member_action[1], method) in {("invitation", "POST"), ("role", "PATCH")}
    pairing_action = _PAIRING_REVOCATION.fullmatch(path)
    if pairing_action:
        return method == ("POST" if pairing_action["emergency"] else "DELETE")
    if method == "POST":
        return path in _PANEL_POST
    return method == "PUT" and (path == _HEARTBEAT_SETTINGS or path.startswith("/api/card-access/"))


class _Listener(uvicorn.Server):
    def capture_signals(self):
        # The main application server already owns process signal handling.
        return nullcontext()


class _TunnelHTTPProtocol(H11Protocol):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Uvicorn's config-level access_log switch would change the main server's logger.
        self.access_log = False


class AgentTunnel:
    def __init__(self, main_app, executable: str | None):
        self._app = main_app
        self._executable = Path(executable) if executable else None
        self._task: asyncio.Task | None = None
        self._process: asyncio.subprocess.Process | None = None
        self._stop_requested = asyncio.Event()
        self._state: Literal["stopped", "starting", "running", "error"] = "stopped"
        self._url: str | None = None
        self._expires_at: str | None = None
        self._deadline: float | None = None
        self._expiry: asyncio.Future | None = None
        self._expiry_timer: asyncio.TimerHandle | None = None
        self._message: str | None = None
        self._share_panel = False

    def _available(self):
        executable = self._executable
        if not executable or not executable.is_absolute():
            return False
        if os.name == "nt" and executable.suffix.lower() != ".exe":
            return False
        return executable.is_file() and os.access(executable, os.X_OK)

    def status(self) -> AgentTunnelStatus:
        status: AgentTunnelStatus = {
            "available": self._available(),
            "state": self._state,
            "url": self._url,
            "expires_at": self._expires_at,
            "message": self._message,
        }
        if self._url and self._share_panel:
            status["panel_url"] = self._url
        return status

    async def start(self, duration_minutes: int | float | None, *, share_panel: bool = False) -> AgentTunnelStatus:
        if (self._task and not self._task.done()) or (self._process and self._process.returncode is None):
            raise AgentTunnelAlreadyActive("Geçici Agent tüneli zaten etkin.")
        if not self._available():
            raise AgentTunnelUnavailable("cloudflared kullanılamıyor.")
        duration_seconds = None if duration_minutes is None else duration_minutes * 60
        if duration_seconds is not None:
            if duration_seconds <= 0:
                raise ValueError("Tünel süresi sıfırdan büyük olmalıdır.")
            _expiry_timestamp(duration_seconds + _STARTUP_SECONDS)
        self._state = "starting"
        self._message = None
        self._share_panel = share_panel
        self._stop_requested = asyncio.Event()
        self._task = asyncio.create_task(self._run(duration_seconds))
        return self.status()

    async def extend(self, duration_minutes: int) -> AgentTunnelStatus:
        now = asyncio.get_running_loop().time()
        deadline = self._deadline
        if (deadline is None or deadline <= now or self._expiry is None or self._expiry.done()
                or self._stop_requested.is_set()):
            raise AgentTunnelNotRunning("Uzatmak için süreli ve açık bir tünel gerekir.")
        if duration_minutes < 5:
            raise ValueError("Uzatma süresi en az 5 dakika olmalıdır.")
        duration_seconds = duration_minutes * 60
        _expiry_timestamp(duration_seconds)
        self._schedule_expiry(deadline + duration_seconds)
        return self.status()

    def _schedule_expiry(self, deadline: float):
        loop = asyncio.get_running_loop()
        self._expires_at = _expiry_timestamp(deadline - loop.time())
        self._deadline = deadline
        if self._expiry_timer is not None:
            self._expiry_timer.cancel()
        self._expiry_timer = loop.call_at(deadline, self._expiry.set_result, None)

    async def stop(self) -> AgentTunnelStatus:
        task = self._task
        self._stop_requested.set()
        if task and not task.done():
            # A disconnected HTTP caller must not interrupt process cleanup.
            await asyncio.shield(task)
        elif self._process and self._process.returncode is None:
            await _terminate(self._process)
        if self._task is task and (not self._process or self._process.returncode is not None):
            self._state = "stopped"
            self._message = None
        return self.status()

    async def _run(self, duration_seconds: int | float | None):
        loop = asyncio.get_running_loop()
        process = None
        listener = None
        listener_task = None
        watchers = []
        reason = "stopped"
        messages = {
            "startup_failed": "Geçici Agent tüneli başlatılamadı.",
            "startup_timeout": "cloudflared zamanında bağlantı kuramadı.",
            "connection_closed": "Geçici Agent tüneli beklenmedik şekilde kapandı.",
            "shutdown_failed": "cloudflared durdurulamadı.",
        }
        with ExitStack() as resources:
            try:
                if self._stop_requested.is_set():
                    return
                temporary = resources.enter_context(TemporaryDirectory(
                    prefix="virtualdevice-agent-tunnel-", ignore_cleanup_errors=True,
                ))
                config_path = Path(temporary) / "config.yml"
                config_path.write_text("{}\n", encoding="utf-8")
                origin = resources.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
                origin.bind((_LOOPBACK, 0))
                origin_url = f"http://{_LOOPBACK}:{origin.getsockname()[1]}"
                listener = _Listener(uvicorn.Config(
                    self._dispatch,
                    interface="asgi3",
                    host=_LOOPBACK,
                    http=_TunnelHTTPProtocol,
                    lifespan="off",
                    proxy_headers=False,
                    log_config=None,
                    timeout_graceful_shutdown=1,
                ))
                listener_task = asyncio.create_task(listener.serve(sockets=[origin]))
                async with asyncio.timeout(_STARTUP_SECONDS):
                    while not listener.started and not listener_task.done() and not self._stop_requested.is_set():
                        await asyncio.sleep(0.01)
                    if self._stop_requested.is_set():
                        return
                    if listener_task.done():
                        reason = "startup_failed"
                        return

                    kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
                    process = self._process = await asyncio.create_subprocess_exec(
                        str(self._executable), "tunnel", "--url", origin_url,
                        "--config", str(config_path), "--no-autoupdate",
                        stdin=asyncio.subprocess.DEVNULL,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.STDOUT,
                        env={key: value for key, value in os.environ.items() if key.upper() in _CONNECTOR_ENV},
                        limit=_LOG_LINE_BYTES,
                        **kwargs,
                    )
                    ready = loop.create_future()
                    stop = asyncio.create_task(self._stop_requested.wait())
                    logs = asyncio.create_task(_read_connector(process.stdout, ready))
                    exited = asyncio.create_task(process.wait())
                    watchers = [ready, stop, logs, exited]
                    ended = (listener_task, logs, exited)
                    await asyncio.wait((*ended, stop, ready), return_when=asyncio.FIRST_COMPLETED)
                    if self._stop_requested.is_set():
                        return
                    if not ready.done() or any(task.done() for task in ended):
                        reason = "startup_failed"
                        return

                running_tasks = (*ended, stop)
                if duration_seconds is not None:
                    self._expiry = loop.create_future()
                    watchers.append(self._expiry)
                    running_tasks += (self._expiry,)
                    self._schedule_expiry(loop.time() + duration_seconds)
                self._url = ready.result()
                self._state = "running"
                LOGGER.info("Managed Agent tunnel connected")
                done, _ = await asyncio.wait(running_tasks, return_when=asyncio.FIRST_COMPLETED)
                if not self._stop_requested.is_set():
                    reason = "expired" if self._expiry in done else "connection_closed"
            except TimeoutError:
                if not self._stop_requested.is_set():
                    reason = "startup_timeout"
            except Exception:
                reason = "connection_closed" if self._state == "running" else "startup_failed"
            finally:
                self._url = self._expires_at = None
                self._deadline = None
                if self._expiry_timer is not None:
                    self._expiry_timer.cancel()
                self._expiry_timer = self._expiry = None
                try:
                    if listener is not None:
                        listener.should_exit = True
                    if process is not None and not await _terminate(process):
                        reason = "shutdown_failed"
                    else:
                        self._process = None
                    if listener_task is not None:
                        await asyncio.wait((listener_task,), timeout=_SHUTDOWN_SECONDS)
                        if not listener_task.done():
                            for server in getattr(listener, "servers", ()):
                                server.close()
                            for connection in list(listener.server_state.connections):
                                connection.shutdown()
                        watchers.append(listener_task)
                finally:
                    for task in watchers:
                        task.cancel()
                    await asyncio.gather(*watchers, return_exceptions=True)
                    self._message = messages.get(reason)
                    self._state = "error" if self._message else "stopped"
                    log_end = LOGGER.warning if self._message else LOGGER.info
                    log_end("Managed Agent tunnel ended (reason=%s)", reason)

    async def _dispatch(self, scope, receive, send):
        full_path = scope["path"]
        workspace = _WORKSPACE_PATH.match(full_path)
        path = (full_path[workspace.end():] or "/") if workspace else full_path
        kind = scope["type"]
        http_pairing = kind == "http" and scope["method"] == "POST" and path == _PAIRING_PATH
        agent_socket = kind == "websocket" and _PAIRED_PATH.fullmatch(path)
        agent_request = bool(http_pairing or agent_socket) and scope.get("raw_path") == full_path.encode()
        panel_request = self._share_panel and _panel_request(scope, path)
        client = scope.get("client")
        if (
            (agent_request or panel_request)
            and client and client[0] == _LOOPBACK
            and not self._stop_requested.is_set()
            and self._url is not None
            and (self._deadline is None or asyncio.get_running_loop().time() < self._deadline)
        ):
            headers = scope["headers"]
            host = [value.lower() for name, value in headers if name == b"host"]
            proto = [value for name, value in headers if name == b"x-forwarded-proto"]
            if host == [self._url.removeprefix("https://").encode()] and proto == [b"https"]:
                ip = next((value for name, value in headers if name == b"cf-connecting-ip"), b"")
                remote = None
                if 0 < len(ip) <= 45:
                    with suppress(ValueError):
                        remote = (str(ipaddress.ip_address(ip.decode("ascii"))), 0)
                state = {**scope.get("state", {})}
                if agent_request:
                    state["vd_agent_tunnel"] = True
                if panel_request:
                    state["vd_panel_origin"] = self._url
                tunnel_scope = {
                    **scope,
                    "scheme": "wss" if kind == "websocket" else "https",
                    "client": remote,
                    "state": state,
                }
                await self._app(tunnel_scope, receive, send)
                return
        await Response(status_code=404)(scope, receive, send)


async def _read_connector(stream: asyncio.StreamReader, ready: asyncio.Future):
    url = None
    registered = False
    discard_line = False
    while True:
        try:
            line = await stream.readuntil(b"\n")
        except asyncio.LimitOverrunError as exc:
            await stream.readexactly(exc.consumed)
            discard_line = True
            continue
        except asyncio.IncompleteReadError:
            return
        if discard_line:
            discard_line = False
            continue
        if ready.done():
            continue
        if url is None and (match := _QUICK_URL_LINE.fullmatch(line)):
            url = match.group(1).decode("ascii")
        if _CONNECTION_LINE.match(line):
            registered = True
        if url and registered:
            ready.set_result(url)


async def _terminate(process: asyncio.subprocess.Process):
    for signal_child in (process.terminate, process.kill):
        if process.returncode is not None:
            break
        try:
            with suppress(ProcessLookupError):
                signal_child()
            await asyncio.wait_for(process.wait(), timeout=_SHUTDOWN_SECONDS)
        except (OSError, TimeoutError):
            continue
    return process.returncode is not None
