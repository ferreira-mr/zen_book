"""Tests for imaging I/O (Unicode paths), deskew, clean, render, and figure deduplication."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from bookforge.imaging.clean import clean_scanned_page
from bookforge.imaging.deskew import deskew_image
from bookforge.imaging.io import imread_unicode, imwrite_unicode
from bookforge.imaging.pdf_render import render_pdf_pages
from bookforge.ingest.extractor import extract_source_figures


def test_unicode_path_io(tmp_path: Path) -> None:
    target = tmp_path / "página_ação" / "teste_çã.png"
    img = np.full((100, 120, 3), 200, dtype=np.uint8)
    imwrite_unicode(target, img)
    loaded = imread_unicode(target)
    assert loaded.shape == (100, 120, 3)


def test_deskew_and_clean_modes(tmp_path: Path) -> None:
    # Build synthetic skewed text page
    canvas = np.full((600, 500, 3), 240, dtype=np.uint8)
    for y in range(100, 500, 35):
        cv2.rectangle(canvas, (50, y), (450, y + 8), (20, 20, 20), -1)
    rot_m = cv2.getRotationMatrix2D((250, 300), 5.0, 1.0)
    skewed = cv2.warpAffine(canvas, rot_m, (500, 600), borderValue=(240, 240, 240))
    src = tmp_path / "skewed.png"
    imwrite_unicode(src, skewed)

    deskewed = tmp_path / "deskewed.png"
    angle = deskew_image(src, deskewed)
    assert abs(angle) > 1.0
    assert deskewed.is_file()

    for mode in ("enhanced_grayscale", "pure_white_bg", "binarized"):
        out = tmp_path / f"clean_{mode}.png"
        clean_scanned_page(deskewed, out, mode=mode)  # type: ignore[arg-type]
        arr = imread_unicode(out, flags=cv2.IMREAD_GRAYSCALE)
        if mode == "pure_white_bg":
            # Background must be bright white, never wrapped around to near-black by uint8 overflow
            assert float(np.median(arr)) > 240.0


def test_render_pdf_pages_and_deduplicated_figures(tmp_path: Path, make_digital_pdf) -> None:
    pdf = make_digital_pdf(
        tmp_path / "book.pdf",
        ["Page 1 text " * 20, "Page 2 text " * 20],
        with_image=True,
    )
    rendered = render_pdf_pages(pdf, [1, 2], tmp_path / "imgs", dpi=96)
    assert len(rendered) == 2
    assert all(p.is_file() for p in rendered)

    figs = extract_source_figures(pdf, tmp_path / "figs", min_width=150, min_height=150)
    # Same image inserted on 2 pages should be extracted only once (dedup by xref)
    assert len(figs) == 1
