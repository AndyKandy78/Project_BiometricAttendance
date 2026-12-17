"""Unit tests for database, settings, attendance logic, reporting, and face pipeline."""

from __future__ import annotations

import os
import time
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pytest

from attendance import AttendanceService
from db import Database, is_system_clock_suspicious
from face import (
    ConsensusTracker,
    DetectedFace,
    FaceEngine,
    FaceGallery,
    LivenessChallenge,
    ModelsMissingError,
    cosine_similarity,
)
from settings import LockoutState, SettingsManager, hash_password, verify_password


@pytest.fixture()
def app_ctx(tmp_path: Path):
    db = Database(tmp_path / "test_attendance.db")
    settings = SettingsManager(db)
    svc = AttendanceService(db, settings)
    return tmp_path, db, settings, svc


def test_password_hashing_and_lockout():
    h = hash_password("Clinic@2026")
    assert ":" in h
    assert verify_password("Clinic@2026", h)
    assert not verify_password("wrong", h)

    lock = LockoutState()
    t0 = 1000.0
    for i in range(4):
        locked, rem = lock.record_failure(now=t0 + i)
        assert not locked
    locked, rem = lock.record_failure(now=t0 + 5)
    assert locked
    assert rem == 60
    is_l, rem2 = lock.is_locked(now=t0 + 20)
    assert is_l
    assert rem2 == 45
    is_l3, _ = lock.is_locked(now=t0 + 66)
    assert not is_l3


def test_shift_selection_and_late_grace(app_ctx):
    _, _, _, svc = app_ctx
    # Cutoff default 15:30
    assert svc.choose_shift_for_time("Both", datetime(2026, 5, 10, 10, 5)) == "Morning"
    assert svc.choose_shift_for_time("Both", datetime(2026, 5, 10, 16, 0)) == "Evening"
    # Employee assigned only Evening, arriving at 14:00 -> Evening
    assert svc.choose_shift_for_time("Evening", datetime(2026, 5, 10, 14, 0)) == "Evening"
    # Employee assigned only Morning, arriving at 16:00 -> Morning
    assert svc.choose_shift_for_time("Morning", datetime(2026, 5, 10, 16, 0)) == "Morning"

    # Morning start 10:00, grace 10 min
    assert svc.compute_late_minutes("Morning", datetime(2026, 5, 10, 10, 0, 0)) == 0
    assert svc.compute_late_minutes("Morning", datetime(2026, 5, 10, 10, 10, 0)) == 0
    # 10:10:01 is past grace -> 11 minutes after 10:00
    assert svc.compute_late_minutes("Morning", datetime(2026, 5, 10, 10, 10, 1)) == 11
    assert svc.compute_late_minutes("Morning", datetime(2026, 5, 10, 10, 25, 0)) == 25

    # Early leaving: Morning end 13:00, tolerance 10 min
    assert svc.compute_early_minutes("Morning", datetime(2026, 5, 10, 12, 55, 0)) == 0
    assert svc.compute_early_minutes("Morning", datetime(2026, 5, 10, 12, 40, 0)) == 20


def test_punch_toggle_cooldown_and_duplicate_prevention(app_ctx):
    _, _, _, svc = app_ctx
    eid = svc.add_employee("Asha Sharma", "2026-01-01", "Morning", "Sunday", consent_given=True)

    # Check in at 10:05 (on time)
    r1 = svc.record_face_punch(
        eid, "p1.jpg", 0.65,
        now_dt=datetime(2026, 5, 10, 10, 5, 0),
        now_monotonic=100.0,
    )
    assert r1.success
    assert r1.action == "CHECK IN"
    assert r1.status_color == "green"
    assert r1.late_min == 0

    # Immediate repeat within 60s -> cooldown
    r_cd = svc.record_face_punch(
        eid, "p2.jpg", 0.66,
        now_dt=datetime(2026, 5, 10, 10, 5, 30),
        now_monotonic=130.0,
    )
    assert not r_cd.success
    assert r_cd.action == "COOLDOWN"

    # After cooldown (65s later) -> CHECK OUT
    r2 = svc.record_face_punch(
        eid, "p3.jpg", 0.67,
        now_dt=datetime(2026, 5, 10, 13, 2, 0),
        now_monotonic=200.0,
    )
    assert r2.success
    assert r2.action == "CHECK OUT"

    # Another punch same shift same day -> blocked
    r3 = svc.record_face_punch(
        eid, "p4.jpg", 0.67,
        now_dt=datetime(2026, 5, 10, 13, 10, 0),
        now_monotonic=300.0,
    )
    assert not r3.success
    assert r3.action == "ERROR"


def test_monthly_report_and_exports(app_ctx):
    tmp_path, db, _, svc = app_ctx
    # Leap year Feb 2024 (29 days), employee joined Feb 10, weekly off Sunday
    eid = svc.add_employee("Rohan Patel", "2024-02-10", "Morning", "Sunday", consent_given=True)
    # Present on Feb 10 (Sat, late 15m), Feb 12 (Mon, on time), Feb 13 (Tue, on leave BUT punched -> punch wins!)
    svc.record_face_punch(eid, "a.jpg", 0.6, datetime(2024, 2, 10, 10, 15, 0), now_monotonic=10.0)
    svc.record_face_punch(eid, "b.jpg", 0.6, datetime(2024, 2, 10, 13, 0, 0), now_monotonic=100.0)

    svc.record_face_punch(eid, "c.jpg", 0.6, datetime(2024, 2, 12, 9, 55, 0), now_monotonic=200.0)
    svc.record_face_punch(eid, "d.jpg", 0.6, datetime(2024, 2, 12, 13, 0, 0), now_monotonic=300.0)

    svc.add_leave_range(eid, "2024-02-13", "2024-02-14", "Sick", "Fever")
    # Punches on Feb 13 despite leave
    svc.record_face_punch(eid, "e.jpg", 0.6, datetime(2024, 2, 13, 10, 0, 0), now_monotonic=400.0)
    svc.record_face_punch(eid, "f.jpg", 0.6, datetime(2024, 2, 13, 13, 0, 0), now_monotonic=500.0)

    # Evaluate as of Feb 16, 2024 (today=2024-02-16):
    # Days >= Feb 10 and < Feb 16: Feb 10, 11(Sun-off), 12, 13, 14(Sick), 15(Absent)
    # Present: 3 (Feb 10, 12, 13)
    # Late: 1 (Feb 10)
    # Marked leaves: 1 (Feb 14 Sick; Feb 13 overridden by punch)
    # Unmarked absences: 1 (Feb 15)
    # Total leaves: 2
    report = svc.get_monthly_report(2024, 2, today=date(2024, 2, 16))
    assert len(report) == 1
    s = report[0]
    assert s.present_days == 3
    assert s.late_entries == 1
    assert s.leaves_by_type["Sick"] == 1
    assert s.marked_leaves == 1
    assert s.unmarked_absences == 1
    assert s.total_leaves == 2
    assert s.total_hours > 8.5

    csv_file = svc.export_monthly_csv(2024, 2, tmp_path / "rep.csv", today=date(2024, 2, 16))
    raw_bytes = csv_file.read_bytes()
    assert raw_bytes.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM for Excel

    xlsx_file = svc.export_monthly_excel(2024, 2, tmp_path / "rep.xlsx", today=date(2024, 2, 16))
    assert xlsx_file.exists()
    assert xlsx_file.stat().st_size > 1000


def test_backup_rotation_and_clock_sanity(app_ctx):
    tmp_path, db, _, svc = app_ctx
    eid = svc.add_employee("Meera Nair", "2026-05-01", "Both", "", consent_given=True)
    svc.record_face_punch(eid, "x.jpg", 0.5, datetime(2026, 5, 20, 10, 0, 0), now_monotonic=10.0)

    suspicious, latest = is_system_clock_suspicious(db, today=date(2026, 5, 19))
    assert suspicious
    assert latest == "2026-05-20"

    bdir = tmp_path / "backups"
    for _ in range(5):
        db.backup_to(bdir, keep_last=3)
        time.sleep(0.02)
    assert len(list(bdir.glob("attendance_*.db"))) == 3


def test_face_pipeline_matching_consensus_and_liveness(app_ctx):
    _, db, _, svc = app_ctx
    # 1. Model loading check
    models_dir = Path(__file__).resolve().parent.parent / "models"
    if (models_dir / "face_detection_yunet_2023mar.onnx").exists():
        engine = FaceEngine(models_dir)
        blank = np.zeros((480, 640, 3), dtype=np.uint8)
        assert engine.detect_faces(blank) == []
    else:
        with pytest.raises(ModelsMissingError):
            FaceEngine(models_dir)

    # 2. Cosine similarity & Gallery margin check
    e1 = svc.add_employee("Emp One", "2026-01-01", "Both", "", consent_given=True)
    e2 = svc.add_employee("Emp Two", "2026-01-01", "Both", "", consent_given=True)

    v1 = np.zeros(128, dtype=np.float32)
    v1[0] = 1.0
    v2 = np.zeros(128, dtype=np.float32)
    v2[1] = 1.0
    db.execute(
        "INSERT INTO face_embeddings(emp_id, embedding, is_average, thumb_path, created_at) VALUES (?, ?, 1, '', '2026-01-01 00:00:00')",
        (e1, v1.tobytes()),
    )
    db.execute(
        "INSERT INTO face_embeddings(emp_id, embedding, is_average, thumb_path, created_at) VALUES (?, ?, 1, '', '2026-01-01 00:00:00')",
        (e2, v2.tobytes()),
    )
    gallery = FaceGallery(db)
    assert cosine_similarity(v1, v1) == pytest.approx(1.0)
    m = gallery.match(v1, threshold=0.363, margin=0.05)
    assert m is not None and m.passed and m.emp_id == e1

    # Ambiguous vector equally close to v1 and v2
    amb = (v1 + v2) / np.linalg.norm(v1 + v2)
    m_amb = gallery.match(amb, threshold=0.363, margin=0.05)
    assert m_amb is not None and not m_amb.passed and m_amb.reason == "ambiguous_margin"

    # 3. Consensus tracker (5 consecutive frames)
    ct = ConsensusTracker(required_frames=5, window_seconds=1.5)
    for i in range(4):
        ok, _, _ = ct.update(e1, 0.7, now=10.0 + i * 0.1)
        assert not ok
    ok, matched, _ = ct.update(e1, 0.7, now=10.4)
    assert ok and matched == e1

    # 4. Liveness challenge: static photo (zero motion) must NOT pass; head turn with motion passes
    def make_face(nose_x: float, jitter: float = 0.0) -> DetectedFace:
        return DetectedFace(
            bbox=(100, 100, 160, 160),
            right_eye=(140.0 + jitter, 150.0),
            left_eye=(220.0 + jitter, 150.0),
            nose=(nose_x, 180.0 + jitter),
            mouth_right=(150.0, 210.0),
            mouth_left=(210.0, 210.0),
            score=0.95,
            raw_row=np.zeros(15, dtype=np.float32),
        )

    static_challenge = LivenessChallenge("LEFT", baseline_yaw=0.0, timeout_seconds=5.0)
    # Identical landmarks -> cumulative_motion == 0 -> stays PENDING even if nose shifted
    assert static_challenge.update(make_face(180.0), now=static_challenge.started_at + 0.1) == "PENDING"
    assert static_challenge.update(make_face(180.0), now=static_challenge.started_at + 0.2) == "PENDING"

    live_challenge = LivenessChallenge("LEFT", baseline_yaw=0.0, timeout_seconds=5.0)
    assert live_challenge.update(make_face(180.0, 0.0), now=live_challenge.started_at + 0.1) == "PENDING"
    assert live_challenge.update(make_face(172.0, 1.5), now=live_challenge.started_at + 0.2) == "PENDING"
    assert live_challenge.update(make_face(160.0, 2.0), now=live_challenge.started_at + 0.3) == "PASSED"


def test_clock_rollback_detection_blocks_and_flags(app_ctx):
    _, db, _, svc = app_ctx
    eid = svc.add_employee("Kiran Rao", "2026-01-01", "Both", "", consent_given=True)

    # Heartbeat at 10:30:00 sets watermark
    assert svc.record_clock_heartbeat(datetime(2026, 6, 15, 10, 30, 0))
    assert svc.get_clock_watermark() == "2026-06-15 10:30:00"

    # Minor 30s drift (within 60s tolerance) is still allowed
    rolled, _ = svc.check_clock_rollback(datetime(2026, 6, 15, 10, 29, 30))
    assert not rolled

    # Same-day rollback > 60s (e.g. 10:30 -> 09:55 to fake on-time arrival) is blocked & flagged
    fake_time = datetime(2026, 6, 15, 9, 55, 0)
    assert not svc.record_clock_heartbeat(fake_time)
    decision = svc.decide_punch_action(eid, now_dt=fake_time)
    assert decision.action == "BLOCKED"
    assert decision.clock_rollback

    res = svc.record_face_punch(eid, "tamper.jpg", 0.72, now_dt=fake_time, now_monotonic=50.0)
    assert not res.success
    assert res.action == "BLOCKED"
    assert res.status_color == "red"

    flagged = db.query_all("SELECT * FROM flagged_attempts WHERE reason = 'clock_rollback'")
    assert len(flagged) == 1
    assert flagged[0]["best_emp_id"] == eid

    # Previous-day rollback is also blocked
    prev_day = datetime(2026, 6, 14, 10, 0, 0)
    assert svc.decide_punch_action(eid, now_dt=prev_day).clock_rollback

    # Admin resets watermark after fixing clock -> punching works again
    svc.reset_clock_watermark("Fixed wrong future clock", now_dt=datetime(2026, 6, 15, 10, 35, 0))
    ok_res = svc.record_face_punch(eid, "ok.jpg", 0.75, now_dt=datetime(2026, 6, 15, 10, 36, 0), now_monotonic=200.0)
    assert ok_res.success
    assert ok_res.action == "CHECK IN"
    assert ok_res.late_min == 36


def test_monthly_email_report_trigger_and_attachment(app_ctx, monkeypatch):
    tmp_path, _, settings, svc = app_ctx
    svc.add_employee("Priya Verma", "2026-01-01", "Both", "", consent_given=True)

    # Disabled by default -> does not send
    sent_calls = []
    assert not svc.send_pending_monthly_email(
        tmp_path,
        today=date(2026, 7, 1),
        send_fn=lambda *a: sent_calls.append(a),
    )
    assert sent_calls == []

    # Enable & configure SMTP settings
    settings.set("email_reports_enabled", True)
    settings.set("smtp_user", "clinic@gmail.com")
    settings.set("smtp_password", "abcd efgh ijkl mnop")
    settings.set("admin_email", "admin@clinic.com")

    # Mock smtplib.SMTP so we verify full emailer.send_monthly_report_email end-to-end
    captured_msgs = []

    class DummySMTP:
        def __init__(self, host, port, timeout=15):
            self.host = host
            self.port = port

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def ehlo(self):
            pass

        def starttls(self, context=None):
            pass

        def login(self, user, password):
            assert user == "clinic@gmail.com"

        def send_message(self, msg):
            captured_msgs.append(msg)

    import emailer
    monkeypatch.setattr(emailer.smtplib, "SMTP", DummySMTP)

    # Run on July 1 -> generates & emails June 2026 report
    assert svc.send_pending_monthly_email(tmp_path, today=date(2026, 7, 1))
    assert len(captured_msgs) == 1
    msg = captured_msgs[0]
    assert "June 2026" in msg["Subject"]
    assert msg["To"] == "admin@clinic.com"
    attachments = list(msg.iter_attachments())
    assert len(attachments) == 1
    assert attachments[0].get_filename() == "attendance_2026-06.xlsx"

    # Running again in July does NOT duplicate the email
    assert not svc.send_pending_monthly_email(tmp_path, today=date(2026, 7, 2))
    assert len(captured_msgs) == 1


def test_individual_employee_monthly_email_reports(app_ctx, monkeypatch):
    tmp_path, _, settings, svc = app_ctx
    e1 = svc.add_employee("Priya Verma", "2026-01-01", "Both", "", consent_given=True, email="priya@clinic.com")
    svc.add_employee("No Email Staff", "2026-01-01", "Both", "", consent_given=True, email="")
    svc.record_face_punch(e1, "p.jpg", 0.7, datetime(2026, 6, 10, 10, 0, 0), now_monotonic=10.0)

    settings.set("email_employee_reports_enabled", True)
    settings.set("smtp_user", "clinic@gmail.com")
    settings.set("smtp_password", "abcd efgh ijkl mnop")

    captured_msgs = []

    class DummySMTP:
        def __init__(self, host, port, timeout=15):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def ehlo(self):
            pass

        def starttls(self, context=None):
            pass

        def login(self, user, password):
            pass

        def send_message(self, msg):
            captured_msgs.append(msg)

    import emailer
    monkeypatch.setattr(emailer.smtplib, "SMTP", DummySMTP)

    assert svc.send_pending_monthly_email(tmp_path, today=date(2026, 7, 1))
    assert len(captured_msgs) == 1
    msg = captured_msgs[0]
    assert msg["To"] == "priya@clinic.com"
    assert "Priya Verma" in msg.get_body(preferencelist=("plain",)).get_content()
    attachments = list(msg.iter_attachments())
    assert len(attachments) == 1
    assert attachments[0].get_filename() == "attendance_Priya_Verma_2026-06.xlsx"

    # Second run in same month does not resend
    assert not svc.send_pending_monthly_email(tmp_path, today=date(2026, 7, 2))
    assert len(captured_msgs) == 1



