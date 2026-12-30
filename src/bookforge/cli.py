"""BookForge 2.0 Agent-First CLI with structured `--json` output and deterministic exit codes.

Exit codes:
  0 = success
  1 = operational error
  2 = guardrail or validation failure
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import shutil
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from bookforge import __version__
from bookforge.config import (
    VALID_ENGINES,
    VALID_MODES,
    BookConfig,
    KindleConfig,
    deliverable_filename,
    find_original_source,
    find_project_root,
    get_book_dir,
    get_library_dir,
    get_templates_dir,
    load_book_config,
    save_book_config,
    validate_slug,
)
from bookforge.engines.latex_epub import build_latex_kindle_epub
from bookforge.engines.latex_pdf import compile_latex_target, find_latex_engine
from bookforge.engines.typst_epub import build_typst_kindle_epub
from bookforge.engines.typst_pdf import compile_typst_target, sync_typst_main_includes
from bookforge.epub.azw3 import convert_epub_to_azw3, find_ebook_convert
from bookforge.epub.reflow_sanitizer import sanitize_reflow_epub
from bookforge.imaging.clean import clean_scanned_page
from bookforge.imaging.deskew import deskew_image
from bookforge.imaging.pdf_render import render_pdf_pages
from bookforge.ingest.extractor import extract_source_figures
from bookforge.ingest.inspector import inspect_source
from bookforge.kindle.transfer import send_book_to_kindle, sync_kindle_covers
from bookforge.state import (
    BookManifest,
    Glossary,
    load_glossary,
    load_manifest,
    match_glossary_terms,
    save_glossary,
    save_manifest,
    set_glossary_term,
    update_progress_md,
)
from bookforge.workflow.batch import complete_batch, next_batch, release_batch
from bookforge.workflow.guardrails import check_book, check_unit, validate_book
from bookforge.workflow.planner import plan_book


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            reconf(encoding="utf-8", errors="replace")


def _emit(payload: dict[str, Any], *, as_json: bool, text_lines: list[str] | None = None) -> None:
    if as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return
    if text_lines is not None:
        print("\n".join(text_lines))
    else:
        print(json.dumps(payload, indent=2, ensure_ascii=False))


def _load_book(slug: str) -> tuple[Path, BookConfig]:
    book_dir = get_book_dir(slug)
    return book_dir, load_book_config(book_dir)


# -----------------------------------------------------------------------------
# Command handlers
# -----------------------------------------------------------------------------


def _cmd_doctor(args: argparse.Namespace) -> int:
    deps = {}
    for mod in ("pymupdf", "PIL", "typst", "yaml", "cv2", "numpy"):
        deps[mod] = importlib.util.find_spec(mod) is not None

    latex_eng: str | None = None
    latex_bin: str | None = None
    try:
        eng_name, eng_path = find_latex_engine()
        latex_eng, latex_bin = eng_name, str(eng_path)
    except FileNotFoundError:
        pass

    calibre = find_ebook_convert()
    root = find_project_root()
    payload = {
        "ok": all(deps.values()),
        "version": __version__,
        "python": sys.version.split()[0],
        "project_root": str(root),
        "templates_dir_exists": get_templates_dir(root).is_dir(),
        "dependencies": deps,
        "external_tools": {
            "latex_engine": latex_eng,
            "latex_path": latex_bin,
            "calibre_ebook_convert": str(calibre) if calibre else None,
        },
    }
    lines = [
        f"BookForge {__version__} | Python {payload['python']}",
        f"Project root: {root}",
        "Dependencies: " + ", ".join(f"{k}={'ok' if v else 'MISSING'}" for k, v in deps.items()),
        f"LaTeX: {latex_eng or 'not found'}" + (f" ({latex_bin})" if latex_bin else ""),
        f"Calibre ebook-convert: {calibre or 'not found'}",
    ]
    _emit(payload, as_json=args.json, text_lines=lines)
    return 0 if payload["ok"] else 1


def _cmd_list(args: argparse.Namespace) -> int:
    lib_dir = get_library_dir()
    books: list[dict[str, Any]] = []
    if lib_dir.is_dir():
        for entry in sorted(lib_dir.iterdir()):
            if not entry.is_dir():
                continue
            try:
                cfg = load_book_config(entry)
                stats = load_manifest(entry).stats()
                dist_dir = entry / "dist"
                dist_files = (
                    [f.name for f in sorted(dist_dir.iterdir()) if f.is_file() and f.suffix.lower() in {".pdf", ".epub", ".azw3"}]
                    if dist_dir.is_dir()
                    else []
                )
                books.append(
                    {
                        "slug": cfg.slug,
                        "title": cfg.title,
                        "author": cfg.author,
                        "engine": cfg.engine,
                        "mode": cfg.mode,
                        "stats": stats,
                        "deliverables": dist_files,
                    }
                )
            except Exception as exc:
                books.append({"slug": entry.name, "error": str(exc)})

    lines = [f"Biblioteca BookForge ({len(books)} obras):"]
    for b in books:
        if "error" in b:
            lines.append(f"  [!] {b['slug']}: {b['error']}")
        else:
            st = b["stats"]
            lines.append(
                f"  - [{b['slug']}] {b['title']} ({b['engine']}/{b['mode']}) "
                f"{st['completed']}/{st['active_total']} ({st['percent']:.1f}%) "
                f"dist={len(b['deliverables'])}"
            )
    _emit({"ok": True, "books": books}, as_json=args.json, text_lines=lines)
    return 0


def _cmd_init(args: argparse.Namespace) -> int:
    slug = validate_slug(args.slug)
    lib_dir = get_library_dir()
    book_dir = lib_dir / slug
    if book_dir.exists():
        _emit({"ok": False, "error": f"Book '{slug}' already exists at {book_dir}"}, as_json=args.json)
        return 1

    for sub in (
        "original",
        "assets/figures",
        "intermediate/page_images",
        "intermediate/text_raw",
        "source/pages",
        "source/chapters",
        "state",
        "dist",
    ):
        (book_dir / sub).mkdir(parents=True, exist_ok=True)

    orig_name = ""
    if args.file:
        src = Path(args.file).resolve()
        if not src.is_file():
            _emit({"ok": False, "error": f"Original file not found: {src}"}, as_json=args.json)
            return 1
        shutil.copy2(src, book_dir / "original" / src.name)
        orig_name = src.name

    cfg = BookConfig(
        slug=slug,
        title=args.title or slug.replace("-", " ").title(),
        author=args.author or "",
        engine=args.engine,
        mode=args.mode,
        original_file=orig_name,
        kindle=KindleConfig(category=args.category or "", asin=args.asin or ""),
    )
    save_book_config(book_dir, cfg)
    save_manifest(book_dir, BookManifest(schema_version=2, unit_type="page" if cfg.engine == "typst" else "chapter"))

    tpl_glossary = get_templates_dir() / "config" / "glossary.template.json"
    if tpl_glossary.is_file():
        g_data = json.loads(tpl_glossary.read_text(encoding="utf-8"))
        g_data["project"] = slug
        save_glossary(book_dir, Glossary.from_dict(g_data, fallback_project=slug))
    else:
        save_glossary(book_dir, Glossary(project=slug))

    if cfg.engine == "typst":
        (book_dir / "source" / "template.typ").write_text(
            '#import "/templates/typst/theme.typ": *\n', encoding="utf-8"
        )
        sync_typst_main_includes(book_dir, cfg)

    update_progress_md(book_dir, cfg)
    payload = {"ok": True, "slug": slug, "book_dir": str(book_dir), "config": cfg.to_dict()}
    _emit(payload, as_json=args.json, text_lines=[f"Initialized book '{slug}' at {book_dir}"])
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    book_dir, cfg = _load_book(args.slug)
    mf = load_manifest(book_dir)
    st = mf.stats()
    dist_dir = book_dir / "dist"
    deliverables: list[dict[str, Any]] = []
    if dist_dir.is_dir():
        for f in sorted(dist_dir.iterdir()):
            if f.is_file() and f.suffix.lower() in {".pdf", ".epub", ".azw3"}:
                deliverables.append({"name": f.name, "size_bytes": f.stat().st_size})
    payload = {
        "ok": True,
        "slug": cfg.slug,
        "title": cfg.title,
        "author": cfg.author,
        "engine": cfg.engine,
        "mode": cfg.mode,
        "unit_type": mf.unit_type,
        "stats": st,
        "deliverables": deliverables,
    }
    lines = [
        f"{cfg.title} ({cfg.author or 'Autor desconhecido'})",
        f"Slug: {cfg.slug} | Engine: {cfg.engine} | Mode: {cfg.mode}",
        f"Progress: {st['completed']}/{st['active_total']} ({st['percent']:.1f}%) "
        f"[pending={st['pending']}, in_progress={st['in_progress']}, failed={st['failed']}, skipped={st['skipped']}]",
        "Deliverables: " + (", ".join(d["name"] for d in deliverables) if deliverables else "none"),
    ]
    _emit(payload, as_json=args.json, text_lines=lines)
    return 0


def _cmd_inspect(args: argparse.Namespace) -> int:
    if args.file:
        src = Path(args.file)
    else:
        book_dir, cfg = _load_book(args.slug)
        found = find_original_source(book_dir, cfg)
        if found is None:
            _emit({"ok": False, "error": f"No PDF/EPUB source found in {book_dir / 'original'}"}, as_json=args.json)
            return 1
        src = found

    report = inspect_source(src)
    report["ok"] = True
    lines = [
        f"Source: {report['filename']} ({report['source_type']})",
        f"Recommended: engine={report['recommended_engine']}, mode={report['recommended_mode']}, unit_type={report['recommended_unit_type']}",
        f"Images: {report['total_images']}",
    ]
    _emit(report, as_json=args.json, text_lines=lines)
    return 0


def _cmd_plan(args: argparse.Namespace) -> int:
    book_dir, cfg = _load_book(args.slug)
    result = plan_book(
        book_dir,
        cfg,
        unit_type=args.unit_type,
        page_offset=args.page_offset,
        skip_blank=not args.no_skip_blank,
        force=args.force,
    )
    st = result["stats"]
    _emit(
        result,
        as_json=args.json,
        text_lines=[f"Planned '{cfg.slug}': {st['active_total']} active / {st['total']} total units."],
    )
    return 0 if result["ok"] else 1


def _cmd_batch_next(args: argparse.Namespace) -> int:
    book_dir, cfg = _load_book(args.slug)
    result = next_batch(
        book_dir,
        cfg,
        size=args.size,
        worker=args.worker,
        prepare=not args.no_prepare,
        deskew=args.deskew,
        clean=args.clean,
        dpi=args.dpi,
    )
    lines = [
        f"Claimed {len(result['batch'])} units for worker '{args.worker}' (remaining pending: {result['remaining_pending']})."
    ]
    for item in result["batch"]:
        lines.append(f"  - {item['id']} -> {item['output_file']}")
    _emit(result, as_json=args.json, text_lines=lines)
    return 0


def _cmd_batch_complete(args: argparse.Namespace) -> int:
    book_dir, cfg = _load_book(args.slug)
    result = complete_batch(
        book_dir,
        cfg,
        args.units,
        status=args.status,
        note=args.note,
        sync_includes=not args.no_sync,
    )
    _emit(
        result,
        as_json=args.json,
        text_lines=[f"Updated {len(result['updated'])} units to '{args.status}'."],
    )
    return 0 if result["ok"] else 1


def _cmd_batch_release(args: argparse.Namespace) -> int:
    book_dir, cfg = _load_book(args.slug)
    result = release_batch(book_dir, cfg, worker=args.worker, unit_ids=args.units or None)
    _emit(result, as_json=args.json, text_lines=[f"Released {len(result['released'])} units."])
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    book_dir, cfg = _load_book(args.slug)
    if args.unit:
        result = check_unit(book_dir, cfg, args.unit, compile_check=not args.no_compile)
    else:
        result = check_book(book_dir, cfg, compile_check=not args.no_compile)

    lines = [
        f"Check '{cfg.slug}': {'PASS' if result['ok'] else 'FAIL'} "
        f"(errors={result['error_count']}, warnings={result['warning_count']})"
    ]
    for issue in result["issues"]:
        loc = f":{issue['line']}" if issue.get("line") else ""
        lines.append(f"  [{issue['severity'].upper()}] {issue['rule']} {issue['file']}{loc}: {issue['message']}")
    _emit(result, as_json=args.json, text_lines=lines)
    return 0 if result["ok"] else 2


def _cmd_validate(args: argparse.Namespace) -> int:
    book_dir, cfg = _load_book(args.slug)
    result = validate_book(book_dir, cfg)
    lines = [
        f"Validate '{cfg.slug}': {'PASS' if result['ok'] else 'FAIL'} "
        f"(errors={result['error_count']}, warnings={result['warning_count']})"
    ]
    for issue in result["issues"]:
        loc = f":{issue['line']}" if issue.get("line") else ""
        lines.append(f"  [{issue['severity'].upper()}] {issue['rule']} {issue['file']}{loc}: {issue['message']}")
    _emit(result, as_json=args.json, text_lines=lines)
    return 0 if result["ok"] else 2


def _cmd_build(args: argparse.Namespace) -> int:
    book_dir, cfg = _load_book(args.slug)
    dist_dir = book_dir / "dist"
    dist_dir.mkdir(parents=True, exist_ok=True)
    target = args.target
    outputs: dict[str, Any] = {}
    errors: list[str] = []
    warnings: list[str] = []

    if cfg.engine == "typst":
        if target in ("screen", "all"):
            out = dist_dir / deliverable_filename(cfg, "Screen", "pdf")
            outputs["screen"] = compile_typst_target(book_dir, cfg, "screen", out)
        if target in ("print", "all"):
            out = dist_dir / deliverable_filename(cfg, "Print-A4", "pdf")
            outputs["print"] = compile_typst_target(book_dir, cfg, "print", out)
        if target in ("kindle", "all"):
            out_pdf = dist_dir / deliverable_filename(cfg, "Kindle", "pdf")
            outputs["kindle_pdf"] = compile_typst_target(book_dir, cfg, "kindle", out_pdf)

            out_epub = dist_dir / deliverable_filename(cfg, "Kindle", "epub")
            try:
                outputs["kindle_epub"] = build_typst_kindle_epub(book_dir, cfg, out_epub)
            except Exception as exc:
                errors.append(f"Kindle EPUB failed: {exc}")

            if out_epub.is_file():
                out_azw3 = dist_dir / deliverable_filename(cfg, "Kindle", "azw3")
                ok_azw, path_azw, msg_azw = convert_epub_to_azw3(
                    out_epub, out_azw3, title=cfg.title, author=cfg.author
                )
                if ok_azw and path_azw:
                    outputs["kindle_azw3"] = {"ok": True, "output": str(path_azw), "size_bytes": path_azw.stat().st_size}
                elif find_ebook_convert() is None:
                    outputs["kindle_azw3"] = {"ok": False, "skipped": True, "reason": msg_azw}
                    warnings.append(msg_azw)
                else:
                    errors.append(msg_azw)
    else:
        for lbl, key in (("screen", "screen"), ("print", "print"), ("kindle", "kindle_pdf")):
            if target in (lbl, "all"):
                file_lbl = {"screen": "Screen", "print": "Print-A4", "kindle": "Kindle"}[lbl]
                out = dist_dir / deliverable_filename(cfg, file_lbl, "pdf")
                outputs[key] = compile_latex_target(book_dir, lbl, out)
        if target in ("kindle", "all"):
            out_epub = dist_dir / deliverable_filename(cfg, "Kindle", "epub")
            try:
                outputs["kindle_epub"] = build_latex_kindle_epub(book_dir, cfg, out_epub)
            except Exception as exc:
                errors.append(f"Kindle EPUB failed: {exc}")
            if out_epub.is_file():
                out_azw3 = dist_dir / deliverable_filename(cfg, "Kindle", "azw3")
                ok_azw, path_azw, msg_azw = convert_epub_to_azw3(
                    out_epub, out_azw3, title=cfg.title, author=cfg.author
                )
                if ok_azw and path_azw:
                    outputs["kindle_azw3"] = {"ok": True, "output": str(path_azw), "size_bytes": path_azw.stat().st_size}
                elif find_ebook_convert() is None:
                    outputs["kindle_azw3"] = {"ok": False, "skipped": True, "reason": msg_azw}
                    warnings.append(msg_azw)
                else:
                    errors.append(msg_azw)

    update_progress_md(book_dir, cfg)
    ok = not errors
    payload = {"ok": ok, "slug": cfg.slug, "engine": cfg.engine, "target": target, "outputs": outputs, "warnings": warnings, "errors": errors}
    lines = [f"Build '{cfg.slug}' ({target}): {'OK' if ok else 'FAILED'}"]
    for k, v in outputs.items():
        if v.get("skipped"):
            lines.append(f"  - {k}: skipped ({v.get('reason')})")
        else:
            sz = v.get("size_bytes", 0) / (1024 * 1024)
            lines.append(f"  - {k}: {Path(v.get('output', v.get('output_epub', ''))).name} ({sz:.2f} MB)")
    for err in errors:
        lines.append(f"  [ERROR] {err}")
    _emit(payload, as_json=args.json, text_lines=lines)
    return 0 if ok else 1


def _cmd_glossary_list(args: argparse.Namespace) -> int:
    book_dir, _cfg = _load_book(args.slug)
    gl = load_glossary(book_dir)
    lines = [f"{k} => {v}" for k, v in sorted(gl.terms.items())] or ["(empty glossary)"]
    _emit({"ok": True, "slug": args.slug, **gl.to_dict()}, as_json=args.json, text_lines=lines)
    return 0


def _cmd_glossary_set(args: argparse.Namespace) -> int:
    book_dir, _cfg = _load_book(args.slug)
    gl = set_glossary_term(book_dir, args.source, args.target)
    _emit(
        {"ok": True, "slug": args.slug, "source": args.source, "target": args.target, "total_terms": len(gl.terms)},
        as_json=args.json,
        text_lines=[f"Saved glossary term: {args.source!r} => {args.target!r}"],
    )
    return 0


def _cmd_glossary_match(args: argparse.Namespace) -> int:
    book_dir, _cfg = _load_book(args.slug)
    gl = load_glossary(book_dir)
    if args.file:
        text_path = Path(args.file)
        if not text_path.is_absolute():
            text_path = book_dir / text_path
    else:
        text_path = book_dir / "intermediate" / "text_raw" / f"{args.unit}.txt"
    if not text_path.is_file():
        _emit({"ok": False, "error": f"Text file not found: {text_path}"}, as_json=args.json)
        return 1
    matches = match_glossary_terms(gl, text_path.read_text(encoding="utf-8", errors="ignore"))
    lines = [f"{k} => {v}" for k, v in matches.items()] or ["(no matches)"]
    _emit({"ok": True, "slug": args.slug, "matches": matches}, as_json=args.json, text_lines=lines)
    return 0


def _cmd_render_pages(args: argparse.Namespace) -> int:
    book_dir, cfg = _load_book(args.slug)
    src = find_original_source(book_dir, cfg)
    if src is None or src.suffix.lower() != ".pdf":
        _emit({"ok": False, "error": f"No PDF source found in {book_dir / 'original'}"}, as_json=args.json)
        return 1
    out_dir = book_dir / "intermediate" / "page_images"
    rendered = render_pdf_pages(src, range(args.start, args.end + 1), out_dir, dpi=args.dpi, overwrite=args.overwrite)
    _emit(
        {"ok": True, "slug": cfg.slug, "rendered": [p.name for p in rendered], "count": len(rendered)},
        as_json=args.json,
        text_lines=[f"Rendered {len(rendered)} pages to {out_dir}"],
    )
    return 0


def _cmd_enhance(args: argparse.Namespace) -> int:
    book_dir, cfg = _load_book(args.slug)
    img_dir = book_dir / "intermediate" / "page_images"
    if not img_dir.is_dir():
        _emit({"ok": False, "error": f"Image directory not found: {img_dir}"}, as_json=args.json)
        return 1
    images = sorted(img_dir.glob("*.png")) + sorted(img_dir.glob("*.jpg"))
    for p in images:
        if args.deskew:
            deskew_image(p, p)
        if args.clean:
            clean_scanned_page(p, p, mode=args.mode)
    _emit(
        {"ok": True, "slug": cfg.slug, "processed": len(images)},
        as_json=args.json,
        text_lines=[f"Enhanced {len(images)} images."],
    )
    return 0


def _cmd_extract_figures(args: argparse.Namespace) -> int:
    book_dir, cfg = _load_book(args.slug)
    src = find_original_source(book_dir, cfg)
    if src is None:
        _emit({"ok": False, "error": f"No source file found in {book_dir / 'original'}"}, as_json=args.json)
        return 1
    extracted = extract_source_figures(src, book_dir / "assets" / "figures")
    _emit(
        {"ok": True, "slug": cfg.slug, "count": len(extracted), "figures": extracted},
        as_json=args.json,
        text_lines=[f"Extracted {len(extracted)} unique figures."],
    )
    return 0


def _cmd_convert_azw3(args: argparse.Namespace) -> int:
    book_dir, cfg = _load_book(args.slug)
    dist_dir = book_dir / "dist"
    epub_path = Path(args.input) if args.input else (dist_dir / deliverable_filename(cfg, "Kindle", "epub"))
    azw3_path = dist_dir / deliverable_filename(cfg, "Kindle", "azw3")
    ok, out_file, msg = convert_epub_to_azw3(
        epub_path,
        azw3_path,
        title=cfg.title,
        author=cfg.author,
        sanitize_reflow=args.sanitize_reflow,
    )
    _emit(
        {"ok": ok, "output": str(out_file) if out_file else None, "message": msg},
        as_json=args.json,
        text_lines=[msg],
    )
    return 0 if ok else 1


def _cmd_sanitize_reflow(args: argparse.Namespace) -> int:
    book_dir, cfg = _load_book(args.slug)
    dist_dir = book_dir / "dist"
    in_epub = Path(args.input) if args.input else (dist_dir / deliverable_filename(cfg, "Kindle", "epub"))
    out_epub = Path(args.output) if args.output else in_epub
    ok, merges = sanitize_reflow_epub(in_epub, out_epub)
    _emit(
        {"ok": ok, "input": str(in_epub), "output": str(out_epub), "merges": merges},
        as_json=args.json,
        text_lines=[f"Reflow sanitize: {'OK' if ok else 'FAIL'} ({merges} paragraph merges)."],
    )
    return 0 if ok else 1


def _cmd_kindle_send(args: argparse.Namespace) -> int:
    book_dir, cfg = _load_book(args.slug)
    result = send_book_to_kindle(
        book_dir,
        cfg,
        target_drive=args.drive,
        format_choice=args.format,
        include_epub=args.include_epub,
        asin=args.asin,
    )
    _emit(result, as_json=args.json)
    return 0 if result["ok"] else 1


def _cmd_kindle_sync_covers(args: argparse.Namespace) -> int:
    result = sync_kindle_covers(target_drive=args.drive)
    _emit(result, as_json=args.json)
    return 0 if result["ok"] else 1


# -----------------------------------------------------------------------------
# Parser builder
# -----------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    json_parent = argparse.ArgumentParser(add_help=False)
    json_parent.add_argument("--json", action="store_true", default=False, help="Emit structured JSON output")

    parser = argparse.ArgumentParser(prog="bookforge", description="BookForge 2.0 — Agent-First Editorial Platform")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--json", action="store_true", default=False, help="Emit structured JSON output")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("doctor", parents=[json_parent], help="Verify Python deps and external tools").set_defaults(func=_cmd_doctor)
    sub.add_parser("list", parents=[json_parent], help="List all books in library/").set_defaults(func=_cmd_list)

    p_init = sub.add_parser("init", parents=[json_parent], help="Scaffold a new book project")
    p_init.add_argument("slug")
    p_init.add_argument("--file")
    p_init.add_argument("--title")
    p_init.add_argument("--author")
    p_init.add_argument("--engine", choices=VALID_ENGINES, default="typst")
    p_init.add_argument("--mode", choices=VALID_MODES, default="transcribe-image")
    p_init.add_argument("--category", default="")
    p_init.add_argument("--asin", default="")
    p_init.set_defaults(func=_cmd_init)

    p_status = sub.add_parser("status", parents=[json_parent], help="Show book status and deliverables")
    p_status.add_argument("slug")
    p_status.set_defaults(func=_cmd_status)

    p_inspect = sub.add_parser("inspect", parents=[json_parent], help="Inspect source PDF or EPUB")
    p_inspect.add_argument("slug", nargs="?")
    p_inspect.add_argument("--file")
    p_inspect.set_defaults(func=_cmd_inspect)

    p_plan = sub.add_parser("plan", parents=[json_parent], help="Generate work queue in state/manifest.json")
    p_plan.add_argument("slug")
    p_plan.add_argument("--unit-type", choices=("auto", "page", "chapter"), default="auto")
    p_plan.add_argument("--page-offset", type=int, default=0)
    p_plan.add_argument("--no-skip-blank", action="store_true")
    p_plan.add_argument("--force", action="store_true")
    p_plan.set_defaults(func=_cmd_plan)

    p_batch = sub.add_parser("batch", help="Manage atomic micro-batches for AI agents")
    batch_sub = p_batch.add_subparsers(dest="batch_cmd", required=True)

    pb_next = batch_sub.add_parser("next", parents=[json_parent], help="Claim and prepare next micro-batch")
    pb_next.add_argument("slug")
    pb_next.add_argument("--size", type=int, default=4)
    pb_next.add_argument("--worker", default="agent")
    pb_next.add_argument("--no-prepare", action="store_true")
    pb_next.add_argument("--deskew", action="store_true")
    pb_next.add_argument("--clean", action="store_true")
    pb_next.add_argument("--dpi", type=int, default=160)
    pb_next.set_defaults(func=_cmd_batch_next)

    pb_done = batch_sub.add_parser("complete", parents=[json_parent], help="Mark units completed/verified/skipped/failed")
    pb_done.add_argument("slug")
    pb_done.add_argument("units", nargs="+")
    pb_done.add_argument("--status", choices=("completed", "verified", "skipped", "failed"), default="completed")
    pb_done.add_argument("--note", default="")
    pb_done.add_argument("--no-sync", action="store_true")
    pb_done.set_defaults(func=_cmd_batch_complete)

    pb_rel = batch_sub.add_parser("release", parents=[json_parent], help="Release claimed in_progress units back to pending")
    pb_rel.add_argument("slug")
    pb_rel.add_argument("--worker")
    pb_rel.add_argument("units", nargs="*")
    pb_rel.set_defaults(func=_cmd_batch_release)

    p_check = sub.add_parser("check", parents=[json_parent], help="Check guardrail compliance for a unit or whole book")
    p_check.add_argument("slug")
    p_check.add_argument("unit", nargs="?")
    p_check.add_argument("--no-compile", action="store_true")
    p_check.set_defaults(func=_cmd_check)

    p_val = sub.add_parser("validate", parents=[json_parent], help="Validate config, sources, PDFs, and EPUBs")
    p_val.add_argument("slug")
    p_val.set_defaults(func=_cmd_validate)

    p_build = sub.add_parser("build", parents=[json_parent], help="Compile deliverables")
    p_build.add_argument("slug")
    p_build.add_argument("--target", choices=("screen", "print", "kindle", "all"), default="all")
    p_build.set_defaults(func=_cmd_build)

    p_gl = sub.add_parser("glossary", help="Manage book glossary atomically")
    gl_sub = p_gl.add_subparsers(dest="glossary_cmd", required=True)
    p_gl_ls = gl_sub.add_parser("list", parents=[json_parent])
    p_gl_ls.add_argument("slug")
    p_gl_ls.set_defaults(func=_cmd_glossary_list)

    p_gl_set = gl_sub.add_parser("set", parents=[json_parent])
    p_gl_set.add_argument("slug")
    p_gl_set.add_argument("source")
    p_gl_set.add_argument("target")
    p_gl_set.set_defaults(func=_cmd_glossary_set)

    p_gl_match = gl_sub.add_parser("match", parents=[json_parent])
    p_gl_match.add_argument("slug")
    grp = p_gl_match.add_mutually_exclusive_group(required=True)
    grp.add_argument("--unit")
    grp.add_argument("--file")
    p_gl_match.set_defaults(func=_cmd_glossary_match)

    p_rnd = sub.add_parser("render-pages", parents=[json_parent], help="Render PDF pages to PNG")
    p_rnd.add_argument("slug")
    p_rnd.add_argument("--start", type=int, required=True)
    p_rnd.add_argument("--end", type=int, required=True)
    p_rnd.add_argument("--dpi", type=int, default=160)
    p_rnd.add_argument("--overwrite", action="store_true")
    p_rnd.set_defaults(func=_cmd_render_pages)

    p_enh = sub.add_parser("enhance", parents=[json_parent], help="Deskew and clean scanned page images")
    p_enh.add_argument("slug")
    p_enh.add_argument("--deskew", action="store_true")
    p_enh.add_argument("--clean", action="store_true")
    p_enh.add_argument("--mode", choices=("enhanced_grayscale", "pure_white_bg", "binarized"), default="enhanced_grayscale")
    p_enh.set_defaults(func=_cmd_enhance)

    p_ext = sub.add_parser("extract-figures", parents=[json_parent], help="Extract deduplicated figures from original source")
    p_ext.add_argument("slug")
    p_ext.set_defaults(func=_cmd_extract_figures)

    p_azw = sub.add_parser("convert-azw3", parents=[json_parent], help="Convert EPUB to AZW3 via Calibre")
    p_azw.add_argument("slug")
    p_azw.add_argument("--input")
    p_azw.add_argument("--sanitize-reflow", action="store_true")
    p_azw.set_defaults(func=_cmd_convert_azw3)

    p_san = sub.add_parser("sanitize-reflow", parents=[json_parent], help="DOM-safe paragraph reflow sanitizer for EPUB")
    p_san.add_argument("slug")
    p_san.add_argument("--input")
    p_san.add_argument("--output")
    p_san.set_defaults(func=_cmd_sanitize_reflow)

    p_knd = sub.add_parser("kindle", help="Kindle USB transfer and cover synchronization")
    knd_sub = p_knd.add_subparsers(dest="kindle_cmd", required=True)
    pk_send = knd_sub.add_parser("send", parents=[json_parent])
    pk_send.add_argument("slug")
    pk_send.add_argument("--drive")
    pk_send.add_argument("--format", choices=("azw3", "pdf", "both", "all"), default="both")
    pk_send.add_argument("--include-epub", action="store_true")
    pk_send.add_argument("--asin", default="")
    pk_send.set_defaults(func=_cmd_kindle_send)

    pk_sync = knd_sub.add_parser("sync-covers", parents=[json_parent])
    pk_sync.add_argument("--drive")
    pk_sync.set_defaults(func=_cmd_kindle_sync_covers)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    _configure_stdio()
    parser = build_parser()
    # Allow `--json` either before or after the subcommand seamlessly.
    args = parser.parse_args(list(argv) if argv is not None else None)
    raw_argv = sys.argv[1:] if argv is None else list(argv)
    if "--json" in raw_argv:
        args.json = True

    try:
        return int(args.func(args))
    except FileNotFoundError as exc:
        _emit({"ok": False, "error": str(exc)}, as_json=args.json, text_lines=[f"Erro: {exc}"])
        return 1
    except ValueError as exc:
        _emit({"ok": False, "error": str(exc)}, as_json=args.json, text_lines=[f"Erro de validação: {exc}"])
        return 1
    except Exception as exc:
        _emit({"ok": False, "error": str(exc)}, as_json=args.json, text_lines=[f"Erro: {exc}"])
        return 1
