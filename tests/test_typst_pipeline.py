"""End-to-end Typst multi-target PDF/EPUB build and validation tests."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pymupdf

from bookforge.config import deliverable_filename, find_project_root, load_book_config
from bookforge.engines.typst_epub import build_typst_kindle_epub
from bookforge.engines.typst_pdf import compile_typst_target
from bookforge.epub.xhtml import PLANE1_MATH_RE
from bookforge.workflow.guardrails import validate_book


def test_exemplo_livro_modelo_end_to_end(tmp_path: Path) -> None:
    root = find_project_root()
    book_dir = root / "library" / "exemplo-livro-modelo"
    cfg = load_book_config(book_dir)

    out_screen = tmp_path / deliverable_filename(cfg, "Screen", "pdf")
    out_print = tmp_path / deliverable_filename(cfg, "Print-A4", "pdf")
    out_kindle_pdf = tmp_path / deliverable_filename(cfg, "Kindle", "pdf")
    out_kindle_epub = tmp_path / deliverable_filename(cfg, "Kindle", "epub")

    r_screen = compile_typst_target(book_dir, cfg, "screen", out_screen, root_dir=root)
    r_print = compile_typst_target(book_dir, cfg, "print", out_print, root_dir=root)
    r_kindle = compile_typst_target(book_dir, cfg, "kindle", out_kindle_pdf, root_dir=root)
    r_epub = build_typst_kindle_epub(book_dir, cfg, out_kindle_epub, root_dir=root)

    assert r_screen["ok"] and r_print["ok"] and r_kindle["ok"]
    assert r_epub["chapters"] >= 1

    pt_to_mm = 25.4 / 72.0
    dims = {}
    for label, pdf in (("screen", out_screen), ("print", out_print), ("kindle", out_kindle_pdf)):
        with pymupdf.open(str(pdf)) as doc:
            rect = doc[0].rect
            dims[label] = (round(rect.width * pt_to_mm, 1), round(rect.height * pt_to_mm, 1))

    assert abs(dims["screen"][0] - 185.0) < 2.0 and abs(dims["screen"][1] - 260.0) < 2.0
    assert abs(dims["print"][0] - 210.0) < 2.0 and abs(dims["print"][1] - 297.0) < 2.0
    assert abs(dims["kindle"][0] - 105.0) < 2.0 and abs(dims["kindle"][1] - 140.0) < 2.0

    with zipfile.ZipFile(out_kindle_epub, "r") as zf:
        chap_html = zf.read("OEBPS/chap_001.xhtml").decode("utf-8")
        assert 'class="bf-frac"' in chap_html
        assert "<math" not in chap_html
        assert not PLANE1_MATH_RE.search(chap_html)

    val = validate_book(book_dir, cfg)
    assert val["ok"] is True
