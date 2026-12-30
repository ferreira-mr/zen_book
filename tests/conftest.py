"""Shared pytest fixtures for BookForge 2.0 tests."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pymupdf
import pytest
from PIL import Image, ImageDraw

from bookforge.config import find_project_root


@pytest.fixture
def isolated_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Create an isolated BookForge workspace with symlinked/copied templates."""
    real_root = find_project_root()
    (tmp_path / "library").mkdir(parents=True)
    (tmp_path / "pyproject.toml").write_text("[project]\nname='bookforge'\n", encoding="utf-8")
    import shutil

    shutil.copytree(real_root / "templates", tmp_path / "templates")
    monkeypatch.setenv("BOOKFORGE_ROOT", str(tmp_path))
    return tmp_path


@pytest.fixture
def make_digital_pdf():
    def _create(path: Path, pages_text: list[str], *, toc: list[list] | None = None, with_image: bool = False) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        doc = pymupdf.open()
        img_bytes: bytes | None = None
        if with_image:
            img = Image.new("RGB", (240, 200), (30, 80, 160))
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            img_bytes = buf.getvalue()

        for text in pages_text:
            page = doc.new_page(width=595, height=842)
            if text:
                page.insert_textbox(pymupdf.Rect(50, 60, 545, 780), text, fontsize=11)
            if img_bytes is not None:
                # Reusing the same image stream across pages tests xref deduplication
                page.insert_image(pymupdf.Rect(100, 500, 340, 700), stream=img_bytes)

        if toc:
            doc.set_toc(toc)
        doc.save(str(path))
        doc.close()
        return path

    return _create


@pytest.fixture
def make_scanned_pdf():
    def _create(path: Path, num_pages: int = 3, *, duplicate_page_2: bool = False) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        doc = pymupdf.open()
        for i in range(num_pages):
            img = Image.new("RGB", (400, 560), (245, 240, 230))
            draw = ImageDraw.Draw(img)
            seed = 0 if (duplicate_page_2 and i == 1) else i
            for y in range(60, 480, 28):
                draw.rectangle((40, y, 360 - seed * 15, y + 6), fill=(30, 30, 30))
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            page = doc.new_page(width=400, height=560)
            page.insert_image(page.rect, stream=buf.getvalue())
        doc.save(str(path))
        doc.close()
        return path

    return _create


@pytest.fixture
def make_sample_epub():
    def _create(path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        img = Image.new("RGB", (320, 440), (120, 36, 36))
        buf = io.BytesIO()
        img.save(buf, format="JPEG")
        cover_bytes = buf.getvalue()

        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
            zf.writestr(
                "META-INF/container.xml",
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>'
                "</container>",
            )
            zf.writestr(
                "OEBPS/content.opf",
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">'
                '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
                '<dc:identifier id="uid">urn:uuid:1234</dc:identifier>'
                "<dc:title>Sample EPUB</dc:title>"
                "<dc:creator>Test Author</dc:creator>"
                "<dc:language>en</dc:language>"
                "</metadata>"
                "<manifest>"
                '<item id="cov" href="images/cover.jpg" media-type="image/jpeg" properties="cover-image"/>'
                '<item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>'
                '<item id="ch2" href="ch2.xhtml" media-type="application/xhtml+xml"/>'
                "</manifest>"
                '<spine><itemref idref="ch1"/><itemref idref="ch2"/></spine>'
                "</package>",
            )
            zf.writestr("OEBPS/images/cover.jpg", cover_bytes)
            zf.writestr(
                "OEBPS/ch1.xhtml",
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Ch1</title></head>'
                "<body><h1>Chapter One</h1><p>Learning Outcomes for software architecture.</p>"
                '<p><img src="images/cover.jpg" alt="Cover"/></p></body></html>',
            )
            zf.writestr(
                "OEBPS/ch2.xhtml",
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Ch2</title></head>'
                "<body><h1>Chapter Two</h1><p>Testing and verification principles.</p></body></html>",
            )
        return path

    return _create
