"""Local recovery utility to reset the Admin password so a new one can be set."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from db import Database
from settings import SettingsManager


def reset_admin_password(db_path: Path | None = None) -> None:
    root = Path(__file__).resolve().parent
    db = Database(db_path or (root / "attendance.db"))
    settings = SettingsManager(db)
    settings.set("admin_password_hash", "")
    db.execute(
        """
        INSERT INTO audit_log(timestamp, actor, action, target_table, target_id, old_value, new_value, reason)
        VALUES (?, 'LocalCLI', 'ADMIN_PASSWORD_RESET', 'settings', NULL, '<redacted>', '<cleared>', ?)
        """,
        (
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "Admin password cleared via reset_admin_password.py",
        ),
    )
    print("Admin password cleared. Click 'Admin' in the app to set a new password.")


if __name__ == "__main__":
    reset_admin_password()
