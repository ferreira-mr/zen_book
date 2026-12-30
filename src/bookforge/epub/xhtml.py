"""XHTML serialization, XML validation, markup leak detection, and EPUB archive validation."""

from __future__ import annotations

import html
import os
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

MATHML_NS = "http://www.w3.org/1998/Math/MathML"
PLANE1_MATH_RE = re.compile(r"[\U0001D400-\U0001D7FF]")

_VOID_TAGS = (
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
)
_VOID_RE = re.compile(
    r"<(" + "|".join(_VOID_TAGS) + r")\b((?:[^>\"']|\"[^\"]*\"|'[^']*')*?)\s*/?>", re.I
)
_NAMED_ENTITY_RE = re.compile(r"&(?!(?:amp|lt|gt|quot|apos);)([a-zA-Z][a-zA-Z0-9]*);")
_BARE_AMP_RE = re.compile(r"&(?!(?:[a-zA-Z][a-zA-Z0-9]*|#[0-9]+|#x[0-9a-fA-F]+);)")


def html_to_xhtml_fragment(fragment: str) -> str:
    """Convert an HTML5 fragment into well-formed XHTML."""
    fragment = _VOID_RE.sub(lambda m: f"<{m.group(1)}{m.group(2).rstrip()}/>", fragment)
    fragment = _NAMED_ENTITY_RE.sub(
        lambda m: html.unescape(m.group(0))
        if html.unescape(m.group(0)) != m.group(0)
        else f"&amp;{m.group(1)};",
        fragment,
    )
    fragment = _BARE_AMP_RE.sub("&amp;", fragment)
    fragment = re.sub(r"<math(?![^>]*\bxmlns=)", f'<math xmlns="{MATHML_NS}"', fragment)
    return fragment


def xhtml_document(
    title: str,
    body: str,
    *,
    css_href: str = "kindle.css",
    body_attrs: str = "",
    lang: str = "pt-BR",
) -> str:
    """Build a complete EPUB 3 XHTML document."""
    attrs = f" {body_attrs}" if body_attrs else ""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<!DOCTYPE html>\n"
        f'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" '
        f'xml:lang="{html.escape(lang)}" lang="{html.escape(lang)}">\n'
        "<head>\n"
        '    <meta charset="UTF-8"/>\n'
        f"    <title>{html.escape(title)}</title>\n"
        f'    <link rel="stylesheet" type="text/css" href="{html.escape(css_href)}"/>\n'
        "</head>\n"
        f"<body{attrs}>\n"
        f"{body}\n"
        "</body>\n"
        "</html>\n"
    )


def validate_xhtml(content: str, name: str = "") -> str | None:
    """Return None when `content` is well-formed XML, otherwise a diagnostic error string."""
    try:
        ET.fromstring(content.encode("utf-8"))
        return None
    except ET.ParseError as exc:
        line_no = exc.position[0] if hasattr(exc, "position") else 0
        lines = content.splitlines()
        ctx = lines[line_no - 1][:200] if 0 < line_no <= len(lines) else ""
        return f"{name}: {exc} :: {ctx}"


_LEAK_PATTERNS = {
    "comando LaTeX": re.compile(
        r"\\(?:begin|end|text[a-z]+|emph|section|chapter|item|frac|href|url|vspace|hspace|"
        r"small|large|Large|Huge|bfseries|sffamily|itshape|centering|noindent|par\b|"
        r"includegraphics|caption|label|ref|cite|footnote|quad|times|rightarrow)\b"
    ),
    "chamada Typst": re.compile(
        r"#(?:text|align|block|box|grid|table|strong|emph|link|image|figure|place|rect|"
        r"set|show|let|import|include|v|h|pad|stack|columns|par|smallcaps|underline|"
        r"linebreak|pagebreak|context|for|if|sym)\b[\(\[\s.]"
    ),
    "argumento nomeado Typst": re.compile(
        r"\b(?:fill|inset|stroke|weight|tracking|radius|columns|font):\s*"
        r"(?:rgb|\(|\d|\"|cor-|font-|white|black|none|auto)"
    ),
}


def visible_text(xhtml: str) -> str:
    """Extract reader-visible text, excluding <head>, <pre>, <code>, and <math>."""
    s = re.sub(r"(?is)<head.*?</head>", " ", xhtml)
    s = re.sub(r"(?is)<(pre|code|math)\b.*?</\1>", " ", s)
    s = re.sub(r"<[^>]+>", " ", s)
    return html.unescape(s)


def find_markup_leaks(xhtml: str, *, max_samples: int = 5) -> dict[str, list[str]]:
    """Detect residual LaTeX/Typst markup leaked into reader-visible XHTML text."""
    text = visible_text(xhtml)
    found: dict[str, list[str]] = {}
    for label, pat in _LEAK_PATTERNS.items():
        for m in pat.finditer(text):
            lst = found.setdefault(label, [])
            if len(lst) < max_samples:
                a, b = max(0, m.start() - 40), min(len(text), m.end() + 40)
                lst.append(re.sub(r"\s+", " ", text[a:b]).strip())
    return found


def report_leaks(docs: dict[str, str], *, tag: str = "EPUB") -> dict[str, dict[str, list[str]]]:
    """Collect and return markup leaks across XHTML documents."""
    leaks_by_doc: dict[str, dict[str, list[str]]] = {}
    for name, content in docs.items():
        leaks = find_markup_leaks(content)
        if leaks:
            leaks_by_doc[name] = leaks
    return leaks_by_doc


def write_epub_zip(staging: Path, output_epub: Path) -> Path:
    """Package `staging` into an EPUB archive with uncompressed `mimetype` as first entry."""
    output_epub = Path(output_epub)
    output_epub.parent.mkdir(parents=True, exist_ok=True)
    if output_epub.exists():
        output_epub.unlink()
    with zipfile.ZipFile(output_epub, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        for root, dirs, files in os.walk(staging):
            dirs.sort()
            for file in sorted(files):
                full_path = Path(root) / file
                rel_path = full_path.relative_to(staging).as_posix()
                if rel_path == "mimetype":
                    continue
                zf.write(full_path, rel_path, compress_type=zipfile.ZIP_DEFLATED)
    return output_epub


def validate_epub_archive(epub_path: Path) -> dict[str, Any]:
    """Validate an EPUB 3 archive against XML, packaging, leak, and KINDLE_MATH_SAFETY rules."""
    epub_path = Path(epub_path)
    errors: list[str] = []
    warnings: list[str] = []
    xhtml_count = 0
    leaks: dict[str, dict[str, list[str]]] = {}

    if not epub_path.is_file():
        return {"ok": False, "path": str(epub_path), "errors": ["EPUB file not found"], "warnings": []}

    with zipfile.ZipFile(epub_path, "r") as zf:
        infos = zf.infolist()
        names = set(zf.namelist())
        if not infos or infos[0].filename != "mimetype":
            errors.append("EPUB packaging violation: 'mimetype' must be the first ZIP entry.")
        else:
            if infos[0].compress_type != zipfile.ZIP_STORED:
                errors.append("EPUB packaging violation: 'mimetype' must be stored uncompressed.")
            mime_val = zf.read("mimetype").decode("ascii", errors="replace").strip()
            if mime_val != "application/epub+zip":
                errors.append(f"Invalid mimetype content: {mime_val!r}")

        if "META-INF/container.xml" not in names:
            errors.append("Missing META-INF/container.xml")
        else:
            try:
                container_root = ET.fromstring(zf.read("META-INF/container.xml"))
                rf = container_root.find(".//{urn:oasis:names:tc:opendocument:xmlns:container}rootfile")
                if rf is None or "full-path" not in rf.attrib:
                    errors.append("META-INF/container.xml missing <rootfile full-path=...>")
                else:
                    opf_path = rf.attrib["full-path"]
                    if opf_path not in names:
                        errors.append(f"OPF referenced in container.xml missing: {opf_path}")
                    else:
                        ET.fromstring(zf.read(opf_path))
            except ET.ParseError as exc:
                errors.append(f"Invalid container/OPF XML: {exc}")

        for name in sorted(names):
            if not name.lower().endswith((".xhtml", ".html", ".htm")):
                continue
            xhtml_count += 1
            raw = zf.read(name).decode("utf-8", errors="replace")
            xml_err = validate_xhtml(raw, name)
            if xml_err:
                errors.append(f"Invalid XHTML: {xml_err}")

            # KINDLE_MATH_SAFETY: no raw <math> tags or Plane 1 math Unicode codepoints
            if re.search(r"<math\b", raw, re.I):
                errors.append(f"KINDLE_MATH_SAFETY violation in {name}: raw <math> tag present.")
            p1_match = PLANE1_MATH_RE.search(raw)
            if p1_match:
                cp = ord(p1_match.group(0))
                errors.append(
                    f"KINDLE_MATH_SAFETY violation in {name}: Plane 1 math glyph U+{cp:04X} present."
                )

            # Check local image references exist inside the archive
            base_dir = posixpath.dirname(name)
            for img_m in re.finditer(r'<img\b[^>]*\bsrc="([^"]+)"', raw):
                src = img_m.group(1)
                if src.startswith(("http://", "https://", "data:")):
                    continue
                target = posixpath.normpath(posixpath.join(base_dir, src)) if base_dir else src
                if target not in names:
                    errors.append(f"Missing image asset referenced by {name}: {src}")

            doc_leaks = find_markup_leaks(raw)
            if doc_leaks:
                leaks[name] = doc_leaks
                warnings.append(f"Possible leaked markup in {name}: {', '.join(doc_leaks.keys())}")

    return {
        "ok": len(errors) == 0,
        "path": str(epub_path),
        "xhtml_documents": xhtml_count,
        "errors": errors,
        "warnings": warnings,
        "leaks": leaks,
    }
