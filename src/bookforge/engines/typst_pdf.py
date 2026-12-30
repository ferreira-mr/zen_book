"""Typst multi-target PDF compiler (screen, print, kindle) and isolated unit checker."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Literal

import pymupdf
import typst

from bookforge.config import BookConfig, find_project_root
from bookforge.state import BookManifest

TypstTarget = Literal["screen", "print", "kindle"]

_INCLUDES_START = "// BOOKFORGE:INCLUDES_START"
_INCLUDES_END = "// BOOKFORGE:INCLUDES_END"


def strip_nested_set_page(text: str) -> str:
    """Remove `#set page(...)` and `#page(...)` directives, preserving bracketed body content."""
    while True:
        idx = text.find("#set page(")
        if idx == -1:
            break
        depth = 0
        end_idx = idx + len("#set page")
        for i in range(idx + len("#set page"), len(text)):
            if text[i] == "(":
                depth += 1
            elif text[i] == ")":
                depth -= 1
                if depth == 0:
                    end_idx = i + 1
                    break
        text = text[:idx] + text[end_idx:]

    while True:
        m = re.search(r"(?<![\w-])#page\(", text)
        if not m:
            break
        idx = m.start()
        depth = 0
        end_idx = m.end() - 1
        for i in range(m.end() - 1, len(text)):
            if text[i] == "(":
                depth += 1
            elif text[i] == ")":
                depth -= 1
                if depth == 0:
                    end_idx = i + 1
                    break
        rest = text[end_idx:]
        rest_l = rest.lstrip()
        if rest_l.startswith("["):
            ws = rest[: len(rest) - len(rest_l)]
            text = text[:idx] + "#block" + ws + rest_l
        else:
            text = text[:idx] + text[end_idx:]
    return text


def fix_typst_lists(text: str) -> str:
    """Indent continuation lines in Typst bullet/numbered lists so reflow remains intact."""
    lines = text.splitlines()
    new_lines: list[str] = []
    in_item = False
    indent_level = "  "

    for line in lines:
        m = re.match(r"^([ ]*)([0-9]+\.|-|\+)\s+(\S.*)$", line)
        if m:
            in_item = True
            indent_level = " " * (len(m.group(1)) + 2)
            new_lines.append(line)
        elif in_item:
            if not line.strip() or re.match(r"^(?:[0-9]+\.|-|\+|==|=|#|```|<|>)", line):
                in_item = False
                new_lines.append(line)
            elif not line.startswith(("  ", "\t")):
                new_lines.append(indent_level + line.lstrip())
            else:
                new_lines.append(line)
        else:
            new_lines.append(line)
    return "\n".join(new_lines)


def _discover_typst_units(source_dir: Path, manifest: BookManifest | None = None) -> list[str]:
    """Return ordered unit paths relative to `source_dir`."""
    if manifest is not None and manifest.units:
        rels: list[str] = []
        for u in manifest.units:
            if u.status == "skipped" or not u.source_file:
                continue
            p = (source_dir.parent / u.source_file).resolve()
            if p.is_file() and p.suffix.lower() == ".typ":
                rels.append(p.relative_to(source_dir.resolve()).as_posix())
        if rels:
            return rels

    for sub in ("pages", "chapters"):
        d = source_dir / sub
        if d.is_dir():
            found = [
                f.relative_to(source_dir).as_posix()
                for f in sorted(d.glob("*.typ"))
                if not f.name.startswith(("_bf_build_", "_bfepub_"))
            ]
            if found:
                return found
    return []


def sync_typst_main_includes(
    book_dir: Path,
    cfg: BookConfig,
    manifest: BookManifest | None = None,
) -> Path:
    """Keep `source/main.typ` `#include` directives synchronized with completed/existing units."""
    source_dir = Path(book_dir) / "source"
    source_dir.mkdir(parents=True, exist_ok=True)
    main_typ = source_dir / "main.typ"
    rels = _discover_typst_units(source_dir, manifest)
    include_block = "\n".join(f'#include "{r}"' for r in rels)

    if main_typ.is_file():
        existing = main_typ.read_text(encoding="utf-8")
        if _INCLUDES_START in existing and _INCLUDES_END in existing:
            pattern = re.compile(
                rf"{re.escape(_INCLUDES_START)}.*?{re.escape(_INCLUDES_END)}", re.DOTALL
            )
            replacement = f"{_INCLUDES_START}\n{include_block}\n{_INCLUDES_END}"
            main_typ.write_text(pattern.sub(replacement, existing, count=1), encoding="utf-8")
            return main_typ

    escaped_title = cfg.title.replace('"', '\\"')
    escaped_author = cfg.author.replace('"', '\\"')
    content = (
        '#import "template.typ": *\n\n'
        f'#show: bookforge-theme.with(title: "{escaped_title}", author: "{escaped_author}")\n\n'
        f"{_INCLUDES_START}\n"
        f"{include_block}\n"
        f"{_INCLUDES_END}\n"
    )
    main_typ.write_text(content, encoding="utf-8")
    return main_typ


def compile_typst_unit(
    book_dir: Path,
    unit_file: Path,
    *,
    root_dir: Path | None = None,
) -> tuple[bool, str]:
    """Compile a single Typst page/chapter in isolation for fast agentic verification."""
    book_dir = Path(book_dir).resolve()
    unit_file = Path(unit_file).resolve()
    root = Path(root_dir).resolve() if root_dir is not None else find_project_root(book_dir)
    if not unit_file.is_file():
        return False, f"Unit file not found: {unit_file}"

    try:
        typst.compile(
            input=str(unit_file),
            output=None,
            root=str(root),
            sys_inputs={"target": "screen"},
        )
        return True, ""
    except Exception as exc:
        return False, str(exc)


def _find_cover_file(book_dir: Path) -> Path | None:
    fig_dir = book_dir / "assets" / "figures"
    for name in ("capa.jpg", "capa.jpeg", "capa.png", "cover.jpg", "cover.jpeg", "cover.png"):
        cand = fig_dir / name
        if cand.is_file():
            return cand
    return None


def _typst_escape_str(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _build_kindle_wrapper(book_dir: Path, cfg: BookConfig) -> tuple[str, bool]:
    """Assemble a fluid 10.5pt Kindle Typst source from the book's pages or chapters."""
    source_dir = book_dir / "source"
    pages_dir = source_dir / "pages"
    chapters_dir = source_dir / "chapters"

    unit_files: list[Path] = []
    is_chapters = False
    if pages_dir.is_dir():
        unit_files = [
            p for p in sorted(pages_dir.glob("*.typ")) if not p.name.startswith(("_bf_build_", "_bfepub_"))
        ]
    if not unit_files and chapters_dir.is_dir():
        is_chapters = True
        unit_files = [
            p for p in sorted(chapters_dir.glob("*.typ")) if not p.name.startswith(("_bf_build_", "_bfepub_"))
        ]
    if not unit_files:
        main_typ = source_dir / "main.typ"
        if main_typ.is_file():
            unit_files = [main_typ]
        else:
            raise FileNotFoundError(f"No .typ files found in {source_dir}")

    header: list[str] = [
        '#import "/templates/typst/theme.typ": *',
        f'#show: bookforge-theme.with(title: "{_typst_escape_str(cfg.title)}", author: "{_typst_escape_str(cfg.author)}", target: "kindle")',
        '#show heading: set text(fill: black)',
        '#show heading.where(level: 1): it => {',
        "  v(1.1em)",
        "  block(",
        "    width: 100%,",
        '    stroke: (bottom: 1.5pt + black),',
        "    inset: (bottom: 0.35em),",
        '    text(size: 12pt, font: font-sans, weight: "bold", fill: black, tracking: 0.06em)[#upper(it.body)],',
        "  )",
        "  v(0.7em)",
        "}",
        '#let footnote(body) = text(size: 8.5pt, fill: rgb("#333333"))[ (#body)]',
    ]

    cover = _find_cover_file(book_dir)
    if cover is not None:
        rel_cover = cover.relative_to(book_dir).as_posix()
        header.append(
            f'#place(top + left, dx: -8mm, dy: -9mm)[#image("/{book_dir.relative_to(find_project_root(book_dir)).as_posix()}/{rel_cover}", width: 105mm, height: 140mm, fit: "cover")]\n#pagebreak()'
        )

    body_parts: list[str] = []
    has_headings = False
    for unit_path in unit_files:
        txt = unit_path.read_text(encoding="utf-8")
        # Remove local imports and theme setup; wrapper provides them.
        txt = re.sub(r'(?m)^\s*#import\s+"[^"]+":\s*\*?\s*$', "", txt)
        txt = re.sub(r"(?m)^\s*#show:\s*bookforge-theme\.with\([^)]*\)\s*$", "", txt)
        txt = strip_nested_set_page(txt)
        # Strip accidental microfont overrides & tight paragraph overrides.
        txt = re.sub(r"#set\s+text\(\s*size:\s*[0-9.]+pt\s*\)", "", txt)
        txt = re.sub(r"#set\s+par\([^)]*\)", "", txt)
        # Normalize relative asset references relative to book source/.
        txt = txt.replace("../../assets/", "../assets/")
        if re.search(r"(?m)^\s*=\s+\S|#chapter-header\(", txt):
            has_headings = True
        body_parts.append(fix_typst_lists(txt).strip())

    # Title page + optional TOC (only when multiple chapters or explicit headings exist)
    if len(unit_files) > 1 or has_headings:
        header.append(
            "\n#align(center + horizon)[\n"
            f'  #text(size: 13.5pt, font: font-sans, weight: "bold", fill: black)[{_typst_escape_str(cfg.title.upper())}]\n'
            "  #v(1em)\n"
            + (
                f'  #text(size: 10.5pt, font: font-sans, fill: rgb("#333333"))[{_typst_escape_str(cfg.author)}]\n'
                if cfg.author
                else ""
            )
            + "  #v(2em)\n"
            '  #text(size: 8.5pt, font: font-sans, fill: rgb("#555555"))[Edição Digital Kindle]\n'
            "]\n#pagebreak()\n"
        )
    if has_headings:
        header.append(
            '\n#align(center)[#text(size: 11.5pt, font: font-sans, weight: "bold", fill: black)[SUMÁRIO]]\n'
            "#v(0.5em)\n#outline(title: none, indent: 1.2em, depth: 1)\n#pagebreak()\n"
        )

    sep = "\n\n#pagebreak()\n\n" if is_chapters else "\n\n"
    return "\n".join(header) + "\n\n" + sep.join(body_parts) + "\n", has_headings


def compile_typst_target(
    book_dir: Path,
    cfg: BookConfig,
    target: TypstTarget,
    output_pdf: Path,
    *,
    root_dir: Path | None = None,
) -> dict[str, Any]:
    """Compile a Typst book into `screen` (185x260mm), `print` (A4), or `kindle` (105x140mm)."""
    book_dir = Path(book_dir).resolve()
    output_pdf = Path(output_pdf).resolve()
    output_pdf.parent.mkdir(parents=True, exist_ok=True)
    root = Path(root_dir).resolve() if root_dir is not None else find_project_root(book_dir)
    source_dir = book_dir / "source"

    sys_inputs = {
        "target": target,
        "title": cfg.title,
        "author": cfg.author,
    }

    tmp_wrapper: Path | None = None
    try:
        if target == "kindle":
            wrapper_src, _ = _build_kindle_wrapper(book_dir, cfg)
            tmp_wrapper = source_dir / "_bf_build_kindle.typ"
            tmp_wrapper.write_text(wrapper_src, encoding="utf-8")
            compile_input = tmp_wrapper
        else:
            main_typ = source_dir / "main.typ"
            if not main_typ.is_file():
                candidates = sorted(source_dir.glob("*.typ"))
                if not candidates:
                    raise FileNotFoundError(f"No main.typ found in {source_dir}")
                main_typ = candidates[0]
            compile_input = main_typ

        typst.compile(
            input=str(compile_input),
            output=str(output_pdf),
            root=str(root),
            sys_inputs=sys_inputs,
        )
    finally:
        if tmp_wrapper is not None:
            tmp_wrapper.unlink(missing_ok=True)

    with pymupdf.open(str(output_pdf)) as doc:
        page_count = len(doc)

    return {
        "ok": True,
        "target": target,
        "output": str(output_pdf),
        "pages": page_count,
        "size_bytes": output_pdf.stat().st_size,
    }
