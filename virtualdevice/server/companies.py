import asyncio
import contextlib
import ipaddress
import logging
import re
import secrets
import sqlite3
import time
import unicodedata
from collections import OrderedDict, deque
from contextlib import AsyncExitStack, asynccontextmanager, closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from pydantic import ValidationError

from virtualdevice import __version__ as VERSION

from .agent_tunnel import AgentTunnel
from .models import Registration
from .platform_admin import EXISTING_OWNER, INVALID_INVITE, create_platform_tables, enabled as platform_enabled, register_platform_routes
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
                columns = {column[1] for column in self.registry.execute("PRAGMA table_info(companies)")}
                if "owner_email" not in columns:
                    self.registry.execute("ALTER TABLE companies ADD COLUMN owner_email TEXT")
                if "deleted_at" not in columns:
                    self.registry.execute("ALTER TABLE companies ADD COLUMN deleted_at REAL")
                if platform_enabled(self.settings):
                    create_platform_tables(self.registry)
                    self.backfill_company_owners()
            self.tunnel = AgentTunnel(application, self.settings.resolve_cloudflared())
            try:
                await self.child(LEGACY_SLUG)
                if platform_enabled(self.settings):
                    with self.registry:
                        self.registry.execute("""
                            UPDATE company_invitations SET revoked=?
                            WHERE revoked IS NULL AND workspace_slug IS NULL AND expires>?
                            AND (email IN (SELECT owner_email FROM companies WHERE deleted_at IS NULL) OR email=?)
                        """, (time.time(), time.time(), self.legacy_owner_email()))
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
        row = self.registry.execute("SELECT name FROM companies WHERE slug=? AND deleted_at IS NULL", (slug,)).fetchone()
        return row[0] if row else None

    def backfill_company_owners(self):
        for (slug,) in self.registry.execute("SELECT slug FROM companies WHERE owner_email IS NULL").fetchall():
            database = self.root / slug / "workspace.sqlite3"
            if not SLUG.fullmatch(slug) or not database.is_file():
                continue
            with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
                owner = db.execute("SELECT u.email FROM workspace w JOIN users u ON u.id=w.admin_id WHERE w.id=1").fetchone()
            if owner:
                self.registry.execute("UPDATE companies SET owner_email=? WHERE slug=?", (owner[0].lower(), slug))

    def legacy_owner_email(self):
        store = self.children[LEGACY_SLUG].state.store
        workspace = store.workspace()
        if workspace:
            owner = store.db.execute("SELECT email FROM users WHERE id=?", (workspace["admin_id"],)).fetchone()
            return owner[0].lower() if owner else None
        return self.settings.admin_email.strip().lower() if self.legacy_name() else None

    def companies(self):
        rows = self.registry.execute("""
            SELECT slug, name, owner_email FROM companies WHERE deleted_at IS NULL ORDER BY name COLLATE NOCASE, slug
        """).fetchall()
        legacy_name = self.legacy_name()
        if legacy_name:
            rows.append((LEGACY_SLUG, legacy_name, self.legacy_owner_email()))
        return rows

    def has_company_owner(self, email):
        return email == self.legacy_owner_email() or self.registry.execute(
            "SELECT 1 FROM companies WHERE owner_email=? AND deleted_at IS NULL", (email,)
        ).fetchone() is not None

    async def delete_company(self, slug):
        if slug == LEGACY_SLUG:
            raise HTTPException(409, "Yerleşik çalışma alanı site panelinden silinemez.")
        async with self.start_lock:
            with self.registry:
                deleted = self.registry.execute("""
                    UPDATE companies SET deleted_at=? WHERE slug=? AND deleted_at IS NULL
                """, (time.time(), slug))
                if not deleted.rowcount:
                    raise HTTPException(404, "Şirket çalışma alanı bulunamadı.")
            if slug in self.children:
                self.children[slug].state.workspace_deleted.set()

    def register(self, payload, hashed_password, invitation_digest=None):
        with self.registry:
            self.registry.execute("BEGIN IMMEDIATE")
            if invitation_digest is not None and self.has_company_owner(payload.email):
                raise HTTPException(409, EXISTING_OWNER)
            while True:
                slug = payload.workspace_code or company_slug(payload.workspace_name)
                folder = self.root / slug
                if slug != LEGACY_SLUG and not self.registry.execute("SELECT 1 FROM companies WHERE slug=?", (slug,)).fetchone():
                    try:
                        folder.mkdir(mode=0o700)
                        break
                    except FileExistsError:
                        pass
                if payload.workspace_code is not None:
                    raise HTTPException(409, "Bu şirket kodu kullanılamıyor. Başka bir kod seç.")
            if invitation_digest is not None:
                claimed = self.registry.execute("""
                    UPDATE company_invitations SET workspace_slug=? WHERE digest=? AND email=?
                    AND expires>? AND revoked IS NULL AND workspace_slug IS NULL
                """, (slug, invitation_digest, payload.email, time.time()))
                if claimed.rowcount != 1:
                    folder.rmdir()
                    raise HTTPException(400, INVALID_INVITE)
            store = Store(folder / "workspace.sqlite3")
            try:
                store.create_workspace(payload.workspace_name, payload.email, payload.name, hashed_password)
            finally:
                store.close()
            # The directory entry and the invitation's use commit together.
            self.registry.execute("INSERT INTO companies(slug, name, owner_email) VALUES(?,?,?)",
                                  (slug, payload.workspace_name, payload.email))
        return slug

    async def child(self, slug):
        if slug in self.children:
            return self.children[slug]
        async with self.start_lock:
            if slug not in self.children:
                if slug != LEGACY_SLUG and self.lookup(slug) is None:
                    return None
                settings = self.settings if slug == LEGACY_SLUG else replace(
                    self.settings, database_path=str(self.root / slug / "workspace.sqlite3"),
                    admin_password="", agent_keys={},
                )
                application = self.app_factory(settings, shared_tunnel=self.tunnel)
                application.state.workspace_deleted = asyncio.Event()
                await self.stack.enter_async_context(application.router.lifespan_context(application))
                self.children[slug] = application
        return self.children[slug]

    def limit_registrations(self, request, action="registration"):
        source = request.client.host if request.client else "unknown"
        source = (action, source)
        now = time.monotonic()
        attempts = self.attempts.setdefault(source, deque())
        self.attempts.move_to_end(source)
        while attempts and attempts[0] <= now - 60:
            attempts.popleft()
        if len(attempts) >= 5:
            raise HTTPException(429, "Çok fazla deneme yapıldı. Bir dakika bekleyip tekrar dene.")
        attempts.append(now)
        while len(self.attempts) > 1000:
            self.attempts.popitem(last=False)


class WorkspaceDispatch:
    def __init__(self, app, directory):
        self.app, self.directory = app, directory

    async def workspace_socket(self, child, scope, receive, send):
        deleted = child.state.workspace_deleted
        closed = False

        async def close_on_delete():
            nonlocal closed
            await deleted.wait()
            if not closed:
                closed = True
                with contextlib.suppress(OSError, RuntimeError):
                    await send({"type": "websocket.close", "code": 4404})

        async def send_message(message):
            nonlocal closed
            if not closed and not deleted.is_set():
                closed = message["type"] == "websocket.close"
                await send(message)

        async def receive_message():
            message = await receive()
            if deleted.is_set() and message["type"] == "websocket.receive":
                return {"type": "websocket.disconnect", "code": 4404}
            return message

        watchdog = asyncio.create_task(close_on_delete())
        try:
            await child(scope, receive_message, send_message)
        finally:
            if deleted.is_set() and not closed:
                await close_on_delete()
            watchdog.cancel()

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
            if child is None or child.state.workspace_deleted.is_set():
                if scope["type"] == "websocket":
                    return await send({"type": "websocket.close", "code": 4404})
                return await Response(status_code=404)(scope, receive, send)
            child_scope = {**scope, "path": f"/{tail}", "root_path": root + prefix,
                           "state": {**scope.get("state", {}), "vd_workspace_prefix": prefix}}
            if raw_path is not None:
                child_scope["raw_path"] = raw_path[len(raw_prefix):]
            if scope["type"] == "websocket" and slug != LEGACY_SLUG:
                return await self.workspace_socket(child, child_scope, receive, send)
            return await child(child_scope, receive, send)

        directory_path = path in {"/api/meta", "/api/companies"} or path.startswith(("/api/companies/", "/api/platform/"))
        if not directory_path and path.startswith(("/api/", "/ws/")):
            legacy = await self.directory.child(LEGACY_SLUG)
            return await legacy(scope, receive, send)
        return await self.app(scope, receive, send)


def create_company_site(settings, app_factory):
    directory = WorkspaceDirectory(settings, app_factory)
    site = FastAPI(title="VirtualDevice", version=VERSION, lifespan=directory.lifespan)
    site.add_middleware(WorkspaceDispatch, directory=directory)
    register_platform_routes(site, directory, workspace_url)

    @site.middleware("http")
    async def platform_headers(request, call_next):
        if not request.url.path.startswith("/api/platform/"):
            return await call_next(request)
        if request.method in {"POST", "PUT", "PATCH"}:
            body = bytearray()
            async for chunk in request.stream():
                if len(body) + len(chunk) > COMPANY_PAYLOAD_LIMIT:
                    return JSONResponse({"detail": "İstek çok büyük."}, status_code=413,
                                        headers={"Cache-Control": "no-store"})
                body.extend(chunk)
            request._body = bytes(body)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    @site.get("/api/meta")
    async def meta(response: Response):
        response.headers["Cache-Control"] = "no-store"
        return {"company_directory": True, "platform_admin_enabled": platform_enabled(settings),
                "legacy_workspace_available": bool(directory.legacy_name()),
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
        if platform_enabled(settings):
            raise HTTPException(403, "Şirket kaydı için bir davet bağlantısı gerekir.")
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
        if path in {"site-admin", "site-admin/"} and not platform_enabled(settings):
            raise HTTPException(404, "Bulunamadı.")
        candidate = (root / ("index.html" if path in {"", "site-admin", "site-admin/"} else path)).resolve()
        if not candidate.is_relative_to(root) or not candidate.is_file():
            raise HTTPException(404, "Bulunamadı.")
        return FileResponse(candidate, headers={"X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin"})

    return site
