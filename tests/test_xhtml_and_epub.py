"""Tests for XHTML utilities, EpubBuilder, and validate_epub_archive."""

from __future__ import annotations

import zipfile
from pathlib import Path

from bookforge.epub.builder import EpubBuilder, EpubChapter
from bookforge.epub.xhtml import (
    find_markup_leaks,
    html_to_xhtml_fragment,
    validate_epub_archive,
    validate_xhtml,
    xhtml_document,
)


def test_html_to_xhtml_and_validation() -> None:
    frag = html_to_xhtml_fragment('<p>Tom & Jerry<br><img src="a.png"> &nbsp; ok</p>')
    assert "<br/>" in frag
    assert '<img src="a.png"/>' in frag
    assert "&amp;" in frag
    doc = xhtml_document("Test", frag)
    assert validate_xhtml(doc, "test.xhtml") is None


def test_find_markup_leaks() -> None:
    doc = xhtml_document("Test", '<p>Bad #text(fill: red)[hi] and \\textbf{oops}</p><pre>\\begin{x}</pre>')
    leaks = find_markup_leaks(doc)
    assert "chamada Typst" in leaks
    assert "comando LaTeX" in leaks


def test_epub_builder_and_validator(isolated_root: Path) -> None:
    out = isolated_root / "sample.epub"
    builder = EpubBuilder(slug="demo-book", title="Demo & Test", author="Author")
    builder.add_chapter(
        EpubChapter(
            id="chap_001",
            filename="chap_001.xhtml",
            title="Capítulo 1",
            body_xhtml='<h1 id="c1">Capítulo 1</h1><p>Texto limpo.</p>',
            toc_subitems=[("s1", "Seção 1.1")],
        )
    )
    rep = builder.build(out)
    assert rep["chapters"] == 1
    assert out.is_file()

    with zipfile.ZipFile(out, "r") as zf:
        first = zf.infolist()[0]
        assert first.filename == "mimetype"
        assert first.compress_type == zipfile.ZIP_STORED

    val = validate_epub_archive(out)
    assert val["ok"] is True
    assert val["errors"] == []


def test_validate_epub_catches_plane1_math(tmp_path: Path) -> None:
    bad_epub = tmp_path / "bad.epub"
    with zipfile.ZipFile(bad_epub, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        zf.writestr("OEBPS/content.opf", '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0"/>')
        zf.writestr(
            "OEBPS/ch1.xhtml",
            xhtml_document("Bad", "<p>𝑥 + 𝑦</p>"),
        )
    val = validate_epub_archive(bad_epub)
    assert val["ok"] is False
    assert any("KINDLE_MATH_SAFETY" in err for err in val["errors"])
