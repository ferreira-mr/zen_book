"""Tests for DOM-safe EPUB paragraph reflow sanitizer."""

from __future__ import annotations

import zipfile
from pathlib import Path

from bookforge.epub.reflow_sanitizer import sanitize_reflow_epub, unwrap_xhtml_paragraphs
from bookforge.epub.xhtml import validate_xhtml, xhtml_document


def test_preserves_intermediate_structural_tags() -> None:
    body = (
        '<div class="box"><p>Esta é uma frase incompleta</p></div>'
        '<aside class="kindle-box"><p>continuação dentro de outro bloco.</p></aside>'
        "<p>Um parágrafo que termina antes de figura,</p>"
        '<figure><img src="a.png" alt="fig"/></figure>'
        "<p>legenda separada.</p>"
    )
    doc = xhtml_document("Test", body)
    cleaned, merges = unwrap_xhtml_paragraphs(doc)
    assert merges == 0
    assert "</aside>" in cleaned
    assert "<figure>" in cleaned
    assert validate_xhtml(cleaned, "test.xhtml") is None


def test_merges_broken_sibling_paragraphs_and_preserves_ptbr_hyphens() -> None:
    body = (
        "<p>O estudo das sub-</p>"
        "<p>rotinas exige atenção.</p>"
        "<p>Também deve-</p>"
        "<p>se verificar os dados.</p>"
        "<p>Uma frase que continua</p>"
        "<p>na linha seguinte.</p>"
    )
    doc = xhtml_document("Test", body)
    cleaned, merges = unwrap_xhtml_paragraphs(doc)
    assert merges == 3
    assert "sub-rotinas" in cleaned
    assert "deve-se" in cleaned
    assert "continua na linha seguinte." in cleaned
    assert validate_xhtml(cleaned, "test.xhtml") is None


def test_sanitize_does_not_mutate_input_when_output_differs(tmp_path: Path) -> None:
    src = tmp_path / "in.epub"
    dst = tmp_path / "out.epub"
    original_xhtml = xhtml_document("Ch", "<p>Linha quebrada</p><p>sem ponto final.</p>")
    with zipfile.ZipFile(src, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("OEBPS/ch1.xhtml", original_xhtml)

    ok, merges = sanitize_reflow_epub(src, dst)
    assert ok is True
    assert merges == 1

    with zipfile.ZipFile(src, "r") as z_in, zipfile.ZipFile(dst, "r") as z_out:
        assert z_in.read("OEBPS/ch1.xhtml").decode("utf-8") == original_xhtml
        assert "Linha quebrada sem ponto final." in z_out.read("OEBPS/ch1.xhtml").decode("utf-8")
