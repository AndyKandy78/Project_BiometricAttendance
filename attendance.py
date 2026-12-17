"""Attendance business logic, punch rules, leaves, and monthly reporting (Tkinter-free)."""

from __future__ import annotations

import calendar
import csv
import json
import logging
import shutil
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill

from db import Database
from emailer import send_employee_report_email, send_monthly_report_email
from settings import SettingsManager

logger = logging.getLogger(__name__)

WEEKDAYS = [
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
]

LEAVE_TYPES = ["Casual", "Sick", "Earned", "Unpaid", "Other"]
CLOCK_ROLLBACK_TOLERANCE_SECONDS = 60


def parse_hhmm(hhmm: str) -> int:
    """Convert 'HH:MM' or 'HH:MM:SS' to minutes since midnight."""
    parts = hhmm.strip().split(":")
    h = int(parts[0])
    m = int(parts[1])
    return h * 60 + m


def parse_hhmmss_seconds(hhmmss: str) -> int:
    """Convert 'HH:MM:SS' (or 'HH:MM') to seconds since midnight."""
    parts = hhmmss.strip().split(":")
    h = int(parts[0])
    m = int(parts[1])
    s = int(parts[2]) if len(parts) > 2 else 0
    return h * 3600 + m * 60 + s


@dataclass
class PunchDecision:
    emp_id: int
    emp_name: str
    action: str  # 'CHECK IN' | 'CHECK OUT' | 'BLOCKED'
    shift: str   # 'Morning' | 'Evening'
    message: str = ""
    clock_rollback: bool = False


@dataclass
class PunchResult:
    success: bool
    emp_id: int
    emp_name: str
    action: str          # 'CHECK IN' | 'CHECK OUT' | 'COOLDOWN' | 'ERROR'
    shift: str
    status_color: str    # 'green' | 'red' | 'amber'
    headline: str
    detail: str
    late_min: int = 0
    early_min: int = 0
    leave_conflict: bool = False


@dataclass
class EmployeeMonthlySummary:
    emp_id: int
    emp_code: str
    name: str
    joining_date: str
    weekly_off: str
    assigned_shifts: str
    present_days: int = 0
    late_entries: int = 0
    early_leaving_count: int = 0
    missing_checkouts: int = 0
    leaves_by_type: dict[str, int] = field(default_factory=lambda: {t: 0 for t in LEAVE_TYPES})
    marked_leaves: int = 0
    unmarked_absences: int = 0
    total_leaves: int = 0
    total_hours: float = 0.0
    has_manual_entries: bool = False


class AttendanceService:
    """Core attendance, leave, and reporting service."""

    def __init__(self, db: Database, settings: SettingsManager) -> None:
        self.db = db
        self.settings = settings
        self._cooldown_cache: dict[int, float] = {}

    # ------------------------------------------------------------------
    # Employee management
    # ------------------------------------------------------------------

    def list_employees(self, active_only: bool = True) -> list[dict[str, Any]]:
        if active_only:
            return self.db.query_all(
                "SELECT * FROM employees WHERE active = 1 ORDER BY name COLLATE NOCASE"
            )
        return self.db.query_all(
            "SELECT * FROM employees ORDER BY active DESC, name COLLATE NOCASE"
        )

    def get_employee(self, emp_id: int) -> dict[str, Any] | None:
        return self.db.query_one("SELECT * FROM employees WHERE id = ?", (emp_id,))

    def add_employee(
        self,
        name: str,
        joining_date: str,
        assigned_shifts: str = "Both",
        weekly_off: str = "",
        phone: str = "",
        emp_code: str = "",
        consent_given: bool = False,
        consent_date: str = "",
        email: str = "",
    ) -> int:
        name = name.strip()
        if not name:
            raise ValueError("Employee name is required.")
        if assigned_shifts not in ("Morning", "Evening", "Both"):
            raise ValueError("Invalid assigned_shifts value.")
        if weekly_off and weekly_off not in WEEKDAYS:
            raise ValueError("Invalid weekly_off day.")
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        code = emp_code.strip() or None
        c_date = consent_date.strip() if consent_given else ""
        if consent_given and not c_date:
            c_date = date.today().isoformat()
        emp_id = self.db.execute(
            """
            INSERT INTO employees(
                emp_code, name, phone, email, joining_date, assigned_shifts,
                weekly_off, consent_given, consent_date, active, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            """,
            (
                code,
                name,
                phone.strip(),
                email.strip(),
                joining_date,
                assigned_shifts,
                weekly_off,
                1 if consent_given else 0,
                c_date,
                now,
                now,
            ),
        )
        if not code:
            self.db.execute(
                "UPDATE employees SET emp_code = ? WHERE id = ?",
                (f"UEC{emp_id:03d}", emp_id),
            )
        return emp_id

    def update_employee(
        self,
        emp_id: int,
        name: str,
        joining_date: str,
        assigned_shifts: str,
        weekly_off: str,
        phone: str,
        emp_code: str,
        consent_given: bool,
        consent_date: str,
        email: str = "",
    ) -> None:
        name = name.strip()
        if not name:
            raise ValueError("Employee name is required.")
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        c_date = consent_date.strip() if consent_given else ""
        if consent_given and not c_date:
            c_date = date.today().isoformat()
        self.db.execute(
            """
            UPDATE employees
            SET emp_code = ?, name = ?, phone = ?, email = ?, joining_date = ?,
                assigned_shifts = ?, weekly_off = ?, consent_given = ?,
                consent_date = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                emp_code.strip() or f"UEC{emp_id:03d}",
                name,
                phone.strip(),
                email.strip(),
                joining_date,
                assigned_shifts,
                weekly_off,
                1 if consent_given else 0,
                c_date,
                now,
                emp_id,
            ),
        )

    def set_employee_active(self, emp_id: int, active: bool, reason: str = "Admin status change") -> None:
        emp = self.get_employee(emp_id)
        if not emp:
            raise ValueError("Employee not found.")
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.db.execute(
            "UPDATE employees SET active = ?, updated_at = ? WHERE id = ?",
            (1 if active else 0, now, emp_id),
        )
        self.log_audit(
            action="ACTIVATE_EMPLOYEE" if active else "DEACTIVATE_EMPLOYEE",
            target_table="employees",
            target_id=emp_id,
            old_value=str(emp["active"]),
            new_value="1" if active else "0",
            reason=reason,
        )

    def delete_biometric_data(self, emp_id: int, reason: str = "DPDP Act biometric deletion request") -> int:
        """Delete all face embeddings and enrolment thumbnail files for an employee."""
        rows = self.db.query_all(
            "SELECT thumb_path FROM face_embeddings WHERE emp_id = ?", (emp_id,)
        )
        for r in rows:
            tp = r.get("thumb_path")
            if tp:
                p = Path(tp)
                if p.exists():
                    try:
                        p.unlink()
                    except OSError as exc:
                        logger.warning("Could not delete enrolment thumb %s: %s", p, exc)
        self.db.execute("DELETE FROM face_embeddings WHERE emp_id = ?", (emp_id,))
        self.log_audit(
            action="DELETE_BIOMETRIC_DATA",
            target_table="face_embeddings",
            target_id=emp_id,
            old_value=f"{len(rows)} records",
            new_value="0 records",
            reason=reason,
        )
        return len(rows)

    def log_audit(
        self,
        action: str,
        target_table: str,
        target_id: int | None,
        old_value: str,
        new_value: str,
        reason: str,
        actor: str = "Admin",
    ) -> None:
        if not reason or not reason.strip():
            raise ValueError("Audit reason is mandatory.")
        self.db.execute(
            """
            INSERT INTO audit_log(timestamp, actor, action, target_table, target_id, old_value, new_value, reason)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                actor,
                action,
                target_table,
                target_id,
                old_value,
                new_value,
                reason.strip(),
            ),
        )

    # ------------------------------------------------------------------
    # Shift, late, early, cooldown, and punch decision logic
    # ------------------------------------------------------------------

    def choose_shift_for_time(self, emp_assigned_shifts: str, now_dt: datetime) -> str:
        """Choose 'Morning' or 'Evening' based on cutoff, falling back to employee's assigned shift."""
        if emp_assigned_shifts == "Morning":
            return "Morning"
        if emp_assigned_shifts == "Evening":
            return "Evening"
        cutoff_min = parse_hhmm(self.settings.get("shift_cutoff", "15:30"))
        now_min = now_dt.hour * 60 + now_dt.minute
        return "Morning" if now_min < cutoff_min else "Evening"

    def compute_late_minutes(self, shift: str, now_dt: datetime) -> int:
        """Return late minutes (minutes after shift start) if past shift_start + grace, else 0."""
        start_key = "morning_start" if shift == "Morning" else "evening_start"
        default_start = "10:00" if shift == "Morning" else "18:00"
        start_sec = parse_hhmm(self.settings.get(start_key, default_start)) * 60
        grace_sec = self.settings.get_int("grace_minutes", 10) * 60
        now_sec = now_dt.hour * 3600 + now_dt.minute * 60 + now_dt.second
        if now_sec > start_sec + grace_sec:
            # Minutes after shift start (not after grace)
            return max(1, (now_sec - start_sec + 59) // 60) if (now_sec - start_sec) % 60 else (now_sec - start_sec) // 60
        return 0

    def compute_early_minutes(self, shift: str, now_dt: datetime) -> int:
        """Return early minutes if check-out is earlier than shift_end - tolerance, else 0."""
        end_key = "morning_end" if shift == "Morning" else "evening_end"
        default_end = "13:00" if shift == "Morning" else "21:30"
        end_sec = parse_hhmm(self.settings.get(end_key, default_end)) * 60
        tol_sec = self.settings.get_int("early_leave_tolerance", 10) * 60
        now_sec = now_dt.hour * 3600 + now_dt.minute * 60 + now_dt.second
        if now_sec < end_sec - tol_sec:
            return max(1, (end_sec - now_sec) // 60)
        return 0

    def is_in_cooldown(self, emp_id: int, now_monotonic: float | None = None) -> tuple[bool, int]:
        cooldown = self.settings.get_int("cooldown_seconds", 60)
        if cooldown <= 0:
            return False, 0
        t = time.monotonic() if now_monotonic is None else now_monotonic
        last = self._cooldown_cache.get(emp_id)
        if last is not None and (t - last) < cooldown:
            return True, max(1, int(cooldown - (t - last) + 0.999))
        return False, 0

    def mark_cooldown(self, emp_id: int, now_monotonic: float | None = None) -> None:
        self._cooldown_cache[emp_id] = time.monotonic() if now_monotonic is None else now_monotonic

    # ------------------------------------------------------------------
    # Anti-tamper system clock watermark
    # ------------------------------------------------------------------

    def get_clock_watermark(self) -> str | None:
        """Return the latest trusted timestamp ('YYYY-MM-DD HH:MM:SS') seen by the app."""
        saved = self.settings.get("last_seen_timestamp", "").strip()
        row = self.db.query_one("SELECT MAX(updated_at) AS latest FROM attendance")
        att_latest = row["latest"] if row and row["latest"] else ""
        candidates = [c for c in (saved, att_latest) if c]
        return max(candidates) if candidates else None

    def check_clock_rollback(self, now_dt: datetime | None = None) -> tuple[bool, str | None]:
        """Return (True, watermark) if now_dt is behind the watermark by more than tolerance."""
        now_dt = now_dt or datetime.now()
        watermark = self.get_clock_watermark()
        if not watermark:
            return False, None
        try:
            wm_dt = datetime.strptime(watermark, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return False, watermark
        if now_dt < wm_dt - timedelta(seconds=CLOCK_ROLLBACK_TOLERANCE_SECONDS):
            return True, watermark
        return False, watermark

    def record_clock_heartbeat(self, now_dt: datetime | None = None) -> bool:
        """Advance last_seen_timestamp forward; never move it backward. Returns False on rollback."""
        now_dt = now_dt or datetime.now()
        rolled_back, watermark = self.check_clock_rollback(now_dt)
        if rolled_back:
            return False
        now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")
        if not watermark or now_str > watermark:
            self.settings.set("last_seen_timestamp", now_str)
        return True

    def reset_clock_watermark(self, reason: str, now_dt: datetime | None = None) -> str:
        """Admin-only reset of the clock watermark after fixing a wrong Windows clock."""
        if not reason.strip():
            raise ValueError("Reason is required to reset the clock watermark.")
        old_wm = self.get_clock_watermark() or ""
        new_str = (now_dt or datetime.now()).strftime("%Y-%m-%d %H:%M:%S")
        self.settings.set("last_seen_timestamp", new_str)
        self.log_audit(
            "admin",
            "RESET_CLOCK_WATERMARK",
            "settings",
            "last_seen_timestamp",
            old_wm,
            new_str,
            reason.strip(),
        )
        return new_str

    def decide_punch_action(self, emp_id: int, now_dt: datetime | None = None) -> PunchDecision:
        """Determine whether the next punch for emp_id is CHECK IN, CHECK OUT, or BLOCKED."""
        now_dt = now_dt or datetime.now()
        emp = self.get_employee(emp_id)
        if not emp or not emp["active"]:
            return PunchDecision(emp_id, "Unknown", "BLOCKED", "Morning", "Employee is inactive or not found.")
        if not emp["consent_given"]:
            return PunchDecision(emp_id, emp["name"], "BLOCKED", "Morning", "Consent not recorded for this employee.")

        rolled_back, watermark = self.check_clock_rollback(now_dt)
        if rolled_back:
            return PunchDecision(
                emp_id=emp_id,
                emp_name=emp["name"],
                action="BLOCKED",
                shift="Morning",
                message=f"PC clock is behind last seen time ({watermark}). Contact Admin.",
                clock_rollback=True,
            )

        today_str = now_dt.strftime("%Y-%m-%d")
        # Check for any open check-in today (check_in IS NOT NULL AND check_out IS NULL)
        open_row = self.db.query_one(
            """
            SELECT * FROM attendance
            WHERE emp_id = ? AND date = ? AND check_in IS NOT NULL AND check_out IS NULL
            ORDER BY id DESC LIMIT 1
            """,
            (emp_id, today_str),
        )
        if open_row:
            return PunchDecision(
                emp_id=emp_id,
                emp_name=emp["name"],
                action="CHECK OUT",
                shift=open_row["shift"],
            )

        shift = self.choose_shift_for_time(emp["assigned_shifts"], now_dt)
        existing = self.db.query_one(
            "SELECT * FROM attendance WHERE emp_id = ? AND date = ? AND shift = ?",
            (emp_id, today_str, shift),
        )
        if existing and existing["check_in"] and existing["check_out"]:
            return PunchDecision(
                emp_id=emp_id,
                emp_name=emp["name"],
                action="BLOCKED",
                shift=shift,
                message=f"Already checked in & out for {shift} shift today.",
            )

        return PunchDecision(
            emp_id=emp_id,
            emp_name=emp["name"],
            action="CHECK IN",
            shift=shift,
        )

    def record_face_punch(
        self,
        emp_id: int,
        photo_path: str,
        score: float,
        now_dt: datetime | None = None,
        now_monotonic: float | None = None,
    ) -> PunchResult:
        """Execute CHECK IN or CHECK OUT for a recognised employee."""
        now_dt = now_dt or datetime.now()
        in_cd, rem = self.is_in_cooldown(emp_id, now_monotonic)
        emp = self.get_employee(emp_id)
        emp_name = emp["name"] if emp else f"ID {emp_id}"
        if in_cd:
            return PunchResult(
                success=False,
                emp_id=emp_id,
                emp_name=emp_name,
                action="COOLDOWN",
                shift="",
                status_color="amber",
                headline=f"{emp_name} — Already punched",
                detail=f"Please wait {rem}s before scanning again.",
            )

        decision = self.decide_punch_action(emp_id, now_dt)
        if decision.action == "BLOCKED":
            if decision.clock_rollback:
                self.record_flagged_attempt("clock_rollback", photo_path, emp_id, score, now_dt=now_dt)
                return PunchResult(
                    success=False,
                    emp_id=emp_id,
                    emp_name=decision.emp_name,
                    action="BLOCKED",
                    shift=decision.shift,
                    status_color="red",
                    headline="Clock Tampering Detected",
                    detail=decision.message,
                )
            return PunchResult(
                success=False,
                emp_id=emp_id,
                emp_name=decision.emp_name,
                action="ERROR",
                shift=decision.shift,
                status_color="amber",
                headline=f"{decision.emp_name} — Notice",
                detail=decision.message,
            )

        today_str = now_dt.strftime("%Y-%m-%d")
        time_str = now_dt.strftime("%H:%M:%S")
        now_stamp = now_dt.strftime("%Y-%m-%d %H:%M:%S")

        # Check leave conflict
        leave_row = self.db.query_one(
            "SELECT * FROM leaves WHERE emp_id = ? AND date = ?", (emp_id, today_str)
        )
        leave_conflict = leave_row is not None

        if decision.action == "CHECK IN":
            late_min = self.compute_late_minutes(decision.shift, now_dt)
            self.db.execute(
                """
                INSERT INTO attendance(
                    emp_id, date, shift, check_in, late_min, in_photo, in_score, source, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'face', ?, ?)
                """,
                (emp_id, today_str, decision.shift, time_str, late_min, photo_path, score, now_stamp, now_stamp),
            )
            self.mark_cooldown(emp_id, now_monotonic)
            self.record_clock_heartbeat(now_dt)
            if late_min > 0:
                color = "red"
                headline = f"{decision.emp_name} — CHECK IN (LATE {late_min} min)"
                detail = f"{decision.shift} shift at {time_str[:5]} • Late by {late_min} min"
            elif leave_conflict:
                color = "amber"
                headline = f"{decision.emp_name} — CHECK IN (Leave conflict)"
                detail = f"{decision.shift} shift at {time_str[:5]} • Marked on leave today"
            else:
                color = "green"
                headline = f"{decision.emp_name} — CHECK IN (On time)"
                detail = f"{decision.shift} shift at {time_str[:5]}"

            return PunchResult(
                success=True,
                emp_id=emp_id,
                emp_name=decision.emp_name,
                action="CHECK IN",
                shift=decision.shift,
                status_color=color,
                headline=headline,
                detail=detail,
                late_min=late_min,
                leave_conflict=leave_conflict,
            )

        # CHECK OUT
        early_min = self.compute_early_minutes(decision.shift, now_dt)
        self.db.execute(
            """
            UPDATE attendance
            SET check_out = ?, early_min = ?, out_photo = ?, out_score = ?, updated_at = ?
            WHERE emp_id = ? AND date = ? AND shift = ? AND check_out IS NULL
            """,
            (time_str, early_min, photo_path, score, now_stamp, emp_id, today_str, decision.shift),
        )
        self.mark_cooldown(emp_id, now_monotonic)
        self.record_clock_heartbeat(now_dt)
        if early_min > 0:
            color = "amber"
            headline = f"{decision.emp_name} — CHECK OUT (Early {early_min} min)"
            detail = f"{decision.shift} shift at {time_str[:5]} • Left {early_min} min early"
        else:
            color = "green"
            headline = f"{decision.emp_name} — CHECK OUT"
            detail = f"{decision.shift} shift at {time_str[:5]}"

        return PunchResult(
            success=True,
            emp_id=emp_id,
            emp_name=decision.emp_name,
            action="CHECK OUT",
            shift=decision.shift,
            status_color=color,
            headline=headline,
            detail=detail,
            early_min=early_min,
            leave_conflict=leave_conflict,
        )

    # ------------------------------------------------------------------
    # Manual punch & flagged attempts
    # ------------------------------------------------------------------

    def save_manual_attendance(
        self,
        emp_id: int,
        att_date: str,
        shift: str,
        check_in: str | None,
        check_out: str | None,
        reason: str,
        note: str = "",
    ) -> None:
        if not reason or not reason.strip():
            raise ValueError("A reason is required for manual attendance changes.")
        if shift not in ("Morning", "Evening"):
            raise ValueError("Shift must be Morning or Evening.")

        existing = self.db.query_one(
            "SELECT * FROM attendance WHERE emp_id = ? AND date = ? AND shift = ?",
            (emp_id, att_date, shift),
        )
        late_min = 0
        early_min = 0
        if check_in:
            dt_in = datetime.strptime(f"{att_date} {check_in}", "%Y-%m-%d %H:%M:%S")
            late_min = self.compute_late_minutes(shift, dt_in)
        if check_out:
            dt_out = datetime.strptime(f"{att_date} {check_out}", "%Y-%m-%d %H:%M:%S")
            early_min = self.compute_early_minutes(shift, dt_out)

        now_stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        if existing:
            old_val = json.dumps(
                {
                    "check_in": existing["check_in"],
                    "check_out": existing["check_out"],
                    "source": existing["source"],
                }
            )
            self.db.execute(
                """
                UPDATE attendance
                SET check_in = ?, check_out = ?, late_min = ?, early_min = ?,
                    source = 'manual', note = ?, updated_at = ?
                WHERE id = ?
                """,
                (check_in, check_out, late_min, early_min, note.strip(), now_stamp, existing["id"]),
            )
            target_id = existing["id"]
        else:
            old_val = "{}"
            target_id = self.db.execute(
                """
                INSERT INTO attendance(
                    emp_id, date, shift, check_in, check_out, late_min, early_min,
                    source, note, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'manual', ?, ?, ?)
                """,
                (emp_id, att_date, shift, check_in, check_out, late_min, early_min, note.strip(), now_stamp, now_stamp),
            )

        new_val = json.dumps(
            {"emp_id": emp_id, "date": att_date, "shift": shift, "check_in": check_in, "check_out": check_out}
        )
        self.log_audit(
            action="MANUAL_ATTENDANCE",
            target_table="attendance",
            target_id=target_id,
            old_value=old_val,
            new_value=new_val,
            reason=reason,
        )

    def record_flagged_attempt(
        self,
        reason: str,
        photo_path: str,
        best_emp_id: int | None = None,
        best_score: float | None = None,
        now_dt: datetime | None = None,
    ) -> int:
        ts = (now_dt or datetime.now()).strftime("%Y-%m-%d %H:%M:%S")
        return self.db.execute(
            """
            INSERT INTO flagged_attempts(timestamp, reason, best_emp_id, best_score, photo_path, reviewed)
            VALUES (?, ?, ?, ?, ?, 0)
            """,
            (ts, reason, best_emp_id, best_score, photo_path),
        )

    # ------------------------------------------------------------------
    # Leaves
    # ------------------------------------------------------------------

    def add_leave_range(
        self,
        emp_id: int,
        start_date: str,
        end_date: str,
        leave_type: str,
        note: str = "",
    ) -> int:
        if leave_type not in LEAVE_TYPES:
            raise ValueError(f"Invalid leave type: {leave_type}")
        d1 = date.fromisoformat(start_date)
        d2 = date.fromisoformat(end_date)
        if d2 < d1:
            raise ValueError("End date cannot be before start date.")
        now_stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        count = 0
        cur = d1
        with self.db.transaction() as conn:
            while cur <= d2:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO leaves(emp_id, date, leave_type, note, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (emp_id, cur.isoformat(), leave_type, note.strip(), now_stamp),
                )
                count += 1
                cur += timedelta(days=1)
        return count

    def remove_leave(self, leave_id: int) -> None:
        self.db.execute("DELETE FROM leaves WHERE id = ?", (leave_id,))

    def list_leaves(self, emp_id: int | None = None, year: int | None = None, month: int | None = None) -> list[dict[str, Any]]:
        clauses = []
        params: list[Any] = []
        if emp_id is not None:
            clauses.append("l.emp_id = ?")
            params.append(emp_id)
        if year is not None and month is not None:
            ym = f"{year:04d}-{month:02d}-%"
            clauses.append("l.date LIKE ?")
            params.append(ym)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        return self.db.query_all(
            f"""
            SELECT l.*, e.name AS emp_name
            FROM leaves l
            JOIN employees e ON e.id = l.emp_id
            {where}
            ORDER BY l.date DESC, e.name COLLATE NOCASE
            """,
            tuple(params),
        )

    # ------------------------------------------------------------------
    # Today's Board
    # ------------------------------------------------------------------

    def get_todays_board(self, target_date: date | None = None) -> list[dict[str, Any]]:
        d = target_date or date.today()
        d_str = d.isoformat()
        weekday_name = WEEKDAYS[d.weekday()]
        employees = self.list_employees(active_only=True)
        att_rows = self.db.query_all("SELECT * FROM attendance WHERE date = ?", (d_str,))
        leave_rows = self.db.query_all("SELECT * FROM leaves WHERE date = ?", (d_str,))

        att_map: dict[tuple[int, str], dict[str, Any]] = {
            (r["emp_id"], r["shift"]): r for r in att_rows
        }
        leave_map: dict[int, dict[str, Any]] = {r["emp_id"]: r for r in leave_rows}

        board: list[dict[str, Any]] = []
        for emp in employees:
            eid = emp["id"]
            m_row = att_map.get((eid, "Morning"))
            e_row = att_map.get((eid, "Evening"))
            l_row = leave_map.get(eid)

            m_in = m_row["check_in"][:5] if m_row and m_row["check_in"] else "-"
            m_out = m_row["check_out"][:5] if m_row and m_row["check_out"] else ("Missing" if m_row and m_row["check_in"] else "-")
            e_in = e_row["check_in"][:5] if e_row and e_row["check_in"] else "-"
            e_out = e_row["check_out"][:5] if e_row and e_row["check_out"] else ("Missing" if e_row and e_row["check_in"] else "-")

            has_punch = bool((m_row and m_row["check_in"]) or (e_row and e_row["check_in"]))
            max_late = max(
                m_row["late_min"] if m_row else 0,
                e_row["late_min"] if e_row else 0,
            )
            missing_out = bool(
                (m_row and m_row["check_in"] and not m_row["check_out"])
                or (e_row and e_row["check_in"] and not e_row["check_out"])
            )

            if has_punch:
                if l_row:
                    status = f"Leave conflict ({l_row['leave_type']})"
                elif max_late > 0:
                    status = f"Late ({max_late} min)"
                elif missing_out:
                    status = "In (No check-out)"
                else:
                    status = "On time"
            elif l_row:
                status = f"On leave ({l_row['leave_type']})"
            elif emp["weekly_off"] == weekday_name:
                status = "Weekly off"
            else:
                status = "Not in yet"

            board.append(
                {
                    "emp_id": eid,
                    "name": emp["name"],
                    "assigned_shifts": emp["assigned_shifts"],
                    "m_in": m_in,
                    "m_out": m_out,
                    "e_in": e_in,
                    "e_out": e_out,
                    "status": status,
                }
            )
        return board

    # ------------------------------------------------------------------
    # Monthly report & exports
    # ------------------------------------------------------------------

    def get_monthly_report(
        self,
        year: int,
        month: int,
        today: date | None = None,
    ) -> list[EmployeeMonthlySummary]:
        today = today or date.today()
        _, num_days = calendar.monthrange(year, month)
        month_start = date(year, month, 1)
        month_end = date(year, month, num_days)
        ym_prefix = f"{year:04d}-{month:02d}-%"

        employees = self.db.query_all(
            """
            SELECT * FROM employees
            WHERE joining_date <= ?
              AND (active = 1 OR id IN (SELECT DISTINCT emp_id FROM attendance WHERE date LIKE ?))
            ORDER BY name COLLATE NOCASE
            """,
            (month_end.isoformat(), ym_prefix),
        )
        att_rows = self.db.query_all(
            "SELECT * FROM attendance WHERE date LIKE ?", (ym_prefix,)
        )
        leave_rows = self.db.query_all(
            "SELECT * FROM leaves WHERE date LIKE ?", (ym_prefix,)
        )

        att_by_emp_date: dict[int, dict[str, list[dict[str, Any]]]] = {}
        for r in att_rows:
            att_by_emp_date.setdefault(r["emp_id"], {}).setdefault(r["date"], []).append(r)

        leave_by_emp_date: dict[int, dict[str, dict[str, Any]]] = {}
        for r in leave_rows:
            leave_by_emp_date.setdefault(r["emp_id"], {})[r["date"]] = r

        summaries: list[EmployeeMonthlySummary] = []
        for emp in employees:
            eid = emp["id"]
            j_date = date.fromisoformat(emp["joining_date"])
            s = EmployeeMonthlySummary(
                emp_id=eid,
                emp_code=emp["emp_code"] or f"UEC{eid:03d}",
                name=emp["name"],
                joining_date=emp["joining_date"],
                weekly_off=emp["weekly_off"] or "",
                assigned_shifts=emp["assigned_shifts"],
            )
            emp_att = att_by_emp_date.get(eid, {})
            emp_leaves = leave_by_emp_date.get(eid, {})
            total_seconds = 0

            for day_num in range(1, num_days + 1):
                cur_d = date(year, month, day_num)
                d_str = cur_d.isoformat()
                day_punches = emp_att.get(d_str, [])
                day_leave = emp_leaves.get(d_str)
                weekday_name = WEEKDAYS[cur_d.weekday()]

                if day_punches:
                    s.present_days += 1
                    for p in day_punches:
                        if p["late_min"] > 0:
                            s.late_entries += 1
                        if p["early_min"] > 0:
                            s.early_leaving_count += 1
                        if p["check_in"] and not p["check_out"]:
                            s.missing_checkouts += 1
                        if p["source"] == "manual":
                            s.has_manual_entries = True
                        if p["check_in"] and p["check_out"]:
                            sec_in = parse_hhmmss_seconds(p["check_in"])
                            sec_out = parse_hhmmss_seconds(p["check_out"])
                            if sec_out > sec_in:
                                total_seconds += sec_out - sec_in
                elif day_leave:
                    ltype = day_leave["leave_type"]
                    s.leaves_by_type[ltype] = s.leaves_by_type.get(ltype, 0) + 1
                    s.marked_leaves += 1
                else:
                    # Unmarked absence: past day, on/after joining date, not weekly off
                    if cur_d < today and cur_d >= j_date and emp["weekly_off"] != weekday_name:
                        s.unmarked_absences += 1

            s.total_leaves = s.marked_leaves + s.unmarked_absences
            s.total_hours = round(total_seconds / 3600.0, 2)
            summaries.append(s)

        return summaries

    def get_employee_month_detail(
        self,
        emp_id: int,
        year: int,
        month: int,
        today: date | None = None,
    ) -> list[dict[str, Any]]:
        today = today or date.today()
        emp = self.get_employee(emp_id)
        if not emp:
            return []
        j_date = date.fromisoformat(emp["joining_date"])
        _, num_days = calendar.monthrange(year, month)
        ym_prefix = f"{year:04d}-{month:02d}-%"

        att_rows = self.db.query_all(
            "SELECT * FROM attendance WHERE emp_id = ? AND date LIKE ?", (emp_id, ym_prefix)
        )
        leave_rows = self.db.query_all(
            "SELECT * FROM leaves WHERE emp_id = ? AND date LIKE ?", (emp_id, ym_prefix)
        )
        att_map = {(r["date"], r["shift"]): r for r in att_rows}
        leave_map = {r["date"]: r for r in leave_rows}

        details: list[dict[str, Any]] = []
        for day_num in range(1, num_days + 1):
            cur_d = date(year, month, day_num)
            d_str = cur_d.isoformat()
            weekday_name = WEEKDAYS[cur_d.weekday()]
            m = att_map.get((d_str, "Morning"))
            e = att_map.get((d_str, "Evening"))
            lv = leave_map.get(d_str)

            has_punch = bool((m and m["check_in"]) or (e and e["check_in"]))
            sources = {r["source"] for r in (m, e) if r is not None}
            source_str = ", ".join(sorted(sources)) if sources else ""

            if has_punch:
                flags = []
                if lv:
                    flags.append(f"Leave conflict ({lv['leave_type']})")
                if (m and m["late_min"] > 0) or (e and e["late_min"] > 0):
                    flags.append(f"Late ({max(m['late_min'] if m else 0, e['late_min'] if e else 0)}m)")
                if (m and m["check_in"] and not m["check_out"]) or (e and e["check_in"] and not e["check_out"]):
                    flags.append("Missing check-out")
                if "manual" in sources:
                    flags.append("Manual")
                status = "Present" + (f" [{', '.join(flags)}]" if flags else "")
            elif lv:
                status = f"Leave ({lv['leave_type']})"
            elif cur_d < j_date:
                status = "Before joining"
            elif emp["weekly_off"] == weekday_name:
                status = "Weekly off"
            elif cur_d < today:
                status = "ABSENT"
            elif cur_d == today:
                status = "Today (No punch)"
            else:
                status = "-"

            details.append(
                {
                    "date": d_str,
                    "day": weekday_name[:3],
                    "m_in": m["check_in"] if m and m["check_in"] else "-",
                    "m_out": m["check_out"] if m and m["check_out"] else ("Missing check-out" if m and m["check_in"] else "-"),
                    "e_in": e["check_in"] if e and e["check_in"] else "-",
                    "e_out": e["check_out"] if e and e["check_out"] else ("Missing check-out" if e and e["check_in"] else "-"),
                    "source": source_str,
                    "status": status,
                }
            )
        return details

    def export_monthly_csv(
        self,
        year: int,
        month: int,
        out_path: str | Path,
        today: date | None = None,
    ) -> Path:
        summaries = self.get_monthly_report(year, month, today=today)
        clinic = self.settings.get("clinic_name")
        month_name = f"{calendar.month_name[month]} {year}"
        dest = Path(out_path)
        dest.parent.mkdir(parents=True, exist_ok=True)

        with open(dest, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow([f"{clinic} — Monthly Attendance Report ({month_name})"])
            writer.writerow([])
            writer.writerow(
                [
                    "Emp Code",
                    "Name",
                    "Shifts",
                    "Weekly Off",
                    "Present Days",
                    "Late Entries",
                    "Early Leaving",
                    "Missing Check-Out",
                    "Casual",
                    "Sick",
                    "Earned",
                    "Unpaid",
                    "Other",
                    "Marked Leaves",
                    "Unmarked Absences",
                    "Total Leaves",
                    "Total Hours",
                    "Manual Edits",
                ]
            )
            for s in summaries:
                writer.writerow(
                    [
                        s.emp_code,
                        s.name,
                        s.assigned_shifts,
                        s.weekly_off or "None",
                        s.present_days,
                        s.late_entries,
                        s.early_leaving_count,
                        s.missing_checkouts,
                        s.leaves_by_type.get("Casual", 0),
                        s.leaves_by_type.get("Sick", 0),
                        s.leaves_by_type.get("Earned", 0),
                        s.leaves_by_type.get("Unpaid", 0),
                        s.leaves_by_type.get("Other", 0),
                        s.marked_leaves,
                        s.unmarked_absences,
                        s.total_leaves,
                        f"{s.total_hours:.2f}",
                        "Yes" if s.has_manual_entries else "No",
                    ]
                )
        return dest

    def export_monthly_excel(
        self,
        year: int,
        month: int,
        out_path: str | Path,
        today: date | None = None,
    ) -> Path:
        summaries = self.get_monthly_report(year, month, today=today)
        clinic = self.settings.get("clinic_name")
        month_name = f"{calendar.month_name[month]} {year}"
        dest = Path(out_path)
        dest.parent.mkdir(parents=True, exist_ok=True)

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = f"{calendar.month_abbr[month]} {year}"

        ws.merge_cells("A1:R1")
        ws["A1"] = f"{clinic} — Monthly Attendance Report ({month_name})"
        ws["A1"].font = Font(size=14, bold=True, color="1F4E78")
        ws["A1"].alignment = Alignment(horizontal="left", vertical="center")
        ws.row_dimensions[1].height = 26

        headers = [
            "Emp Code", "Name", "Shifts", "Weekly Off", "Present Days",
            "Late Entries", "Early Leaving", "Missing Check-Out",
            "Casual", "Sick", "Earned", "Unpaid", "Other",
            "Marked Leaves", "Unmarked Absences", "Total Leaves",
            "Total Hours", "Manual Edits",
        ]
        ws.append([])
        ws.append(headers)
        header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
        header_font = Font(color="FFFFFF", bold=True)
        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=3, column=col_idx)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center")

        for s in summaries:
            ws.append(
                [
                    s.emp_code,
                    s.name,
                    s.assigned_shifts,
                    s.weekly_off or "None",
                    s.present_days,
                    s.late_entries,
                    s.early_leaving_count,
                    s.missing_checkouts,
                    s.leaves_by_type.get("Casual", 0),
                    s.leaves_by_type.get("Sick", 0),
                    s.leaves_by_type.get("Earned", 0),
                    s.leaves_by_type.get("Unpaid", 0),
                    s.leaves_by_type.get("Other", 0),
                    s.marked_leaves,
                    s.unmarked_absences,
                    s.total_leaves,
                    s.total_hours,
                    "Yes" if s.has_manual_entries else "No",
                ]
            )

        from openpyxl.utils import get_column_letter

        for col_idx in range(1, len(headers) + 1):
            col_cells = [ws.cell(row=r, column=col_idx) for r in range(3, ws.max_row + 1)]
            max_len = max((len(str(c.value or "")) for c in col_cells), default=10)
            ws.column_dimensions[get_column_letter(col_idx)].width = max(11, min(max_len + 3, 28))

        wb.save(dest)
        return dest

    # ------------------------------------------------------------------
    # Startup maintenance (auto-backup, photo retention, auto-report)
    # ------------------------------------------------------------------

    def run_startup_maintenance(self, base_dir: Path, today: date | None = None) -> dict[str, Any]:
        today = today or date.today()
        today_str = today.isoformat()
        info: dict[str, Any] = {"backup_created": None, "photos_purged": 0, "auto_report": None}

        # 0. Advance clock watermark if system clock is valid
        self.record_clock_heartbeat()

        # 1. Daily automatic backup
        last_backup = self.settings.get("last_auto_backup_date", "")
        if last_backup != today_str:
            try:
                bpath = self.db.backup_to(base_dir / "backups", keep_last=60)
                self.settings.set("last_auto_backup_date", today_str)
                info["backup_created"] = str(bpath)
            except Exception as exc:
                logger.exception("Auto backup failed: %s", exc)

        # 2. Photo retention purge (delete files older than retention_days, never DB records)
        retention = self.settings.get_int("photo_retention_days", 90)
        if retention > 0:
            cutoff_dt = today - timedelta(days=retention)
            photos_root = base_dir / "photos"
            if photos_root.exists():
                purged = 0
                for year_dir in photos_root.iterdir():
                    if not year_dir.is_dir() or not year_dir.name.isdigit():
                        continue
                    for month_dir in year_dir.iterdir():
                        if not month_dir.is_dir() or not month_dir.name.isdigit():
                            continue
                        for day_dir in month_dir.iterdir():
                            if not day_dir.is_dir() or not day_dir.name.isdigit():
                                continue
                            try:
                                dir_date = date(int(year_dir.name), int(month_dir.name), int(day_dir.name))
                            except ValueError:
                                continue
                            if dir_date < cutoff_dt:
                                file_count = sum(1 for f in day_dir.rglob("*") if f.is_file())
                                shutil.rmtree(day_dir, ignore_errors=True)
                                purged += file_count
                info["photos_purged"] = purged

        # 3. Auto-generate previous month's report on the 1st (or first open day of new month)
        if self.settings.get_bool("auto_monthly_report", True):
            first_of_this_month = today.replace(day=1)
            prev_last = first_of_this_month - timedelta(days=1)
            ym_key = f"{prev_last.year:04d}-{prev_last.month:02d}"
            if self.settings.get("last_auto_report_ym", "") != ym_key:
                try:
                    reports_dir = base_dir / "reports"
                    csv_path = reports_dir / f"attendance_{ym_key}.csv"
                    xlsx_path = reports_dir / f"attendance_{ym_key}.xlsx"
                    self.export_monthly_csv(prev_last.year, prev_last.month, csv_path, today=today)
                    self.export_monthly_excel(prev_last.year, prev_last.month, xlsx_path, today=today)
                    self.settings.set("last_auto_report_ym", ym_key)
                    info["auto_report"] = str(xlsx_path)
                except Exception as exc:
                    logger.exception("Auto monthly report failed: %s", exc)

        return info

    def send_pending_monthly_email(
        self,
        base_dir: Path,
        today: date | None = None,
        send_fn: Any = None,
        emp_send_fn: Any = None,
    ) -> bool:
        """Email previous month's .xlsx report to Admin (and optionally each employee) if enabled."""
        admin_enabled = self.settings.get_bool("email_reports_enabled", False)
        emp_enabled = self.settings.get_bool("email_employee_reports_enabled", False)
        if not admin_enabled and not emp_enabled:
            return False

        today = today or date.today()
        prev_last = today.replace(day=1) - timedelta(days=1)
        ym_key = f"{prev_last.year:04d}-{prev_last.month:02d}"
        month_name = calendar.month_name[prev_last.month]
        any_sent = False

        # 1. Admin consolidated report
        if admin_enabled and self.settings.get("last_emailed_report_ym", "") != ym_key:
            reports_dir = base_dir / "reports"
            xlsx_path = reports_dir / f"attendance_{ym_key}.xlsx"
            if not xlsx_path.exists():
                self.export_monthly_excel(prev_last.year, prev_last.month, xlsx_path, today=today)
            staff_count = len(self.list_employees(active_only=True))
            sender = send_fn or send_monthly_report_email
            try:
                sender(self.settings, xlsx_path, prev_last.year, month_name, staff_count)
                self.settings.set("last_emailed_report_ym", ym_key)
                any_sent = True
            except Exception as exc:
                logger.warning("Could not email monthly report (%s): %s", ym_key, exc)

        # 2. Individual employee reports
        if emp_enabled and self.settings.get("last_emailed_emp_reports_ym", "") != ym_key:
            summaries = {s.emp_id: s for s in self.get_monthly_report(prev_last.year, prev_last.month, today=today)}
            emps = self.list_employees(active_only=True)
            indiv_dir = base_dir / "reports" / "individual" / ym_key
            e_sender = emp_send_fn or send_employee_report_email
            all_ok = True
            for e in emps:
                to_addr = (e.get("email") or "").strip()
                if not to_addr:
                    continue
                s = summaries.get(e["id"])
                if not s:
                    continue
                safe_name = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in e["name"]).strip("_")
                emp_xlsx = indiv_dir / f"attendance_{safe_name}_{ym_key}.xlsx"
                self.export_employee_monthly_excel(e["id"], prev_last.year, prev_last.month, emp_xlsx, today=today)
                summary_txt = (
                    f"Summary for {month_name} {prev_last.year}:\n"
                    f"- Present Days: {s.present_days}\n"
                    f"- Late Entries: {s.late_entries}\n"
                    f"- Early Leaves: {s.early_leaving_count}\n"
                    f"- Missing Check-Outs: {s.missing_checkouts}\n"
                    f"- Marked Leaves: {s.marked_leaves}\n"
                    f"- Unmarked Absences: {s.unmarked_absences}\n"
                    f"- Total Hours: {s.total_hours:.2f}"
                )
                try:
                    e_sender(self.settings, to_addr, e["name"], emp_xlsx, prev_last.year, month_name, summary_txt)
                    any_sent = True
                except Exception as exc:
                    all_ok = False
                    logger.warning("Could not email individual report to %s (%s): %s", e["name"], to_addr, exc)
            if all_ok:
                self.settings.set("last_emailed_emp_reports_ym", ym_key)

        return any_sent

    def export_employee_monthly_excel(
        self,
        emp_id: int,
        year: int,
        month: int,
        out_path: str | Path,
        today: date | None = None,
    ) -> Path:
        """Export an individual employee's monthly summary + day-by-day attendance to .xlsx."""
        emp = self.get_employee(emp_id)
        if not emp:
            raise ValueError(f"Employee #{emp_id} not found.")
        summaries = [s for s in self.get_monthly_report(year, month, today=today) if s.emp_id == emp_id]
        details = self.get_employee_month_detail(emp_id, year, month)

        out = Path(out_path)
        out.parent.mkdir(parents=True, exist_ok=True)

        wb = openpyxl.Workbook()
        ws = wb.active
        assert ws is not None
        ws.title = f"{year}-{month:02d}"

        clinic = self.settings.get("clinic_name", "Clinic")
        month_name = calendar.month_name[month]
        ws.merge_cells("A1:H1")
        ws["A1"] = f"{clinic} — {emp['name']} ({month_name} {year})"
        ws["A1"].font = Font(size=13, bold=True, color="1B365D")
        ws["A1"].alignment = Alignment(horizontal="center")

        if summaries:
            s = summaries[0]
            ws["A3"] = "Present Days"
            ws["B3"] = s.present_days
            ws["C3"] = "Late Entries"
            ws["D3"] = s.late_entries
            ws["E3"] = "Marked Leaves"
            ws["F3"] = s.marked_leaves
            ws["G3"] = "Total Hours"
            ws["H3"] = round(s.total_hours, 2)
            for cell_ref in ("A3", "C3", "E3", "G3"):
                ws[cell_ref].font = Font(bold=True)

        headers = ["Date", "Day", "Morning In", "Morning Out", "Evening In", "Evening Out", "Source", "Status"]
        header_row = 5
        header_fill = PatternFill(start_color="1B365D", end_color="1B365D", fill_type="solid")
        header_font = Font(color="FFFFFF", bold=True)
        for col_idx, h in enumerate(headers, start=1):
            c = ws.cell(row=header_row, column=col_idx, value=h)
            c.fill = header_fill
            c.font = header_font
            c.alignment = Alignment(horizontal="center")

        for r_offset, d in enumerate(details, start=1):
            r = header_row + r_offset
            ws.cell(row=r, column=1, value=d["date"])
            ws.cell(row=r, column=2, value=d["day"])
            ws.cell(row=r, column=3, value=d["m_in"])
            ws.cell(row=r, column=4, value=d["m_out"])
            ws.cell(row=r, column=5, value=d["e_in"])
            ws.cell(row=r, column=6, value=d["e_out"])
            ws.cell(row=r, column=7, value=d["source"])
            ws.cell(row=r, column=8, value=d["status"])

        for col_idx in range(1, 9):
            col_letter = openpyxl.utils.get_column_letter(col_idx)
            ws.column_dimensions[col_letter].width = 16 if col_idx != 8 else 22

        wb.save(out)
        return out

    def send_pending_monthly_email_async(self, base_dir: Path) -> None:
        """Run send_pending_monthly_email in a daemon thread so startup never blocks when offline."""
        if (
            not self.settings.get_bool("email_reports_enabled", False)
            and not self.settings.get_bool("email_employee_reports_enabled", False)
        ):
            return
        t = threading.Thread(
            target=self.send_pending_monthly_email,
            args=(base_dir,),
            daemon=True,
            name="MonthlyEmailWorker",
        )
        t.start()
