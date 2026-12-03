import hashlib
import json
import secrets
import time
from typing import Literal

from pydantic import ConfigDict, Field

from .models import AccountIdentity, Model


INVITATION_SECONDS = 24 * 60 * 60
MemberRole = Literal["viewer", "operator"]

_MEMBER_FIELDS = """
SELECT u.id,u.email,u.name,u.role,u.disabled,(i.user_id IS NOT NULL) AS invitation_pending
FROM users u LEFT JOIN member_invitations i ON i.user_id=u.id
WHERE u.email NOT LIKE '%@demo.local'
"""


class MemberCreate(AccountIdentity):
    role: MemberRole


class MemberRoleUpdate(Model):
    model_config = ConfigDict(extra="forbid", strict=True)

    role: MemberRole


class MemberActivation(Model):
    model_config = ConfigDict(extra="forbid", strict=True)

    token: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")
    password: str = Field(min_length=8, max_length=1024)


def _public_member(row):
    if row is None:
        return None
    return {**dict(row), "disabled": bool(row["disabled"]), "invitation_pending": bool(row["invitation_pending"])}


def _digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _new_invitation():
    token = secrets.token_urlsafe(32)
    return token, _digest(token), time.time() + INVITATION_SECONDS


class Members:
    def __init__(self, store):
        self.store = store
        self.db = store.db
        with self.db:
            self.db.execute("""CREATE TABLE IF NOT EXISTS member_invitations(
                user_id TEXT PRIMARY KEY, code_hash TEXT NOT NULL UNIQUE, expires REAL NOT NULL
            )""")

    def list(self, administrator_id):
        return [
            _public_member(row)
            for row in self.db.execute(_MEMBER_FIELDS + "AND u.id<>? ORDER BY u.email", (administrator_id,))
        ]

    def _member(self, user_id):
        return _public_member(self.db.execute(_MEMBER_FIELDS + "AND u.id=?", (user_id,)).fetchone())

    def create(self, *, name, email, role):
        email = email.lower()
        if email.endswith("@demo.local"):
            return None
        user_id = secrets.token_hex(12)
        token, digest, expires = _new_invitation()
        with self.db:
            created = self.db.execute(
                "INSERT INTO users(id,email,name,role,password) VALUES(?,?,?,?,'') ON CONFLICT(email) DO NOTHING",
                (user_id, email, name, role),
            )
            if not created.rowcount:
                return None
            self.db.execute("INSERT INTO card_access(user_id,grants) VALUES(?,'{}')", (user_id,))
            self.db.execute("INSERT INTO member_invitations VALUES(?,?,?)", (user_id, digest, expires))
        return self._member(user_id), token, expires

    def renew(self, user_id, administrator_id):
        if user_id == administrator_id:
            return None
        token, digest, expires = _new_invitation()
        with self.db:
            updated = self.db.execute(
                """UPDATE member_invitations SET code_hash=?,expires=? WHERE user_id=?
                   AND EXISTS (SELECT 1 FROM users u WHERE u.id=member_invitations.user_id
                               AND u.disabled=0 AND u.password='' AND u.email NOT LIKE '%@demo.local')""",
                (digest, expires, user_id),
            )
            if not updated.rowcount:
                return None
        return self._member(user_id), token, expires

    def activate(self, token, hashed_password):
        digest = _digest(token)
        with self.db:
            pending = self.db.execute(
                "SELECT user_id FROM member_invitations WHERE code_hash=?", (digest,),
            ).fetchone()
            if pending is None:
                return None
            user_id = pending["user_id"]
            claimed = self.db.execute(
                """DELETE FROM member_invitations WHERE code_hash=? AND expires>?
                   AND EXISTS (SELECT 1 FROM users u WHERE u.id=member_invitations.user_id
                               AND u.disabled=0 AND u.password='' AND u.email NOT LIKE '%@demo.local')""",
                (digest, time.time()),
            )
            if not claimed.rowcount:
                return None
            self.db.execute("UPDATE users SET password=? WHERE id=?", (hashed_password, user_id))
            return dict(self.db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone())

    def change_role(self, user_id, role, administrator_id):
        if user_id == administrator_id:
            return None
        with self.db:
            updated = self.db.execute(
                """UPDATE users SET role=? WHERE id=? AND role<>? AND disabled=0
                   AND email NOT LIKE '%@demo.local'""",
                (role, user_id, role),
            )
            if updated.rowcount:
                if role == "viewer":
                    grants = self.store.card_access(user_id)
                    if grants:
                        viewers = dict.fromkeys(grants, "viewer")
                        self.db.execute("UPDATE card_access SET grants=? WHERE user_id=?", (json.dumps(viewers), user_id))
                self.db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
                self.db.execute("DELETE FROM agent_pairings WHERE user_id=?", (user_id,))
            member = self._member(user_id)
            if member is None or member["disabled"]:
                return None
            return member, bool(updated.rowcount)
