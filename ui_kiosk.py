"""Kiosk main window (Tkinter/ttk) — readable from 1 meter, non-blocking camera queue."""

from __future__ import annotations

import logging
import queue
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Callable

from PIL import Image, ImageTk

from attendance import AttendanceService, PunchResult
from camera import CameraEvent, CameraWorker
from face import FaceEngine, FaceGallery, save_punch_snapshot
from settings import SettingsManager

logger = logging.getLogger(__name__)


class KioskWindow:
    """Main attendance kiosk UI."""

    def __init__(
        self,
        root: tk.Tk,
        base_dir: Path,
        attendance_svc: AttendanceService,
        settings: SettingsManager,
        face_engine: FaceEngine,
        gallery: FaceGallery,
        camera: CameraWorker,
        open_admin_cb: Callable[[], None],
    ) -> None:
        self.root = root
        self.base_dir = base_dir
        self.attendance_svc = attendance_svc
        self.settings = settings
        self.face_engine = face_engine
        self.gallery = gallery
        self.camera = camera
        self.open_admin_cb = open_admin_cb

        self._photo_image: ImageTk.PhotoImage | None = None
        self._countdown_after_id: str | None = None
        self._banner_after_id: str | None = None
        self._pending_punch: dict | None = None
        self._in_result_banner: bool = False

        self._build_ui()
        self._update_clock()
        self._refresh_board()
        self._poll_camera_queue()

    def _build_ui(self) -> None:
        clinic = self.settings.get("clinic_name")
        subtitle = self.settings.get("clinic_subtitle")
        self.root.title(f"{clinic} — Biometric Attendance")
        self.root.geometry("1220x740")
        self.root.minsize(1024, 660)
        self.root.configure(bg="#F3F6FA")

        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("Board.Treeview", font=("Segoe UI", 11), rowheight=32)
        style.configure("Board.Treeview.Heading", font=("Segoe UI", 11, "bold"))

        # Top header
        header = tk.Frame(self.root, bg="#1B365D", height=84)
        header.pack(fill=tk.X, side=tk.TOP)
        header.pack_propagate(False)

        title_frame = tk.Frame(header, bg="#1B365D")
        title_frame.pack(side=tk.LEFT, padx=20, pady=10)
        self.lbl_clinic = tk.Label(
            title_frame,
            text=clinic,
            font=("Segoe UI", 22, "bold"),
            fg="#FFFFFF",
            bg="#1B365D",
        )
        self.lbl_clinic.pack(anchor="w")
        self.lbl_subtitle = tk.Label(
            title_frame,
            text=subtitle,
            font=("Segoe UI", 11),
            fg="#CBD5E1",
            bg="#1B365D",
        )
        self.lbl_subtitle.pack(anchor="w")

        right_hdr = tk.Frame(header, bg="#1B365D")
        right_hdr.pack(side=tk.RIGHT, padx=20, pady=10)

        self.btn_admin = tk.Button(
            right_hdr,
            text="Admin",
            font=("Segoe UI", 12, "bold"),
            bg="#2D5A8E",
            fg="#FFFFFF",
            activebackground="#3B71B0",
            activeforeground="#FFFFFF",
            relief=tk.FLAT,
            padx=18,
            pady=8,
            cursor="hand2",
            command=self._on_admin_click,
        )
        self.btn_admin.pack(side=tk.RIGHT, padx=(18, 0))

        clock_frame = tk.Frame(right_hdr, bg="#1B365D")
        clock_frame.pack(side=tk.RIGHT)
        self.lbl_time = tk.Label(
            clock_frame,
            text="00:00:00",
            font=("Segoe UI", 24, "bold"),
            fg="#FFFFFF",
            bg="#1B365D",
        )
        self.lbl_time.pack(anchor="e")
        self.lbl_date = tk.Label(
            clock_frame,
            text="",
            font=("Segoe UI", 11),
            fg="#CBD5E1",
            bg="#1B365D",
        )
        self.lbl_date.pack(anchor="e")

        # Main body: Left camera + Right board
        body = tk.Frame(self.root, bg="#F3F6FA")
        body.pack(fill=tk.BOTH, expand=True, padx=16, pady=14)
        body.columnconfigure(0, weight=5)
        body.columnconfigure(1, weight=5)
        body.rowconfigure(0, weight=1)

        # Left pane: Webcam + Status / Confirmation Banner
        left_card = tk.Frame(body, bg="#FFFFFF", bd=1, relief=tk.SOLID)
        left_card.grid(row=0, column=0, sticky="nsew", padx=(0, 10))

        self.lbl_video = tk.Label(
            left_card,
            text="Starting camera...",
            font=("Segoe UI", 16),
            fg="#E2E8F0",
            bg="#0F172A",
            width=580,
            height=420,
        )
        self.lbl_video.pack(fill=tk.BOTH, expand=True, padx=12, pady=(12, 8))

        # Status / Action banner
        self.banner_frame = tk.Frame(left_card, bg="#E2E8F0", height=130)
        self.banner_frame.pack(fill=tk.X, padx=12, pady=(0, 12))
        self.banner_frame.pack_propagate(False)

        self.lbl_banner_main = tk.Label(
            self.banner_frame,
            text="Look at the camera to Check In / Check Out",
            font=("Segoe UI", 18, "bold"),
            fg="#1E293B",
            bg="#E2E8F0",
            wraplength=520,
            justify=tk.CENTER,
        )
        self.lbl_banner_main.pack(expand=True, pady=(10, 2))

        self.lbl_banner_sub = tk.Label(
            self.banner_frame,
            text="",
            font=("Segoe UI", 12),
            fg="#475569",
            bg="#E2E8F0",
        )
        self.lbl_banner_sub.pack(pady=(0, 6))

        self.btn_cancel_punch = tk.Button(
            self.banner_frame,
            text="Cancel",
            font=("Segoe UI", 12, "bold"),
            bg="#DC2626",
            fg="#FFFFFF",
            relief=tk.FLAT,
            padx=20,
            pady=4,
            cursor="hand2",
            command=self._cancel_countdown,
        )
        # Hidden by default

        # Right pane: Today's Board
        right_card = tk.Frame(body, bg="#FFFFFF", bd=1, relief=tk.SOLID)
        right_card.grid(row=0, column=1, sticky="nsew", padx=(10, 0))

        board_hdr = tk.Frame(right_card, bg="#FFFFFF")
        board_hdr.pack(fill=tk.X, padx=14, pady=(12, 6))
        tk.Label(
            board_hdr,
            text="Today's Attendance Board",
            font=("Segoe UI", 16, "bold"),
            fg="#1B365D",
            bg="#FFFFFF",
        ).pack(side=tk.LEFT)
        self.lbl_board_summary = tk.Label(
            board_hdr,
            text="",
            font=("Segoe UI", 11),
            fg="#475569",
            bg="#FFFFFF",
        )
        self.lbl_board_summary.pack(side=tk.RIGHT)

        tree_frame = tk.Frame(right_card, bg="#FFFFFF")
        tree_frame.pack(fill=tk.BOTH, expand=True, padx=12, pady=(0, 12))

        cols = ("name", "morning", "evening", "status")
        self.tree = ttk.Treeview(
            tree_frame,
            columns=cols,
            show="headings",
            style="Board.Treeview",
            selectmode="none",
        )
        self.tree.heading("name", text="Staff Name")
        self.tree.heading("morning", text="Morning (In / Out)")
        self.tree.heading("evening", text="Evening (In / Out)")
        self.tree.heading("status", text="Status")

        self.tree.column("name", width=165, anchor="w")
        self.tree.column("morning", width=130, anchor="center")
        self.tree.column("evening", width=130, anchor="center")
        self.tree.column("status", width=145, anchor="center")

        vsb = ttk.Scrollbar(tree_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)

        self.tree.tag_configure("on_time", foreground="#15803D")
        self.tree.tag_configure("late", foreground="#B91C1C")
        self.tree.tag_configure("leave", foreground="#1D4ED8")
        self.tree.tag_configure("off", foreground="#64748B")
        self.tree.tag_configure("warn", foreground="#B45309")

    def reload_header(self) -> None:
        self.lbl_clinic.config(text=self.settings.get("clinic_name"))
        self.lbl_subtitle.config(text=self.settings.get("clinic_subtitle"))
        self.root.title(f"{self.settings.get('clinic_name')} — Biometric Attendance")

    def _on_admin_click(self) -> None:
        self.camera.set_recognition_paused(True)
        try:
            self.open_admin_cb()
        finally:
            self.gallery.reload()
            self.reload_header()
            self._refresh_board_now()
            if not self._pending_punch and not self._in_result_banner:
                self.camera.set_recognition_paused(False)

    def _update_clock(self) -> None:
        now = datetime.now()
        self.lbl_time.config(text=now.strftime("%H:%M:%S"))
        self.lbl_date.config(text=now.strftime("%A, %d %b %Y (IST)"))
        self.root.after(1000, self._update_clock)

    def _refresh_board(self) -> None:
        self.attendance_svc.record_clock_heartbeat()
        self._refresh_board_now()
        self.root.after(30_000, self._refresh_board)

    def _refresh_board_now(self) -> None:
        for item in self.tree.get_children():
            self.tree.delete(item)
        rows = self.attendance_svc.get_todays_board()
        present_cnt = 0
        for r in rows:
            m_txt = f"{r['m_in']} / {r['m_out']}"
            e_txt = f"{r['e_in']} / {r['e_out']}"
            st = r["status"]
            tag = ""
            if st == "On time":
                tag = "on_time"
                present_cnt += 1
            elif st.startswith("Late"):
                tag = "late"
                present_cnt += 1
            elif st.startswith("In ") or "conflict" in st:
                tag = "warn"
                present_cnt += 1
            elif st.startswith("On leave"):
                tag = "leave"
            elif st == "Weekly off":
                tag = "off"
            self.tree.insert("", tk.END, values=(r["name"], m_txt, e_txt, st), tags=(tag,))
        self.lbl_board_summary.config(text=f"Present: {present_cnt} / {len(rows)}")

    def _set_banner(self, bg: str, fg: str, main_text: str, sub_text: str = "", show_cancel: bool = False) -> None:
        self.banner_frame.config(bg=bg)
        self.lbl_banner_main.config(bg=bg, fg=fg, text=main_text)
        self.lbl_banner_sub.config(bg=bg, fg=fg, text=sub_text)
        if show_cancel:
            self.btn_cancel_punch.pack(pady=(0, 8))
        else:
            self.btn_cancel_punch.pack_forget()

    def _poll_camera_queue(self) -> None:
        try:
            while True:
                ev: CameraEvent = self.camera.events.get_nowait()
                self._handle_camera_event(ev)
        except queue.Empty:
            pass
        self.root.after(30, self._poll_camera_queue)

    def _handle_camera_event(self, ev: CameraEvent) -> None:
        if ev.kind == "FRAME" and ev.frame_rgb is not None:
            img = Image.fromarray(ev.frame_rgb)
            # Fit to label size if laid out
            lw = max(320, self.lbl_video.winfo_width())
            lh = max(240, self.lbl_video.winfo_height())
            img.thumbnail((lw, lh), Image.Resampling.BILINEAR)
            self._photo_image = ImageTk.PhotoImage(img)
            self.lbl_video.config(image=self._photo_image, text="")
            if not self._pending_punch and not self._in_result_banner and ev.message:
                self._set_banner("#E2E8F0", "#1E293B", ev.message)

        elif ev.kind == "CAMERA_ERROR":
            self.lbl_video.config(image="", text=ev.message, fg="#FCA5A5", bg="#0F172A")
            if not self._pending_punch and not self._in_result_banner:
                self._set_banner("#FEE2E2", "#991B1B", "Camera Unavailable", ev.message)

        elif ev.kind == "LIVENESS_PROMPT":
            if not self._pending_punch and not self._in_result_banner:
                self._set_banner("#DBEAFE", "#1E40AF", ev.message, "Turn your head slightly to verify")

        elif ev.kind == "LIVENESS_FAILED":
            self._show_result_banner("amber", "Liveness Check Failed", ev.message, duration_ms=4000)

        elif ev.kind == "UNKNOWN_FACE":
            if not self._pending_punch and not self._in_result_banner:
                self._show_result_banner("red", "Face not recognised", "Please try again or contact Admin", duration_ms=3000)

        elif ev.kind == "COOLDOWN":
            if not self._pending_punch and not self._in_result_banner:
                self._show_result_banner("amber", ev.emp_name, ev.message, duration_ms=4000)

        elif ev.kind == "RECOGNISED" and ev.emp_id is not None:
            if not self._pending_punch and not self._in_result_banner:
                self._start_countdown(ev)

    def _start_countdown(self, ev: CameraEvent) -> None:
        assert ev.emp_id is not None
        decision = self.attendance_svc.decide_punch_action(ev.emp_id)
        if decision.action == "BLOCKED":
            if decision.clock_rollback:
                snap_path = ""
                if ev.frame_bgr is not None:
                    snap_path = save_punch_snapshot(
                        self.base_dir,
                        ev.frame_bgr,
                        f"emp{ev.emp_id}",
                        "CLOCK_ROLLBACK",
                        ev.score,
                    )
                self.attendance_svc.record_flagged_attempt("clock_rollback", snap_path, ev.emp_id, ev.score)
                self._show_result_banner("red", "Clock Tampering Detected", decision.message, duration_ms=6000)
            else:
                self._show_result_banner("amber", f"{decision.emp_name} — Notice", decision.message, duration_ms=5000)
            return

        self.camera.set_recognition_paused(True)
        self._pending_punch = {
            "emp_id": ev.emp_id,
            "emp_name": decision.emp_name,
            "action": decision.action,
            "shift": decision.shift,
            "frame_bgr": ev.frame_bgr,
            "score": ev.score,
            "remaining": 3,
        }
        self._tick_countdown()

    def _tick_countdown(self) -> None:
        if not self._pending_punch:
            return
        rem = self._pending_punch["remaining"]
        name = self._pending_punch["emp_name"]
        action = self._pending_punch["action"]
        shift = self._pending_punch["shift"]
        if rem > 0:
            self._set_banner(
                "#DBEAFE",
                "#1E3A8A",
                f"Recognised: {name} — {action} ({shift})",
                f"Confirming in {rem}...",
                show_cancel=True,
            )
            self._pending_punch["remaining"] = rem - 1
            self._countdown_after_id = self.root.after(1000, self._tick_countdown)
        else:
            self._commit_pending_punch()

    def _cancel_countdown(self) -> None:
        if self._countdown_after_id:
            self.root.after_cancel(self._countdown_after_id)
            self._countdown_after_id = None
        self._pending_punch = None
        self._set_banner("#E2E8F0", "#1E293B", "Cancelled", "Step back and try again")
        self.camera.set_recognition_paused(False)

    def _commit_pending_punch(self) -> None:
        p = self._pending_punch
        self._pending_punch = None
        self._countdown_after_id = None
        if not p:
            return

        snap_path = ""
        if p["frame_bgr"] is not None:
            snap_path = save_punch_snapshot(
                self.base_dir,
                p["frame_bgr"],
                f"emp{p['emp_id']}",
                p["action"],
                p["score"],
            )
        result: PunchResult = self.attendance_svc.record_face_punch(
            emp_id=p["emp_id"],
            photo_path=snap_path,
            score=p["score"],
        )
        self._refresh_board_now()
        self._show_result_banner(result.status_color, result.headline, result.detail, duration_ms=6000)

    def _show_result_banner(self, color: str, headline: str, detail: str, duration_ms: int = 6000) -> None:
        self._in_result_banner = True
        self.camera.set_recognition_paused(True)
        palette = {
            "green": ("#DCFCE7", "#166534"),
            "red": ("#FEE2E2", "#991B1B"),
            "amber": ("#FEF3C7", "#92400E"),
        }
        bg, fg = palette.get(color, ("#E2E8F0", "#1E293B"))
        self._set_banner(bg, fg, headline, detail, show_cancel=False)
        if self._banner_after_id:
            self.root.after_cancel(self._banner_after_id)
        self._banner_after_id = self.root.after(duration_ms, self._end_result_banner)

    def _end_result_banner(self) -> None:
        self._in_result_banner = False
        self._banner_after_id = None
        self._set_banner("#E2E8F0", "#1E293B", "Look at the camera to Check In / Check Out")
        self.camera.set_recognition_paused(False)
