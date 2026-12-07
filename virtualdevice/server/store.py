import hashlib
import hmac
import json
import secrets
import sqlite3
import time
from datetime import datetime, timezone
from itertools import islice
from pathlib import Path


def timestamp(value=None):
    return datetime.fromtimestamp(time.time() if value is None else value, timezone.utc).isoformat()


def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 260000).hex()
    return salt + ":" + digest


def password_matches(password, hashed):
    return hmac.compare_digest(password_hash(password, hashed.split(":")[0]), hashed)


class Store:
    def __init__(self, path):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY,email TEXT UNIQUE,name TEXT,role TEXT,password TEXT);
        CREATE TABLE IF NOT EXISTS workspace(id INTEGER PRIMARY KEY CHECK(id=1),name TEXT NOT NULL,admin_id TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,user_id TEXT,expires REAL);
        CREATE TABLE IF NOT EXISTS epochs(device_id TEXT PRIMARY KEY,epoch INTEGER);
        CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,device_id TEXT,body TEXT);
        CREATE TABLE IF NOT EXISTS activity(id TEXT PRIMARY KEY,timestamp TEXT,body TEXT);
        CREATE TABLE IF NOT EXISTS devices(id TEXT PRIMARY KEY,body TEXT);
        CREATE TABLE IF NOT EXISTS agent_pairings(code_hash TEXT PRIMARY KEY,user_id TEXT NOT NULL,expires REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS paired_agents(
            id TEXT PRIMARY KEY, name TEXT NOT NULL, token_hash TEXT NOT NULL, revoked INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS card_access(user_id TEXT PRIMARY KEY,grants TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS heartbeat_settings(
            id INTEGER PRIMARY KEY CHECK(id=1), interval_seconds INTEGER NOT NULL, timeout_seconds INTEGER NOT NULL
        );
        """)
        columns = {row["name"] for row in self.db.execute("PRAGMA table_info(users)")}
        if "disabled" not in columns:
            self.db.execute("ALTER TABLE users ADD COLUMN disabled INTEGER NOT NULL DEFAULT 0")
        pairing_columns = {row["name"] for row in self.db.execute("PRAGMA table_info(paired_agents)")}
        if "revoked" not in pairing_columns:
            self.db.execute("ALTER TABLE paired_agents ADD COLUMN revoked INTEGER NOT NULL DEFAULT 0")
        if "viewer_id" not in pairing_columns:
            self.db.execute("ALTER TABLE paired_agents ADD COLUMN viewer_id TEXT")
        self.db.commit()

    def close(self):
        self.db.close()

    def heartbeat_settings(self):
        row = self.db.execute("SELECT interval_seconds,timeout_seconds FROM heartbeat_settings WHERE id=1").fetchone()
        return dict(row) if row else None

    def set_heartbeat_settings(self, interval_seconds, timeout_seconds):
        with self.db:
            self.db.execute(
                """INSERT INTO heartbeat_settings VALUES(1,?,?) ON CONFLICT(id) DO UPDATE SET
                   interval_seconds=excluded.interval_seconds, timeout_seconds=excluded.timeout_seconds""",
                (interval_seconds, timeout_seconds),
            )

    def user(self, email):
        row = self.db.execute("SELECT * FROM users WHERE email=?", (email.lower(),)).fetchone()
        return dict(row) if row else None

    def ensure_user(self, email, name, role, password=""):
        existing = self.user(email)
        if existing:
            return existing
        user = dict(
            id=secrets.token_hex(12),
            email=email.lower(),
            name=name,
            role=role,
            password=password_hash(password) if password else "",
        )
        self.db.execute(
            "INSERT INTO users(id,email,name,role,password) VALUES(:id,:email,:name,:role,:password)", user
        )
        self.db.commit()
        return user

    def workspace(self):
        row = self.db.execute("SELECT name,admin_id FROM workspace WHERE id=1").fetchone()
        return dict(row) if row else None

    def adopt_workspace(self, name, admin_id):
        with self.db:
            self.db.execute("INSERT INTO workspace VALUES(1,?,?) ON CONFLICT(id) DO NOTHING", (name, admin_id))

    def create_workspace(self, name, email, admin_name, hashed_password):
        user = dict(id=secrets.token_hex(12), email=email, name=admin_name, role="operator", password=hashed_password)
        with self.db:
            claimed = self.db.execute(
                """INSERT INTO workspace(id,name,admin_id)
                   SELECT 1,?,? WHERE NOT EXISTS (SELECT 1 FROM users WHERE email=?)
                   ON CONFLICT(id) DO NOTHING""",
                (name, user["id"], email),
            )
            if not claimed.rowcount:
                return None
            self.db.execute("INSERT INTO users(id,email,name,role,password) VALUES(:id,:email,:name,:role,:password)", user)
        return user

    def session(self, token):
        row = self.db.execute(
            "SELECT u.*,s.expires FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token=? AND s.expires>? AND u.disabled=0",
            (token, time.time()),
        ).fetchone()
        return dict(row) if row else None

    def disable_user(self, email):
        user = self.user(email)
        if not user:
            raise ValueError("Account not found")
        workspace = self.workspace()
        if workspace and workspace["admin_id"] == user["id"]:
            raise ValueError("The workspace administrator cannot be disabled")
        with self.db:
            self.db.execute("UPDATE users SET disabled=1 WHERE id=?", (user["id"],))
            self.db.execute("DELETE FROM sessions WHERE user_id=?", (user["id"],))
        return user

    def users(self):
        return [
            dict(row)
            for row in self.db.execute("SELECT id,email,name,role,disabled FROM users ORDER BY email")
        ]

    def card_access(self, user_id):
        row = self.db.execute("SELECT grants FROM card_access WHERE user_id=?", (user_id,)).fetchone()
        return json.loads(row["grants"]) if row else None

    def set_card_access(self, user_id, grants):
        with self.db:
            if grants is None:
                self.db.execute("DELETE FROM card_access WHERE user_id=?", (user_id,))
            else:
                self.db.execute(
                    "INSERT INTO card_access VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET grants=excluded.grants",
                    (user_id, json.dumps(grants)),
                )

    def new_session(self, user_id, seconds):
        token = secrets.token_urlsafe(32)
        self.db.execute("DELETE FROM sessions WHERE expires<=?", (time.time(),))
        self.db.execute("INSERT INTO sessions VALUES(?,?,?)", (token, user_id, time.time() + seconds))
        self.db.commit()
        return token

    def revoke(self, token):
        self.db.execute("DELETE FROM sessions WHERE token=?", (token,))
        self.db.commit()

    def issue_agent_code(self, user_id, seconds):
        code = secrets.token_urlsafe(16)
        now = time.time()
        expires = now + seconds
        with self.db:
            self.db.execute("DELETE FROM agent_pairings WHERE expires<=?", (now,))
            self.db.execute("INSERT INTO agent_pairings VALUES(?,?,?)",
                            (hashlib.sha256(code.encode()).hexdigest(), user_id, expires))
        return code, expires

    def redeem_agent_code(self, code, name):
        digest = hashlib.sha256(code.encode()).hexdigest()
        agent_id = "paired-" + secrets.token_hex(12)
        token = secrets.token_urlsafe(32)
        with self.db:
            consumed = self.db.execute(
                """DELETE FROM agent_pairings WHERE code_hash=? AND expires>?
                   AND EXISTS (SELECT 1 FROM users WHERE users.id=agent_pairings.user_id
                               AND role IN ('operator','viewer') AND disabled=0)
                   RETURNING user_id""",
                (digest, time.time()),
            ).fetchone()
            if consumed is None:
                return None
            viewer = self.db.execute("SELECT id FROM users WHERE id=? AND role='viewer'", (consumed["user_id"],)).fetchone()
            self.db.execute("INSERT INTO paired_agents(id,name,token_hash,viewer_id) VALUES(?,?,?,?)",
                            (agent_id, name, hashlib.sha256(token.encode()).hexdigest(), viewer["id"] if viewer else None))
        return {"agent_id": agent_id, "token": token}

    def paired_agent(self, agent_id):
        return self.db.execute("SELECT name,token_hash,revoked FROM paired_agents WHERE id=?", (agent_id,)).fetchone()

    def paired_agents(self):
        return self.db.execute("SELECT id,name,revoked FROM paired_agents ORDER BY name,id").fetchall()

    def revoke_paired_agent(self, agent_id):
        with self.db:
            self.db.execute("UPDATE paired_agents SET revoked=1,token_hash='' WHERE id=?", (agent_id,))

    def delete_paired_agent(self, agent_id, device_ids):
        with self.db:
            self.db.execute("DELETE FROM paired_agents WHERE id=?", (agent_id,))
            self.db.executemany("DELETE FROM devices WHERE id=?", ((device_id,) for device_id in device_ids))
            if device_ids:
                for row in self.db.execute("SELECT user_id, grants FROM card_access").fetchall():
                    grants = json.loads(row["grants"])
                    if device_ids.intersection(grants):
                        self.db.execute("UPDATE card_access SET grants=? WHERE user_id=?", (
                            json.dumps({device_id: role for device_id, role in grants.items() if device_id not in device_ids}),
                            row["user_id"],
                        ))

    def epoch(self, device_id):
        row = self.db.execute("SELECT epoch FROM epochs WHERE device_id=?", (device_id,)).fetchone()
        return row["epoch"] if row else 0

    def next_epoch(self, device_id):
        with self.db:
            self.db.execute(
                "INSERT INTO epochs VALUES(?,1) ON CONFLICT(device_id) DO UPDATE SET epoch=epoch+1",
                (device_id,),
            )
        return self.epoch(device_id)

    def save_job(self, job):
        with self.db:
            self.db.execute(
                "INSERT INTO jobs VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET body=excluded.body",
                (job["id"], job["device_id"], json.dumps(job)),
            )

    def save_device(self, device, *, connection_events=(), first_seen=False):
        with self.db:
            self.db.execute(
                "INSERT INTO devices VALUES(?,?) ON CONFLICT(id) DO UPDATE SET body=excluded.body",
                (device["id"], json.dumps(device)),
            )
            if first_seen:
                self._grant_pairing_viewer_access(device["agent_id"], device["id"])
            events = [
                self._insert_activity(kind, device["id"], device["_agent_name"], device["port"])
                for kind in connection_events
            ]
            if events:
                self._trim_activity()
        return events

    def _grant_pairing_viewer_access(self, agent_id, device_id):
        account = self.db.execute("""
            SELECT u.id, c.grants FROM paired_agents a
            JOIN users u ON u.id=a.viewer_id JOIN card_access c ON c.user_id=u.id
            WHERE a.id=? AND a.revoked=0 AND u.disabled=0 AND u.role='viewer'
        """, (agent_id,)).fetchone()
        if account:
            grants = json.loads(account["grants"])
            grants.setdefault(device_id, "viewer")
            self.db.execute("UPDATE card_access SET grants=? WHERE user_id=?",
                            (json.dumps(grants), account["id"]))

    def devices(self):
        return [json.loads(row["body"]) for row in self.db.execute("SELECT body FROM devices ORDER BY id")]

    def jobs(self, device_id=None):
        rows = self.db.execute(
            "SELECT body FROM jobs" + (" WHERE device_id=?" if device_id else ""),
            (device_id,) if device_id else (),
        ).fetchall()
        return sorted([json.loads(r["body"]) for r in rows], key=lambda x: x["created_at"], reverse=True)

    def audit(self, kind, device_id, actor, message):
        with self.db:
            event = self._insert_activity(kind, device_id, actor, message)
            self._trim_activity()
        return event

    def _insert_activity(self, kind, device_id, actor, message):
        event = dict(
            id=secrets.token_hex(12),
            timestamp=timestamp(),
            kind=kind,
            device_id=device_id,
            actor=actor,
            message=message,
        )
        self.db.execute(
            "INSERT INTO activity VALUES(?,?,?)", (event["id"], event["timestamp"], json.dumps(event))
        )
        return event

    def _trim_activity(self):
        self.db.execute(
            "DELETE FROM activity WHERE id IN ("
            "SELECT id FROM activity ORDER BY timestamp DESC, rowid DESC LIMIT -1 OFFSET 10000)"
        )

    def activity(self, limit, visible=None):
        if visible is None:
            rows = self.db.execute("SELECT body FROM activity ORDER BY timestamp DESC, rowid DESC LIMIT ?", (limit,))
            return [json.loads(row["body"]) for row in rows]
        rows = self.db.execute("SELECT body FROM activity ORDER BY timestamp DESC, rowid DESC")
        events = (json.loads(row["body"]) for row in rows)
        return list(islice(filter(visible, events), limit))
