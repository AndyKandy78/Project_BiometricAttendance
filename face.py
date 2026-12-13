"""Face detection (YuNet), recognition (SFace), quality checks, and active liveness."""

from __future__ import annotations

import logging
import math
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from db import Database

logger = logging.getLogger(__name__)

YUNET_FILENAME = "face_detection_yunet_2023mar.onnx"
SFACE_FILENAME = "face_recognition_sface_2021dec.onnx"


class ModelsMissingError(RuntimeError):
    """Raised when YuNet or SFace ONNX model files are missing."""


@dataclass
class DetectedFace:
    bbox: tuple[int, int, int, int]  # x, y, w, h
    right_eye: tuple[float, float]
    left_eye: tuple[float, float]
    nose: tuple[float, float]
    mouth_right: tuple[float, float]
    mouth_left: tuple[float, float]
    score: float
    raw_row: np.ndarray

    @property
    def yaw_ratio(self) -> float:
        """Normalized horizontal nose offset relative to eye midpoint."""
        mid_x = (self.right_eye[0] + self.left_eye[0]) / 2.0
        iod = math.hypot(
            self.left_eye[0] - self.right_eye[0],
            self.left_eye[1] - self.right_eye[1],
        )
        return (self.nose[0] - mid_x) / max(iod, 1.0)

    def landmark_vector(self) -> np.ndarray:
        return np.array(
            [
                self.right_eye[0], self.right_eye[1],
                self.left_eye[0], self.left_eye[1],
                self.nose[0], self.nose[1],
            ],
            dtype=np.float32,
        )


def cosine_similarity(vec_a: np.ndarray, vec_b: np.ndarray) -> float:
    """Compute cosine similarity between two 1D embedding vectors."""
    a = vec_a.reshape(-1).astype(np.float32)
    b = vec_b.reshape(-1).astype(np.float32)
    na = float(np.linalg.norm(a))
    nb = float(np.linalg.norm(b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return float(np.dot(a, b) / (na * nb))


def compute_blur_score(frame_bgr: np.ndarray, bbox: tuple[int, int, int, int]) -> float:
    """Return variance of Laplacian on the face ROI (higher = sharper)."""
    h_img, w_img = frame_bgr.shape[:2]
    x, y, w, h = bbox
    x1 = max(0, x)
    y1 = max(0, y)
    x2 = min(w_img, x + w)
    y2 = min(h_img, y + h)
    if x2 <= x1 or y2 <= y1:
        return 0.0
    roi = frame_bgr[y1:y2, x1:x2]
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


class FaceEngine:
    """Wraps OpenCV YuNet detector and SFace recognizer."""

    def __init__(self, models_dir: str | Path) -> None:
        self.models_dir = Path(models_dir)
        self.yunet_path = self.models_dir / YUNET_FILENAME
        self.sface_path = self.models_dir / SFACE_FILENAME
        self._verify_models()

        self.detector = cv2.FaceDetectorYN.create(
            str(self.yunet_path),
            "",
            (640, 480),
            score_threshold=0.85,
            nms_threshold=0.3,
            top_k=5000,
        )
        self.recognizer = cv2.FaceRecognizerSF.create(str(self.sface_path), "")

    def _verify_models(self) -> None:
        missing = []
        if not self.yunet_path.exists():
            missing.append(str(self.yunet_path))
        if not self.sface_path.exists():
            missing.append(str(self.sface_path))
        if missing:
            raise ModelsMissingError(
                "Required face recognition model files are missing:\n"
                + "\n".join(f" - {m}" for m in missing)
                + "\n\nPlease run 'python setup_models.py' (or see README.md for manual download URLs)."
            )

    def detect_faces(self, frame_bgr: np.ndarray) -> list[DetectedFace]:
        if frame_bgr is None or frame_bgr.size == 0:
            return []
        h, w = frame_bgr.shape[:2]
        self.detector.setInputSize((w, h))
        _, raw_faces = self.detector.detect(frame_bgr)
        if raw_faces is None or len(raw_faces) == 0:
            return []

        results: list[DetectedFace] = []
        for row in raw_faces:
            bx, by, bw, bh = int(row[0]), int(row[1]), int(row[2]), int(row[3])
            results.append(
                DetectedFace(
                    bbox=(bx, by, bw, bh),
                    right_eye=(float(row[4]), float(row[5])),
                    left_eye=(float(row[6]), float(row[7])),
                    nose=(float(row[8]), float(row[9])),
                    mouth_right=(float(row[10]), float(row[11])),
                    mouth_left=(float(row[12]), float(row[13])),
                    score=float(row[14]),
                    raw_row=row,
                )
            )
        return results

    def check_face_quality(
        self,
        frame_bgr: np.ndarray,
        faces: list[DetectedFace],
        min_face_width: int = 120,
        min_blur_var: float = 45.0,
    ) -> tuple[bool, str, DetectedFace | None]:
        if len(faces) == 0:
            return False, "No face detected", None
        if len(faces) > 1:
            return False, "Multiple faces in frame — one person at a time", None
        face = faces[0]
        if face.bbox[2] < min_face_width:
            return False, f"Please step closer (face width {face.bbox[2]}px < {min_face_width}px)", face
        blur_var = compute_blur_score(frame_bgr, face.bbox)
        if blur_var < min_blur_var:
            return False, "Image too blurry — hold steady", face
        return True, "OK", face

    def extract_embedding(self, frame_bgr: np.ndarray, face: DetectedFace) -> np.ndarray:
        aligned = self.recognizer.alignCrop(frame_bgr, face.raw_row)
        feat = self.recognizer.feature(aligned)
        vec = feat.reshape(-1).astype(np.float32)
        norm = float(np.linalg.norm(vec))
        if norm > 0:
            vec = vec / norm
        return vec


@dataclass
class MatchCandidate:
    emp_id: int
    emp_name: str
    score: float
    second_best_score: float
    passed: bool
    reason: str


class FaceGallery:
    """In-memory gallery of enrolled employee embeddings loaded from SQLite."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self.entries: dict[int, dict[str, Any]] = {}
        self.reload()

    def reload(self) -> None:
        rows = self.db.query_all(
            """
            SELECT fe.emp_id, fe.embedding, fe.is_average, fe.thumb_path, e.name
            FROM face_embeddings fe
            JOIN employees e ON e.id = fe.emp_id
            WHERE e.active = 1 AND e.consent_given = 1
            """
        )
        new_entries: dict[int, dict[str, Any]] = {}
        for r in rows:
            eid = r["emp_id"]
            vec = np.frombuffer(r["embedding"], dtype=np.float32).copy()
            entry = new_entries.setdefault(
                eid,
                {"name": r["name"], "vectors": [], "thumb_path": ""},
            )
            entry["vectors"].append(vec)
            if r["thumb_path"] and not entry["thumb_path"]:
                entry["thumb_path"] = r["thumb_path"]
        self.entries = new_entries

    def match(
        self,
        probe_vec: np.ndarray,
        threshold: float = 0.363,
        margin: float = 0.05,
    ) -> MatchCandidate | None:
        if not self.entries:
            return None

        scores: list[tuple[float, int, str]] = []
        for eid, data in self.entries.items():
            best_for_emp = max(cosine_similarity(probe_vec, v) for v in data["vectors"])
            scores.append((best_for_emp, eid, data["name"]))

        scores.sort(key=lambda x: x[0], reverse=True)
        best_score, best_id, best_name = scores[0]
        second_score = scores[1][0] if len(scores) > 1 else 0.0

        if best_score < threshold:
            return MatchCandidate(
                emp_id=best_id,
                emp_name=best_name,
                score=best_score,
                second_best_score=second_score,
                passed=False,
                reason="below_threshold",
            )
        if len(scores) > 1 and (best_score - second_score) < margin:
            return MatchCandidate(
                emp_id=best_id,
                emp_name=best_name,
                score=best_score,
                second_best_score=second_score,
                passed=False,
                reason="ambiguous_margin",
            )
        return MatchCandidate(
            emp_id=best_id,
            emp_name=best_name,
            score=best_score,
            second_best_score=second_score,
            passed=True,
            reason="ok",
        )


class ConsensusTracker:
    """Requires N consecutive frames within a time window voting for the same emp_id."""

    def __init__(self, required_frames: int = 5, window_seconds: float = 1.5) -> None:
        self.required_frames = max(1, required_frames)
        self.window_seconds = window_seconds
        self.votes: deque[tuple[float, int | None, float]] = deque()

    def reset(self) -> None:
        self.votes.clear()

    def update(self, emp_id: int | None, score: float, now: float | None = None) -> tuple[bool, int | None, float]:
        t = time.monotonic() if now is None else now
        self.votes.append((t, emp_id, score))
        while self.votes and (t - self.votes[0][0]) > self.window_seconds:
            self.votes.popleft()

        if len(self.votes) < self.required_frames:
            return False, None, 0.0

        recent = list(self.votes)[-self.required_frames :]
        ids = [v[1] for v in recent]
        if ids[0] is not None and all(x == ids[0] for x in ids):
            avg_score = sum(v[2] for v in recent) / len(recent)
            return True, ids[0], avg_score
        return False, None, 0.0


class LivenessChallenge:
    """Active head-turn challenge + natural micro-movement check using 5 YuNet landmarks."""

    def __init__(
        self,
        direction: str,
        baseline_yaw: float,
        timeout_seconds: float = 7.0,
        yaw_delta_threshold: float = 0.14,
        min_landmark_motion: float = 6.0,
    ) -> None:
        self.direction = direction  # 'LEFT' or 'RIGHT'
        self.baseline_yaw = baseline_yaw
        self.started_at = time.monotonic()
        self.timeout_seconds = timeout_seconds
        self.yaw_delta_threshold = yaw_delta_threshold
        self.min_landmark_motion = min_landmark_motion
        self.prev_landmarks: np.ndarray | None = None
        self.cumulative_motion: float = 0.0

    def update(self, face: DetectedFace, now: float | None = None) -> str:
        """Return 'PENDING', 'PASSED', or 'FAILED'."""
        t = time.monotonic() if now is None else now
        if (t - self.started_at) > self.timeout_seconds:
            return "FAILED"

        lm = face.landmark_vector()
        if self.prev_landmarks is not None:
            self.cumulative_motion += float(np.linalg.norm(lm - self.prev_landmarks))
        self.prev_landmarks = lm

        delta = face.yaw_ratio - self.baseline_yaw
        turned_ok = (
            (self.direction == "LEFT" and delta <= -self.yaw_delta_threshold)
            or (self.direction == "RIGHT" and delta >= self.yaw_delta_threshold)
        )
        if turned_ok and self.cumulative_motion >= self.min_landmark_motion:
            return "PASSED"
        return "PENDING"


def save_enrolment_data(
    db: Database,
    base_dir: Path,
    emp_id: int,
    embeddings: list[np.ndarray],
    thumbnails_bgr: list[np.ndarray],
) -> int:
    """Store individual + averaged SFace embeddings and enrolment thumbnails."""
    if not embeddings:
        raise ValueError("No embeddings provided.")
    enroll_dir = base_dir / "photos" / "enrolment" / str(emp_id)
    enroll_dir.mkdir(parents=True, exist_ok=True)

    # Clear previous embeddings for re-enrolment
    db.execute("DELETE FROM face_embeddings WHERE emp_id = ?", (emp_id,))
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    saved_thumbs: list[str] = []
    for idx, (vec, img) in enumerate(zip(embeddings, thumbnails_bgr)):
        t_path = enroll_dir / f"enroll_{idx + 1}.jpg"
        cv2.imwrite(str(t_path), img, [int(cv2.IMWRITE_JPEG_QUALITY), 90])
        saved_thumbs.append(str(t_path))
        db.execute(
            """
            INSERT INTO face_embeddings(emp_id, embedding, is_average, thumb_path, created_at)
            VALUES (?, ?, 0, ?, ?)
            """,
            (emp_id, vec.astype(np.float32).tobytes(), str(t_path), now),
        )

    avg_vec = np.mean(np.stack(embeddings, axis=0), axis=0).astype(np.float32)
    norm = float(np.linalg.norm(avg_vec))
    if norm > 0:
        avg_vec = avg_vec / norm

    primary_thumb = saved_thumbs[0] if saved_thumbs else ""
    db.execute(
        """
        INSERT INTO face_embeddings(emp_id, embedding, is_average, thumb_path, created_at)
        VALUES (?, ?, 1, ?, ?)
        """,
        (emp_id, avg_vec.tobytes(), primary_thumb, now),
    )
    return len(embeddings)


def save_punch_snapshot(
    base_dir: Path,
    frame_bgr: np.ndarray,
    label: str,
    action: str,
    score: float,
    now_dt: datetime | None = None,
) -> str:
    """Save a JPEG snapshot under /photos/YYYY/MM/DD/ and return its path."""
    now_dt = now_dt or datetime.now()
    day_dir = base_dir / "photos" / f"{now_dt.year:04d}" / f"{now_dt.month:02d}" / f"{now_dt.day:02d}"
    day_dir.mkdir(parents=True, exist_ok=True)
    safe_action = action.replace(" ", "_").lower()
    fname = f"{label}_{safe_action}_{now_dt.strftime('%Y%m%d_%H%M%S')}_{score:.3f}.jpg"
    dest = day_dir / fname
    cv2.imwrite(str(dest), frame_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
    return str(dest)
