import sqlite3
from pathlib import Path

from .buffer import timestamp
from .state_lock import StateDirectoryLock


class FlashJournal:
    """A committed SQLite transaction precedes every firmware receipt/result."""

    def __init__(self, state_dir, agent_id):
        # Must precede SQLite recovery and all device construction/discovery.
        self.state_lock = StateDirectoryLock(state_dir)
        self.db = None
        try:
            self._open(state_dir, agent_id)
        except BaseException:
            self.close()
            raise

    def _open(self, state_dir, agent_id):
        self.db = sqlite3.connect(Path(state_dir) / "flash.sqlite3")
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("CREATE TABLE IF NOT EXISTS identity (id TEXT NOT NULL)")
        owner = self.db.execute("SELECT id FROM identity").fetchone()
        if owner and owner[0] != agent_id:
            raise ValueError("State directory belongs to a different Agent identity")
        with self.db:
            if not owner:
                self.db.execute("INSERT INTO identity VALUES (?)", (agent_id,))
            self.db.execute("CREATE TABLE IF NOT EXISTS jobs (job_id TEXT PRIMARY KEY, device_id TEXT NOT NULL, status TEXT NOT NULL, progress INTEGER NOT NULL, message TEXT NOT NULL, updated_at TEXT NOT NULL)")
            columns = {row[1] for row in self.db.execute("PRAGMA table_info(jobs)")}
            for name, definition in (("phase", "TEXT NOT NULL DEFAULT 'preparing'"),
                    ("integrity", "TEXT NOT NULL DEFAULT 'pending'"),
                    ("rollback_status", "TEXT NOT NULL DEFAULT 'none'"), ("backup_sha256", "TEXT"),
                    ("legacy", "INTEGER NOT NULL DEFAULT 0")):
                if name not in columns:
                    self.db.execute(f"ALTER TABLE jobs ADD COLUMN {name} {definition}")
            if "phase" not in columns:
                self.db.execute("UPDATE jobs SET legacy=1")
            # Also recognize rows migrated by an earlier build before the
            # provenance flag existed. A new transaction can never succeed
            # without both verified integrity and a durable backup hash.
            self.db.execute("UPDATE jobs SET legacy=1 WHERE status='succeeded' AND integrity='pending' AND backup_sha256 IS NULL AND rollback_status='none'")
            self.db.execute("UPDATE jobs SET status='unknown', phase='recovery_required', rollback_status=CASE WHEN backup_sha256 IS NULL THEN 'unavailable' ELSE 'ready' END, message='Agent process interrupted; external programmer may still be running. Stop it and verify hardware idle before explicit recovery', updated_at=? WHERE status IN ('running','queued')", (timestamp(),))

    @property
    def jobs(self):
        return {row[0]: dict(zip(("job_id", "device_id", "status", "progress", "message", "updated_at",
                                  "phase", "integrity", "rollback_status", "backup_sha256", "legacy"), row))
                for row in self.db.execute("SELECT job_id,device_id,status,progress,message,updated_at,phase,integrity,rollback_status,backup_sha256,legacy FROM jobs ORDER BY updated_at")}

    def put(self, job_id, device_id, status, progress, message, **metadata):
        extra = dict(phase="preparing", integrity="pending", rollback_status="none", backup_sha256=None)
        previous = self.jobs.get(job_id)
        if previous:
            extra.update({key: previous[key] for key in extra})
        extra.update(metadata)
        with self.db:
            self.db.execute("INSERT INTO jobs (job_id,device_id,status,progress,message,updated_at,phase,integrity,rollback_status,backup_sha256) VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(job_id) DO UPDATE SET status=excluded.status, progress=excluded.progress, message=excluded.message, updated_at=excluded.updated_at,phase=excluded.phase,integrity=excluded.integrity,rollback_status=excluded.rollback_status,backup_sha256=excluded.backup_sha256", (job_id, device_id, status, progress, message[:1000], timestamp(), extra["phase"], extra["integrity"], extra["rollback_status"], extra["backup_sha256"]))
            self.db.execute("DELETE FROM jobs WHERE job_id IN (SELECT job_id FROM jobs WHERE status NOT IN ('running','queued','unknown') ORDER BY updated_at DESC LIMIT -1 OFFSET 512)")
        return self.jobs[job_id]

    def close(self):
        if self.db is not None:
            self.db.close()
            self.db = None
        self.state_lock.close()
