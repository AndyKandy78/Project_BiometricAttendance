"""Application entry point with single-instance guard, logging, and startup checks."""

from __future__ import annotations

import ctypes
import logging
import sys
import tkinter as tk
from logging.handlers import RotatingFileHandler
from pathlib import Path
from tkinter import messagebox

from attendance import AttendanceService
from camera import CameraWorker
from db import Database
from face import FaceEngine, FaceGallery, ModelsMissingError
from settings import LockoutState, SettingsManager
from ui_admin import AdminWindow, prompt_admin_login
from ui_kiosk import KioskWindow


def get_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def setup_logging(base_dir: Path) -> None:
    log_dir = base_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "attendance.log"

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    fh = RotatingFileHandler(log_file, maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8")
    fh.setFormatter(fmt)
    root_logger.addHandler(fh)

    if sys.stdout is not None:
        ch = logging.StreamHandler(sys.stdout)
        ch.setFormatter(fmt)
        root_logger.addHandler(ch)


def acquire_single_instance_mutex(name: str = "UtsavEyeClinic_BiometricAttendance_Mutex"):
    """Acquire a Windows named mutex to prevent two instances from running simultaneously."""
    if sys.platform != "win32":
        return object()
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, name)
    last_err = kernel32.GetLastError()
    if last_err == 183:  # ERROR_ALREADY_EXISTS
        if handle:
            kernel32.CloseHandle(handle)
        return None
    return handle


def main() -> int:
    base_dir = get_base_dir()
    setup_logging(base_dir)
    logger = logging.getLogger(__name__)

    mutex = acquire_single_instance_mutex()
    if mutex is None:
        tmp_root = tk.Tk()
        tmp_root.withdraw()
        messagebox.showinfo(
            "Already Running",
            "The Biometric Attendance application is already open.",
            parent=tmp_root,
        )
        tmp_root.destroy()
        return 0

    root = tk.Tk()
    root.withdraw()

    def _friendly_tk_error(exc_type, exc_val, exc_tb) -> None:
        logger.error("Unhandled UI exception", exc_info=(exc_type, exc_val, exc_tb))
        messagebox.showerror(
            "Unexpected Error",
            "Something went wrong. Details have been saved to the logs folder.\n"
            "Please contact the clinic administrator if this continues.",
            parent=root,
        )

    root.report_callback_exception = _friendly_tk_error

    try:
        db = Database(base_dir / "attendance.db")
        settings = SettingsManager(db)
        attendance_svc = AttendanceService(db, settings)
        maint = attendance_svc.run_startup_maintenance(base_dir)
        logger.info("Startup maintenance: %s", maint)
        attendance_svc.send_pending_monthly_email_async(base_dir)

        face_engine = FaceEngine(base_dir / "models")
        gallery = FaceGallery(db)
    except ModelsMissingError as exc:
        logger.error("Models missing: %s", exc)
        messagebox.showerror("Face Models Missing", str(exc), parent=root)
        root.destroy()
        return 1
    except Exception as exc:
        logger.exception("Startup failure: %s", exc)
        messagebox.showerror(
            "Startup Error",
            f"Could not start the attendance system:\n{exc}\n\nCheck logs/attendance.log for details.",
            parent=root,
        )
        root.destroy()
        return 1

    camera = CameraWorker(base_dir, face_engine, gallery, attendance_svc, settings)
    lockout = LockoutState()

    def open_admin() -> None:
        if prompt_admin_login(root, settings, lockout):
            adm = AdminWindow(root, base_dir, db, settings, attendance_svc, face_engine, gallery, camera)
            root.wait_window(adm)

    KioskWindow(
        root=root,
        base_dir=base_dir,
        attendance_svc=attendance_svc,
        settings=settings,
        face_engine=face_engine,
        gallery=gallery,
        camera=camera,
        open_admin_cb=open_admin,
    )

    def on_close() -> None:
        logger.info("Shutting down application...")
        camera.stop()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    root.deiconify()
    camera.start()
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
