"""Password-protected Admin area (Tkinter/ttk) for staff, enrolment, review, reports, and settings."""

from __future__ import annotations

import calendar
import logging
import tkinter as tk
from datetime import date, datetime
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageTk

from attendance import LEAVE_TYPES, WEEKDAYS, AttendanceService
from camera import CameraWorker
from db import Database, is_system_clock_suspicious
from emailer import send_test_email
from face import FaceEngine, FaceGallery, save_enrolment_data
from settings import LockoutState, SettingsManager

logger = logging.getLogger(__name__)


def prompt_admin_login(
    parent: tk.Tk,
    settings: SettingsManager,
    lockout: LockoutState,
) -> bool:
    """Handle first-run password creation or password login with 60s lockout."""
    if not settings.is_admin_password_set():
        dlg = _SetPasswordDialog(parent, settings, first_run=True)
        parent.wait_window(dlg)
        return dlg.success

    locked, rem = lockout.is_locked()
    if locked:
        messagebox.showwarning(
            "Admin Locked",
            f"Too many wrong password attempts. Please wait {rem} seconds.",
            parent=parent,
        )
        return False

    dlg = _LoginDialog(parent, settings, lockout)
    parent.wait_window(dlg)
    return dlg.success


class _SetPasswordDialog(tk.Toplevel):
    def __init__(self, parent: tk.Misc, settings: SettingsManager, first_run: bool = False) -> None:
        super().__init__(parent)
        self.settings = settings
        self.success = False
        self.title("Set Admin Password" if first_run else "Change Admin Password")
        self.geometry("380x240")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        msg = (
            "First-run setup: create an Admin password.\n(There is no default password.)"
            if first_run
            else "Enter a new Admin password (min 6 characters)."
        )
        tk.Label(self, text=msg, font=("Segoe UI", 10), justify=tk.LEFT).pack(
            anchor="w", padx=16, pady=(14, 8)
        )
        tk.Label(self, text="New Password:").pack(anchor="w", padx=16)
        self.e1 = tk.Entry(self, show="*", width=34)
        self.e1.pack(padx=16, pady=4)
        self.e1.focus_set()

        tk.Label(self, text="Confirm Password:").pack(anchor="w", padx=16)
        self.e2 = tk.Entry(self, show="*", width=34)
        self.e2.pack(padx=16, pady=4)

        btn_f = tk.Frame(self)
        btn_f.pack(pady=14)
        tk.Button(btn_f, text="Save Password", width=14, command=self._save).pack(side=tk.LEFT, padx=6)
        tk.Button(btn_f, text="Cancel", width=10, command=self.destroy).pack(side=tk.LEFT, padx=6)
        self.bind("<Return>", lambda _e: self._save())

    def _save(self) -> None:
        p1 = self.e1.get()
        p2 = self.e2.get()
        if len(p1) < 6:
            messagebox.showwarning("Invalid", "Password must be at least 6 characters.", parent=self)
            return
        if p1 != p2:
            messagebox.showwarning("Mismatch", "Passwords do not match.", parent=self)
            return
        self.settings.set_admin_password(p1)
        self.success = True
        self.destroy()


class _LoginDialog(tk.Toplevel):
    def __init__(self, parent: tk.Misc, settings: SettingsManager, lockout: LockoutState) -> None:
        super().__init__(parent)
        self.settings = settings
        self.lockout = lockout
        self.success = False
        self.title("Admin Login")
        self.geometry("340x170")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        tk.Label(self, text="Enter Admin Password:", font=("Segoe UI", 11)).pack(
            anchor="w", padx=16, pady=(16, 6)
        )
        self.entry = tk.Entry(self, show="*", width=32, font=("Segoe UI", 11))
        self.entry.pack(padx=16, pady=4)
        self.entry.focus_set()

        self.lbl_err = tk.Label(self, text="", fg="#B91C1C", font=("Segoe UI", 9))
        self.lbl_err.pack(anchor="w", padx=16)

        btn_f = tk.Frame(self)
        btn_f.pack(pady=10)
        tk.Button(btn_f, text="Unlock", width=12, command=self._try_login).pack(side=tk.LEFT, padx=6)
        tk.Button(btn_f, text="Cancel", width=10, command=self.destroy).pack(side=tk.LEFT, padx=6)
        self.bind("<Return>", lambda _e: self._try_login())

    def _try_login(self) -> None:
        locked, rem = self.lockout.is_locked()
        if locked:
            self.lbl_err.config(text=f"Locked out. Wait {rem}s.")
            return
        if self.settings.check_admin_password(self.entry.get()):
            self.lockout.record_success()
            self.success = True
            self.destroy()
        else:
            now_locked, sec = self.lockout.record_failure()
            if now_locked:
                messagebox.showerror(
                    "Locked Out",
                    f"5 wrong attempts. Admin is locked for {sec} seconds.",
                    parent=self,
                )
                self.destroy()
            else:
                self.lbl_err.config(
                    text=f"Incorrect password ({self.lockout.failed_attempts}/5 attempts)."
                )
                self.entry.delete(0, tk.END)


class AdminWindow(tk.Toplevel):
    """Main Admin console with tabs for all management workflows."""

    def __init__(
        self,
        parent: tk.Tk,
        base_dir: Path,
        db: Database,
        settings: SettingsManager,
        attendance_svc: AttendanceService,
        face_engine: FaceEngine,
        gallery: FaceGallery,
        camera: CameraWorker,
    ) -> None:
        super().__init__(parent)
        self.base_dir = base_dir
        self.db = db
        self.settings = settings
        self.svc = attendance_svc
        self.face_engine = face_engine
        self.gallery = gallery
        self.camera = camera

        self.title("Admin Console — Utsav Eye Clinic")
        self.geometry("1160x720")
        self.minsize(980, 620)
        self.transient(parent)
        self.grab_set()

        # Clock sanity warning
        suspicious_date, latest_date = is_system_clock_suspicious(self.db)
        rolled_back, wm = self.svc.check_clock_rollback()
        if suspicious_date or rolled_back:
            ref_txt = wm if rolled_back else latest_date
            self._clock_warn_bar = tk.Frame(self, bg="#FEE2E2")
            self._clock_warn_bar.pack(fill=tk.X)
            tk.Label(
                self._clock_warn_bar,
                text=(
                    f"WARNING: PC system clock ({datetime.now().strftime('%Y-%m-%d %H:%M:%S')}) is earlier than "
                    f"the latest recorded time ({ref_txt}). Check Windows clock!"
                ),
                bg="#FEE2E2",
                fg="#991B1B",
                font=("Segoe UI", 10, "bold"),
                pady=6,
            ).pack(side=tk.LEFT, padx=10)
            tk.Button(
                self._clock_warn_bar,
                text="Reset Clock Check",
                bg="#991B1B",
                fg="white",
                relief=tk.FLAT,
                padx=10,
                command=self._reset_clock_check,
            ).pack(side=tk.RIGHT, padx=10, pady=4)

        self.nb = ttk.Notebook(self)
        self.nb.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        self.tab_emp = ttk.Frame(self.nb)
        self.tab_manual = ttk.Frame(self.nb)
        self.tab_flagged = ttk.Frame(self.nb)
        self.tab_photos = ttk.Frame(self.nb)
        self.tab_leaves = ttk.Frame(self.nb)
        self.tab_reports = ttk.Frame(self.nb)
        self.tab_settings = ttk.Frame(self.nb)

        self.nb.add(self.tab_emp, text="Staff & Enrolment")
        self.nb.add(self.tab_manual, text="Manual Punch & Audit")
        self.nb.add(self.tab_flagged, text="Flagged Attempts")
        self.nb.add(self.tab_photos, text="Punch Photo Review")
        self.nb.add(self.tab_leaves, text="Leaves")
        self.nb.add(self.tab_reports, text="Monthly Report")
        self.nb.add(self.tab_settings, text="Settings & Backup")

        self._build_employees_tab()
        self._build_manual_tab()
        self._build_flagged_tab()
        self._build_photos_tab()
        self._build_leaves_tab()
        self._build_reports_tab()
        self._build_settings_tab()

    # ------------------------------------------------------------------
    # Tab 1: Staff & Enrolment
    # ------------------------------------------------------------------

    def _build_employees_tab(self) -> None:
        top = tk.Frame(self.tab_emp)
        top.pack(fill=tk.X, padx=10, pady=8)

        tk.Button(top, text="+ Add Staff", command=self._add_employee_dlg).pack(side=tk.LEFT, padx=4)
        tk.Button(top, text="Edit Selected", command=self._edit_employee_dlg).pack(side=tk.LEFT, padx=4)
        tk.Button(top, text="Toggle Active", command=self._toggle_employee_active).pack(side=tk.LEFT, padx=4)
        tk.Button(top, text="Enrol Face (Webcam)", bg="#1D4ED8", fg="white", command=self._enrol_selected).pack(side=tk.LEFT, padx=10)
        tk.Button(top, text="Delete Biometric Data", fg="#B91C1C", command=self._delete_biometrics).pack(side=tk.RIGHT, padx=4)

        cols = ("id", "code", "name", "phone", "email", "joined", "shifts", "off", "consent", "enrolled", "active")
        self.emp_tree = ttk.Treeview(self.tab_emp, columns=cols, show="headings")
        headers = {
            "id": ("ID", 40),
            "code": ("Code", 75),
            "name": ("Name", 150),
            "phone": ("Phone", 95),
            "email": ("Email", 145),
            "joined": ("Joined", 85),
            "shifts": ("Shifts", 70),
            "off": ("Weekly Off", 85),
            "consent": ("Consent", 100),
            "enrolled": ("Face Frames", 80),
            "active": ("Status", 70),
        }
        for c, (txt, w) in headers.items():
            self.emp_tree.heading(c, text=txt)
            self.emp_tree.column(c, width=w, anchor="center" if c != "name" else "w")
        self.emp_tree.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 10))
        self._refresh_employees()

    def _refresh_employees(self) -> None:
        for i in self.emp_tree.get_children():
            self.emp_tree.delete(i)
        emps = self.svc.list_employees(active_only=False)
        counts = {
            r["emp_id"]: r["cnt"]
            for r in self.db.query_all(
                "SELECT emp_id, COUNT(*) AS cnt FROM face_embeddings WHERE is_average = 0 GROUP BY emp_id"
            )
        }
        for e in emps:
            c_txt = f"Yes ({e['consent_date']})" if e["consent_given"] else "No"
            self.emp_tree.insert(
                "",
                tk.END,
                values=(
                    e["id"],
                    e["emp_code"] or "",
                    e["name"],
                    e["phone"] or "",
                    e.get("email") or "",
                    e["joining_date"],
                    e["assigned_shifts"],
                    e["weekly_off"] or "None",
                    c_txt,
                    counts.get(e["id"], 0),
                    "Active" if e["active"] else "Inactive",
                ),
            )
        self._refresh_employee_combos()

    def _selected_emp_id(self) -> int | None:
        sel = self.emp_tree.selection()
        if not sel:
            messagebox.showinfo("Select Staff", "Please select an employee first.", parent=self)
            return None
        return int(self.emp_tree.item(sel[0], "values")[0])

    def _add_employee_dlg(self) -> None:
        dlg = _EmployeeFormDialog(self, self.svc)
        self.wait_window(dlg)
        if dlg.saved:
            self._refresh_employees()

    def _edit_employee_dlg(self) -> None:
        eid = self._selected_emp_id()
        if eid is None:
            return
        emp = self.svc.get_employee(eid)
        if not emp:
            return
        dlg = _EmployeeFormDialog(self, self.svc, emp=emp)
        self.wait_window(dlg)
        if dlg.saved:
            self._refresh_employees()

    def _toggle_employee_active(self) -> None:
        eid = self._selected_emp_id()
        if eid is None:
            return
        emp = self.svc.get_employee(eid)
        if not emp:
            return
        new_state = not bool(emp["active"])
        reason = simpledialog.askstring(
            "Reason",
            f"Reason to {'reactivate' if new_state else 'deactivate'} {emp['name']}:",
            parent=self,
        )
        if not reason:
            return
        self.svc.set_employee_active(eid, new_state, reason=reason)
        self._refresh_employees()

    def _delete_biometrics(self) -> None:
        eid = self._selected_emp_id()
        if eid is None:
            return
        emp = self.svc.get_employee(eid)
        if not emp:
            return
        if not messagebox.askyesno(
            "Confirm Biometric Deletion",
            f"Delete all stored face embeddings and enrolment photos for {emp['name']}?\n"
            "Attendance history will be preserved.",
            parent=self,
        ):
            return
        cnt = self.svc.delete_biometric_data(eid)
        self.gallery.reload()
        self._refresh_employees()
        messagebox.showinfo("Deleted", f"Removed {cnt} biometric records.", parent=self)

    def _enrol_selected(self) -> None:
        eid = self._selected_emp_id()
        if eid is None:
            return
        emp = self.svc.get_employee(eid)
        if not emp:
            return
        if not emp["consent_given"]:
            messagebox.showwarning(
                "Consent Required",
                "Cannot enrol face: employee consent has not been recorded.\n"
                "Edit the employee and tick 'Consent recorded' first.",
                parent=self,
            )
            return
        dlg = _EnrolmentWizard(self, self.base_dir, self.db, self.face_engine, self.camera, emp)
        self.wait_window(dlg)
        if dlg.saved:
            self.gallery.reload()
            self._refresh_employees()

    # ------------------------------------------------------------------
    # Tab 2: Manual Punch & Audit
    # ------------------------------------------------------------------

    def _build_manual_tab(self) -> None:
        form = ttk.LabelFrame(self.tab_manual, text="Add / Correct Attendance Punch")
        form.pack(fill=tk.X, padx=10, pady=8)

        tk.Label(form, text="Staff:").grid(row=0, column=0, padx=6, pady=6, sticky="e")
        self.man_emp_var = tk.StringVar()
        self.man_emp_cb = ttk.Combobox(form, textvariable=self.man_emp_var, state="readonly", width=24)
        self.man_emp_cb.grid(row=0, column=1, padx=6, pady=6)

        tk.Label(form, text="Date (YYYY-MM-DD):").grid(row=0, column=2, padx=6, pady=6, sticky="e")
        self.man_date_e = tk.Entry(form, width=12)
        self.man_date_e.insert(0, date.today().isoformat())
        self.man_date_e.grid(row=0, column=3, padx=6, pady=6)

        tk.Label(form, text="Shift:").grid(row=0, column=4, padx=6, pady=6, sticky="e")
        self.man_shift_cb = ttk.Combobox(form, values=["Morning", "Evening"], state="readonly", width=10)
        self.man_shift_cb.set("Morning")
        self.man_shift_cb.grid(row=0, column=5, padx=6, pady=6)

        tk.Label(form, text="Check-In (HH:MM:SS):").grid(row=1, column=0, padx=6, pady=6, sticky="e")
        self.man_in_e = tk.Entry(form, width=12)
        self.man_in_e.insert(0, "10:00:00")
        self.man_in_e.grid(row=1, column=1, padx=6, pady=6, sticky="w")

        tk.Label(form, text="Check-Out (HH:MM:SS):").grid(row=1, column=2, padx=6, pady=6, sticky="e")
        self.man_out_e = tk.Entry(form, width=12)
        self.man_out_e.insert(0, "13:00:00")
        self.man_out_e.grid(row=1, column=3, padx=6, pady=6, sticky="w")

        tk.Label(form, text="Reason (required):").grid(row=1, column=4, padx=6, pady=6, sticky="e")
        self.man_reason_e = tk.Entry(form, width=28)
        self.man_reason_e.grid(row=1, column=5, padx=6, pady=6)

        tk.Button(form, text="Save Manual Punch", bg="#1B365D", fg="white", command=self._save_manual_punch).grid(
            row=2, column=5, padx=6, pady=8, sticky="e"
        )

        # Audit log table
        audit_lbl = tk.Label(self.tab_manual, text="Audit Log (Recent Changes)", font=("Segoe UI", 11, "bold"))
        audit_lbl.pack(anchor="w", padx=10, pady=(6, 2))
        cols = ("ts", "actor", "action", "target", "old", "new", "reason")
        self.audit_tree = ttk.Treeview(self.tab_manual, columns=cols, show="headings")
        for c, w in [("ts", 140), ("actor", 70), ("action", 140), ("target", 110), ("old", 180), ("new", 180), ("reason", 220)]:
            self.audit_tree.heading(c, text=c.title())
            self.audit_tree.column(c, width=w)
        self.audit_tree.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 10))
        self._refresh_audit_log()

    def _save_manual_punch(self) -> None:
        eid = self._parse_combo_emp_id(self.man_emp_var.get())
        if eid is None:
            messagebox.showwarning("Select Staff", "Please select a staff member.", parent=self)
            return
        d_str = self.man_date_e.get().strip()
        shift = self.man_shift_cb.get().strip()
        c_in = self.man_in_e.get().strip() or None
        c_out = self.man_out_e.get().strip() or None
        reason = self.man_reason_e.get().strip()
        try:
            date.fromisoformat(d_str)
            if c_in:
                datetime.strptime(c_in, "%H:%M:%S")
            if c_out:
                datetime.strptime(c_out, "%H:%M:%S")
            self.svc.save_manual_attendance(eid, d_str, shift, c_in, c_out, reason)
        except Exception as exc:
            messagebox.showerror("Error", str(exc), parent=self)
            return
        self.man_reason_e.delete(0, tk.END)
        self._refresh_audit_log()
        messagebox.showinfo("Saved", "Manual attendance saved and logged.", parent=self)

    def _refresh_audit_log(self) -> None:
        for i in self.audit_tree.get_children():
            self.audit_tree.delete(i)
        rows = self.db.query_all("SELECT * FROM audit_log ORDER BY id DESC LIMIT 200")
        for r in rows:
            self.audit_tree.insert(
                "",
                tk.END,
                values=(
                    r["timestamp"],
                    r["actor"],
                    r["action"],
                    f"{r['target_table']}#{r['target_id']}",
                    r["old_value"],
                    r["new_value"],
                    r["reason"],
                ),
            )

    # ------------------------------------------------------------------
    # Tab 3: Flagged Attempts
    # ------------------------------------------------------------------

    def _build_flagged_tab(self) -> None:
        top = tk.Frame(self.tab_flagged)
        top.pack(fill=tk.X, padx=10, pady=8)
        self.flagged_only_unrev = tk.BooleanVar(value=True)
        tk.Checkbutton(
            top, text="Show unreviewed only", variable=self.flagged_only_unrev, command=self._refresh_flagged
        ).pack(side=tk.LEFT)
        tk.Button(top, text="Mark Reviewed", command=self._mark_flagged_reviewed).pack(side=tk.LEFT, padx=8)
        tk.Button(top, text="Assign & Create Manual Punch", command=self._assign_flagged_punch).pack(side=tk.LEFT, padx=4)

        body = tk.Frame(self.tab_flagged)
        body.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 10))
        cols = ("id", "ts", "reason", "best_emp", "score", "reviewed")
        self.flag_tree = ttk.Treeview(body, columns=cols, show="headings")
        for c, w in [("id", 50), ("ts", 150), ("reason", 130), ("best_emp", 150), ("score", 70), ("reviewed", 80)]:
            self.flag_tree.heading(c, text=c.title())
            self.flag_tree.column(c, width=w)
        self.flag_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.flag_tree.bind("<<TreeviewSelect>>", self._on_flagged_select)

        self.lbl_flag_preview = tk.Label(body, text="Select an attempt to view snapshot", width=45, bg="#0F172A", fg="white")
        self.lbl_flag_preview.pack(side=tk.RIGHT, fill=tk.BOTH, padx=(10, 0))
        self._flag_photo_ref: ImageTk.PhotoImage | None = None
        self._refresh_flagged()

    def _refresh_flagged(self) -> None:
        for i in self.flag_tree.get_children():
            self.flag_tree.delete(i)
        where = "WHERE f.reviewed = 0" if self.flagged_only_unrev.get() else ""
        rows = self.db.query_all(
            f"""
            SELECT f.*, e.name AS best_name
            FROM flagged_attempts f
            LEFT JOIN employees e ON e.id = f.best_emp_id
            {where}
            ORDER BY f.id DESC LIMIT 200
            """
        )
        for r in rows:
            self.flag_tree.insert(
                "",
                tk.END,
                values=(
                    r["id"],
                    r["timestamp"],
                    r["reason"],
                    r["best_name"] or "-",
                    f"{r['best_score']:.3f}" if r["best_score"] is not None else "-",
                    "Yes" if r["reviewed"] else "No",
                ),
            )

    def _on_flagged_select(self, _ev: Any) -> None:
        sel = self.flag_tree.selection()
        if not sel:
            return
        fid = int(self.flag_tree.item(sel[0], "values")[0])
        row = self.db.query_one("SELECT photo_path FROM flagged_attempts WHERE id = ?", (fid,))
        if row and row["photo_path"] and Path(row["photo_path"]).exists():
            img = Image.open(row["photo_path"])
            img.thumbnail((360, 320))
            self._flag_photo_ref = ImageTk.PhotoImage(img)
            self.lbl_flag_preview.config(image=self._flag_photo_ref, text="")
        else:
            self.lbl_flag_preview.config(image="", text="Snapshot file not found (may be purged)")

    def _mark_flagged_reviewed(self) -> None:
        sel = self.flag_tree.selection()
        if not sel:
            return
        fid = int(self.flag_tree.item(sel[0], "values")[0])
        self.db.execute("UPDATE flagged_attempts SET reviewed = 1 WHERE id = ?", (fid,))
        self._refresh_flagged()

    def _assign_flagged_punch(self) -> None:
        sel = self.flag_tree.selection()
        if not sel:
            return
        fid = int(self.flag_tree.item(sel[0], "values")[0])
        row = self.db.query_one("SELECT * FROM flagged_attempts WHERE id = ?", (fid,))
        if not row:
            return
        emps = self.svc.list_employees(active_only=True)
        if not emps:
            return
        names = [f"{e['id']}: {e['name']}" for e in emps]
        choice = simpledialog.askstring(
            "Assign Employee",
            "Enter Employee ID from list:\n" + "\n".join(names),
            parent=self,
        )
        if not choice:
            return
        try:
            eid = int(choice.split(":")[0].strip())
        except ValueError:
            messagebox.showerror("Invalid", "Invalid Employee ID.", parent=self)
            return
        ts_dt = datetime.strptime(row["timestamp"], "%Y-%m-%d %H:%M:%S")
        emp = self.svc.get_employee(eid)
        if not emp:
            return
        shift = self.svc.choose_shift_for_time(emp["assigned_shifts"], ts_dt)
        self.svc.save_manual_attendance(
            eid,
            ts_dt.strftime("%Y-%m-%d"),
            shift,
            ts_dt.strftime("%H:%M:%S"),
            None,
            reason=f"Assigned from flagged attempt #{fid}",
        )
        self.db.execute(
            "UPDATE flagged_attempts SET reviewed = 1, resolved_emp_id = ? WHERE id = ?",
            (eid, fid),
        )
        self._refresh_flagged()
        self._refresh_audit_log()
        messagebox.showinfo("Assigned", f"Created manual {shift} check-in for {emp['name']}.", parent=self)

    # ------------------------------------------------------------------
    # Tab 4: Punch Photo Review (Side-by-Side Proxy Check)
    # ------------------------------------------------------------------

    def _build_photos_tab(self) -> None:
        top = tk.Frame(self.tab_photos)
        top.pack(fill=tk.X, padx=10, pady=8)
        tk.Label(top, text="Date (YYYY-MM-DD):").pack(side=tk.LEFT)
        self.pr_date_e = tk.Entry(top, width=12)
        self.pr_date_e.insert(0, date.today().isoformat())
        self.pr_date_e.pack(side=tk.LEFT, padx=6)
        tk.Label(top, text="Staff:").pack(side=tk.LEFT)
        self.pr_emp_var = tk.StringVar(value="All")
        self.pr_emp_cb = ttk.Combobox(top, textvariable=self.pr_emp_var, state="readonly", width=22)
        self.pr_emp_cb.pack(side=tk.LEFT, padx=6)
        tk.Button(top, text="Load Punches", command=self._refresh_punch_review).pack(side=tk.LEFT, padx=6)

        body = tk.Frame(self.tab_photos)
        body.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 10))
        cols = ("id", "name", "date", "shift", "in", "out", "in_score", "out_score", "source")
        self.pr_tree = ttk.Treeview(body, columns=cols, show="headings")
        for c, w in [("id", 40), ("name", 130), ("date", 85), ("shift", 70), ("in", 70), ("out", 70), ("in_score", 60), ("out_score", 60), ("source", 60)]:
            self.pr_tree.heading(c, text=c.title())
            self.pr_tree.column(c, width=w)
        self.pr_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.pr_tree.bind("<<TreeviewSelect>>", self._on_pr_select)

        pics = tk.Frame(body)
        pics.pack(side=tk.RIGHT, fill=tk.BOTH, padx=(10, 0))
        tk.Label(pics, text="Enrolment Reference", font=("Segoe UI", 10, "bold")).pack()
        self.lbl_pr_enroll = tk.Label(pics, text="-", bg="#0F172A", fg="white", width=36, height=11)
        self.lbl_pr_enroll.pack(pady=(2, 8))
        tk.Label(pics, text="Punch Snapshot (In / Out)", font=("Segoe UI", 10, "bold")).pack()
        self.lbl_pr_punch = tk.Label(pics, text="-", bg="#0F172A", fg="white", width=36, height=11)
        self.lbl_pr_punch.pack(pady=2)
        self._pr_img1: ImageTk.PhotoImage | None = None
        self._pr_img2: ImageTk.PhotoImage | None = None

    def _refresh_punch_review(self) -> None:
        for i in self.pr_tree.get_children():
            self.pr_tree.delete(i)
        d_str = self.pr_date_e.get().strip()
        eid = self._parse_combo_emp_id(self.pr_emp_var.get())
        params: list[Any] = [d_str]
        emp_clause = ""
        if eid is not None:
            emp_clause = "AND a.emp_id = ?"
            params.append(eid)
        rows = self.db.query_all(
            f"""
            SELECT a.*, e.name
            FROM attendance a
            JOIN employees e ON e.id = a.emp_id
            WHERE a.date = ? {emp_clause}
            ORDER BY a.id DESC
            """,
            tuple(params),
        )
        for r in rows:
            self.pr_tree.insert(
                "",
                tk.END,
                values=(
                    r["id"],
                    r["name"],
                    r["date"],
                    r["shift"],
                    r["check_in"] or "-",
                    r["check_out"] or "-",
                    f"{r['in_score']:.2f}" if r["in_score"] is not None else "-",
                    f"{r['out_score']:.2f}" if r["out_score"] is not None else "-",
                    r["source"],
                ),
            )

    def _on_pr_select(self, _ev: Any) -> None:
        sel = self.pr_tree.selection()
        if not sel:
            return
        aid = int(self.pr_tree.item(sel[0], "values")[0])
        att = self.db.query_one("SELECT * FROM attendance WHERE id = ?", (aid,))
        if not att:
            return
        enr = self.db.query_one(
            "SELECT thumb_path FROM face_embeddings WHERE emp_id = ? AND thumb_path != '' LIMIT 1",
            (att["emp_id"],),
        )
        if enr and Path(enr["thumb_path"]).exists():
            im = Image.open(enr["thumb_path"])
            im.thumbnail((280, 200))
            self._pr_img1 = ImageTk.PhotoImage(im)
            self.lbl_pr_enroll.config(image=self._pr_img1, text="")
        else:
            self.lbl_pr_enroll.config(image="", text="No enrolment photo")

        p_path = att["in_photo"] or att["out_photo"]
        if p_path and Path(p_path).exists():
            im2 = Image.open(p_path)
            im2.thumbnail((280, 200))
            self._pr_img2 = ImageTk.PhotoImage(im2)
            self.lbl_pr_punch.config(image=self._pr_img2, text="")
        else:
            self.lbl_pr_punch.config(image="", text="No punch photo")

    # ------------------------------------------------------------------
    # Tab 5: Leaves
    # ------------------------------------------------------------------

    def _build_leaves_tab(self) -> None:
        form = ttk.LabelFrame(self.tab_leaves, text="Mark Leave (Single Day or Date Range)")
        form.pack(fill=tk.X, padx=10, pady=8)

        tk.Label(form, text="Staff:").grid(row=0, column=0, padx=6, pady=6)
        self.lv_emp_var = tk.StringVar()
        self.lv_emp_cb = ttk.Combobox(form, textvariable=self.lv_emp_var, state="readonly", width=22)
        self.lv_emp_cb.grid(row=0, column=1, padx=6, pady=6)

        tk.Label(form, text="From (YYYY-MM-DD):").grid(row=0, column=2, padx=6, pady=6)
        self.lv_start_e = tk.Entry(form, width=12)
        self.lv_start_e.insert(0, date.today().isoformat())
        self.lv_start_e.grid(row=0, column=3, padx=6, pady=6)

        tk.Label(form, text="To:").grid(row=0, column=4, padx=6, pady=6)
        self.lv_end_e = tk.Entry(form, width=12)
        self.lv_end_e.insert(0, date.today().isoformat())
        self.lv_end_e.grid(row=0, column=5, padx=6, pady=6)

        tk.Label(form, text="Type:").grid(row=1, column=0, padx=6, pady=6)
        self.lv_type_cb = ttk.Combobox(form, values=LEAVE_TYPES, state="readonly", width=12)
        self.lv_type_cb.set("Casual")
        self.lv_type_cb.grid(row=1, column=1, padx=6, pady=6, sticky="w")

        tk.Label(form, text="Note:").grid(row=1, column=2, padx=6, pady=6)
        self.lv_note_e = tk.Entry(form, width=28)
        self.lv_note_e.grid(row=1, column=3, columnspan=2, padx=6, pady=6, sticky="w")

        tk.Button(form, text="Mark Leave", bg="#1B365D", fg="white", command=self._add_leave).grid(
            row=1, column=5, padx=6, pady=6
        )

        btn_bar = tk.Frame(self.tab_leaves)
        btn_bar.pack(fill=tk.X, padx=10)
        tk.Button(btn_bar, text="Remove Selected Leave", fg="#B91C1C", command=self._remove_leave).pack(side=tk.RIGHT)

        cols = ("id", "name", "date", "type", "note")
        self.lv_tree = ttk.Treeview(self.tab_leaves, columns=cols, show="headings")
        for c, w in [("id", 50), ("name", 180), ("date", 110), ("type", 100), ("note", 300)]:
            self.lv_tree.heading(c, text=c.title())
            self.lv_tree.column(c, width=w)
        self.lv_tree.pack(fill=tk.BOTH, expand=True, padx=10, pady=(4, 10))
        self._refresh_leaves()

    def _refresh_leaves(self) -> None:
        for i in self.lv_tree.get_children():
            self.lv_tree.delete(i)
        for r in self.svc.list_leaves():
            self.lv_tree.insert("", tk.END, values=(r["id"], r["emp_name"], r["date"], r["leave_type"], r["note"]))

    def _add_leave(self) -> None:
        eid = self._parse_combo_emp_id(self.lv_emp_var.get())
        if eid is None:
            messagebox.showwarning("Select Staff", "Please select an employee.", parent=self)
            return
        try:
            cnt = self.svc.add_leave_range(
                eid,
                self.lv_start_e.get().strip(),
                self.lv_end_e.get().strip(),
                self.lv_type_cb.get(),
                self.lv_note_e.get(),
            )
        except Exception as exc:
            messagebox.showerror("Error", str(exc), parent=self)
            return
        self.lv_note_e.delete(0, tk.END)
        self._refresh_leaves()
        messagebox.showinfo("Saved", f"Marked {cnt} day(s) of leave.", parent=self)

    def _remove_leave(self) -> None:
        sel = self.lv_tree.selection()
        if not sel:
            return
        lid = int(self.lv_tree.item(sel[0], "values")[0])
        self.svc.remove_leave(lid)
        self._refresh_leaves()

    # ------------------------------------------------------------------
    # Tab 6: Monthly Report
    # ------------------------------------------------------------------

    def _build_reports_tab(self) -> None:
        top = tk.Frame(self.tab_reports)
        top.pack(fill=tk.X, padx=10, pady=8)

        today = date.today()
        tk.Label(top, text="Month:").pack(side=tk.LEFT)
        self.rep_month_cb = ttk.Combobox(
            top, values=[f"{m:02d} - {calendar.month_name[m]}" for m in range(1, 13)], state="readonly", width=16
        )
        self.rep_month_cb.current(today.month - 1)
        self.rep_month_cb.pack(side=tk.LEFT, padx=6)

        tk.Label(top, text="Year:").pack(side=tk.LEFT)
        self.rep_year_spin = tk.Spinbox(top, from_=2023, to=2035, width=6)
        self.rep_year_spin.delete(0, tk.END)
        self.rep_year_spin.insert(0, str(today.year))
        self.rep_year_spin.pack(side=tk.LEFT, padx=6)

        tk.Button(top, text="Generate Report", bg="#1B365D", fg="white", command=self._load_monthly_report).pack(
            side=tk.LEFT, padx=8
        )
        tk.Button(top, text="Export CSV", command=self._export_csv).pack(side=tk.RIGHT, padx=4)
        tk.Button(top, text="Export Excel (.xlsx)", command=self._export_xlsx).pack(side=tk.RIGHT, padx=4)

        tk.Label(
            self.tab_reports,
            text="Tip: Double-click any employee row to view their day-by-day attendance.",
            fg="#475569",
        ).pack(anchor="w", padx=10)

        cols = (
            "emp_id", "code", "name", "present", "late", "early", "missing",
            "casual", "sick", "earned", "unpaid", "other", "unmarked", "total_lv", "hours", "manual",
        )
        self.rep_tree = ttk.Treeview(self.tab_reports, columns=cols, show="headings")
        col_defs = [
            ("emp_id", "ID", 35), ("code", "Code", 65), ("name", "Name", 140),
            ("present", "Present", 60), ("late", "Late", 50), ("early", "Early", 50),
            ("missing", "Miss Out", 65), ("casual", "CL", 40), ("sick", "SL", 40),
            ("earned", "EL", 40), ("unpaid", "UL", 40), ("other", "Oth", 40),
            ("unmarked", "Absent", 55), ("total_lv", "Tot Lv", 55), ("hours", "Hours", 60),
            ("manual", "Manual", 55),
        ]
        for c, txt, w in col_defs:
            self.rep_tree.heading(c, text=txt)
            self.rep_tree.column(c, width=w, anchor="center" if c != "name" else "w")
        self.rep_tree.pack(fill=tk.BOTH, expand=True, padx=10, pady=(4, 10))
        self.rep_tree.bind("<Double-1>", self._open_day_detail)
        self._load_monthly_report()

    def _get_rep_ym(self) -> tuple[int, int]:
        m = int(self.rep_month_cb.get().split("-")[0].strip())
        y = int(self.rep_year_spin.get().strip())
        return y, m

    def _load_monthly_report(self) -> None:
        for i in self.rep_tree.get_children():
            self.rep_tree.delete(i)
        y, m = self._get_rep_ym()
        for s in self.svc.get_monthly_report(y, m):
            self.rep_tree.insert(
                "",
                tk.END,
                values=(
                    s.emp_id, s.emp_code, s.name, s.present_days, s.late_entries,
                    s.early_leaving_count, s.missing_checkouts,
                    s.leaves_by_type.get("Casual", 0), s.leaves_by_type.get("Sick", 0),
                    s.leaves_by_type.get("Earned", 0), s.leaves_by_type.get("Unpaid", 0),
                    s.leaves_by_type.get("Other", 0), s.unmarked_absences, s.total_leaves,
                    f"{s.total_hours:.2f}", "Yes" if s.has_manual_entries else "No",
                ),
            )

    def _open_day_detail(self, _ev: Any) -> None:
        sel = self.rep_tree.selection()
        if not sel:
            return
        vals = self.rep_tree.item(sel[0], "values")
        eid = int(vals[0])
        ename = vals[2]
        y, m = self._get_rep_ym()
        details = self.svc.get_employee_month_detail(eid, y, m)

        dlg = tk.Toplevel(self)
        dlg.title(f"{ename} — {calendar.month_name[m]} {y}")
        dlg.geometry("760x520")
        dlg.transient(self)
        cols = ("date", "day", "m_in", "m_out", "e_in", "e_out", "source", "status")
        t = ttk.Treeview(dlg, columns=cols, show="headings")
        for c, w in [("date", 95), ("day", 50), ("m_in", 80), ("m_out", 105), ("e_in", 80), ("e_out", 105), ("source", 70), ("status", 160)]:
            t.heading(c, text=c.upper())
            t.column(c, width=w, anchor="center" if c != "status" else "w")
        for d in details:
            t.insert("", tk.END, values=(d["date"], d["day"], d["m_in"], d["m_out"], d["e_in"], d["e_out"], d["source"], d["status"]))
        t.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

    def _export_csv(self) -> None:
        y, m = self._get_rep_ym()
        path = filedialog.asksaveasfilename(
            parent=self,
            defaultextension=".csv",
            initialfile=f"attendance_{y:04d}_{m:02d}.csv",
            filetypes=[("CSV files", "*.csv")],
        )
        if not path:
            return
        self.svc.export_monthly_csv(y, m, path)
        messagebox.showinfo("Exported", f"CSV saved to:\n{path}", parent=self)

    def _export_xlsx(self) -> None:
        y, m = self._get_rep_ym()
        path = filedialog.asksaveasfilename(
            parent=self,
            defaultextension=".xlsx",
            initialfile=f"attendance_{y:04d}_{m:02d}.xlsx",
            filetypes=[("Excel files", "*.xlsx")],
        )
        if not path:
            return
        self.svc.export_monthly_excel(y, m, path)
        messagebox.showinfo("Exported", f"Excel report saved to:\n{path}", parent=self)

    # ------------------------------------------------------------------
    # Tab 7: Settings & Backup
    # ------------------------------------------------------------------

    def _build_settings_tab(self) -> None:
        container = tk.Frame(self.tab_settings)
        container.pack(fill=tk.BOTH, expand=True, padx=16, pady=12)

        fields = [
            ("clinic_name", "Clinic Name:"),
            ("clinic_subtitle", "Clinic Subtitle / Location:"),
            ("morning_start", "Morning Start (HH:MM):"),
            ("morning_end", "Morning End (HH:MM):"),
            ("evening_start", "Evening Start (HH:MM):"),
            ("evening_end", "Evening End (HH:MM):"),
            ("shift_cutoff", "Morning/Evening Cutoff (HH:MM):"),
            ("grace_minutes", "Grace Period (minutes):"),
            ("early_leave_tolerance", "Early-Leave Tolerance (minutes):"),
            ("match_threshold", "SFace Cosine Threshold (default 0.363):"),
            ("camera_index", "Webcam Index (0, 1, 2...):"),
            ("photo_retention_days", "Photo Retention (days):"),
        ]
        self._set_entries: dict[str, tk.Entry] = {}
        for idx, (key, label) in enumerate(fields):
            tk.Label(container, text=label).grid(row=idx, column=0, sticky="e", padx=8, pady=4)
            ent = tk.Entry(container, width=34)
            ent.insert(0, self.settings.get(key))
            ent.grid(row=idx, column=1, sticky="w", padx=8, pady=4)
            self._set_entries[key] = ent

        self.set_liveness_var = tk.BooleanVar(value=self.settings.get_bool("liveness_enabled", True))
        tk.Checkbutton(container, text="Enable Active Liveness Challenge (head turn)", variable=self.set_liveness_var).grid(
            row=len(fields), column=1, sticky="w", padx=8, pady=4
        )
        self.set_autorep_var = tk.BooleanVar(value=self.settings.get_bool("auto_monthly_report", True))
        tk.Checkbutton(container, text="Auto-generate previous month report on 1st of month", variable=self.set_autorep_var).grid(
            row=len(fields) + 1, column=1, sticky="w", padx=8, pady=4
        )

        tk.Button(container, text="Save Settings", bg="#1B365D", fg="white", command=self._save_settings).grid(
            row=len(fields) + 2, column=1, sticky="w", padx=8, pady=10
        )

        # Right column: Security & Backup
        right = ttk.LabelFrame(container, text="Security & Database Backups")
        right.grid(row=0, column=2, rowspan=5, sticky="new", padx=28, pady=4)

        tk.Button(right, text="Change Admin Password", width=24, command=self._change_password).pack(padx=14, pady=6)
        tk.Button(right, text="Backup Database Now", width=24, command=self._backup_now).pack(padx=14, pady=6)
        tk.Button(right, text="Restore from Backup...", width=24, fg="#B91C1C", command=self._restore_backup).pack(padx=14, pady=6)

        # Right column (below): Monthly Email Report (Gmail / SMTP)
        email_box = ttk.LabelFrame(container, text="Monthly Email Report (Gmail / SMTP)")
        email_box.grid(row=5, column=2, rowspan=10, sticky="new", padx=28, pady=(12, 4))

        self.set_email_enabled_var = tk.BooleanVar(value=self.settings.get_bool("email_reports_enabled", False))
        tk.Checkbutton(
            email_box,
            text="Email .xlsx report to Admin on 1st",
            variable=self.set_email_enabled_var,
        ).grid(row=0, column=0, columnspan=2, sticky="w", padx=8, pady=(6, 2))

        self.set_emp_email_enabled_var = tk.BooleanVar(
            value=self.settings.get_bool("email_employee_reports_enabled", False)
        )
        tk.Checkbutton(
            email_box,
            text="Email individual report to each employee on 1st",
            variable=self.set_emp_email_enabled_var,
        ).grid(row=1, column=0, columnspan=2, sticky="w", padx=8, pady=(0, 4))

        email_fields = [
            ("admin_email", "Admin Email (To):", False),
            ("smtp_user", "Sender Gmail:", False),
            ("smtp_password", "App Password:", True),
            ("smtp_host", "SMTP Server:", False),
            ("smtp_port", "SMTP Port:", False),
        ]
        for r_idx, (key, lbl, is_secret) in enumerate(email_fields, start=2):
            tk.Label(email_box, text=lbl).grid(row=r_idx, column=0, sticky="e", padx=6, pady=3)
            ent = tk.Entry(email_box, width=24, show="*" if is_secret else "")
            ent.insert(0, self.settings.get(key))
            ent.grid(row=r_idx, column=1, sticky="w", padx=6, pady=3)
            self._set_entries[key] = ent

        tk.Button(
            email_box,
            text="Send Test Email",
            command=self._send_test_email_clicked,
        ).grid(row=len(email_fields) + 2, column=1, sticky="w", padx=6, pady=(6, 8))

    def _save_settings(self) -> None:
        old_cam = self.settings.get_int("camera_index", 0)
        for key, ent in self._set_entries.items():
            self.settings.set(key, ent.get().strip())
        self.settings.set("liveness_enabled", self.set_liveness_var.get())
        self.settings.set("auto_monthly_report", self.set_autorep_var.get())
        self.settings.set("email_reports_enabled", self.set_email_enabled_var.get())
        self.settings.set("email_employee_reports_enabled", self.set_emp_email_enabled_var.get())

        new_cam = self.settings.get_int("camera_index", 0)
        if new_cam != old_cam:
            self.camera.switch_camera(new_cam)
        messagebox.showinfo("Saved", "Settings updated.", parent=self)

    def _send_test_email_clicked(self) -> None:
        for key, ent in self._set_entries.items():
            self.settings.set(key, ent.get().strip())
        self.settings.set("email_reports_enabled", self.set_email_enabled_var.get())
        self.settings.set("email_employee_reports_enabled", self.set_emp_email_enabled_var.get())
        try:
            send_test_email(self.settings)
            messagebox.showinfo("Success", "Test email sent! Check your Admin inbox.", parent=self)
        except Exception as exc:
            messagebox.showerror(
                "Email Failed",
                f"Could not send test email:\n{exc}\n\n"
                "Tip: For Gmail, use a 16-character Google App Password (not your regular Gmail password).",
                parent=self,
            )

    def _change_password(self) -> None:
        dlg = _SetPasswordDialog(self, self.settings, first_run=False)
        self.wait_window(dlg)
        if dlg.success:
            messagebox.showinfo("Updated", "Admin password changed.", parent=self)

    def _backup_now(self) -> None:
        dest = self.db.backup_to(self.base_dir / "backups", keep_last=60)
        messagebox.showinfo("Backup Created", f"Database backed up to:\n{dest}", parent=self)

    def _restore_backup(self) -> None:
        bdir = self.base_dir / "backups"
        bdir.mkdir(parents=True, exist_ok=True)
        path = filedialog.askopenfilename(
            parent=self,
            initialdir=str(bdir),
            title="Select Backup File",
            filetypes=[("SQLite DB", "*.db")],
        )
        if not path:
            return
        if not messagebox.askyesno(
            "Confirm Restore",
            "Restoring will replace current data with the selected backup.\n"
            "A safety copy of the current database will be saved first. Continue?",
            parent=self,
        ):
            return
        try:
            self.db.restore_from(path)
            self.gallery.reload()
            self._refresh_employees()
            self._refresh_leaves()
            self._refresh_audit_log()
            messagebox.showinfo("Restored", "Database restored successfully.", parent=self)
        except Exception as exc:
            messagebox.showerror("Restore Failed", str(exc), parent=self)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _reset_clock_check(self) -> None:
        reason = simpledialog.askstring(
            "Reset Clock Check",
            "Only reset this after fixing the Windows date and time.\nEnter reason:",
            parent=self,
        )
        if not reason:
            return
        self.svc.reset_clock_watermark(reason)
        if hasattr(self, "_clock_warn_bar"):
            self._clock_warn_bar.destroy()
        self._refresh_audit_log()
        messagebox.showinfo("Reset", "Clock watermark reset to current PC time.", parent=self)

    def _refresh_employee_combos(self) -> None:
        emps = self.svc.list_employees(active_only=True)
        items = [f"{e['id']}: {e['name']}" for e in emps]
        if hasattr(self, "man_emp_cb"):
            self.man_emp_cb["values"] = items
            if items and not self.man_emp_var.get():
                self.man_emp_var.set(items[0])
        if hasattr(self, "lv_emp_cb"):
            self.lv_emp_cb["values"] = items
            if items and not self.lv_emp_var.get():
                self.lv_emp_var.set(items[0])
        if hasattr(self, "pr_emp_cb"):
            self.pr_emp_cb["values"] = ["All"] + items

    @staticmethod
    def _parse_combo_emp_id(val: str) -> int | None:
        if not val or val == "All":
            return None
        try:
            return int(val.split(":")[0].strip())
        except ValueError:
            return None


class _EmployeeFormDialog(tk.Toplevel):
    def __init__(self, parent: tk.Misc, svc: AttendanceService, emp: dict[str, Any] | None = None) -> None:
        super().__init__(parent)
        self.svc = svc
        self.emp = emp
        self.saved = False
        self.title("Edit Staff" if emp else "Add Staff")
        self.geometry("420x440")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        f = tk.Frame(self)
        f.pack(fill=tk.BOTH, expand=True, padx=16, pady=12)

        tk.Label(f, text="Full Name *:").grid(row=0, column=0, sticky="e", pady=5)
        self.e_name = tk.Entry(f, width=28)
        self.e_name.grid(row=0, column=1, pady=5)

        tk.Label(f, text="Emp Code:").grid(row=1, column=0, sticky="e", pady=5)
        self.e_code = tk.Entry(f, width=28)
        self.e_code.grid(row=1, column=1, pady=5)

        tk.Label(f, text="Phone:").grid(row=2, column=0, sticky="e", pady=5)
        self.e_phone = tk.Entry(f, width=28)
        self.e_phone.grid(row=2, column=1, pady=5)

        tk.Label(f, text="Email:").grid(row=3, column=0, sticky="e", pady=5)
        self.e_email = tk.Entry(f, width=28)
        self.e_email.grid(row=3, column=1, pady=5)

        tk.Label(f, text="Joining Date (YYYY-MM-DD):").grid(row=4, column=0, sticky="e", pady=5)
        self.e_join = tk.Entry(f, width=28)
        self.e_join.insert(0, date.today().isoformat())
        self.e_join.grid(row=4, column=1, pady=5)

        tk.Label(f, text="Assigned Shifts:").grid(row=5, column=0, sticky="e", pady=5)
        self.cb_shifts = ttk.Combobox(f, values=["Both", "Morning", "Evening"], state="readonly", width=25)
        self.cb_shifts.set("Both")
        self.cb_shifts.grid(row=5, column=1, pady=5)

        tk.Label(f, text="Weekly Off:").grid(row=6, column=0, sticky="e", pady=5)
        self.cb_off = ttk.Combobox(f, values=["None"] + WEEKDAYS, state="readonly", width=25)
        self.cb_off.set("None")
        self.cb_off.grid(row=6, column=1, pady=5)

        self.var_consent = tk.BooleanVar(value=False)
        tk.Checkbutton(f, text="Biometric Consent Recorded (DPDP Act)", variable=self.var_consent).grid(
            row=7, column=0, columnspan=2, sticky="w", pady=(10, 2)
        )
        tk.Label(f, text="Consent Date (YYYY-MM-DD):").grid(row=8, column=0, sticky="e", pady=5)
        self.e_cdate = tk.Entry(f, width=28)
        self.e_cdate.insert(0, date.today().isoformat())
        self.e_cdate.grid(row=8, column=1, pady=5)

        if emp:
            self.e_name.insert(0, emp["name"])
            self.e_code.insert(0, emp["emp_code"] or "")
            self.e_phone.insert(0, emp["phone"] or "")
            self.e_email.insert(0, emp.get("email") or "")
            self.e_join.delete(0, tk.END)
            self.e_join.insert(0, emp["joining_date"])
            self.cb_shifts.set(emp["assigned_shifts"])
            self.cb_off.set(emp["weekly_off"] or "None")
            self.var_consent.set(bool(emp["consent_given"]))
            self.e_cdate.delete(0, tk.END)
            self.e_cdate.insert(0, emp["consent_date"] or date.today().isoformat())

        btns = tk.Frame(self)
        btns.pack(pady=10)
        tk.Button(btns, text="Save", width=12, bg="#1B365D", fg="white", command=self._save).pack(side=tk.LEFT, padx=6)
        tk.Button(btns, text="Cancel", width=10, command=self.destroy).pack(side=tk.LEFT, padx=6)

    def _save(self) -> None:
        off = self.cb_off.get()
        weekly_off = "" if off == "None" else off
        try:
            date.fromisoformat(self.e_join.get().strip())
            if self.var_consent.get() and self.e_cdate.get().strip():
                date.fromisoformat(self.e_cdate.get().strip())
            if self.emp:
                self.svc.update_employee(
                    self.emp["id"],
                    self.e_name.get(),
                    self.e_join.get().strip(),
                    self.cb_shifts.get(),
                    weekly_off,
                    self.e_phone.get(),
                    self.e_code.get(),
                    self.var_consent.get(),
                    self.e_cdate.get().strip(),
                    email=self.e_email.get(),
                )
            else:
                self.svc.add_employee(
                    self.e_name.get(),
                    self.e_join.get().strip(),
                    self.cb_shifts.get(),
                    weekly_off,
                    self.e_phone.get(),
                    self.e_code.get(),
                    self.var_consent.get(),
                    self.e_cdate.get().strip(),
                    email=self.e_email.get(),
                )
        except Exception as exc:
            messagebox.showerror("Error", str(exc), parent=self)
            return
        self.saved = True
        self.destroy()


class _EnrolmentWizard(tk.Toplevel):
    """Captures 6 clear face frames with slight pose variation for enrolment."""

    POSES = [
        "1/6: Look straight at camera",
        "2/6: Turn head slightly LEFT",
        "3/6: Turn head slightly RIGHT",
        "4/6: Tilt head slightly UP",
        "5/6: Tilt head slightly DOWN",
        "6/6: Natural smile / straight",
    ]

    def __init__(
        self,
        parent: tk.Misc,
        base_dir: Path,
        db: Database,
        face_engine: FaceEngine,
        camera: CameraWorker,
        emp: dict[str, Any],
    ) -> None:
        super().__init__(parent)
        self.base_dir = base_dir
        self.db = db
        self.face_engine = face_engine
        self.camera = camera
        self.emp = emp
        self.saved = False

        self.embeddings: list[np.ndarray] = []
        self.thumbs: list[np.ndarray] = []
        self._preview_ref: ImageTk.PhotoImage | None = None
        self._running = True

        self.title(f"Face Enrolment — {emp['name']}")
        self.geometry("680x560")
        self.transient(parent)
        self.grab_set()
        self.protocol("WM_DELETE_WINDOW", self._close)

        self.lbl_pose = tk.Label(self, text=self.POSES[0], font=("Segoe UI", 14, "bold"), fg="#1B365D")
        self.lbl_pose.pack(pady=(10, 4))

        self.lbl_status = tk.Label(self, text="Position face inside frame", font=("Segoe UI", 10), fg="#475569")
        self.lbl_status.pack(pady=(0, 6))

        self.lbl_cam = tk.Label(self, bg="#0F172A", fg="white", text="Waiting for webcam...", width=600, height=380)
        self.lbl_cam.pack(fill=tk.BOTH, expand=True, padx=14)

        btns = tk.Frame(self)
        btns.pack(pady=10)
        self.btn_cap = tk.Button(btns, text="Capture Frame", font=("Segoe UI", 12, "bold"), bg="#15803D", fg="white", padx=16, command=self._capture)
        self.btn_cap.pack(side=tk.LEFT, padx=8)
        tk.Button(btns, text="Cancel", font=("Segoe UI", 11), command=self._close).pack(side=tk.LEFT, padx=8)

        self._update_preview()

    def _update_preview(self) -> None:
        if not self._running:
            return
        frame = self.camera.get_latest_frame_bgr()
        if frame is not None:
            disp = frame.copy()
            faces = self.face_engine.detect_faces(frame)
            for f in faces:
                x, y, w, h = f.bbox
                cv2.rectangle(disp, (x, y), (x + w, y + h), (46, 204, 113), 2)
            ok, msg, _ = self.face_engine.check_face_quality(frame, faces)
            self.lbl_status.config(text=msg, fg="#15803D" if ok else "#B45309")

            rgb = cv2.cvtColor(disp, cv2.COLOR_BGR2RGB)
            im = Image.fromarray(rgb)
            im.thumbnail((580, 380))
            self._preview_ref = ImageTk.PhotoImage(im)
            self.lbl_cam.config(image=self._preview_ref, text="")
        self.after(50, self._update_preview)

    def _capture(self) -> None:
        frame = self.camera.get_latest_frame_bgr()
        if frame is None:
            messagebox.showwarning("No Camera", "No webcam frame available.", parent=self)
            return
        faces = self.face_engine.detect_faces(frame)
        ok, msg, face = self.face_engine.check_face_quality(frame, faces)
        if not ok or face is None:
            messagebox.showwarning("Quality Check Failed", msg, parent=self)
            return

        vec = self.face_engine.extract_embedding(frame, face)
        x, y, w, h = face.bbox
        pad = 25
        fh, fw = frame.shape[:2]
        crop = frame[max(0, y - pad) : min(fh, y + h + pad), max(0, x - pad) : min(fw, x + w + pad)]
        self.embeddings.append(vec)
        self.thumbs.append(crop)

        idx = len(self.embeddings)
        if idx >= len(self.POSES):
            save_enrolment_data(self.db, self.base_dir, self.emp["id"], self.embeddings, self.thumbs)
            self.saved = True
            messagebox.showinfo("Enrolled", f"Saved {idx} face samples for {self.emp['name']}.", parent=self)
            self._close()
        else:
            self.lbl_pose.config(text=self.POSES[idx])

    def _close(self) -> None:
        self._running = False
        self.destroy()
