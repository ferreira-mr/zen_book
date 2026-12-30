"""Typst -> EPUB 3 builder using Typst's native HTML export and KINDLE_MATH_SAFETY.

Protects converted math fragments with placeholders before running HTML cleanup regexes
so no tag-merging rule can ever corrupt `.bf-frac` or math markup.
"""

from __future__ import annotations

import base64
import hashlib
import html
import os
import re
from pathlib import Path
from typing import Any

import typst

from bookforge.config import BookConfig, find_project_root
from bookforge.engines.typst_pdf import fix_typst_lists, strip_nested_set_page
from bookforge.epub.builder import EpubBuilder, EpubChapter
from bookforge.epub.math_kindle import mathml_to_kindle_html, restore_math_placeholders
from bookforge.epub.xhtml import html_to_xhtml_fragment

_BF_HTML_PRELUDE = r'''
#set text(lang: "pt", region: "BR")
#show pagebreak: none
#show colbreak: none
#let _bf-grid-cells(children) = {
  let out = ()
  for c in children {
    let f = c.func()
    if f == grid.cell { out.push((body: c.body, span: c.at("colspan", default: 1))) }
    else if f == grid.header or f == grid.footer { out += _bf-grid-cells(c.children) }
  }
  out
}
#show grid: it => {
  let n = if type(it.columns) == array { it.columns.len() } else if type(it.columns) == int { it.columns } else { 1 }
  let cells = _bf-grid-cells(it.children)
  if cells.len() == 0 { return none }
  if n <= 1 {
    html.elem("div", attrs: (class: "bf-stack"), cells.map(c => html.elem("div", attrs: (class: "bf-cell"), c.body)).join())
  } else {
    let rows = ()
    let cur = ()
    let used = 0
    for c in cells {
      cur.push(c)
      used += c.span
      if used >= n { rows.push(cur); cur = (); used = 0 }
    }
    if cur.len() > 0 { rows.push(cur) }
    html.elem("table", attrs: (class: "bf-grid"), rows.map(r => html.elem("tr", r.map(c => html.elem("td", attrs: if c.span > 1 { (colspan: str(c.span)) } else { (:) }, c.body)).join())).join())
  }
}
#show align: it => {
  let x = it.alignment.x
  if x == center { html.elem("div", attrs: (class: "bf-center"), it.body) }
  else if x == right or x == end { html.elem("div", attrs: (class: "bf-right"), it.body) }
  else { it.body }
}
#show place: it => it.body
#show pad: it => it.body
#show columns: it => it.body
#show scale: it => it.body
#show rotate: it => it.body
#show move: it => it.body
#show skew: it => it.body
#show hide: none
#show rect: it => if it.body != none { html.elem("div", attrs: (class: "bf-rect"), it.body) }
#show square: it => if it.body != none { html.elem("span", attrs: (class: "bf-shape"), it.body) }
#show circle: it => if it.body != none { html.elem("span", attrs: (class: "bf-shape"), it.body) }
#show ellipse: it => if it.body != none { html.elem("span", attrs: (class: "bf-shape"), it.body) }
#show stack: it => html.elem("div", attrs: (class: "bf-stack"), it.children.filter(c => type(c) == content).map(c => html.elem("div", attrs: (class: "bf-cell"), c)).join())
#show text.where(weight: "bold"): it => html.elem("b", it)
#show text.where(weight: "semibold"): it => html.elem("b", it)
#show text.where(weight: "extrabold"): it => html.elem("b", it)
#show text.where(weight: "black"): it => html.elem("b", it)
#show text.where(style: "italic"): it => html.elem("i", it)
'''

_HEADING_MACROS = {
    "part-banner": ("h1", "part-title"),
    "chapter-header": ("h1", "chapter-title"),
    "sec": ("h2", "section-title"),
    "subsec": ("h3", "subsection-title"),
    "exercicios-header": ("h3", "subsection-title"),
}
_BOX_MACROS = (
    "feature-box", "exemplo", "dica", "atencao", "obs", "obss",
    "questao", "solucao", "gabarito", "caixa-formula",
)
_CHAPTER_MARKER_RE = re.compile(r"^\s*#(?:chapter-header|part-banner)\s*\(", re.MULTILINE)
_TMP_PREFIX = "_bfepub_"


def _typst_include_order(source_dir: Path) -> list[Path]:
    main_typ = source_dir / "main.typ"
    files: list[Path] = []
    if main_typ.is_file():
        main_txt = re.sub(r"(?m)^\s*//.*$", "", main_typ.read_text(encoding="utf-8"))
        for m in re.finditer(r'#include\s+"([^"]+\.typ)"', main_txt):
            p = (source_dir / m.group(1)).resolve()
            if p.is_file() and p not in files:
                files.append(p)
    if not files:
        for sub in ("pages", "chapters"):
            d = source_dir / sub
            if d.is_dir():
                found = sorted(p.resolve() for p in d.glob("*.typ"))
                if found:
                    files = found
                    break
    return [f for f in files if not f.name.startswith((_TMP_PREFIX, "_bf_build_"))]


def _template_override_layer(template_text: str) -> str:
    lines = ["", "// ---- BookForge EPUB semantic override layer ----"]
    for name, (tag, cls) in _HEADING_MACROS.items():
        if re.search(rf"(?m)^#let\s+{re.escape(name)}\s*\(", template_text):
            ident = "_bf_orig_" + name.replace("-", "_")
            lines.append(f"#let {ident} = {name}")
            lines.append(f'#let {name}(..args) = html.elem("{tag}", attrs: (class: "{cls}"), {ident}(..args))')
    for name in _BOX_MACROS:
        if re.search(rf"(?m)^#let\s+{re.escape(name)}\s*\(", template_text):
            ident = "_bf_orig_" + name.replace("-", "_")
            lines.append(f"#let {ident} = {name}")
            lines.append(f'#let {name}(..args) = html.elem("aside", attrs: (class: "kindle-box"), {ident}(..args))')
    return "\n".join(lines) + "\n"


def _plain(fragment: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


def clean_typst_html(fragment: str) -> str:
    """Clean non-math HTML emitted by Typst (merging adjacent <b>/<i>, fixing headings)."""
    fragment = re.sub(r"</b>(\s*)<b>", r"\1", fragment)
    fragment = re.sub(r"</i>(\s*)<i>", r"\1", fragment)

    def fix_heading(m: re.Match[str]) -> str:
        inner = m.group(3)
        inner = re.sub(r"</p>\s*<p>", " ", inner)
        inner = re.sub(r"</?p>", "", inner)
        inner = re.sub(r"<div\b[^>]*>", "<span>", inner)
        inner = inner.replace("</div>", "</span> ")
        inner = re.sub(
            r"<table\b.*?</table>",
            lambda t: " ".join(f"<span>{c}</span>" for c in re.findall(r"<td[^>]*>(.*?)</td>", t.group(0), re.S)),
            inner,
            flags=re.S,
        )
        return f"<{m.group(1)}{m.group(2)}>{inner.strip()}</{m.group(1)}>"

    fragment = re.sub(r"<(h[1-6])(\b[^>]*)>(.*?)</\1>", fix_heading, fragment, flags=re.S)
    fragment = re.sub(r"<p>\s*</p>", "", fragment)
    fragment = re.sub(r'<div class="bf-(?:center|right|rect|cell)">\s*</div>', "", fragment)
    fragment = re.sub(r"</ol>\s*<ol[^>]*>", "", fragment)
    fragment = re.sub(r"</ul>\s*<ul[^>]*>", "", fragment)
    return fragment


def sanitize_typst_html_fragment(fragment: str) -> str:
    """Convert MathML to protected placeholders BEFORE running `clean_typst_html`."""
    math_store: list[str] = []
    protected = mathml_to_kindle_html(fragment, placeholder_store=math_store)
    cleaned = clean_typst_html(protected)
    return restore_math_placeholders(cleaned, math_store)


def _extract_li_items(section_html: str) -> list[tuple[str, str]]:
    items: list[tuple[str, str]] = []
    for m in re.finditer(r'<li id="([^"]+)">', section_html):
        start = m.end()
        depth, i = 1, start
        while depth and i < len(section_html):
            nxt_open = section_html.find("<li", i)
            nxt_close = section_html.find("</li>", i)
            if nxt_close == -1:
                break
            if nxt_open != -1 and nxt_open < nxt_close:
                depth += 1
                i = nxt_open + 3
            else:
                depth -= 1
                i = nxt_close + 5
        items.append((m.group(1), section_html[start : i - 5]))
    return items


def build_typst_kindle_epub(
    book_dir: Path,
    cfg: BookConfig,
    output_epub: Path,
    *,
    root_dir: Path | None = None,
) -> dict[str, Any]:
    """Build a Kindle-safe EPUB 3 from Typst sources via native Typst HTML export."""
    book_dir = Path(book_dir).resolve()
    output_epub = Path(output_epub).resolve()
    source_dir = book_dir / "source"
    root = Path(root_dir).resolve() if root_dir is not None else find_project_root(book_dir)

    files = _typst_include_order(source_dir)
    if not files:
        raise FileNotFoundError(f"No .typ files found in {source_dir}")

    texts = {f: f.read_text(encoding="utf-8") for f in files}
    has_markers = any(_CHAPTER_MARKER_RE.search(t) for t in texts.values())
    chunks: list[list[Path]] = []
    if has_markers:
        for f in files:
            if not chunks or _CHAPTER_MARKER_RE.search(texts[f]) or len(chunks[-1]) >= 40:
                chunks.append([f])
            else:
                chunks[-1].append(f)
    elif len(files) <= 60:
        chunks = [[f] for f in files]
    else:
        chunks = [files[i : i + 20] for i in range(0, len(files), 20)]

    template = source_dir / "template.typ"
    tmp_template = source_dir / f"{_TMP_PREFIX}template.typ"
    tmp_files: list[Path] = []
    for stale in source_dir.rglob(f"{_TMP_PREFIX}*"):
        stale.unlink(missing_ok=True)

    # Read base macros text if template imports shared templates, so overrides wrap macros too.
    def collect_macro_sources(tpl_path: Path) -> str:
        combined = tpl_path.read_text(encoding="utf-8")
        base_typ = root / "templates" / "typst" / "base.typ"
        if base_typ.is_file() and "templates/typst/" in combined:
            combined = base_typ.read_text(encoding="utf-8") + "\n" + combined
        return combined

    def rewrite_imports(src_file: Path, text: str) -> str:
        if not template.is_file():
            return text

        def repl(m: re.Match[str]) -> str:
            target = (src_file.parent / m.group(2)).resolve()
            if target == template.resolve():
                new_rel = os.path.relpath(tmp_template, src_file.parent).replace("\\", "/")
                return f'{m.group(1)}"{new_rel}"'
            return m.group(0)

        return re.sub(r'(#import\s+)"([^"]*template\.typ)"', repl, text)

    wrapper = source_dir / f"{_TMP_PREFIX}book.typ"
    try:
        if template.is_file():
            tpl_text = template.read_text(encoding="utf-8")
            override_src = _template_override_layer(collect_macro_sources(template))
            tmp_template.write_text(tpl_text + override_src, encoding="utf-8")
            tmp_files.append(tmp_template)

        wrapper_lines = [_BF_HTML_PRELUDE]
        for ci, chunk in enumerate(chunks):
            wrapper_lines.append(f'#html.elem("div", attrs: (class: "bf-chunk", "data-bf": "{ci}"))[')
            for f in chunk:
                tmp_f = f.with_name(_TMP_PREFIX + f.name)
                tmp_f.write_text(
                    fix_typst_lists(strip_nested_set_page(rewrite_imports(f, texts[f]))),
                    encoding="utf-8",
                )
                tmp_files.append(tmp_f)
                rel = os.path.relpath(tmp_f, source_dir).replace("\\", "/")
                wrapper_lines.append(f'  #include "{rel}"')
            wrapper_lines.append("]")
        wrapper.write_text("\n".join(wrapper_lines) + "\n", encoding="utf-8")
        tmp_files.append(wrapper)

        try:
            html_bytes, _warns = typst.compile_with_warnings(
                str(wrapper),
                root=str(root),
                format="html",
                sys_inputs={"target": "epub", "title": cfg.title, "author": cfg.author},
            )
        except Exception as exc:
            raise RuntimeError(f"Failed to compile Typst HTML export: {str(exc).replace(_TMP_PREFIX, '')}") from exc
    finally:
        for t in tmp_files:
            t.unlink(missing_ok=True)

    full_html = html_bytes.decode("utf-8")
    head_css = "\n".join(re.findall(r"(?s)<style>(.*?)</style>", full_html.split("<body", 1)[0]))
    body = full_html.split("<body", 1)[1]
    body = body[body.find(">") + 1 : body.rfind("</body>")]

    notes_html = ""
    nm = re.search(r'<section role="doc-endnotes">.*?</section>\s*$', body, re.S)
    if nm:
        notes_html = sanitize_typst_html_fragment(nm.group(0))
        body = body[: nm.start()]

    starts = [(m.start(), m.end()) for m in re.finditer(r'<div class="bf-chunk" data-bf="\d+">', body)]
    chunk_bodies: list[str] = []
    for k, (_s, e) in enumerate(starts):
        seg_end = starts[k + 1][0] if k + 1 < len(starts) else len(body)
        seg = body[e:seg_end].rstrip()
        if seg.endswith("</div>"):
            seg = seg[:-6]
        chunk_bodies.append(seg)

    builder = EpubBuilder(
        slug=cfg.slug,
        title=cfg.title,
        author=cfg.author,
        language=cfg.language,
        extra_css=f"/* Typst HTML export styles */\n{head_css}" if head_css else "",
    )

    ext_by_mime = {
        "image/png": "png",
        "image/jpeg": "jpg",
        "image/jpg": "jpg",
        "image/gif": "gif",
        "image/svg+xml": "svg",
        "image/webp": "webp",
    }

    def extract_img(m: re.Match[str]) -> str:
        mime, b64 = m.group(1), m.group(2)
        data = base64.b64decode(b64)
        ext = ext_by_mime.get(mime, "bin")
        name = f"img_{hashlib.sha1(data).hexdigest()[:16]}.{ext}"
        builder.add_image(name, data, "image/jpeg" if mime == "image/jpg" else mime)
        return f'src="assets/images/{name}"'

    chunk_bodies = [re.sub(r'src="data:([\w/+.-]+);base64,([^"]+)"', extract_img, cb) for cb in chunk_bodies]
    chunk_bodies = [re.sub(r"<img(?![^>]*\balt=)", '<img alt=""', cb) for cb in chunk_bodies]
    chunk_bodies = [sanitize_typst_html_fragment(cb) for cb in chunk_bodies]

    chap_titles: list[str] = []
    for idx, (chunk, cb) in enumerate(zip(chunks, chunk_bodies, strict=True)):
        title_str = ""
        hm = re.search(r"<h1\b[^>]*>(.*?)</h1>", cb, re.S) or re.search(r"<h([2-4])\b[^>]*>(.*?)</h\1>", cb, re.S)
        if hm:
            title_str = _plain(hm.group(hm.lastindex or 1))
        if not title_str:
            centers = [_plain(c) for c in re.findall(r'<div class="bf-center">(.*?)</div>', cb, re.S)[:2]]
            centers = [c for c in centers if c]
            if centers:
                title_str = (
                    centers[0]
                    if len(centers) == 1 or len(centers[0]) > 25
                    else f"{centers[0]} — {centers[1]}"
                )
        if not title_str:
            title_str = (
                chunk[0].stem.replace("-", " ").replace("_", " ").title()
                if len(chunk) == 1
                else f"Parte {idx + 1}"
            )
        chap_titles.append(title_str[:120])

    chap_files = [f"chap_{i + 1:03d}.xhtml" for i in range(len(chunk_bodies))]
    id_to_file: dict[str, str] = {}
    for fname, cb in zip(chap_files, chunk_bodies, strict=True):
        for i_m in re.finditer(r'\bid="([^"]+)"', cb):
            id_to_file[i_m.group(1)] = fname

    notes_by_file: dict[str, list[str]] = {}
    if notes_html:
        for note_id, content in _extract_li_items(notes_html):
            back = re.search(r'<sup role="doc-backlink"><a href="#([^"]+)">(.*?)</a></sup>', content)
            ref_id = back.group(1) if back else ""
            label = _plain(back.group(2)) if back else ""
            content = re.sub(r'<sup role="doc-backlink">.*?</sup>', "", content, count=1, flags=re.S)
            target = id_to_file.get(ref_id, chap_files[-1] if chap_files else "")
            id_to_file[note_id] = target
            notes_by_file.setdefault(target, []).append(
                f'<aside epub:type="footnote" role="doc-footnote" class="footnote" id="{note_id}">'
                f'<p><a href="#{ref_id}">{label}</a> {content.strip()}</p></aside>'
            )

    for cand in ("capa.jpg", "capa.jpeg", "capa.png", "cover.jpg", "cover.jpeg", "cover.png"):
        cov = book_dir / "assets" / "figures" / cand
        if cov.is_file():
            cmime = "image/png" if cov.suffix.lower() == ".png" else "image/jpeg"
            builder.set_cover(f"cover{cov.suffix.lower()}", cov.read_bytes(), cmime)
            break

    for idx, (fname, cb, ctitle) in enumerate(zip(chap_files, chunk_bodies, chap_titles, strict=True), start=1):
        def fix_href(m: re.Match[str], cur_file: str = fname) -> str:
            target_id = m.group(1)
            target_file = id_to_file.get(target_id)
            if target_file and target_file != cur_file:
                return f'href="{target_file}#{target_id}"'
            return m.group(0)

        cb = re.sub(
            r'<sup id="([^"]+)" role="doc-noteref"><a href="#([^"]+)">',
            r'<sup id="\1" role="doc-noteref"><a epub:type="noteref" href="#\2">',
            cb,
        )
        cb = re.sub(r'href="#([^"]+)"', fix_href, cb)
        notes = "".join(notes_by_file.get(fname, []))
        if notes:
            notes = re.sub(r'href="#([^"]+)"', fix_href, notes)

        body_xhtml = html_to_xhtml_fragment(cb + notes)
        props = ["svg"] if "<svg" in body_xhtml else []
        builder.add_chapter(
            EpubChapter(
                id=f"chap_{idx:03d}",
                filename=fname,
                title=ctitle,
                body_xhtml=body_xhtml,
                properties=props,
            )
        )

    result = builder.build(output_epub)
    result["source_files"] = len(files)
    return result
