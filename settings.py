"""Application settings and Admin password security (PBKDF2-HMAC-SHA256)."""

from __future__ import annotations

import hashlib
import hmac
import os
import time
from dataclasses import dataclass
from typing import Any

from db import Database

DEFAULT_SETTINGS: dict[str, str] = {
    "clinic_name": "Utsav Eye Clinic & Surgery Centre",
    "clinic_subtitle": "Kharghar, Navi Mumbai",
    "morning_start": "10:00",
    "morning_end": "13:00",
    "evening_start": "18:00",
    "evening_end": "21:30",
    "shift_cutoff": "15:30",
    "grace_minutes": "10",
    "early_leave_tolerance": "10",
    "match_threshold": "0.363",
    "match_margin": "0.05",
    "consensus_frames": "5",
    "cooldown_seconds": "60",
    "liveness_enabled": "1",
    "camera_index": "0",
    "photo_retention_days": "90",
    "auto_monthly_report": "1",
    "last_auto_backup_date": "",
    "last_auto_report_ym": "",
    "last_emailed_report_ym": "",
    "last_emailed_emp_reports_ym": "",
    "email_reports_enabled": "0",
    "email_employee_reports_enabled": "0",
    "smtp_host": "smtp.gmail.com",
    "smtp_port": "587",
    "smtp_user": "",
    "smtp_password": "",
    "admin_email": "",
    "last_seen_timestamp": "",
    "admin_password_hash": "",
}

PBKDF2_ITERATIONS = 200_000
MAX_FAILED_ATTEMPTS = 5
LOCKOUT_SECONDS = 60


def hash_password(password: str, salt: bytes | None = None) -> str:
    """Hash a password with PBKDF2-HMAC-SHA256 and a random 16-byte salt."""
    if not password:
        raise ValueError("Password cannot be empty.")
    actual_salt = salt if salt is not None else os.urandom(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        actual_salt,
        PBKDF2_ITERATIONS,
    )
    return f"{actual_salt.hex()}:{digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a password against a stored 'salt_hex:hash_hex' string."""
    if not stored_hash or ":" not in stored_hash:
        return False
    try:
        salt_hex, expected_hex = stored_hash.split(":", 1)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(expected_hex)
    except ValueError:
        return False
    candidate = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        PBKDF2_ITERATIONS,
    )
    return hmac.compare_digest(candidate, expected)


@dataclass
class LockoutState:
    """Tracks failed admin login attempts and enforces a 60s lockout."""

    failed_attempts: int = 0
    locked_until: float = 0.0

    def is_locked(self, now: float | None = None) -> tuple[bool, int]:
        t = time.monotonic() if now is None else now
        if t < self.locked_until:
            return True, max(1, int(self.locked_until - t + 0.999))
        return False, 0

    def record_failure(self, now: float | None = None) -> tuple[bool, int]:
        t = time.monotonic() if now is None else now
        self.failed_attempts += 1
        if self.failed_attempts >= MAX_FAILED_ATTEMPTS:
            self.locked_until = t + LOCKOUT_SECONDS
            self.failed_attempts = 0
            return True, LOCKOUT_SECONDS
        return False, 0

    def record_success(self) -> None:
        self.failed_attempts = 0
        self.locked_until = 0.0


class SettingsManager:
    """Reads and persists application configuration in SQLite."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self.ensure_defaults()

    def ensure_defaults(self) -> None:
        with self.db.transaction() as conn:
            for key, val in DEFAULT_SETTINGS.items():
                conn.execute(
                    "INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)",
                    (key, val),
                )

    def get(self, key: str, default: str | None = None) -> str:
        row = self.db.query_one("SELECT value FROM settings WHERE key = ?", (key,))
        if row is not None:
            return row["value"]
        if default is not None:
            return default
        return DEFAULT_SETTINGS.get(key, "")

    def get_int(self, key: str, default: int = 0) -> int:
        try:
            return int(self.get(key, str(default)))
        except ValueError:
            return default

    def get_float(self, key: str, default: float = 0.0) -> float:
        try:
            return float(self.get(key, str(default)))
        except ValueError:
            return default

    def get_bool(self, key: str, default: bool = False) -> bool:
        val = self.get(key, "1" if default else "0").strip().lower()
        return val in ("1", "true", "yes", "on")

    def set(self, key: str, value: Any) -> None:
        str_val = "1" if value is True else ("0" if value is False else str(value))
        self.db.execute(
            "INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)",
            (key, str_val),
        )

    def get_all(self) -> dict[str, str]:
        rows = self.db.query_all("SELECT key, value FROM settings")
        result = dict(DEFAULT_SETTINGS)
        for r in rows:
            result[r["key"]] = r["value"]
        return result

    def is_admin_password_set(self) -> bool:
        return bool(self.get("admin_password_hash", "").strip())

    def set_admin_password(self, new_password: str) -> None:
        hashed = hash_password(new_password)
        self.set("admin_password_hash", hashed)

    def check_admin_password(self, password: str) -> bool:
        stored = self.get("admin_password_hash", "")
        return verify_password(password, stored)
