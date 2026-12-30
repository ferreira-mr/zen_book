"""Tests for config, slug validation, Windows-safe naming, and atomic state."""

from __future__ import annotations

from pathlib import Path

import pytest

from bookforge.config import (
    BookConfig,
    deliverable_filename,
    load_book_config,
    sanitize_filename,
    save_book_config,
    validate_slug,
)
from bookforge.state import (
    BookManifest,
    Glossary,
    UnitRecord,
    load_glossary,
    load_manifest,
    match_glossary_terms,
    save_glossary,
    save_manifest,
    set_glossary_term,
)


@pytest.mark.parametrize("bad_slug", ["", "../escape", "UpperCase", "with spaces", "bad_underscore", "foo/bar"])
def test_validate_slug_rejects_invalid(bad_slug: str) -> None:
    with pytest.raises(ValueError):
        validate_slug(bad_slug)


def test_validate_slug_accepts_kebab_case() -> None:
    assert validate_slug("clean-code-2") == "clean-code-2"


def test_sanitize_filename_windows_safe() -> None:
    raw = 'Clean Code: A Handbook? <v1/2> *test* "ok"...'
    safe = sanitize_filename(raw)
    for ch in '<>:"/\\|?*':
        assert ch not in safe
    assert not safe.endswith(".")
    assert sanitize_filename("CON") == "_CON"


def test_deliverable_filename_sanitizes_title() -> None:
    cfg = BookConfig(slug="clean-code", title="Clean Code: A Handbook", author="Robert C. Martin")
    name = deliverable_filename(cfg, "Kindle", "pdf")
    assert ":" not in name
    assert name == "Clean Code - A Handbook (Robert C. Martin) - Kindle.pdf"


def test_book_config_roundtrip_and_validation(tmp_path: Path) -> None:
    cfg = BookConfig(slug="demo-book", title="Demo", author="Author", engine="typst", mode="transcribe-image")
    save_book_config(tmp_path, cfg)
    loaded = load_book_config(tmp_path)
    assert loaded.slug == "demo-book"
    assert loaded.title == "Demo"

    bad = BookConfig(slug="demo-book", title="Demo", engine="pandoc", mode="translate")
    with pytest.raises(ValueError):
        bad.validate()


def test_manifest_and_glossary_operations(tmp_path: Path) -> None:
    mf = BookManifest(
        unit_type="page",
        units=[
            UnitRecord(id="page_0001", index=1, source_file="source/pages/page_0001.typ", status="completed"),
            UnitRecord(id="page_0002", index=2, source_file="source/pages/page_0002.typ", status="pending"),
            UnitRecord(id="page_0003", index=3, source_file="source/pages/page_0003.typ", status="skipped"),
        ],
    )
    save_manifest(tmp_path, mf)
    loaded = load_manifest(tmp_path)
    st = loaded.stats()
    assert st["total"] == 3
    assert st["active_total"] == 2
    assert st["completed"] == 1
    assert st["pending"] == 1
    assert st["percent"] == 50.0

    save_glossary(tmp_path, Glossary(project="demo-book", terms={"Learning Outcomes": "Objetivos de Aprendizagem"}))
    set_glossary_term(tmp_path, "Thread", "Linha de execução")
    gl = load_glossary(tmp_path)
    assert gl.terms["Thread"] == "Linha de execução"

    matches = match_glossary_terms(gl, "Here we review learning outcomes in detail.")
    assert matches == {"Learning Outcomes": "Objetivos de Aprendizagem"}
