import asyncio
import ipaddress
import logging
import re
import secrets
import sqlite3
import time
import unicodedata
from collections import OrderedDict, deque
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from pydantic import ValidationError

from virtualdevice import __version__ as VERSION

from .agent_tunnel import AgentTunnel
from .models import Registration
from .store import Store, password_hash


LOGGER = logging.getLogger(__name__)
LEGACY_SLUG = "yerel"
SLUG = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
COMPANY_PAYLOAD_LIMIT = 24 * 1024


def workspace_url(slug):
    return f"/s/{slug}/"


def company_slug(name):
    folded = unicodedata.normalize("NFKD", name.casefold().replace("ı", "i"))
    ascii_name = folded.encode("ascii", "ignore").decode()
    stem = re.sub(r"[^a-z0-9]+", "-", ascii_name).strip("-")[:48].rstrip("-") or "sirket"
    return f"{stem}-{secrets.token_hex(6)}"


def is_loopback(address):
    try:
        return ipaddress.ip_address(address).is_loopback
    except ValueError:
        return False


class WorkspaceDirectory:
    def __init__(self, settings, app_factory):
        self.settings = settings
        self.app_factory = app_factory
        self.children = {}
        self.start_lock = asyncio.Lock()
        self.attempts = OrderedDict()

    @asynccontextmanager
    async def lifespan(self, application):
        async with AsyncExitStack() as stack:
            self.stack = stack
            self.start_lock = asyncio.Lock()
            self.attempts.clear()
            if self.settings.database_path == ":memory:":
                self.root = Path(stack.enter_context(TemporaryDirectory(prefix="virtualdevice-companies-")))
            else:
                database = Path(self.settings.database_path).resolve()
                self.root = database.with_name(database.name + ".companies")
                self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.registry = sqlite3.connect(self.root / "directory.sqlite3")
            stack.callback(self.registry.close)
            with self.registry:
                self.registry.execute("CREATE TABLE IF NOT EXISTS companies(slug TEXT PRIMARY KEY, name TEXT NOT NULL)")
            self.tunnel = AgentTunnel(application, self.settings.resolve_cloudflared())
            try:
                await self.child(LEGACY_SLUG)
                yield
            finally:
                try:
                    await self.tunnel.stop()
                except Exception as exc:
                    LOGGER.warning("Managed Agent tunnel shutdown failed (%s)", type(exc).__name__)
                self.children.clear()

    def legacy_name(self):
        store = self.children[LEGACY_SLUG].state.store
        workspace = store.workspace()
        if workspace:
            return workspace["name"]
        admin = store.user(self.settings.admin_email)
        if admin and admin["role"] == "operator" and admin["password"] and not admin.get("disabled"):
            return "Yerel çalışma alanı"
        return None

    def lookup(self, slug):
        if not SLUG.fullmatch(slug):
            return None
        if slug == LEGACY_SLUG:
            return self.legacy_name()
        row = self.registry.execute("SELECT name FROM companies WHERE slug=?", (slug,)).fetchone()
        return row[0] if row else None

    def register(self, payload, hashed_password):
        while True:
            slug = company_slug(payload.workspace_name)
            folder = self.root / slug
            try:
                folder.mkdir(mode=0o700)
                break
            except FileExistsError:
                continue
        store = Store(folder / "workspace.sqlite3")
        try:
            store.create_workspace(payload.workspace_name, payload.email, payload.name, hashed_password)
        finally:
            store.close()
        # Publish only after the owner is persisted and the new database is ready.
        with self.registry:
            self.registry.execute("INSERT INTO companies VALUES(?,?)", (slug, payload.workspace_name))
        return slug

    async def child(self, slug):
        if slug in self.children:
            return self.children[slug]
        async with self.start_lock:
            if slug not in self.children:
                settings = self.settings if slug == LEGACY_SLUG else replace(
                    self.settings, database_path=str(self.root / slug / "workspace.sqlite3"),
                    admin_password="", agent_keys={},
                )
                application = self.app_factory(settings, shared_tunnel=self.tunnel)
                await self.stack.enter_async_context(application.router.lifespan_context(application))
                self.children[slug] = application
        return self.children[slug]

    def limit_registrations(self, request):
        source = request.client.host if request.client else "unknown"
        now = time.monotonic()
        attempts = self.attempts.setdefault(source, deque())
        self.attempts.move_to_end(source)
        while attempts and attempts[0] <= now - 60:
            attempts.popleft()
        if len(attempts) >= 5:
            raise HTTPException(429, "Çok fazla şirket kaydı denendi. Bir dakika bekleyip tekrar dene.")
        attempts.append(now)
        while len(self.attempts) > 1000:
            self.attempts.popitem(last=False)


class WorkspaceDispatch:
    def __init__(self, app, directory):
        self.app, self.directory = app, directory

    async def __call__(self, scope, receive, send):
        if scope["type"] not in {"http", "websocket"}:
            return await self.app(scope, receive, send)

        root = scope.get("root_path", "")
        path = scope["path"]
        raw_path = scope.get("raw_path")
        if root and path.startswith(root + "/"):
            path = path[len(root):]
            if raw_path and raw_path.startswith(root.encode()):
                raw_path = raw_path[len(root.encode()):]
        if path.startswith("/s/"):
            slug, separator, tail = path[3:].partition("/")
            prefix = f"/s/{slug}"
            canonical = self.directory.lookup(slug)
            if canonical is None:
                if scope["type"] == "websocket":
                    return await send({"type": "websocket.close", "code": 4404})
                return await JSONResponse({"detail": "Şirket çalışma alanı bulunamadı."}, status_code=404)(scope, receive, send)
            raw_prefix = prefix.encode()
            if not separator and scope["type"] == "http":
                return await RedirectResponse(root + workspace_url(slug))(scope, receive, send)
            if raw_path is not None and not raw_path.startswith(raw_prefix + b"/"):
                if scope["type"] == "websocket":
                    return await send({"type": "websocket.close", "code": 4404})
                return await Response(status_code=404)(scope, receive, send)

            child = await self.directory.child(slug)
            child_scope = {**scope, "path": f"/{tail}", "root_path": root + prefix,
                           "state": {**scope.get("state", {}), "vd_workspace_prefix": prefix}}
            if raw_path is not None:
                child_scope["raw_path"] = raw_path[len(raw_prefix):]
            return await child(child_scope, receive, send)

        directory_path = path in {"/api/meta", "/api/companies"} or path.startswith("/api/companies/")
        if not directory_path and path.startswith(("/api/", "/ws/")):
            legacy = await self.directory.child(LEGACY_SLUG)
            return await legacy(scope, receive, send)
        return await self.app(scope, receive, send)


def create_company_site(settings, app_factory):
    directory = WorkspaceDirectory(settings, app_factory)
    site = FastAPI(title="VirtualDevice", version=VERSION, lifespan=directory.lifespan)
    site.add_middleware(WorkspaceDispatch, directory=directory)

    @site.get("/api/meta")
    async def meta(response: Response):
        response.headers["Cache-Control"] = "no-store"
        return {"company_directory": True, "legacy_workspace_available": bool(directory.legacy_name()),
                "demo_mode": False, "version": VERSION}

    @site.get("/api/companies/{slug}")
    async def find_company(slug: str, response: Response):
        name = directory.lookup(slug)
        if name is None:
            raise HTTPException(404, "Şirket çalışma alanı bulunamadı.")
        response.headers["Cache-Control"] = "no-store"
        return {"slug": slug, "name": name, "workspace_url": workspace_url(slug)}

    @site.post("/api/companies", status_code=201)
    async def create_company(request: Request, response: Response):
        origin = request.headers.get("origin")
        tunnel_origin = request.scope.get("state", {}).get("vd_panel_origin")
        allowed_origins = (tunnel_origin,) if tunnel_origin else settings.allowed_origins
        if origin and origin not in allowed_origins:
            raise HTTPException(403, "Origin not allowed")
        local = request.client and is_loopback(request.client.host) and (
            request.url.hostname == "localhost" or is_loopback(request.url.hostname)
        )
        if not local and request.url.scheme != "https":
            raise HTTPException(403, "Uzak bağlantıda şirket oluşturmak için HTTPS gerekir.")
        directory.limit_registrations(request)
        if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
            raise HTTPException(415, "Şirket bilgilerini JSON olarak gönder.")
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > COMPANY_PAYLOAD_LIMIT:
                raise HTTPException(413, "Şirket kayıt isteği çok büyük.")
            body.extend(chunk)
        try:
            payload = Registration.model_validate_json(body)
        except ValidationError as exc:
            errors = exc.errors(include_input=False)
            message = errors[0]["msg"] if errors else "Geçersiz kayıt bilgileri."
            raise HTTPException(422, message) from None
        if payload.email.endswith("@demo.local"):
            raise HTTPException(422, "Geçerli bir şirket e-posta adresi girin.")
        hashed_password = await asyncio.to_thread(password_hash, payload.password)
        slug = directory.register(payload, hashed_password)
        response.headers["Cache-Control"] = "no-store"
        return {"slug": slug, "workspace_url": workspace_url(slug)}

    @site.get("/{path:path}", include_in_schema=False)
    async def frontend(path: str):
        root = Path(settings.frontend_dir).resolve()
        candidate = (root / (path or "index.html")).resolve()
        if not candidate.is_relative_to(root) or not candidate.is_file():
            raise HTTPException(404, "Bulunamadı.")
        return FileResponse(candidate, headers={"X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin"})

    return site
