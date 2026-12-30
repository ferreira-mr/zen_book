"""Cross-platform Kindle USB drive detection and metadata.calibre updater."""

from __future__ import annotations

import json
import os
import string
from datetime import datetime, timezone
from pathlib import Path

from bookforge.config import BookConfig, sanitize_filename
from bookforge.kindle.covers import extract_azw3_identifiers


def detect_kindle_drives() -> list[Path]:
    """Detect mounted USB drives containing a Kindle `documents/` folder."""
    found: list[Path] = []
    if os.name == "nt":
        for letter in string.ascii_uppercase:
            if letter == "C":
                continue
            drive = Path(f"{letter}:\\")
            if (drive / "documents").is_dir():
                found.append(drive)
    else:
        for root in (Path("/media"), Path("/run/media"), Path("/Volumes")):
            if root.is_dir():
                for sub in sorted(root.iterdir()):
                    if (sub / "documents").is_dir():
                        found.append(sub)
    return found


def resolve_kindle_drive(target_drive: str | None = None) -> Path | None:
    if target_drive:
        path = Path(target_drive)
        if not path.is_absolute() and os.name == "nt":
            path = Path(f"{target_drive.rstrip(':')}:\\")
        return path
    drives = detect_kindle_drives()
    return drives[0] if drives else None


def resolve_dest_folder(docs_dir: Path, cfg: BookConfig, book_file: Path) -> Path:
    """Resolve destination subfolder inside Kindle `documents/` from existing .sdr or book.yaml."""
    stem = book_file.stem
    for sdr in docs_dir.rglob(f"{stem}.sdr"):
        if sdr.is_dir() and sdr.parent != docs_dir:
            return sdr.parent
    for existing in docs_dir.rglob(book_file.name):
        if existing.is_file() and existing.parent != docs_dir:
            return existing.parent
    if cfg.kindle.category:
        cat_dir = docs_dir / sanitize_filename(cfg.kindle.category)
        cat_dir.mkdir(parents=True, exist_ok=True)
        return cat_dir
    return docs_dir


def update_metadata_calibre(
    kindle_drive: Path,
    target_file: Path,
    *,
    title: str = "",
    author: str = "",
) -> bool:
    """Update `metadata.calibre` at Kindle root if present, using current UTC timestamp."""
    meta_path = kindle_drive / "metadata.calibre"
    if not meta_path.is_file():
        return False
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8", errors="ignore"))
        if not isinstance(data, list):
            return False
        rel_lpath = target_file.relative_to(kindle_drive).as_posix()
        now_iso = datetime.now(timezone.utc).isoformat()
        azw_ids = extract_azw3_identifiers(target_file)
        uuid_str = next((i for i in azw_ids if not i.startswith("calibre:") and len(i) > 20), "")

        record = next(
            (item for item in data if item.get("lpath") in (rel_lpath, f"documents/{target_file.name}")),
            None,
        )
        if record is None:
            record = {
                "user_metadata": {},
                "series_index": None,
                "title_sort": None,
                "publisher": None,
                "series": None,
                "pages": None,
                "comments": None,
                "pubdate": now_iso,
                "languages": ["por"],
                "thumbnail": None,
                "rating": None,
                "last_modified": now_iso,
                "book_producer": "BookForge",
                "tags": [],
                "cover": None,
                "link_maps": {},
                "db_id": None,
                "publication_type": None,
                "timestamp": now_iso,
                "rights": None,
                "user_categories": {},
                "author_sort_map": {},
            }
            data.append(record)

        record["title"] = title or target_file.stem
        record["authors"] = [author] if author else ["Autor Desconhecido"]
        record["author_sort"] = author or "Desconhecido"
        record["lpath"] = rel_lpath
        record["size"] = target_file.stat().st_size
        record["last_modified"] = now_iso
        if uuid_str:
            record["uuid"] = uuid_str
            record["application_id"] = uuid_str
            record["identifiers"] = {"mobi-asin": uuid_str}
        record["mime"] = (
            "application/x-mobi8-ebook" if target_file.suffix.lower() == ".azw3" else "application/pdf"
        )
        meta_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return True
    except Exception:
        return False
