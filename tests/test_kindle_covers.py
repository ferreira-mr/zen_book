"""Tests for Kindle cover extraction (PDF, EPUB, AZW3) and thumbnail injection."""

from __future__ import annotations

import json
import struct
from pathlib import Path

from PIL import Image

from bookforge.config import BookConfig
from bookforge.kindle.covers import (
    extract_azw3_identifiers,
    extract_cover_image,
    generate_and_inject_thumbnails,
)
from bookforge.kindle.device import update_metadata_calibre


def test_extract_cover_from_pdf(tmp_path: Path, make_digital_pdf) -> None:
    pdf = make_digital_pdf(tmp_path / "demo.pdf", ["Cover Title\nBy Author"], with_image=True)
    cov = extract_cover_image(pdf)
    assert cov is not None
    assert cov.width > 100 and cov.height > 100


def test_extract_cover_from_epub(tmp_path: Path, make_sample_epub) -> None:
    epub = make_sample_epub(tmp_path / "demo.epub")
    cov = extract_cover_image(epub)
    assert cov is not None
    assert cov.size == (320, 440)


def test_extract_azw3_identifiers_minimal_header(tmp_path: Path) -> None:
    asin = b"B0TEST1234"
    rec = struct.pack(">II", 113, 8 + len(asin)) + asin
    exth = b"EXTH" + struct.pack(">II", 12 + len(rec), 1) + rec
    azw = tmp_path / "book.azw3"
    azw.write_bytes(b"\x00" * 64 + exth)
    ids = extract_azw3_identifiers(azw)
    assert "B0TEST1234" in ids


def test_inject_thumbnails_and_update_metadata(tmp_path: Path) -> None:
    kindle_root = tmp_path / "kindle"
    docs_dir = kindle_root / "documents" / "Tech"
    docs_dir.mkdir(parents=True)
    book_file = docs_dir / "Demo.pdf"
    book_file.write_bytes(b"%PDF-1.4 mock content")
    (kindle_root / "metadata.calibre").write_text("[]", encoding="utf-8")

    img = Image.new("RGB", (400, 600), (10, 40, 80))
    written = generate_and_inject_thumbnails(
        book_file,
        img,
        [kindle_root / "system" / "thumbnails", kindle_root / "system" / "bookcovers"],
        asin="B0MOCK0001",
        kindle_drive=kindle_root,
    )
    assert written > 0
    assert (kindle_root / "system" / "thumbnails" / "thumbnail_B0MOCK0001_EBOK_portrait.jpg").is_file()
    assert (kindle_root / "system" / "bookcovers" / "B0MOCK0001.jpg").is_file()

    cfg = BookConfig(slug="demo", title="Demo", author="Author")
    assert update_metadata_calibre(kindle_root, book_file, title=cfg.title, author=cfg.author) is True
    data = json.loads((kindle_root / "metadata.calibre").read_text(encoding="utf-8"))
    assert len(data) == 1
    assert data[0]["title"] == "Demo"
