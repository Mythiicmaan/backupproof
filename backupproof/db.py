"""SQLite results store (lives in the app data folder, never on the backup drive)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import TYPE_CHECKING

from backupproof.models import Problem

if TYPE_CHECKING:  # pragma: no cover
    from backupproof.check import SetResult
    from backupproof.drive import DriveResult

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at REAL NOT NULL,
    finished_at REAL,
    trigger TEXT NOT NULL,
    status TEXT,
    drive_root TEXT,
    drive_label TEXT,
    drive_serial TEXT,
    identity_verified INTEGER,
    problems TEXT,
    error TEXT
);
CREATE TABLE IF NOT EXISTS set_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    set_name TEXT NOT NULL,
    rel_path TEXT,
    format TEXT,
    status TEXT NOT NULL,
    checked_at REAL NOT NULL,
    newest_mtime REAL,
    newest_rel TEXT,
    age_hours REAL,
    max_age_hours REAL,
    file_count INTEGER,
    total_bytes INTEGER,
    prev_file_count INTEGER,
    prev_total_bytes INTEGER,
    sample_target INTEGER,
    sample_done INTEGER,
    sample_ok INTEGER,
    sample_failed INTEGER,
    sample_partial INTEGER,
    sample_bytes INTEGER,
    problems TEXT,
    duration_s REAL
);
CREATE INDEX IF NOT EXISTS ix_set_results_name ON set_results (set_name, id);
CREATE TABLE IF NOT EXISTS samples (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    set_result_id INTEGER NOT NULL REFERENCES set_results(id),
    rel_path TEXT,
    size INTEGER,
    outcome TEXT,
    sha256 TEXT,
    bytes_read INTEGER,
    copied INTEGER,
    copy_note TEXT,
    source TEXT,
    error TEXT,
    seconds REAL
);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sent_at REAL NOT NULL,
    kind TEXT NOT NULL,
    signature TEXT,
    ok INTEGER NOT NULL,
    subject TEXT,
    error TEXT
);
"""


def problems_to_json(problems: list[Problem]) -> str:
    return json.dumps([p.to_dict() for p in problems])


def problems_from_json(text: str | None) -> list[Problem]:
    if not text:
        return []
    return [Problem.from_dict(d) for d in json.loads(text)]


class Store:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.execute(
            "INSERT OR IGNORE INTO meta (key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),)
        )
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # -- runs -------------------------------------------------------------------------
    def start_run(self, trigger: str, started_at: float) -> int:
        cur = self.conn.execute("INSERT INTO runs (started_at, trigger) VALUES (?, ?)", (started_at, trigger))
        self.conn.commit()
        return int(cur.lastrowid)

    def finish_run(
        self,
        run_id: int,
        *,
        finished_at: float,
        status: str,
        drive: DriveResult | None,
        problems: list[Problem],
        error: str | None = None,
    ) -> None:
        self.conn.execute(
            """UPDATE runs SET finished_at=?, status=?, drive_root=?, drive_label=?, drive_serial=?,
                   identity_verified=?, problems=?, error=? WHERE id=?""",
            (
                finished_at,
                status,
                str(drive.root) if drive and drive.root else None,
                drive.label if drive else None,
                drive.serial if drive else None,
                int(drive.identity_verified) if drive else None,
                problems_to_json(problems),
                error,
                run_id,
            ),
        )
        self.conn.commit()

    def last_completed_run(self) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM runs WHERE finished_at IS NOT NULL AND status != 'ERROR' ORDER BY id DESC LIMIT 1"
        ).fetchone()

    def run_before(self, run_id: int) -> sqlite3.Row | None:
        """The most recent completed run before ``run_id``."""
        return self.conn.execute(
            "SELECT * FROM runs WHERE id < ? AND finished_at IS NOT NULL AND status != 'ERROR' ORDER BY id DESC LIMIT 1",
            (run_id,),
        ).fetchone()

    def runs_since(self, ts: float) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM runs WHERE started_at >= ? ORDER BY id", (ts,)).fetchall()

    # -- set results ------------------------------------------------------------------
    def add_set_result(self, run_id: int, r: SetResult) -> int:
        cur = self.conn.execute(
            """INSERT INTO set_results (run_id, set_name, rel_path, format, status, checked_at, newest_mtime,
                   newest_rel, age_hours, max_age_hours, file_count, total_bytes, prev_file_count,
                   prev_total_bytes, sample_target, sample_done, sample_ok, sample_failed, sample_partial,
                   sample_bytes, problems, duration_s)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                run_id,
                r.name,
                r.rel_path,
                r.format,
                r.status,
                r.checked_at,
                r.newest_mtime,
                r.newest_rel,
                r.age_hours,
                r.max_age_hours,
                r.file_count,
                r.total_bytes,
                r.prev_file_count,
                r.prev_total_bytes,
                r.sample_target,
                r.sample_done,
                r.sample_ok,
                r.sample_failed,
                r.sample_partial,
                r.sample_bytes,
                problems_to_json(r.problems),
                r.duration_s,
            ),
        )
        set_result_id = int(cur.lastrowid)
        self.conn.executemany(
            """INSERT INTO samples (set_result_id, rel_path, size, outcome, sha256, bytes_read, copied,
                   copy_note, source, error, seconds) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            [
                (
                    set_result_id,
                    s.rel,
                    s.size,
                    s.outcome,
                    s.sha256,
                    s.bytes_read,
                    int(s.copied),
                    s.copy_note,
                    s.source,
                    s.error,
                    s.seconds,
                )
                for s in r.samples
            ],
        )
        self.conn.commit()
        return set_result_id

    def previous_set_result(self, set_name: str) -> sqlite3.Row | None:
        """Most recent result for this set that has a file count (i.e. the scan completed)."""
        return self.conn.execute(
            "SELECT * FROM set_results WHERE set_name=? AND file_count IS NOT NULL ORDER BY id DESC LIMIT 1",
            (set_name,),
        ).fetchone()

    def latest_set_results(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            """SELECT sr.* FROM set_results sr
               JOIN (SELECT set_name, MAX(id) AS id FROM set_results GROUP BY set_name) last ON last.id = sr.id
               ORDER BY sr.set_name"""
        ).fetchall()

    def set_results_since(self, ts: float) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM set_results WHERE checked_at >= ? ORDER BY id", (ts,)
        ).fetchall()

    def samples_for(self, set_result_id: int) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM samples WHERE set_result_id=? ORDER BY id", (set_result_id,)).fetchall()

    # -- notifications ----------------------------------------------------------------
    def record_notification(
        self, kind: str, sent_at: float, *, ok: bool, signature: str | None = None, subject: str | None = None, error: str | None = None
    ) -> None:
        self.conn.execute(
            "INSERT INTO notifications (sent_at, kind, signature, ok, subject, error) VALUES (?,?,?,?,?,?)",
            (sent_at, kind, signature, int(ok), subject, error),
        )
        self.conn.commit()

    def last_notification(self, kind: str, *, ok: bool = True) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM notifications WHERE kind=? AND ok=? ORDER BY id DESC LIMIT 1", (kind, int(ok))
        ).fetchone()

    def notifications_since(self, ts: float) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM notifications WHERE sent_at >= ? ORDER BY id", (ts,)).fetchall()
