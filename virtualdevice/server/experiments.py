"""Shared, durable experiment timelines. All mutations run on the coordinator event loop."""

import secrets
import sqlite3
from datetime import datetime, timezone

from fastapi import HTTPException

from .store import timestamp


SERIAL_LIMIT = 2000
SERIAL_BYTE_LIMIT = 2 * 1024 * 1024
OPERATION_LIMIT = 1000
NOTE_LIMIT = 200
SUMMARY_FIELDS = ("id", "device_id", "device_name", "board", "agent_id", "simulated",
                  "started_at", "started_by", "ended_at", "ended_by", "event_count", "dropped_events")
EVENT_FIELDS = "id, timestamp, kind, text, actor, direction"


class Experiments:
    def __init__(self, db):
        self.db = db
        db.executescript("""
            CREATE TABLE IF NOT EXISTS experiments (
                id TEXT PRIMARY KEY, device_id TEXT NOT NULL, device_name TEXT NOT NULL,
                board TEXT NOT NULL, agent_id TEXT NOT NULL, simulated INTEGER NOT NULL,
                started_at TEXT NOT NULL, started_by TEXT NOT NULL, ended_at TEXT, ended_by TEXT,
                event_count INTEGER NOT NULL DEFAULT 0, dropped_events INTEGER NOT NULL DEFAULT 0,
                serial_count INTEGER NOT NULL DEFAULT 0, serial_bytes INTEGER NOT NULL DEFAULT 0,
                note_count INTEGER NOT NULL DEFAULT 0, stream_id TEXT NOT NULL, last_seq INTEGER NOT NULL,
                awaiting_backlog INTEGER NOT NULL DEFAULT 0
            );
            CREATE UNIQUE INDEX IF NOT EXISTS experiments_active_board
                ON experiments(device_id) WHERE ended_at IS NULL;
            CREATE INDEX IF NOT EXISTS experiments_board_date ON experiments(device_id, started_at DESC);
            CREATE TABLE IF NOT EXISTS experiment_events (
                id INTEGER PRIMARY KEY, experiment_id TEXT NOT NULL, timestamp TEXT NOT NULL,
                kind TEXT NOT NULL, text TEXT NOT NULL, actor TEXT, direction TEXT
            );
            CREATE INDEX IF NOT EXISTS experiment_timeline ON experiment_events(experiment_id, id);
        """)
        columns = {row["name"] for row in db.execute("PRAGMA table_info(experiments)")}
        if "awaiting_backlog" not in columns:
            with db:
                db.execute("ALTER TABLE experiments ADD COLUMN awaiting_backlog INTEGER NOT NULL DEFAULT 0")

    @staticmethod
    def summary(row):
        return {**{field: row[field] for field in SUMMARY_FIELDS}, "simulated": bool(row["simulated"])}

    def active(self, device_id):
        return self.db.execute(
            "SELECT * FROM experiments WHERE device_id=? AND ended_at IS NULL", (device_id,)
        ).fetchone()

    def get(self, device_id, experiment_id):
        row = self.db.execute(
            "SELECT * FROM experiments WHERE device_id=? AND id=?", (device_id, experiment_id)
        ).fetchone()
        if row is None:
            raise HTTPException(404, "Deney bulunamadı.")
        return row

    def list(self, device_id):
        return [self.summary(row) for row in self.db.execute(
            "SELECT * FROM experiments WHERE device_id=? ORDER BY started_at DESC, rowid DESC", (device_id,)
        )]

    def start(self, device, actor, last_seq):
        experiment_id = secrets.token_hex(12)
        try:
            with self.db:
                self.db.execute("""
                    INSERT INTO experiments (id,device_id,device_name,board,agent_id,simulated,
                                             started_at,started_by,stream_id,last_seq,awaiting_backlog)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?)
                """, (experiment_id, device["id"], device["name"], device["board"], device["agent_id"],
                      device["simulated"], timestamp(), actor, device["stream_id"], last_seq, not device["online"]))
        except sqlite3.IntegrityError:
            if self.active(device["id"]):
                raise HTTPException(409, "Bu kartta zaten bir deney sürüyor.") from None
            raise
        return self.summary(self.get(device["id"], experiment_id))

    def finish(self, device_id, experiment_id, actor):
        with self.db:
            self.db.execute("""
                UPDATE experiments SET ended_at=?,ended_by=? WHERE device_id=? AND id=? AND ended_at IS NULL
            """, (timestamp(), actor, device_id, experiment_id))
        return self.summary(self.get(device_id, experiment_id))

    def report(self, device_id, experiment_id, limit):
        summary = self.summary(self.get(device_id, experiment_id))
        rows = self.db.execute(
            f"SELECT {EVENT_FIELDS} FROM experiment_events WHERE experiment_id=? ORDER BY id DESC LIMIT ?",
            (experiment_id, -1 if limit is None else limit),
        ).fetchall()
        return {"experiment": summary, "events": [dict(row) for row in reversed(rows)]}

    def _append(self, row, kind, text, *, actor=None, direction=None, observed_at=None):
        # A telemetry stream cannot use the capacity reserved for commands, outcomes or team notes.
        if kind not in {"note", "serial"} and row["event_count"] - row["serial_count"] - row["note_count"] >= OPERATION_LIMIT:
            self.db.execute("UPDATE experiments SET dropped_events=dropped_events+1 WHERE id=?", (row["id"],))
            return None
        event = dict(timestamp=observed_at or timestamp(), kind=kind, text=text, actor=actor, direction=direction)
        cursor = self.db.execute("""
            INSERT INTO experiment_events(experiment_id,timestamp,kind,text,actor,direction)
            VALUES (:experiment_id,:timestamp,:kind,:text,:actor,:direction)
        """, {"experiment_id": row["id"], **event})
        self.db.execute("""
            UPDATE experiments SET event_count=event_count+1, note_count=note_count+?,
                serial_count=serial_count+?, serial_bytes=serial_bytes+? WHERE id=?
        """, (kind == "note", kind == "serial", len(text.encode()) if kind == "serial" else 0, row["id"]))
        return {"id": cursor.lastrowid, **event}

    def note(self, device_id, experiment_id, actor, text):
        row = self.get(device_id, experiment_id)
        if row["ended_at"] is not None:
            raise HTTPException(409, "Bu deney bitirildi.")
        if row["note_count"] >= NOTE_LIMIT:
            raise HTTPException(409, f"Bu deney için {NOTE_LIMIT} gözlem notu sınırına ulaşıldı.")
        with self.db:
            return self._append(row, "note", text, actor=actor)

    def record(self, device_id, kind, text, actor=None, *, expected_id=None):
        row = self.active(device_id)
        if row is None or (expected_id is not None and expected_id != row["id"]):
            return None
        with self.db:
            self._append(row, kind, text, actor=actor)
        return row["id"]

    def firmware(self, job, actor=None):
        status = {"queued": "sırada", "running": "sürüyor", "succeeded": "başarılı",
                  "failed": "başarısız", "unknown": "sonuç belirsiz"}
        integrity = {"pending": "doğrulama bekliyor", "verified": "dosya bütünlüğü doğrulandı",
                     "failed": "dosya bütünlüğü doğrulanamadı"}
        rollback = {"ready": "geri yükleme hazır", "running": "geri yükleme sürüyor",
                    "succeeded": "önceki yazılım geri yüklendi", "failed": "geri yükleme başarısız",
                    "unavailable": "geri yükleme kullanılamıyor"}
        parts = [job["filename"], status[job["status"]], integrity.get(job.get("integrity")),
                 rollback.get(job.get("rollback_status")), job.get("message")]
        self.record(job["device_id"], "firmware", " · ".join(part for part in parts if part), actor)

    def serial(self, record, replayed):
        row = self.active(record["device_id"])
        if row is None:
            return
        same_stream = record["stream_id"] == row["stream_id"]
        previous = row["last_seq"] if same_stream else 0
        seq = record["seq"]
        if seq <= previous:
            return
        with self.db:
            self.db.execute("UPDATE experiments SET stream_id=?,last_seq=? WHERE id=?",
                            (record["stream_id"], seq, row["id"]))
            try:
                sampled = datetime.fromisoformat(record["timestamp"])
                sampled = sampled.astimezone(timezone.utc) if sampled.tzinfo else None
            except (ValueError, OverflowError):
                sampled = None
            observed_at = sampled.isoformat(timespec="milliseconds") if sampled else None
            # A recording can be started while the board is offline, before its backlog arrives.
            if row["awaiting_backlog"]:
                if replayed and observed_at and sampled < datetime.fromisoformat(row["started_at"]):
                    return
                self.db.execute("UPDATE experiments SET awaiting_backlog=0 WHERE id=?", (row["id"],))
            if not same_stream:
                self._append(row, "reset", "Kartın seri kaydı yeni bir akışta devam ediyor.")
            if seq > previous + 1:
                self._append(row, "gap", f"{seq - previous - 1} seri kaydı eksik (sıra {previous + 1}–{seq - 1}).")
            # Leave half of the serial budget available for replies, transmitted commands and system lines.
            divisor = 2 if record.get("telemetry") else 1
            if (row["serial_count"] >= SERIAL_LIMIT // divisor
                    or row["serial_bytes"] + len(record["text"].encode()) > SERIAL_BYTE_LIMIT // divisor):
                self.db.execute("UPDATE experiments SET dropped_events=dropped_events+1 WHERE id=?", (row["id"],))
                return
            self._append(row, "serial", record["text"], direction=record["direction"], observed_at=observed_at)
