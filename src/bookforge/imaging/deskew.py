"""Automatic deskewing for scanned book pages."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from bookforge.imaging.io import imread_unicode, imwrite_unicode


def detect_skew_angle(image: np.ndarray) -> float:
    """Detect the dominant text-line skew angle in degrees."""
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
    blur = cv2.GaussianBlur(gray, (9, 9), 0)
    thresh = cv2.adaptiveThreshold(
        blur, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 21, 10
    )
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (30, 3))
    dilated = cv2.dilate(thresh, kernel, iterations=2)
    contours, _ = cv2.findContours(dilated, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)

    angles: list[float] = []
    for c in contours:
        if cv2.contourArea(c) < 500:
            continue
        angle = float(cv2.minAreaRect(c)[-1])
        if angle < -45.0:
            angle = 90.0 + angle
        elif angle > 45.0:
            angle = angle - 90.0
        if abs(angle) < 15.0:
            angles.append(angle)

    return float(np.median(angles)) if angles else 0.0


def deskew_image(input_path: Path, output_path: Path) -> float:
    """Deskew a scanned page image and return the applied rotation angle in degrees."""
    img = imread_unicode(input_path)
    angle = detect_skew_angle(img)
    if abs(angle) < 0.2:
        imwrite_unicode(output_path, img)
        return 0.0

    h, w = img.shape[:2]
    center = (w / 2.0, h / 2.0)
    matrix = cv2.getRotationMatrix2D(center, angle, 1.0)
    rotated = cv2.warpAffine(
        img, matrix, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE
    )
    imwrite_unicode(output_path, rotated)
    return angle
