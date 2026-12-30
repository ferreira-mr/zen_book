"""Tests for agentic ingestion, planning, parallel batch claiming, and guardrails."""

from __future__ import annotations

from pathlib import Path

from bookforge.config import BookConfig, save_book_config
from bookforge.ingest.inspector import inspect_source
from bookforge.state import Glossary, save_glossary
from bookforge.workflow.batch import complete_batch, next_batch, release_batch
from bookforge.workflow.guardrails import check_unit
from bookforge.workflow.planner import plan_book


def test_inspect_digital_scanned_and_epub(
    tmp_path: Path, make_digital_pdf, make_scanned_pdf, make_sample_epub
) -> None:
    dig_pdf = make_digital_pdf(
        tmp_path / "dig.pdf",
        ["Chapter 1 " * 40, "Chapter 2 " * 40],
        toc=[[1, "Chapter 1", 1], [1, "Chapter 2", 2]],
    )
    rep_dig = inspect_source(dig_pdf)
    assert rep_dig["source_type"] == "digital_pdf"
    assert rep_dig["recommended_mode"] == "translate"
    assert rep_dig["recommended_unit_type"] == "chapter"

    scan_pdf = make_scanned_pdf(tmp_path / "scan.pdf", num_pages=3, duplicate_page_2=True)
    rep_scan = inspect_source(scan_pdf)
    assert rep_scan["source_type"] == "scanned_pdf"
    assert rep_scan["recommended_engine"] == "typst"
    assert rep_scan["recommended_mode"] == "transcribe-image"
    assert len(rep_scan["duplicate_pages"]) == 1

    epub = make_sample_epub(tmp_path / "sample.epub")
    rep_epub = inspect_source(epub)
    assert rep_epub["source_type"] == "epub"
    assert rep_epub["chapter_count"] == 2


def test_parallel_batch_claiming_release_and_complete(
    isolated_root: Path, make_scanned_pdf
) -> None:
    book_dir = isolated_root / "library" / "scan-demo"
    (book_dir / "original").mkdir(parents=True)
    (book_dir / "source" / "pages").mkdir(parents=True)
    (book_dir / "source" / "template.typ").write_text('#import "/templates/typst/theme.typ": *\n', encoding="utf-8")
    make_scanned_pdf(book_dir / "original" / "scan.pdf", num_pages=4)

    cfg = BookConfig(
        slug="scan-demo",
        title="Scan Demo",
        author="Author",
        engine="typst",
        mode="transcribe-image",
        original_file="scan.pdf",
    )
    save_book_config(book_dir, cfg)
    save_glossary(book_dir, Glossary(project="scan-demo", terms={"Chapter": "Capítulo"}))

    plan_res = plan_book(book_dir, cfg, unit_type="page")
    assert plan_res["stats"]["pending"] == 4

    b1 = next_batch(book_dir, cfg, size=2, worker="w1", prepare=True, dpi=72)
    b2 = next_batch(book_dir, cfg, size=2, worker="w2", prepare=True, dpi=72)
    ids1 = {u["id"] for u in b1["batch"]}
    ids2 = {u["id"] for u in b2["batch"]}
    assert len(ids1) == 2 and len(ids2) == 2
    assert ids1.isdisjoint(ids2)
    assert b1["batch"][0]["input_image"] is not None

    rel = release_batch(book_dir, cfg, worker="w2")
    assert set(rel["released"]) == ids2

    # Write outputs for w1 and complete
    for uid in sorted(ids1):
        out = book_dir / "source" / "pages" / f"{uid}.typ"
        out.write_text('#import "../template.typ": *\n\n#sec("1", "OK")\n\nTexto completo.', encoding="utf-8")
    done = complete_batch(book_dir, cfg, sorted(ids1))
    assert done["ok"] is True
    assert done["stats"]["completed"] == 2
    assert done["stats"]["pending"] == 2
    assert '#include "pages/page_0001.typ"' in (book_dir / "source" / "main.typ").read_text(encoding="utf-8")


def test_guardrails_catch_violations_and_pass_clean_unit(isolated_root: Path) -> None:
    book_dir = isolated_root / "library" / "guard-demo"
    (book_dir / "source" / "pages").mkdir(parents=True)
    (book_dir / "source" / "template.typ").write_text('#import "/templates/typst/theme.typ": *\n', encoding="utf-8")
    cfg = BookConfig(slug="guard-demo", title="Guard Demo", author="Author", engine="typst", mode="transcribe-image")
    save_book_config(book_dir, cfg)

    bad = book_dir / "source" / "pages" / "page_0001.typ"
    bad.write_text(
        '#import "../template.typ": *\n'
        '#set page(width: 100mm)\n'
        '#set text(size: 6pt)\n'
        'Access for free at openstax.org\n'
        'Nota: **Objetivos**\n'
        '[... restante do texto ...]\n'
        '#book-fig("assets/figures/missing.png")\n',
        encoding="utf-8",
    )
    rep_bad = check_unit(book_dir, cfg, "source/pages/page_0001.typ", compile_check=False)
    rules = {i["rule"] for i in rep_bad["issues"]}
    assert rep_bad["ok"] is False
    assert {"ZERO_TRUNCATION", "NO_ARTIFICIAL_LABELS", "ZERO_MICROFONTS", "CLEAN_PAGE_CHROME", "MISSING_ASSET"} <= rules

    good = book_dir / "source" / "pages" / "page_0002.typ"
    good.write_text(
        '#import "../template.typ": *\n\n#sec("1", "CONTEÚDO")\n\nTexto fiel e integral.\n',
        encoding="utf-8",
    )
    rep_good = check_unit(book_dir, cfg, "source/pages/page_0002.typ", compile_check=True)
    assert rep_good["ok"] is True
    assert rep_good["error_count"] == 0
