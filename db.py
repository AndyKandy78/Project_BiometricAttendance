"""SQLite database layer with WAL mode, foreign keys, and schema versioning."""

from __future__ import annotations

import logging
import shutil
import sqlite3
from contextlib import contextmanager
from datetime import datetime, date
from pathlib import Path
from typing import Any, Iterator

logger = logging.getLogger(__name__)

CURRENT_SCHEMA_VERSION = 1

SCHEMA_V1 = """
CREATE TABLE IF NOT EXISTS schema_version (
    version     INTEGER PRIMARY KEY,
    applied_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS employees (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    emp_code        TEXT UNIQUE,
    name            TEXT NOT NULL,
    phone           TEXT DEFAULT '',
    email           TEXT DEFAULT '',
    joining_date    TEXT NOT NULL,          -- YYYY-MM-DD
    assigned_shifts TEXT NOT NULL DEFAULT 'Both', -- 'Morning' | 'Evening' | 'Both'
    weekly_off      TEXT DEFAULT '',        -- '' or 'Monday'..'Sunday'
    consent_given   INTEGER NOT NULL DEFAULT 0,
    consent_date    TEXT DEFAULT '',        -- YYYY-MM-DD
    active          INTEGER NOT NULL DEFAULT 1,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS face_embeddings (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    emp_id          INTEGER NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    embedding       BLOB NOT NULL,          -- float32 numpy bytes (128-d SFace)
    is_average      INTEGER NOT NULL DEFAULT 0,
    thumb_path      TEXT DEFAULT '',
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS attendance (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    emp_id          INTEGER NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    date            TEXT NOT NULL,          -- YYYY-MM-DD (IST)
    shift           TEXT NOT NULL,          -- 'Morning' | 'Evening'
    check_in        TEXT,                   -- HH:MM:SS
    check_out       TEXT,                   -- HH:MM:SS
    late_min        INTEGER NOT NULL DEFAULT 0,
    early_min       INTEGER NOT NULL DEFAULT 0,
    in_photo        TEXT DEFAULT '',
    out_photo       TEXT DEFAULT '',
    in_score        REAL,
    out_score       REAL,
    source          TEXT NOT NULL DEFAULT 'face', -- 'face' | 'manual'
    note            TEXT DEFAULT '',
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    UNIQUE(emp_id, date, shift)
);

CREATE TABLE IF NOT EXISTS leaves (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    emp_id          INTEGER NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    date            TEXT NOT NULL,          -- YYYY-MM-DD
    leave_type      TEXT NOT NULL,          -- 'Casual' | 'Sick' | 'Earned' | 'Unpaid' | 'Other'
    note            TEXT DEFAULT '',
    created_at      TEXT NOT NULL,
    UNIQUE(emp_id, date)
);

CREATE TABLE IF NOT EXISTS flagged_attempts (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp       TEXT NOT NULL,          -- YYYY-MM-DD HH:MM:SS
    reason          TEXT NOT NULL,          -- 'unknown' | 'low_confidence' | 'liveness_failed'
    best_emp_id     INTEGER REFERENCES employees(id) ON DELETE SET NULL,
    best_score      REAL,
    photo_path      TEXT NOT NULL,
    reviewed        INTEGER NOT NULL DEFAULT 0,
    resolved_emp_id INTEGER REFERENCES employees(id) ON DELETE SET NULL,
    notes           TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS audit_log (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp       TEXT NOT NULL,          -- YYYY-MM-DD HH:MM:SS
    actor           TEXT NOT NULL DEFAULT 'Admin',
    action          TEXT NOT NULL,
    target_table    TEXT DEFAULT '',
    target_id       INTEGER,
    old_value       TEXT DEFAULT '',
    new_value       TEXT DEFAULT '',
    reason          TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key             TEXT PRIMARY KEY,
    value           TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_attendance_date ON attendance(date);
CREATE INDEX IF NOT EXISTS idx_attendance_emp_date ON attendance(emp_id, date);
CREATE INDEX IF NOT EXISTS idx_leaves_emp_date ON leaves(emp_id, date);
CREATE INDEX IF NOT EXISTS idx_flagged_reviewed ON flagged_attempts(reviewed, timestamp);
"""


class Database:
    """Thread-safe SQLite database wrapper with WAL mode and migrations."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA busy_timeout=5000;")
        return conn

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self.transaction() as conn:
            # Check if schema_version exists
            row = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_version'"
            ).fetchone()
            current_ver = 0
            if row is not None:
                ver_row = conn.execute("SELECT MAX(version) AS v FROM schema_version").fetchone()
                if ver_row and ver_row["v"] is not None:
                    current_ver = int(ver_row["v"])

            if current_ver < 1:
                conn.executescript(SCHEMA_V1)
                conn.execute(
                    "INSERT OR REPLACE INTO schema_version(version, applied_at) VALUES (?, ?)",
                    (1, datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
                )
                logger.info("Applied database schema v1 at %s", self.db_path)

            # Safe column migration for existing databases
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(employees)").fetchall()}
            if "email" not in cols:
                conn.execute("ALTER TABLE employees ADD COLUMN email TEXT DEFAULT ''")
                logger.info("Migrated employees table: added email column")

    def query_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        with self.transaction() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [dict(r) for r in rows]

    def query_one(self, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
        with self.transaction() as conn:
            row = conn.execute(sql, params).fetchone()
            return dict(row) if row is not None else None

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> int:
        with self.transaction() as conn:
            cur = conn.execute(sql, params)
            return cur.lastrowid or 0

    def get_latest_record_date(self) -> str | None:
        """Return the latest date present in attendance or flagged_attempts for clock sanity checks."""
        row = self.query_one(
            """
            SELECT MAX(d) AS max_d FROM (
                SELECT MAX(date) AS d FROM attendance
                UNION ALL
                SELECT MAX(substr(timestamp, 1, 10)) AS d FROM flagged_attempts
            )
            """
        )
        return row["max_d"] if row and row["max_d"] else None

    def backup_to(self, backup_dir: str | Path, keep_last: int = 60) -> Path:
        """Create a consistent SQLite online backup and prune old backups."""
        bdir = Path(backup_dir)
        bdir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = bdir / f"attendance_{stamp}.db"
        counter = 1
        while dest.exists():
            dest = bdir / f"attendance_{stamp}_{counter}.db"
            counter += 1
        src_conn = self.connect()
        dst_conn = sqlite3.connect(str(dest))
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()

        # Rotate old backups
        backups = sorted(bdir.glob("attendance_*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in backups[keep_last:]:
            try:
                old.unlink()
            except OSError as exc:
                logger.warning("Failed to remove old backup %s: %s", old, exc)
        return dest

    def restore_from(self, backup_file: str | Path) -> None:
        """Restore database from a backup file safely after taking a pre-restore safety copy."""
        src = Path(backup_file)
        if not src.exists():
            raise FileNotFoundError(f"Backup file not found: {src}")
        # Validate it is a valid SQLite DB with employees table
        test_conn = sqlite3.connect(str(src))
        try:
            row = test_conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='employees'"
            ).fetchone()
            if not row:
                raise ValueError("Selected file is not a valid attendance database backup.")
        finally:
            test_conn.close()

        safety_copy = self.db_path.with_suffix(".pre_restore.bak")
        if self.db_path.exists():
            shutil.copy2(self.db_path, safety_copy)

        src_conn = sqlite3.connect(str(src))
        dst_conn = sqlite3.connect(str(self.db_path))
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()

        # Remove WAL/SHM if any stale ones remain
        for suffix in ("-wal", "-shm"):
            wal = Path(str(self.db_path) + suffix)
            if wal.exists():
                try:
                    wal.unlink()
                except OSError:
                    pass
        self._init_schema()


def is_system_clock_suspicious(db: Database, today: date | None = None) -> tuple[bool, str | None]:
    """Return (True, latest_date) if PC date is earlier than the latest DB record date."""
    today_str = (today or date.today()).isoformat()
    latest = db.get_latest_record_date()
    if latest and today_str < latest:
        return True, latest
    return False, latest
