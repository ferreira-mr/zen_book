"""Unicode-safe OpenCV image I/O for Windows paths containing accents/spaces."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np


def imread_unicode(path: Path, flags: int = cv2.IMREAD_COLOR) -> np.ndarray:
    """Read an image from any path (including non-ASCII Windows paths)."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"Image file not found: {p}")
    data = np.fromfile(str(p), dtype=np.uint8)
    img = cv2.imdecode(data, flags)
    if img is None:
        raise ValueError(f"Could not decode image: {p}")
    return img


def imwrite_unicode(path: Path, image: np.ndarray, *, quality: int = 95) -> Path:
    """Write an image to any path (including non-ASCII Windows paths)."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    ext = p.suffix.lower() or ".png"
    params: list[int] = []
    if ext in (".jpg", ".jpeg"):
        params = [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)]
    ok, buf = cv2.imencode(ext, image, params)
    if not ok:
        raise OSError(f"Failed to encode image as {ext}: {p}")
    p.write_bytes(buf.tobytes())
    return p
