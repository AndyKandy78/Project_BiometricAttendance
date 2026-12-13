"""Seed sample employees and one month of attendance/leave data for report inspection."""

from __future__ import annotations

import random
from datetime import date, datetime, timedelta
from pathlib import Path

from attendance import AttendanceService, WEEKDAYS
from db import Database
from settings import SettingsManager


def seed_demo_data(base_dir: Path | None = None) -> None:
    root = base_dir or Path(__file__).resolve().parent
    db = Database(root / "attendance.db")
    settings = SettingsManager(db)
    svc = AttendanceService(db, settings)

    if svc.list_employees(active_only=False):
        print("Database already has employees; skipping seed to avoid overwriting real data.")
        return

    today = date.today()
    prev_month_end = today.replace(day=1) - timedelta(days=1)
    year, month = prev_month_end.year, prev_month_end.month
    first_day = date(year, month, 1)

    sample_staff = [
        ("Dr. Priya Deshmukh", "Both", "Sunday", "9820111001"),
        ("Asha Kulkarni", "Morning", "Wednesday", "9820111002"),
        ("Rohan Patil", "Both", "Tuesday", "9820111003"),
        ("Sneha Nair", "Evening", "Thursday", "9820111004"),
        ("Vikram Joshi", "Morning", "Friday", "9820111005"),
        ("Pooja Sawant", "Both", "Monday", "9820111006"),
        ("Amit Verma", "Evening", "Saturday", "9820111007"),
        ("Meena Iyer", "Morning", "Sunday", "9820111008"),
    ]

    emp_ids = []
    for name, shifts, off_day, phone in sample_staff:
        eid = svc.add_employee(
            name=name,
            joining_date=(first_day - timedelta(days=30)).isoformat(),
            assigned_shifts=shifts,
            weekly_off=off_day,
            phone=phone,
            consent_given=True,
            consent_date=(first_day - timedelta(days=30)).isoformat(),
        )
        emp_ids.append((eid, shifts, off_day))

    rng = random.Random(42)
    cur = first_day
    while cur <= prev_month_end:
        wd = WEEKDAYS[cur.weekday()]
        for eid, shifts, off_day in emp_ids:
            if wd == off_day:
                continue
            roll = rng.random()
            if roll < 0.07:
                svc.add_leave_range(eid, cur.isoformat(), cur.isoformat(), rng.choice(["Casual", "Sick"]), "Demo leave")
                continue
            if roll < 0.10:
                # Unmarked absence
                continue

            if shifts in ("Morning", "Both"):
                late_offset = rng.choice([0, 0, 0, 5, 14, 22])
                t_in = datetime(cur.year, cur.month, cur.day, 10, 0, 0) + timedelta(minutes=late_offset)
                svc.record_face_punch(eid, "", 0.62, now_dt=t_in, now_monotonic=rng.uniform(1, 1e6))
                if rng.random() > 0.04:
                    t_out = datetime(cur.year, cur.month, cur.day, 13, 2, 0)
                    svc.record_face_punch(eid, "", 0.61, now_dt=t_out, now_monotonic=rng.uniform(1, 1e6))

            if shifts in ("Evening", "Both"):
                late_offset = rng.choice([0, 0, 0, 4, 18])
                t_in = datetime(cur.year, cur.month, cur.day, 18, 0, 0) + timedelta(minutes=late_offset)
                svc.record_face_punch(eid, "", 0.60, now_dt=t_in, now_monotonic=rng.uniform(1, 1e6))
                t_out = datetime(cur.year, cur.month, cur.day, 21, 30, 0)
                svc.record_face_punch(eid, "", 0.59, now_dt=t_out, now_monotonic=rng.uniform(1, 1e6))
        cur += timedelta(days=1)

    print(f"Seeded {len(emp_ids)} employees and attendance for {year}-{month:02d}.")


if __name__ == "__main__":
    seed_demo_data()
