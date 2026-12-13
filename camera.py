"""Background camera capture and face-recognition worker thread."""

from __future__ import annotations

import logging
import queue
import random
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from attendance import AttendanceService
from face import (
    ConsensusTracker,
    DetectedFace,
    FaceEngine,
    FaceGallery,
    LivenessChallenge,
    save_punch_snapshot,
)
from settings import SettingsManager

logger = logging.getLogger(__name__)


@dataclass
class CameraEvent:
    kind: str
    # kind in: 'FRAME', 'CAMERA_ERROR', 'STATUS', 'LIVENESS_PROMPT',
    #          'LIVENESS_FAILED', 'RECOGNISED', 'UNKNOWN_FACE', 'COOLDOWN'
    frame_rgb: np.ndarray | None = None
    frame_bgr: np.ndarray | None = None
    message: str = ""
    emp_id: int | None = None
    emp_name: str = ""
    score: float = 0.0
    direction: str = ""
    face_bbox: tuple[int, int, int, int] | None = None


class CameraWorker:
    """Single-owner background thread for webcam capture and face pipeline."""

    def __init__(
        self,
        base_dir: Path,
        face_engine: FaceEngine,
        gallery: FaceGallery,
        attendance_svc: AttendanceService,
        settings: SettingsManager,
    ) -> None:
        self.base_dir = base_dir
        self.face_engine = face_engine
        self.gallery = gallery
        self.attendance_svc = attendance_svc
        self.settings = settings

        self.events: queue.Queue[CameraEvent] = queue.Queue(maxsize=4)
        self._stop_event = threading.Event()
        self._pause_recognition = threading.Event()
        self._lock = threading.Lock()
        self._latest_frame_bgr: np.ndarray | None = None
        self._camera_index = self.settings.get_int("camera_index", 0)
        self._switch_requested = False
        self._thread: threading.Thread | None = None

        self._consensus = ConsensusTracker(
            required_frames=self.settings.get_int("consensus_frames", 5),
            window_seconds=1.5,
        )
        self._liveness: LivenessChallenge | None = None
        self._liveness_target: tuple[int, str, float] | None = None  # (emp_id, name, score)
        self._last_unknown_snapshot_ts: float = 0.0
        self._unknown_streak: int = 0

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, name="CameraWorker", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)

    def set_recognition_paused(self, paused: bool) -> None:
        if paused:
            self._pause_recognition.set()
            self.reset_state()
        else:
            self.reset_state()
            self._pause_recognition.clear()

    def reset_state(self) -> None:
        self._consensus.reset()
        self._liveness = None
        self._liveness_target = None
        self._unknown_streak = 0

    def switch_camera(self, new_index: int) -> None:
        with self._lock:
            self._camera_index = new_index
            self._switch_requested = True

    def get_latest_frame_bgr(self) -> np.ndarray | None:
        with self._lock:
            return None if self._latest_frame_bgr is None else self._latest_frame_bgr.copy()

    def _emit(self, ev: CameraEvent) -> None:
        # Drop oldest frame events if queue is full so UI never lags
        if ev.kind == "FRAME" and self.events.full():
            try:
                self.events.get_nowait()
            except queue.Empty:
                pass
        try:
            self.events.put_nowait(ev)
        except queue.Full:
            pass

    def _open_camera(self, index: int) -> cv2.VideoCapture | None:
        cap = cv2.VideoCapture(index, cv2.CAP_DSHOW)
        if not cap.isOpened():
            cap.release()
            cap = cv2.VideoCapture(index)
        if not cap.isOpened():
            cap.release()
            return None
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
        cap.set(cv2.CAP_PROP_FPS, 30)
        return cap

    def _run(self) -> None:
        cap: cv2.VideoCapture | None = None
        last_retry_ts = 0.0

        try:
            while not self._stop_event.is_set():
                with self._lock:
                    desired_idx = self._camera_index
                    need_switch = self._switch_requested
                    self._switch_requested = False

                if need_switch and cap is not None:
                    cap.release()
                    cap = None

                if cap is None:
                    now = time.monotonic()
                    if now - last_retry_ts < 5.0 and last_retry_ts > 0.0:
                        time.sleep(0.2)
                        continue
                    last_retry_ts = now
                    cap = self._open_camera(desired_idx)
                    if cap is None:
                        self._emit(
                            CameraEvent(
                                kind="CAMERA_ERROR",
                                message=f"Webcam (index {desired_idx}) not found or in use. Retrying in 5s...",
                            )
                        )
                        continue

                ok, frame = cap.read()
                if not ok or frame is None:
                    cap.release()
                    cap = None
                    last_retry_ts = time.monotonic()
                    self._emit(
                        CameraEvent(
                            kind="CAMERA_ERROR",
                            message="Webcam disconnected. Reconnecting in 5s...",
                        )
                    )
                    continue

                # Mirror horizontally so preview & left/right head turn match natural movement
                frame = cv2.flip(frame, 1)
                with self._lock:
                    self._latest_frame_bgr = frame

                annotated = frame.copy()
                status_msg = "Step in front of camera"

                if not self._pause_recognition.is_set():
                    status_msg = self._process_frame(frame, annotated)

                frame_rgb = cv2.cvtColor(annotated, cv2.COLOR_BGR2RGB)
                self._emit(CameraEvent(kind="FRAME", frame_rgb=frame_rgb, message=status_msg))

                # ~15-20 fps cap to keep CPU cool on office PC
                time.sleep(0.04)
        finally:
            if cap is not None:
                cap.release()

    def _process_frame(self, frame_bgr: np.ndarray, annotated: np.ndarray) -> str:
        faces = self.face_engine.detect_faces(frame_bgr)
        for f in faces:
            x, y, w, h = f.bbox
            cv2.rectangle(annotated, (x, y), (x + w, y + h), (46, 204, 113), 2)

        ok, q_msg, face = self.face_engine.check_face_quality(frame_bgr, faces)
        if not ok or face is None:
            if len(faces) == 0:
                self.reset_state()
                return "Look at the camera to Check In / Check Out"
            return q_msg

        # Active liveness challenge in progress
        if self._liveness is not None and self._liveness_target is not None:
            emp_id, emp_name, score = self._liveness_target
            res = self._liveness.update(face)
            if res == "PENDING":
                prompt = f"Hi {emp_name}! Please turn your head {self._liveness.direction}"
                self._emit(
                    CameraEvent(
                        kind="LIVENESS_PROMPT",
                        message=prompt,
                        emp_id=emp_id,
                        emp_name=emp_name,
                        direction=self._liveness.direction,
                    )
                )
                return prompt
            if res == "PASSED":
                self._liveness = None
                self._liveness_target = None
                self._consensus.reset()
                self._emit(
                    CameraEvent(
                        kind="RECOGNISED",
                        frame_bgr=frame_bgr.copy(),
                        emp_id=emp_id,
                        emp_name=emp_name,
                        score=score,
                    )
                )
                return f"Recognised: {emp_name}"
            # FAILED
            self._liveness = None
            self._liveness_target = None
            self._consensus.reset()
            snap_path = save_punch_snapshot(
                self.base_dir, frame_bgr, f"emp{emp_id}", "liveness_failed", score
            )
            self.attendance_svc.record_flagged_attempt(
                reason="liveness_failed",
                photo_path=snap_path,
                best_emp_id=emp_id,
                best_score=score,
            )
            self._emit(
                CameraEvent(
                    kind="LIVENESS_FAILED",
                    message="Liveness check failed — please turn your head when prompted.",
                    emp_id=emp_id,
                    emp_name=emp_name,
                    score=score,
                )
            )
            return "Liveness check failed"

        # Normal recognition + consensus
        if not self.gallery.entries:
            return "No employees enrolled yet (open Admin to enrol staff)"

        threshold = self.settings.get_float("match_threshold", 0.363)
        margin = self.settings.get_float("match_margin", 0.05)
        req_frames = self.settings.get_int("consensus_frames", 5)
        if self._consensus.required_frames != req_frames:
            self._consensus.required_frames = req_frames

        probe = self.face_engine.extract_embedding(frame_bgr, face)
        cand = self.gallery.match(probe, threshold=threshold, margin=margin)

        if cand is None or not cand.passed:
            self._consensus.update(None, 0.0)
            self._unknown_streak += 1
            if self._unknown_streak >= 8:
                now = time.monotonic()
                if now - self._last_unknown_snapshot_ts >= 5.0:
                    self._last_unknown_snapshot_ts = now
                    best_id = cand.emp_id if cand else None
                    best_sc = cand.score if cand else 0.0
                    reason = cand.reason if cand and cand.reason == "low_confidence" else "unknown"
                    if cand and cand.score > 0.2:
                        reason = "low_confidence"
                    snap = save_punch_snapshot(self.base_dir, frame_bgr, "unknown", reason, best_sc)
                    self.attendance_svc.record_flagged_attempt(
                        reason=reason,
                        photo_path=snap,
                        best_emp_id=best_id,
                        best_score=best_sc,
                    )
                    self._emit(
                        CameraEvent(
                            kind="UNKNOWN_FACE",
                            message="Face not recognised",
                            score=best_sc,
                        )
                    )
                self._unknown_streak = 0
            return "Face not recognised — hold steady"

        self._unknown_streak = 0
        reached, matched_id, avg_score = self._consensus.update(cand.emp_id, cand.score)
        if not reached or matched_id is None:
            return f"Identifying {cand.emp_name}..."

        # Check cooldown before starting liveness or countdown
        in_cd, rem = self.attendance_svc.is_in_cooldown(matched_id)
        if in_cd:
            self._consensus.reset()
            self._emit(
                CameraEvent(
                    kind="COOLDOWN",
                    emp_id=matched_id,
                    emp_name=cand.emp_name,
                    message=f"{cand.emp_name}: Already punched. Wait {rem}s.",
                )
            )
            return f"Wait {rem}s..."

        if self.settings.get_bool("liveness_enabled", True):
            direction = random.choice(["LEFT", "RIGHT"])
            self._liveness = LivenessChallenge(
                direction=direction,
                baseline_yaw=face.yaw_ratio,
            )
            self._liveness_target = (matched_id, cand.emp_name, avg_score)
            prompt = f"Hi {cand.emp_name}! Please turn your head {direction}"
            self._emit(
                CameraEvent(
                    kind="LIVENESS_PROMPT",
                    message=prompt,
                    emp_id=matched_id,
                    emp_name=cand.emp_name,
                    direction=direction,
                )
            )
            return prompt

        self._consensus.reset()
        self._emit(
            CameraEvent(
                kind="RECOGNISED",
                frame_bgr=frame_bgr.copy(),
                emp_id=matched_id,
                emp_name=cand.emp_name,
                score=avg_score,
            )
        )
        return f"Recognised: {cand.emp_name}"
