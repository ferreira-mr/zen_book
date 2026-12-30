"""Background normalization and shadow removal for scanned pages."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import cv2
import numpy as np

from bookforge.imaging.io import imread_unicode, imwrite_unicode

CleanMode = Literal["enhanced_grayscale", "pure_white_bg", "binarized"]


def clean_scanned_page(
    input_path: Path,
    output_path: Path,
    mode: CleanMode = "enhanced_grayscale",
) -> Path:
    """Remove spine shadows and normalize background illumination."""
    img = imread_unicode(input_path)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img

    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (51, 51))
    background = cv2.morphologyEx(gray, cv2.MORPH_DILATE, kernel)
    background = cv2.medianBlur(background, 21)

    diff = 255 - cv2.absdiff(gray, background)
    norm = np.empty_like(diff, dtype=np.uint8)
    cv2.normalize(diff, norm, alpha=0, beta=255, norm_type=cv2.NORM_MINMAX, dtype=cv2.CV_8UC1)

    if mode == "binarized":
        _, result = cv2.threshold(norm, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    elif mode == "pure_white_bg":
        # Multiply in float32 to avoid uint8 overflow wrap-around before clipping.
        scaled = np.clip(norm.astype(np.float32) * 1.15, 0.0, 255.0).astype(np.uint8)
        scaled[scaled > 230] = 255
        result = scaled
    else:
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        result = clahe.apply(norm)

    return imwrite_unicode(output_path, result)
