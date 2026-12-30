"""Atomic micro-batch claiming (parallel worker safe), preparation, and completion."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from bookforge.config import BookConfig, find_original_source
from bookforge.engines.typst_pdf import sync_typst_main_includes
from bookforge.imaging.clean import clean_scanned_page
from bookforge.imaging.deskew import deskew_image
from bookforge.imaging.pdf_render import render_pdf_pages
from bookforge.ingest.extractor import extract_epub_chapters, extract_pdf_text_pages
from bookforge.state import (
    VALID_UNIT_STATUSES,
    BookManifest,
    UnitRecord,
    load_glossary,
    match_glossary_terms,
    mutate_manifest,
    update_progress_md,
    utc_now_iso,
)

_PDF_RANGE_RE = re.compile(r"pdf_pages=(\d+)-(\d+)")


def _parse_pdf_range(unit: UnitRecord) -> tuple[int, int]:
    m = _PDF_RANGE_RE.search(unit.note)
    if m:
        return int(m.group(1)), int(m.group(2))
    return unit.index, unit.index


def next_batch(
    book_dir: Path,
    cfg: BookConfig,
    *,
    size: int = 4,
    worker: str = "agent",
    prepare: bool = True,
    deskew: bool = False,
    clean: bool = False,
    dpi: int = 160,
) -> dict[str, Any]:
    """Atomically claim the next `size` pending units for `worker` and prepare their inputs."""
    if size <= 0:
        raise ValueError("Batch size must be positive.")
    book_dir = Path(book_dir).resolve()

    def _claim(mf: BookManifest) -> tuple[list[UnitRecord], int]:
        claimed: list[UnitRecord] = []
        now = utc_now_iso()
        for unit in mf.units:
            if unit.status == "pending" and len(claimed) < size:
                unit.status = "in_progress"
                unit.worker = worker
                unit.updated_at = now
                claimed.append(UnitRecord.from_dict(unit.to_dict()))
        remaining = sum(1 for u in mf.units if u.status == "pending")
        return claimed, remaining

    claimed_units, remaining_pending = mutate_manifest(book_dir, _claim)
    if not claimed_units:
        return {
            "ok": True,
            "slug": cfg.slug,
            "worker": worker,
            "batch": [],
            "remaining_pending": remaining_pending,
            "glossary_matches": {},
        }

    src = find_original_source(book_dir, cfg)
    img_dir = book_dir / "intermediate" / "page_images"
    txt_dir = book_dir / "intermediate" / "text_raw"
    combined_text_parts: list[str] = []
    prepared_items: list[dict[str, Any]] = []

    is_scan_mode = cfg.mode == "transcribe-image"
    src_ext = src.suffix.lower() if src else ""

    for unit in claimed_units:
        input_image: str | None = None
        input_text: str | None = None

        if prepare and src is not None:
            if src_ext == ".pdf":
                if is_scan_mode:
                    rendered = render_pdf_pages(src, [unit.index], img_dir, dpi=dpi)
                    if rendered:
                        png = rendered[0]
                        if deskew:
                            deskew_image(png, png)
                        if clean:
                            clean_scanned_page(png, png, mode="enhanced_grayscale")
                        input_image = png.relative_to(book_dir).as_posix()
                else:
                    start_p, end_p = _parse_pdf_range(unit)
                    pages = list(range(start_p, end_p + 1))
                    extracted = extract_pdf_text_pages(src, pages, txt_dir)
                    if len(pages) == 1:
                        tpath = extracted[pages[0]]
                        input_text = tpath.relative_to(book_dir).as_posix()
                        combined_text_parts.append(tpath.read_text(encoding="utf-8", errors="ignore"))
                    else:
                        merged = txt_dir / f"{unit.id}.txt"
                        chunks = [
                            f"--- PDF page {p} ---\n{extracted[p].read_text(encoding='utf-8', errors='ignore').strip()}"
                            for p in pages
                        ]
                        merged_txt = "\n\n".join(chunks) + "\n"
                        merged.write_text(merged_txt, encoding="utf-8")
                        input_text = merged.relative_to(book_dir).as_posix()
                        combined_text_parts.append(merged_txt)
            elif src_ext == ".epub":
                res = extract_epub_chapters(src, txt_dir, chapter_indices={unit.index})
                if res:
                    tpath = Path(res[0]["file"])
                    input_text = tpath.relative_to(book_dir).as_posix()
                    combined_text_parts.append(tpath.read_text(encoding="utf-8", errors="ignore"))

        prepared_items.append(
            {
                "id": unit.id,
                "index": unit.index,
                "book_page": unit.book_page,
                "title": unit.title,
                "input_image": input_image,
                "input_text": input_text,
                "output_file": unit.source_file,
                "note": unit.note,
            }
        )

    glossary = load_glossary(book_dir)
    if combined_text_parts:
        glossary_matches = match_glossary_terms(glossary, "\n".join(combined_text_parts))
    else:
        glossary_matches = dict(glossary.terms)

    update_progress_md(book_dir, cfg)

    return {
        "ok": True,
        "slug": cfg.slug,
        "worker": worker,
        "engine": cfg.engine,
        "mode": cfg.mode,
        "remaining_pending": remaining_pending,
        "batch": prepared_items,
        "glossary_matches": glossary_matches,
        "rules_reminder": [
            "ZERO_TRUNCATION: never summarize, omit paragraphs, or leave TODO/placeholder markers.",
            "NO_ARTIFICIAL_LABELS: never prepend 'Nota:', 'Dica:', 'Aviso:', or emojis to original titles.",
            "ZERO_MICROFONTS: never shrink body font via #set text(size: ...) or override #set page(...) in units.",
            "CLEAN_PAGE_CHROME: strip repetitive headers and promotional URLs from original pages.",
        ],
    }


def complete_batch(
    book_dir: Path,
    cfg: BookConfig,
    unit_ids: list[str],
    *,
    status: str = "completed",
    note: str = "",
    sync_includes: bool = True,
) -> dict[str, Any]:
    """Update unit status atomically and optionally sync `source/main.typ` includes."""
    if status not in VALID_UNIT_STATUSES:
        raise ValueError(f"Invalid status {status!r}. Expected one of {sorted(VALID_UNIT_STATUSES)}.")
    book_dir = Path(book_dir).resolve()
    missing_outputs: list[str] = []
    unknown_ids: list[str] = []

    def _update(mf: BookManifest) -> list[str]:
        updated: list[str] = []
        now = utc_now_iso()
        for uid in unit_ids:
            unit = mf.get_unit(uid)
            if unit is None:
                unknown_ids.append(uid)
                continue
            if status in ("completed", "verified"):
                out_path = book_dir / unit.source_file
                if not out_path.is_file():
                    missing_outputs.append(unit.source_file)
                    continue
            unit.status = status  # type: ignore[assignment]
            unit.updated_at = now
            if note:
                unit.note = f"{unit.note}; {note}".strip("; ")
            if status != "in_progress":
                unit.worker = None
            updated.append(uid)
        return updated

    updated_ids = mutate_manifest(book_dir, _update)
    from bookforge.state import load_manifest

    manifest = load_manifest(book_dir)
    synced_file: str | None = None
    if sync_includes and cfg.engine == "typst" and updated_ids:
        synced_file = str(sync_typst_main_includes(book_dir, cfg, manifest))

    update_progress_md(book_dir, cfg, manifest)
    ok = not unknown_ids and not missing_outputs
    return {
        "ok": ok,
        "slug": cfg.slug,
        "updated": updated_ids,
        "unknown_ids": unknown_ids,
        "missing_outputs": missing_outputs,
        "synced_main": synced_file,
        "stats": manifest.stats(),
    }


def release_batch(
    book_dir: Path,
    cfg: BookConfig,
    *,
    worker: str | None = None,
    unit_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Release `in_progress` units back to `pending` so another worker can claim them."""
    book_dir = Path(book_dir).resolve()
    id_filter = set(unit_ids) if unit_ids else None

    def _release(mf: BookManifest) -> list[str]:
        released: list[str] = []
        now = utc_now_iso()
        for unit in mf.units:
            if unit.status != "in_progress":
                continue
            if worker is not None and unit.worker != worker:
                continue
            if id_filter is not None and unit.id not in id_filter:
                continue
            unit.status = "pending"
            unit.worker = None
            unit.updated_at = now
            released.append(unit.id)
        return released

    released_ids = mutate_manifest(book_dir, _release)
    update_progress_md(book_dir, cfg)
    return {"ok": True, "slug": cfg.slug, "released": released_ids}
