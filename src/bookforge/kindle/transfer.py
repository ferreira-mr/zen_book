"""USB transfer and generic cover synchronization for Amazon Kindle devices."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from bookforge.config import BookConfig, deliverable_filename
from bookforge.epub.azw3 import convert_epub_to_azw3
from bookforge.kindle.covers import extract_cover_image, generate_and_inject_thumbnails
from bookforge.kindle.device import (
    resolve_dest_folder,
    resolve_kindle_drive,
    update_metadata_calibre,
)


def _thumb_dirs(kindle_drive: Path) -> list[Path]:
    return [
        kindle_drive / "system" / "thumbnails",
        kindle_drive / ".system" / "thumbnails",
        kindle_drive / "system" / "bookcovers",
        kindle_drive / "amazon-cover-bug",
    ]


def send_book_to_kindle(
    book_dir: Path,
    cfg: BookConfig,
    *,
    target_drive: str | None = None,
    format_choice: str = "both",
    include_epub: bool = False,
    asin: str = "",
) -> dict[str, Any]:
    """Transfer a book's Kindle deliverables over USB and inject cover thumbnails."""
    dist_dir = Path(book_dir) / "dist"
    azw3_path = dist_dir / deliverable_filename(cfg, "Kindle", "azw3")
    epub_path = dist_dir / deliverable_filename(cfg, "Kindle", "epub")
    pdf_path = dist_dir / deliverable_filename(cfg, "Kindle", "pdf")

    if format_choice in ("azw3", "both", "all") and not azw3_path.is_file() and epub_path.is_file():
        ok, out_path, _msg = convert_epub_to_azw3(
            epub_path,
            azw3_path,
            title=cfg.title,
            author=cfg.author,
        )
        if ok and out_path:
            azw3_path = out_path

    to_send: list[Path] = []
    if format_choice in ("azw3", "both", "all") and azw3_path.is_file():
        to_send.append(azw3_path)
    if format_choice in ("pdf", "both", "all") and pdf_path.is_file():
        to_send.append(pdf_path)
    if include_epub and epub_path.is_file():
        to_send.append(epub_path)

    if not to_send:
        return {"ok": False, "error": f"No Kindle deliverables found in {dist_dir}"}

    kindle_drive = resolve_kindle_drive(target_drive)
    if kindle_drive is None:
        return {"ok": False, "error": "No Kindle USB drive detected. Specify --drive."}

    docs_dir = kindle_drive / "documents"
    docs_dir.mkdir(parents=True, exist_ok=True)
    effective_asin = asin or cfg.kindle.asin

    cover_img = None
    for cand in (azw3_path, pdf_path, epub_path):
        if cand.is_file():
            cover_img = extract_cover_image(cand)
            if cover_img is not None:
                break

    copied: list[str] = []
    thumbnails_written = 0
    for src in to_send:
        dest_dir = resolve_dest_folder(docs_dir, cfg, src)
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / src.name
        shutil.copy2(src, dest)
        update_metadata_calibre(kindle_drive, dest, title=cfg.title, author=cfg.author)
        copied.append(dest.relative_to(kindle_drive).as_posix())
        if cover_img is not None:
            thumbnails_written += generate_and_inject_thumbnails(
                dest, cover_img, _thumb_dirs(kindle_drive), asin=effective_asin, kindle_drive=kindle_drive
            )

    return {
        "ok": True,
        "drive": str(kindle_drive),
        "copied": copied,
        "thumbnails_written": thumbnails_written,
        "cover_found": cover_img is not None,
    }


def sync_kindle_covers(target_drive: str | None = None) -> dict[str, Any]:
    """Scan all books in a Kindle's `documents/` folder and refresh cover thumbnails."""
    kindle_drive = resolve_kindle_drive(target_drive)
    if kindle_drive is None:
        return {"ok": False, "error": "No Kindle USB drive detected. Specify --drive."}
    docs_dir = kindle_drive / "documents"
    if not docs_dir.is_dir():
        return {"ok": False, "error": f"Kindle documents folder not found: {docs_dir}"}

    t_dirs = _thumb_dirs(kindle_drive)
    processed = 0
    thumbnails_written = 0
    skipped: list[str] = []
    for f in sorted(docs_dir.rglob("*")):
        if not f.is_file() or f.suffix.lower() not in {".pdf", ".epub", ".azw3"}:
            continue
        if any(part in f.parts for part in ("dictionaries", "Downloads", ".cache")):
            continue
        cov = extract_cover_image(f)
        if cov is None:
            skipped.append(f.name)
            continue
        thumbnails_written += generate_and_inject_thumbnails(f, cov, t_dirs, kindle_drive=kindle_drive)
        processed += 1

    return {
        "ok": True,
        "drive": str(kindle_drive),
        "books_processed": processed,
        "thumbnails_written": thumbnails_written,
        "skipped": skipped,
    }
