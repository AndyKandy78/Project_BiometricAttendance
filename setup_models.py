"""Download and verify YuNet and SFace ONNX models from the OpenCV Model Zoo."""

from __future__ import annotations

import hashlib
import sys
import urllib.request
from pathlib import Path

MODELS = {
    "face_detection_yunet_2023mar.onnx": {
        "url": "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
        "sha256": "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    },
    "face_recognition_sface_2021dec.onnx": {
        "url": "https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx",
        "sha256": "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
    },
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def download_models(models_dir: Path | None = None, verify_checksum: bool = True) -> bool:
    target_dir = models_dir or (Path(__file__).resolve().parent / "models")
    target_dir.mkdir(parents=True, exist_ok=True)

    all_ok = True
    for filename, meta in MODELS.items():
        dest = target_dir / filename
        expected = meta["sha256"]
        if dest.exists():
            actual = sha256_file(dest)
            if not verify_checksum or actual == expected:
                print(f"[OK] {filename} already present (sha256: {actual[:12]}...)")
                continue
            print(f"[WARN] {filename} checksum mismatch ({actual} != {expected}), re-downloading...")

        print(f"Downloading {filename} from {meta['url']} ...")
        try:
            urllib.request.urlretrieve(meta["url"], dest)
        except Exception as exc:
            print(f"[ERROR] Failed to download {filename}: {exc}")
            print(f"Manual download URL: {meta['url']}")
            print(f"Save it to: {dest}")
            all_ok = False
            continue

        actual = sha256_file(dest)
        if verify_checksum and actual != expected:
            print(f"[ERROR] Checksum mismatch for {filename}!")
            print(f"  Expected: {expected}")
            print(f"  Actual:   {actual}")
            all_ok = False
        else:
            print(f"[OK] {filename} downloaded and verified (sha256: {actual[:12]}...)")

    return all_ok


if __name__ == "__main__":
    ok = download_models()
    sys.exit(0 if ok else 1)
