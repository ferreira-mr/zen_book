"""Tests for the BookForge 2.0 agent-first CLI and exit codes."""

from __future__ import annotations

import json
from pathlib import Path

from bookforge.cli import main


def test_cli_doctor_and_init_workflow(isolated_root: Path, capsys) -> None:
    rc = main(["doctor", "--json"])
    assert rc == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["ok"] is True

    rc = main(["init", "my-book", "--title", "My Book: Vol 1", "--author", "Jane Doe", "--json"])
    assert rc == 0
    init_res = json.loads(capsys.readouterr().out)
    assert init_res["slug"] == "my-book"

    rc = main(["list", "--json"])
    assert rc == 0
    ls = json.loads(capsys.readouterr().out)
    assert any(b["slug"] == "my-book" for b in ls["books"])

    # Invalid slug returns exit code 1
    rc = main(["init", "Bad Slug!", "--json"])
    assert rc == 1
    err = json.loads(capsys.readouterr().out)
    assert err["ok"] is False

    # Glossary set & list
    assert main(["glossary", "set", "my-book", "Thread", "Fio", "--json"]) == 0
    capsys.readouterr()
    assert main(["glossary", "list", "my-book", "--json"]) == 0
    gl = json.loads(capsys.readouterr().out)
    assert gl["terms"]["Thread"] == "Fio"


def test_cli_check_exit_code_2_on_guardrail_violation(isolated_root: Path, capsys) -> None:
    assert main(["init", "chk-book", "--json"]) == 0
    capsys.readouterr()
    bad_page = isolated_root / "library" / "chk-book" / "source" / "pages" / "page_0001.typ"
    bad_page.write_text('#import "../template.typ": *\nTODO finish\n', encoding="utf-8")

    rc = main(["check", "chk-book", "source/pages/page_0001.typ", "--no-compile", "--json"])
    assert rc == 2
    res = json.loads(capsys.readouterr().out)
    assert res["ok"] is False
    assert any(i["rule"] == "ZERO_TRUNCATION" for i in res["issues"])
