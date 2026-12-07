import asyncio
import hashlib
import hmac
import secrets
import time

from fastapi import Depends, HTTPException, Request, Response
from pydantic import Field, field_validator

from .models import AccountIdentity, Login, Model, Registration
from .store import password_hash, password_matches, timestamp


COOKIE = "vd_platform_session"
COOKIE_PATH = "/api/platform"
SESSION_SECONDS = 8 * 60 * 60
INVITATION_SECONDS = 24 * 60 * 60
TOKEN_PATTERN = r"^[A-Za-z0-9_-]{43}$"
INVALID_INVITE = "Davet geçersiz, kullanılmış veya süresi dolmuş."
EXISTING_OWNER = "Bu e-posta zaten kayıtlı bir şirketin yöneticisine ait."


class InviteEmail(Model):
    email: str = Field(min_length=1, max_length=254)

    @field_validator("email")
    @classmethod
    def clean_email(cls, value):
        email = AccountIdentity.email_address(value)
        if email.endswith("@demo.local"):
            raise ValueError("Geçerli bir e-posta adresi girin.")
        return email


class InvitationToken(Model):
    token: str = Field(pattern=TOKEN_PATTERN)


class CompanyInvitation(InvitationToken, Registration):
    workspace_code: str


def enabled(settings):
    return bool(settings.platform_admin_email and settings.platform_admin_hash)


def create_platform_tables(registry):
    registry.executescript("""
        CREATE TABLE IF NOT EXISTS platform_sessions(digest TEXT PRIMARY KEY, expires REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS company_invitations(
            id TEXT PRIMARY KEY, digest TEXT UNIQUE NOT NULL, email TEXT NOT NULL,
            created REAL NOT NULL, expires REAL NOT NULL, revoked REAL, workspace_slug TEXT
        );
    """)


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def register_platform_routes(site, directory, workspace_url):
    settings = directory.settings

    async def require_platform(request: Request):
        if not enabled(settings):
            raise HTTPException(404, "Bulunamadı.")
        secure = request.url.scheme == "https"
        local = request.client and request.client.host in {"127.0.0.1", "::1"} and request.url.hostname in {
            "127.0.0.1", "::1", "localhost",
        }
        if not secure and not local:
            raise HTTPException(403, "Site yönetimi için HTTPS gerekir.")
        if request.method not in {"GET", "HEAD"} and request.headers.get("origin") not in settings.allowed_origins:
            raise HTTPException(403, "Bu istek site adresinden gönderilmelidir.")

    def session_digest(token):
        return hmac.new(settings.platform_admin_hash.encode(), token.encode(), hashlib.sha256).hexdigest()

    async def require_admin(request: Request, _: None = Depends(require_platform)):
        token = request.cookies.get(COOKIE, "")
        if not token or not directory.registry.execute(
            "SELECT 1 FROM platform_sessions WHERE digest=? AND expires>?", (session_digest(token), time.time())
        ).fetchone():
            raise HTTPException(401, "Site yöneticisi olarak giriş yap.")

    @site.get("/api/platform/session", dependencies=[Depends(require_admin)])
    async def current_admin():
        return {"email": settings.platform_admin_email}

    @site.post("/api/platform/login", dependencies=[Depends(require_platform)])
    async def login(payload: Login, request: Request, response: Response):
        directory.limit_registrations(request, "platform-login")
        valid = await asyncio.to_thread(password_matches, payload.password, settings.platform_admin_hash)
        if not (valid and payload.email.strip().lower() == settings.platform_admin_email):
            raise HTTPException(401, "E-posta veya parola hatalı.")
        token = secrets.token_urlsafe(32)
        previous = request.cookies.get(COOKIE, "")
        now = time.time()
        with directory.registry:
            directory.registry.execute("DELETE FROM platform_sessions WHERE expires<=? OR digest=?",
                                       (now, session_digest(previous)))
            directory.registry.execute("INSERT INTO platform_sessions VALUES(?,?)",
                                       (session_digest(token), now + SESSION_SECONDS))
        response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, path=COOKIE_PATH, httponly=True,
                            secure=request.url.scheme == "https", samesite="strict")
        return {"email": settings.platform_admin_email}

    @site.post("/api/platform/logout", status_code=204, dependencies=[Depends(require_admin)])
    async def logout(request: Request, response: Response):
        with directory.registry:
            directory.registry.execute("DELETE FROM platform_sessions WHERE digest=?",
                                       (session_digest(request.cookies[COOKIE]),))
        response.delete_cookie(COOKIE, path=COOKIE_PATH, httponly=True,
                               secure=request.url.scheme == "https", samesite="strict")

    @site.get("/api/platform/invitations", dependencies=[Depends(require_admin)])
    async def invitations():
        now = time.time()
        rows = directory.registry.execute("""
            SELECT i.id, i.email, i.expires, CASE
                WHEN i.workspace_slug IS NOT NULL THEN 'accepted'
                WHEN i.revoked IS NOT NULL THEN 'revoked'
                WHEN i.expires<=? THEN 'expired' ELSE 'pending' END,
                i.workspace_slug, c.name
            FROM company_invitations i LEFT JOIN companies c ON c.slug=i.workspace_slug
            ORDER BY i.created DESC LIMIT 100
        """, (now,))
        return {"invitations": [
            {"id": key, "email": email, "expires_at": timestamp(expires), "status": status,
             "company_code": slug, "company_name": name}
            for key, email, expires, status, slug, name in rows
        ]}

    @site.get("/api/platform/companies", dependencies=[Depends(require_admin)])
    async def companies():
        return {"companies": [
            {"code": code, "name": name, "owner_email": owner_email, "workspace_url": workspace_url(code),
             "can_delete": code != "yerel"}
            for code, name, owner_email in directory.companies()
        ]}

    @site.delete("/api/platform/companies/{code}", status_code=204, dependencies=[Depends(require_admin)])
    async def delete_company(code: str):
        await directory.delete_company(code)

    @site.post("/api/platform/invitations", status_code=201, dependencies=[Depends(require_admin)])
    async def issue(payload: InviteEmail, request: Request):
        token = secrets.token_urlsafe(32)
        invitation_id = secrets.token_hex(12)
        now = time.time()
        expires = now + INVITATION_SECONDS
        with directory.registry:
            directory.registry.execute("BEGIN IMMEDIATE")
            if directory.has_company_owner(payload.email):
                raise HTTPException(409, EXISTING_OWNER)
            directory.registry.execute("""
                UPDATE company_invitations SET revoked=?
                WHERE email=? AND revoked IS NULL AND workspace_slug IS NULL AND expires>?
            """, (now, payload.email, now))
            directory.registry.execute("INSERT INTO company_invitations VALUES(?,?,?,?,?,NULL,NULL)",
                                       (invitation_id, digest(token), payload.email, now, expires))
        return {"id": invitation_id, "invitation_url": f"{request.headers['origin']}/#sirket-daveti={token}",
                "expires_at": timestamp(expires)}

    @site.delete("/api/platform/invitations/{invitation_id}", status_code=204, dependencies=[Depends(require_admin)])
    async def revoke(invitation_id: str):
        with directory.registry:
            changed = directory.registry.execute("""
                UPDATE company_invitations SET revoked=? WHERE id=? AND revoked IS NULL AND workspace_slug IS NULL
            """, (time.time(), invitation_id))
        if not changed.rowcount:
            raise HTTPException(404, "İptal edilebilecek davet bulunamadı.")

    @site.delete("/api/platform/invitations/{invitation_id}/record", status_code=204, dependencies=[Depends(require_admin)])
    async def delete_invitation(invitation_id: str):
        with directory.registry:
            removed = directory.registry.execute("DELETE FROM company_invitations WHERE id=?", (invitation_id,))
        if not removed.rowcount:
            raise HTTPException(404, "Davet bulunamadı.")

    def invitation_email(invite_digest):
        row = directory.registry.execute("""
            SELECT email FROM company_invitations WHERE digest=?
            AND expires>? AND revoked IS NULL AND workspace_slug IS NULL
        """, (invite_digest, time.time())).fetchone()
        if not row:
            raise HTTPException(400, INVALID_INVITE)
        return row[0]

    @site.post("/api/platform/invitations/details", dependencies=[Depends(require_platform)])
    async def invitation_details(payload: InvitationToken, request: Request):
        directory.limit_registrations(request, "invitation-details")
        return {"email": invitation_email(digest(payload.token))}

    @site.post("/api/platform/invitations/accept", status_code=201, dependencies=[Depends(require_platform)])
    async def accept(payload: CompanyInvitation, request: Request):
        directory.limit_registrations(request, "invitation-accept")
        invite_digest = digest(payload.token)
        if invitation_email(invite_digest) != payload.email:
            raise HTTPException(400, INVALID_INVITE)
        hashed = await asyncio.to_thread(password_hash, payload.password)
        slug = directory.register(payload, hashed, invitation_digest=invite_digest)
        return {"slug": slug, "workspace_url": workspace_url(slug)}
