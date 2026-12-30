"""Plan a book into deterministic work units inside state/manifest.json."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from bookforge.config import BookConfig, find_original_source
from bookforge.ingest.inspector import inspect_source
from bookforge.state import (
    BookManifest,
    UnitRecord,
    UnitType,
    load_manifest,
    save_manifest,
    update_progress_md,
    utc_now_iso,
)


def plan_book(
    book_dir: Path,
    cfg: BookConfig,
    *,
    unit_type: str = "auto",
    page_offset: int = 0,
    skip_blank: bool = True,
    force: bool = False,
) -> dict[str, Any]:
    """Generate or refresh the atomic work queue for a book."""
    book_dir = Path(book_dir).resolve()
    existing = load_manifest(book_dir)
    if existing.units and not force:
        return {
            "ok": True,
            "slug": cfg.slug,
            "skipped_existing": True,
            "message": "Manifest already has planned units. Use --force to regenerate.",
            "stats": existing.stats(),
        }

    src = find_original_source(book_dir, cfg)
    now = utc_now_iso()
    units: list[UnitRecord] = []
    resolved_type: UnitType = "page" if cfg.engine == "typst" else "chapter"
    inspection: dict[str, Any] | None = None

    if src is not None:
        inspection = inspect_source(src)
        if unit_type == "auto":
            resolved_type = "page" if inspection["recommended_unit_type"] == "page" else "chapter"
        else:
            resolved_type = "chapter" if unit_type == "chapter" else "page"

        if inspection["format"] == "epub":
            resolved_type = "chapter"
            ext = ".typ" if cfg.engine == "typst" else ".tex"
            for chap in inspection["chapters"]:
                idx = int(chap["index"])
                uid = f"ch_{idx:04d}"
                out_rel = f"source/chapters/{uid}{ext}"
                out_exists = (book_dir / out_rel).is_file()
                status = "completed" if out_exists else ("skipped" if skip_blank and chap["word_count"] == 0 else "pending")
                units.append(
                    UnitRecord(
                        id=uid,
                        index=idx,
                        title=str(chap["title"]),
                        source_file=out_rel,
                        status=status,  # type: ignore[arg-type]
                        updated_at=now,
                        note=f"source_href={chap['href']}; words={chap['word_count']}",
                    )
                )
        else:
            # PDF source
            blank_set = set(inspection.get("blank_pages", [])) if skip_blank else set()
            dup_map = {d["page"]: d["duplicate_of"] for d in inspection.get("duplicate_pages", [])}
            toc = inspection.get("toc", [])

            if resolved_type == "chapter" and toc:
                level1 = [t for t in toc if t["level"] == 1] or toc
                ext = ".typ" if cfg.engine == "typst" else ".tex"
                page_count = int(inspection["page_count"])
                for idx, entry in enumerate(level1, start=1):
                    start_p = int(entry["page"])
                    end_p = (int(level1[idx]["page"]) - 1) if idx < len(level1) else page_count
                    uid = f"ch_{idx:04d}"
                    out_rel = f"source/chapters/{uid}{ext}"
                    status = "completed" if (book_dir / out_rel).is_file() else "pending"
                    units.append(
                        UnitRecord(
                            id=uid,
                            index=idx,
                            book_page=start_p + page_offset if start_p + page_offset > 0 else None,
                            title=str(entry["title"]),
                            source_file=out_rel,
                            status=status,  # type: ignore[arg-type]
                            updated_at=now,
                            note=f"pdf_pages={start_p}-{max(start_p, end_p)}",
                        )
                    )
            else:
                resolved_type = "page"
                ext = ".typ" if cfg.engine == "typst" else ".tex"
                for p in range(1, int(inspection["page_count"]) + 1):
                    uid = f"page_{p:04d}"
                    out_rel = f"source/pages/{uid}{ext}"
                    bpage = p + page_offset
                    note = ""
                    if (book_dir / out_rel).is_file():
                        status = "completed"
                    elif p in blank_set:
                        status = "skipped"
                        note = "blank_page"
                    elif p in dup_map:
                        status = "skipped"
                        note = f"duplicate_of_page_{dup_map[p]:04d}"
                    else:
                        status = "pending"
                    units.append(
                        UnitRecord(
                            id=uid,
                            index=p,
                            book_page=bpage if bpage > 0 else None,
                            title=f"Página {bpage if bpage > 0 else p}",
                            source_file=out_rel,
                            status=status,  # type: ignore[arg-type]
                            updated_at=now,
                            note=note,
                        )
                    )
    else:
        # Fallback: discover existing source files in source/pages or source/chapters
        source_dir = book_dir / "source"
        for sub, u_type in (("pages", "page"), ("chapters", "chapter")):
            d = source_dir / sub
            if not d.is_dir():
                continue
            files = sorted(f for f in d.iterdir() if f.is_file() and f.suffix.lower() in {".typ", ".tex"})
            if files:
                resolved_type = u_type  # type: ignore[assignment]
                for idx, f in enumerate(files, start=1):
                    units.append(
                        UnitRecord(
                            id=f.stem,
                            index=idx,
                            book_page=idx if u_type == "page" else None,
                            title=f.stem.replace("-", " ").replace("_", " ").title(),
                            source_file=f.relative_to(book_dir).as_posix(),
                            status="completed",
                            updated_at=now,
                        )
                    )
                break

    manifest = BookManifest(
        schema_version=2,
        unit_type=resolved_type,
        page_offset=page_offset,
        units=units,
    )
    save_manifest(book_dir, manifest)
    update_progress_md(book_dir, cfg, manifest)

    return {
        "ok": True,
        "slug": cfg.slug,
        "unit_type": resolved_type,
        "page_offset": page_offset,
        "stats": manifest.stats(),
        "source_type": inspection["source_type"] if inspection else "source_only",
    }
