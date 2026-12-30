"""Mechanical enforcement of BookForge's Hard Guardrails for units and built deliverables."""

from __future__ import annotations

import re
import statistics
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import pymupdf

from bookforge.config import BookConfig, deliverable_filename
from bookforge.engines.typst_pdf import compile_typst_unit
from bookforge.epub.xhtml import validate_epub_archive
from bookforge.state import load_glossary, load_manifest

Severity = Literal["error", "warning"]

_TRUNCATION_PATTERNS = [
    re.compile(r"\[\s*\.\.\.\s*(?:restante|continua|omitido|texto|more|rest)[^\]]*\]", re.I),
    re.compile(r"\[\s*continua\s*\]", re.I),
    re.compile(r"\b(?:TODO|FIXME)\b"),
    re.compile(r"(?:%|//)\s*(?:traduzir|transcrever)\s+depois", re.I),
    re.compile(r"(?:%|//)\s*restante\s+do\s+(?:texto|cap[ií]tulo)", re.I),
]

_ARTIFICIAL_LABEL_PATTERNS = [
    re.compile(r"(?:Nota|Dica|Aviso|Importante)\s*:\s*(?:\*\*|\\textbf\{)", re.I),
    re.compile(r"(?:ℹ️|💡|⚠️)"),
]

_CHROME_PATTERNS = [
    re.compile(r"access\s+for\s+free\s+at\s+openstax\.org", re.I),
]

_TYPST_MICROFONT_RE = re.compile(r"#set\s+text\([^)]*\bsize\s*:\s*([0-9.]+)\s*pt", re.I)
_TYPST_SET_PAGE_RE = re.compile(r"#set\s+page\s*\(")
_TYPST_IMG_RE = re.compile(r'#(?:book-fig|image)\s*\(\s*"([^"]+)"')
_LATEX_IMG_RE = re.compile(r"\\(?:bookfigure|includegraphics(?:\[[^\]]*\])?)\s*\{([^}]+)\}")
_LATEX_ENV_RE = re.compile(r"\\(begin|end)\s*\{([^}]+)\}")

_EXPECTED_PDF_MM: dict[str, tuple[float, float]] = {
    "Screen": (185.0, 260.0),
    "Print-A4": (210.0, 297.0),
    "Kindle": (105.0, 140.0),
}
_PT_TO_MM = 25.4 / 72.0


@dataclass
class GuardrailIssue:
    rule: str
    severity: Severity
    file: str
    message: str
    line: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule": self.rule,
            "severity": self.severity,
            "file": self.file,
            "line": self.line,
            "message": self.message,
        }


def _line_number(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _resolve_asset_path(book_dir: Path, unit_file: Path, raw_ref: str) -> Path:
    if raw_ref.startswith("/"):
        from bookforge.config import find_project_root

        return find_project_root(book_dir) / raw_ref.lstrip("/")
    cand_rel = (unit_file.parent / raw_ref).resolve()
    if cand_rel.is_file():
        return cand_rel
    return (book_dir / raw_ref).resolve()


def _check_latex_env_balance(text: str, rel_file: str) -> list[GuardrailIssue]:
    issues: list[GuardrailIssue] = []
    # Ignore comments and verbatim/lstlisting contents
    cleaned = re.sub(r"\\begin\{(verbatim|lstlisting)\}.*?\\end\{\1\}", "", text, flags=re.S)
    cleaned = re.sub(r"(?<!\\)%.*$", "", cleaned, flags=re.M)
    stack: list[tuple[str, int]] = []
    for m in _LATEX_ENV_RE.finditer(cleaned):
        kind, env = m.group(1), m.group(2).strip()
        line_no = _line_number(cleaned, m.start())
        if kind == "begin":
            stack.append((env, line_no))
        else:
            if not stack or stack[-1][0] != env:
                expected = stack[-1][0] if stack else "none"
                issues.append(
                    GuardrailIssue(
                        rule="LATEX_SYNTAX",
                        severity="error",
                        file=rel_file,
                        line=line_no,
                        message=f"Mismatched \\end{{{env}}} (expected \\end{{{expected}}}).",
                    )
                )
            else:
                stack.pop()
    for env, line_no in stack:
        issues.append(
            GuardrailIssue(
                rule="LATEX_SYNTAX",
                severity="error",
                file=rel_file,
                line=line_no,
                message=f"Unclosed \\begin{{{env}}}.",
            )
        )
    return issues


def _check_unescaped_percent(text: str, rel_file: str) -> list[GuardrailIssue]:
    issues: list[GuardrailIssue] = []
    in_verbatim = False
    for idx, line in enumerate(text.splitlines(), start=1):
        if re.search(r"\\begin\{(?:verbatim|lstlisting)\}", line):
            in_verbatim = True
            continue
        if re.search(r"\\end\{(?:verbatim|lstlisting)\}", line):
            in_verbatim = False
            continue
        if in_verbatim:
            continue
        if re.search(r"\d+(?:[.,]\d+)?\s*(?<!\\)%", line):
            issues.append(
                GuardrailIssue(
                    rule="LATEX_SYNTAX",
                    severity="warning",
                    file=rel_file,
                    line=idx,
                    message="Possible unescaped '%' after a number (use '\\%' in LaTeX prose).",
                )
            )
    return issues


def check_unit_file(
    book_dir: Path,
    cfg: BookConfig,
    unit_file: Path,
    *,
    unit_id: str | None = None,
    compile_check: bool = True,
) -> list[GuardrailIssue]:
    """Run all static and compile-time guardrail checks on a single `.typ` or `.tex` unit."""
    book_dir = Path(book_dir).resolve()
    unit_file = Path(unit_file).resolve()
    rel_file = unit_file.relative_to(book_dir).as_posix() if unit_file.is_relative_to(book_dir) else str(unit_file)
    if not unit_file.is_file():
        return [GuardrailIssue("MISSING_UNIT", "error", rel_file, "Unit source file does not exist.")]

    text = unit_file.read_text(encoding="utf-8", errors="replace")
    issues: list[GuardrailIssue] = []

    for pat in _TRUNCATION_PATTERNS:
        for m in pat.finditer(text):
            issues.append(
                GuardrailIssue(
                    rule="ZERO_TRUNCATION",
                    severity="error",
                    file=rel_file,
                    line=_line_number(text, m.start()),
                    message=f"Forbidden truncation/placeholder marker found: {m.group(0)!r}.",
                )
            )

    for pat in _ARTIFICIAL_LABEL_PATTERNS:
        for m in pat.finditer(text):
            issues.append(
                GuardrailIssue(
                    rule="NO_ARTIFICIAL_LABELS",
                    severity="error",
                    file=rel_file,
                    line=_line_number(text, m.start()),
                    message=f"Forbidden artificial prefix or emoji found: {m.group(0)!r}.",
                )
            )

    for pat in _CHROME_PATTERNS:
        for m in pat.finditer(text):
            issues.append(
                GuardrailIssue(
                    rule="CLEAN_PAGE_CHROME",
                    severity="error",
                    file=rel_file,
                    line=_line_number(text, m.start()),
                    message=f"Repetitive source chrome leaked: {m.group(0)!r}.",
                )
            )

    ext = unit_file.suffix.lower()
    if ext == ".typ":
        for m in _TYPST_MICROFONT_RE.finditer(text):
            size_pt = float(m.group(1))
            if size_pt < 8.5:
                issues.append(
                    GuardrailIssue(
                        rule="ZERO_MICROFONTS",
                        severity="error",
                        file=rel_file,
                        line=_line_number(text, m.start()),
                        message=f"Font size {size_pt}pt is below minimum allowed (8.5pt).",
                    )
                )
        for m in _TYPST_SET_PAGE_RE.finditer(text):
            issues.append(
                GuardrailIssue(
                    rule="CLEAN_PAGE_CHROME",
                    severity="error",
                    file=rel_file,
                    line=_line_number(text, m.start()),
                    message="Do not call '#set page(...)' inside individual unit files; use theme.typ.",
                )
            )
        for m in _TYPST_IMG_RE.finditer(text):
            ref = m.group(1)
            if not _resolve_asset_path(book_dir, unit_file, ref).is_file():
                issues.append(
                    GuardrailIssue(
                        rule="MISSING_ASSET",
                        severity="error",
                        file=rel_file,
                        line=_line_number(text, m.start()),
                        message=f"Referenced image not found: {ref}",
                    )
                )
        if compile_check:
            ok, err = compile_typst_unit(book_dir, unit_file)
            if not ok:
                issues.append(
                    GuardrailIssue(
                        rule="TYPST_COMPILE",
                        severity="error",
                        file=rel_file,
                        message=f"Typst compilation failed: {err}",
                    )
                )
    elif ext == ".tex":
        issues.extend(_check_latex_env_balance(text, rel_file))
        issues.extend(_check_unescaped_percent(text, rel_file))
        for m in _LATEX_IMG_RE.finditer(text):
            ref = m.group(1).strip()
            if not _resolve_asset_path(book_dir, unit_file, ref).is_file():
                issues.append(
                    GuardrailIssue(
                        rule="MISSING_ASSET",
                        severity="error",
                        file=rel_file,
                        line=_line_number(text, m.start()),
                        message=f"Referenced image not found: {ref}",
                    )
                )

    # Length-ratio heuristic against extracted raw text when available
    uid = unit_id or unit_file.stem
    raw_txt_path = book_dir / "intermediate" / "text_raw" / f"{uid}.txt"
    if raw_txt_path.is_file():
        src_len = len(raw_txt_path.read_text(encoding="utf-8", errors="ignore").strip())
        out_len = len(text.strip())
        if src_len >= 200 and out_len < src_len * 0.35:
            issues.append(
                GuardrailIssue(
                    rule="ZERO_TRUNCATION",
                    severity="warning",
                    file=rel_file,
                    message=f"Output length ({out_len} chars) is <35% of extracted source ({src_len} chars). Verify no content was summarized or dropped.",
                )
            )
    _ = cfg
    return issues


def check_unit(
    book_dir: Path,
    cfg: BookConfig,
    unit_id_or_path: str,
    *,
    compile_check: bool = True,
) -> dict[str, Any]:
    """Check a single unit by manifest ID or relative file path."""
    book_dir = Path(book_dir).resolve()
    mf = load_manifest(book_dir)
    unit = mf.get_unit(unit_id_or_path)
    if unit is not None:
        target_path = book_dir / unit.source_file
        uid: str | None = unit.id
    else:
        cand = Path(unit_id_or_path)
        target_path = cand if cand.is_absolute() else (book_dir / cand)
        uid = target_path.stem

    issues = check_unit_file(book_dir, cfg, target_path, unit_id=uid, compile_check=compile_check)
    errors = [i.to_dict() for i in issues if i.severity == "error"]
    warnings = [i.to_dict() for i in issues if i.severity == "warning"]
    return {
        "ok": len(errors) == 0,
        "slug": cfg.slug,
        "unit": unit_id_or_path,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "issues": [i.to_dict() for i in issues],
    }


def check_book(
    book_dir: Path,
    cfg: BookConfig,
    *,
    compile_check: bool = True,
) -> dict[str, Any]:
    """Check all unit files in a book."""
    book_dir = Path(book_dir).resolve()
    source_dir = book_dir / "source"
    targets: list[tuple[str | None, Path]] = []
    for sub in ("pages", "chapters"):
        d = source_dir / sub
        if d.is_dir():
            for f in sorted(d.iterdir()):
                if (
                    f.is_file()
                    and f.suffix.lower() in {".typ", ".tex"}
                    and not f.name.startswith(("_bf_build_", "_bfepub_"))
                ):
                    targets.append((f.stem, f))

    all_issues: list[GuardrailIssue] = []
    for uid, path in targets:
        all_issues.extend(check_unit_file(book_dir, cfg, path, unit_id=uid, compile_check=compile_check))

    errors = [i for i in all_issues if i.severity == "error"]
    warnings = [i for i in all_issues if i.severity == "warning"]
    return {
        "ok": len(errors) == 0,
        "slug": cfg.slug,
        "units_checked": len(targets),
        "error_count": len(errors),
        "warning_count": len(warnings),
        "issues": [i.to_dict() for i in all_issues],
    }


def _inspect_pdf_deliverable(pdf_path: Path, target_label: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    exp_w, exp_h = _EXPECTED_PDF_MM[target_label]
    with pymupdf.open(str(pdf_path)) as doc:
        page_count = len(doc)
        if page_count == 0:
            issues.append(GuardrailIssue("PDF_EMPTY", "error", pdf_path.name, "PDF has 0 pages.").to_dict())
            return issues, {"pages": 0}
        first = doc[0].rect
        w_mm = first.width * _PT_TO_MM
        h_mm = first.height * _PT_TO_MM
        if abs(w_mm - exp_w) > 3.5 or abs(h_mm - exp_h) > 3.5:
            issues.append(
                GuardrailIssue(
                    "PDF_GEOMETRY",
                    "error",
                    pdf_path.name,
                    f"Expected ~{exp_w:.0f}x{exp_h:.0f}mm for {target_label}, got {w_mm:.1f}x{h_mm:.1f}mm.",
                ).to_dict()
            )
        meta: dict[str, Any] = {
            "pages": page_count,
            "width_mm": round(w_mm, 1),
            "height_mm": round(h_mm, 1),
            "size_bytes": pdf_path.stat().st_size,
        }
        if target_label == "Kindle":
            font_sizes: list[float] = []
            for p_idx in range(min(page_count, 5)):
                page_dict = doc[p_idx].get_text("dict")
                for block in page_dict.get("blocks", []):
                    for line in block.get("lines", []):
                        for span in line.get("spans", []):
                            text = str(span.get("text") or "").strip()
                            if len(text) >= 4:
                                font_sizes.append(float(span.get("size", 0.0)))
            if font_sizes:
                med = statistics.median(font_sizes)
                meta["median_font_pt"] = round(med, 2)
                if med < 9.5:
                    issues.append(
                        GuardrailIssue(
                            "ZERO_MICROFONTS",
                            "error",
                            pdf_path.name,
                            f"Kindle PDF median font size {med:.1f}pt is below minimum comfortable size (9.5pt).",
                        ).to_dict()
                    )
    return issues, meta


def validate_book(book_dir: Path, cfg: BookConfig) -> dict[str, Any]:
    """Validate book metadata, manifest, glossary, all source units, and built deliverables."""
    book_dir = Path(book_dir).resolve()
    issues: list[dict[str, Any]] = []
    deliverables: dict[str, Any] = {}

    try:
        cfg.validate()
    except Exception as exc:
        issues.append(GuardrailIssue("CONFIG", "error", "book.yaml", str(exc)).to_dict())

    try:
        mf = load_manifest(book_dir)
        manifest_stats = mf.stats()
    except Exception as exc:
        issues.append(GuardrailIssue("MANIFEST", "error", "state/manifest.json", str(exc)).to_dict())
        manifest_stats = {}

    try:
        load_glossary(book_dir)
    except Exception as exc:
        issues.append(GuardrailIssue("GLOSSARY", "error", "state/glossary.json", str(exc)).to_dict())

    source_report = check_book(book_dir, cfg, compile_check=True)
    issues.extend(source_report["issues"])

    dist_dir = book_dir / "dist"
    if dist_dir.is_dir():
        for label in ("Screen", "Print-A4", "Kindle"):
            pdf_path = dist_dir / deliverable_filename(cfg, label, "pdf")
            if pdf_path.is_file():
                pdf_issues, meta = _inspect_pdf_deliverable(pdf_path, label)
                issues.extend(pdf_issues)
                deliverables[f"{label}.pdf"] = meta

        epub_path = dist_dir / deliverable_filename(cfg, "Kindle", "epub")
        if epub_path.is_file():
            epub_rep = validate_epub_archive(epub_path)
            deliverables["Kindle.epub"] = {
                "ok": epub_rep["ok"],
                "xhtml_documents": epub_rep["xhtml_documents"],
                "size_bytes": epub_path.stat().st_size,
            }
            for err in epub_rep["errors"]:
                issues.append(GuardrailIssue("EPUB_VALIDATION", "error", epub_path.name, err).to_dict())
            for warn in epub_rep["warnings"]:
                issues.append(GuardrailIssue("EPUB_LEAK", "warning", epub_path.name, warn).to_dict())

    error_count = sum(1 for i in issues if i["severity"] == "error")
    warning_count = sum(1 for i in issues if i["severity"] == "warning")
    return {
        "ok": error_count == 0,
        "slug": cfg.slug,
        "manifest_stats": manifest_stats,
        "deliverables": deliverables,
        "error_count": error_count,
        "warning_count": warning_count,
        "issues": issues,
    }
