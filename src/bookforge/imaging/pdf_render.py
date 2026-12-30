"""Efficient batch PDF page rendering (single document open)."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

import pymupdf


def render_pdf_pages(
    pdf_path: Path,
    pages: Iterable[int],
    output_dir: Path,
    *,
    dpi: int = 160,
    overwrite: bool = False,
) -> list[Path]:
    """Render 1-indexed PDF pages to PNG files, opening the document once."""
    pdf_path = Path(pdf_path).resolve()
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    if dpi <= 0:
        raise ValueError(f"dpi must be positive, got {dpi}")

    rendered: list[Path] = []
    zoom = dpi / 72.0
    mat = pymupdf.Matrix(zoom, zoom)

    with pymupdf.open(str(pdf_path)) as doc:
        total = len(doc)
        for page_num in pages:
            if page_num < 1 or page_num > total:
                raise ValueError(f"Page {page_num} out of bounds (1..{total}) for {pdf_path.name}")
            out_png = output_dir / f"page_{page_num:04d}.png"
            if out_png.is_file() and not overwrite:
                rendered.append(out_png)
                continue
            pix = doc[page_num - 1].get_pixmap(matrix=mat, alpha=False)
            pix.save(str(out_png))
            rendered.append(out_png)
    return rendered
