"""LaTeX -> Kindle-safe EPUB 3 converter with proper tabular, figure[H], TOC, and math support."""

from __future__ import annotations

import html
import re
from pathlib import Path
from typing import Any

from bookforge.config import BookConfig
from bookforge.epub.builder import EpubBuilder, EpubChapter
from bookforge.epub.math_kindle import latex_math_to_kindle_html
from bookforge.epub.xhtml import html_to_xhtml_fragment

_AMP_PLACEHOLDER = "@@BF_ESCAPED_AMP@@"
_LBRACE_PLACEHOLDER = "@@BF_LBRACE@@"
_RBRACE_PLACEHOLDER = "@@BF_RBRACE@@"

_SYMBOLS = [
    (r"\copyright", "©"),
    (r"\textregistered", "®"),
    (r"\texttrademark", "™"),
    (r"\textbullet", "•"),
    (r"\textordmasculine", "º"),
    (r"\textordfeminine", "ª"),
    (r"\textbackslash", "\\"),
    (r"\textasciitilde{}", "~"),
    (r"\textasciitilde", "~"),
    (r"\textasciicircum", "^"),
    (r"\textbar", "|"),
    (r"\textless", "&lt;"),
    (r"\textgreater", "&gt;"),
    (r"\dots", "…"),
    (r"\ldots", "…"),
    (r"\times", "×"),
    (r"\div", "÷"),
    (r"\rightarrow", "→"),
    (r"\leftarrow", "←"),
    (r"\uparrow", "↑"),
    (r"\downarrow", "↓"),
    (r"\pi", "π"),
    (r"\Sigma", "Σ"),
    (r"\alpha", "α"),
    (r"\beta", "β"),
    (r"\lambda", "λ"),
    (r"\mu", "μ"),
    (r"\infty", "∞"),
    (r"\ge", "≥"),
    (r"\le", "≤"),
    (r"\neq", "≠"),
    (r"\approx", "≈"),
    (r"\forall", "∀"),
    (r"\exists", "∃"),
    (r"\wedge", "∧"),
    (r"\circ", "°"),
    (r"\quad", " "),
    (r"\qquad", "  "),
    (r"\%", "%"),
    (r"\&", _AMP_PLACEHOLDER),
    (r"\#", "#"),
    (r"\_", "_"),
    (r"\$", "$"),
]


def extract_macro_args(text: str, macro_name: str, num_args: int = 1) -> list[tuple[int, int, list[str]]]:
    """Locate `\\macro_name{arg1}{arg2}...` with balanced nested brace parsing."""
    pattern = re.compile(rf"\\{re.escape(macro_name)}\*?\b")
    results: list[tuple[int, int, list[str]]] = []
    pos = 0
    while True:
        m = pattern.search(text, pos)
        if not m:
            break
        start_idx = m.start()
        cur = m.end()
        args: list[str] = []
        valid = True
        for _ in range(num_args):
            while cur < len(text) and text[cur].isspace():
                cur += 1
            if cur >= len(text) or text[cur] != "{":
                valid = False
                break
            depth = 1
            arg_start = cur + 1
            cur += 1
            while cur < len(text) and depth > 0:
                if text[cur] == "{":
                    depth += 1
                elif text[cur] == "}":
                    depth -= 1
                cur += 1
            if depth != 0:
                valid = False
                break
            args.append(text[arg_start : cur - 1])
        if valid and len(args) == num_args:
            results.append((start_idx, cur, args))
            pos = cur
        else:
            pos = m.end()
    return results


def _slug_anchor(text: str, idx: int) -> str:
    clean = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return f"sec-{idx}-{clean[:40]}" if clean else f"sec-{idx}"


def latex_to_html_body(
    tex_content: str,
    image_rel_prefix: str = "assets/images/",
) -> tuple[str, list[tuple[str, str, str]]]:
    """Convert LaTeX chapter content to Kindle-safe HTML and TOC entries `(level, anchor_id, title)`."""
    toc_entries: list[tuple[str, str, str]] = []
    anchor_counter = 0

    def next_anchor(title_text: str) -> str:
        nonlocal anchor_counter
        anchor_counter += 1
        return _slug_anchor(re.sub(r"<[^>]+>", "", title_text), anchor_counter)

    # 1. Strip comments
    tex = re.sub(r"(?<!\\)%.*$", "", tex_content, flags=re.MULTILINE)

    # 2. Strip layout-only commands
    for macro, argc in (("addcontentsline", 3), ("thispagestyle", 1), ("pagenumbering", 1)):
        for start, end, _ in reversed(extract_macro_args(tex, macro, argc)):
            tex = tex[:start] + tex[end:]
    tex = re.sub(r"\\vspace\*?(?:\{[^}]*\}|\s*\\fill|\s*[0-9.]+[a-zA-Z]+)", "", tex)
    tex = re.sub(r"\\hspace\*?(?:\{[^}]*\}|\s*\\fill|\s*[0-9.]+[a-zA-Z]+)", "", tex)
    tex = re.sub(
        r"\\(?:clearpage|newpage|vfill|noindent|frontmatter|mainmatter|backmatter|tableofcontents|centering|raggedleft|raggedright)\b",
        "",
        tex,
    )

    tex = re.sub(r"\\par\s*\}", r"}\n\n", tex)
    tex = re.sub(r"\\par\\(?:medskip|smallskip|bigskip)\b", "\n\n", tex)
    tex = re.sub(r"\\par\b", "\n\n", tex)
    tex = re.sub(r"\\newline\b", "<br/>", tex)
    tex = re.sub(r"\\underline\{(?:\\hspace\*?(?:\{[^}]*\}|[0-9.]+[a-zA-Z]+)|\s*)\}", "_______", tex)

    # Accents
    tex = re.sub(r"\\=[{]?u[}]?", "ū", tex)
    tex = re.sub(r"\\=[{]?a[}]?", "ā", tex)
    tex = re.sub(r"\\=[{]?(?:\\i\{\}|\\i|i)[}]?", "ī", tex)
    tex = re.sub(r"\\i\{\}|\\i\b", "i", tex)
    tex = tex.replace("{}", "")

    # Block isolation storage (also protects math and tables from downstream regexes)
    blocks_store: list[str] = []

    def store_block(html_code: str) -> str:
        idx = len(blocks_store)
        blocks_store.append(html_code.strip())
        return f"\n\n@@BLOCK_{idx}@@\n\n"

    def store_inline(html_code: str) -> str:
        idx = len(blocks_store)
        blocks_store.append(html_code)
        return f"@@BLOCK_{idx}@@"

    # Protect verbatim/lstlisting BEFORE any escaping or math parsing
    tex = re.sub(
        r"\\begin\{(?:verbatim|lstlisting)\}(.*?)\\end\{(?:verbatim|lstlisting)\}",
        lambda m: store_block(f'<pre class="kindle-code"><code>{html.escape(m.group(1).strip())}</code></pre>'),
        tex,
        flags=re.S,
    )

    # Links & footnotes (nested braces supported)
    for start, end, (url, label) in reversed(extract_macro_args(tex, "href", 2)):
        tex = tex[:start] + f'<a href="{html.escape(url, quote=True)}">{label}</a>' + tex[end:]
    tex = re.sub(r"\\url\{([^}]+)\}", lambda m: f'<a href="{html.escape(m.group(1), quote=True)}">{html.escape(m.group(1))}</a>', tex)
    for start, end, (fn_text,) in reversed(extract_macro_args(tex, "footnote", 1)):
        tex = tex[:start] + f' <small class="kindle-footnote">({fn_text})</small>' + tex[end:]

    # Protect literal braces
    tex = tex.replace(r"\{", _LBRACE_PLACEHOLDER).replace(r"\}", _RBRACE_PLACEHOLDER)

    # Protect currency amounts before inline math parsing
    currency_tokens: list[str] = []

    def save_currency(m: re.Match[str]) -> str:
        currency_tokens.append(m.group(0))
        return f"@@CURRENCY_{len(currency_tokens) - 1}@@"

    tex = re.sub(r"\b(?:R|US|U\$|BRL)\$\s*\d+(?:[.,]\d+)?\b", save_currency, tex)
    tex = re.sub(r"(?<!\\)\$\s*\d+(?:[.,]\d+)?\b(?![^$\n]*\$)", save_currency, tex)

    # Display math -> Kindle-safe HTML (no double <em>)
    tex = re.sub(
        r"\\\[(.+?)\\\]",
        lambda m: store_block(latex_math_to_kindle_html(m.group(1), display=True)),
        tex,
        flags=re.S,
    )
    tex = re.sub(
        r"\\begin\{equation\*?\}(.*?)\\end\{equation\*?\}",
        lambda m: store_block(latex_math_to_kindle_html(m.group(1), display=True)),
        tex,
        flags=re.S,
    )

    # Inline math -> Kindle-safe HTML stored as inline tokens
    tex = re.sub(
        r"(?<!\\)\$([^$\n]+?)\$",
        lambda m: store_inline(latex_math_to_kindle_html(m.group(1), display=False)),
        tex,
    )
    tex = re.sub(
        r"\\\((.+?)\\\)",
        lambda m: store_inline(latex_math_to_kindle_html(m.group(1), display=False)),
        tex,
    )

    for idx, val in enumerate(currency_tokens):
        tex = tex.replace(f"@@CURRENCY_{idx}@@", val)

    # Replace symbols (`\&` becomes placeholder so tabular `&` splitting stays exact!)
    for sym, rep in _SYMBOLS:
        tex = tex.replace(sym, rep)

    tex = tex.replace("``", "“").replace("''", "”")
    tex = tex.replace("---", "—").replace("--", "–")

    # Font switch groups
    font_switches = (
        r"\\(?:Huge|huge|LARGE|Large|large|normalsize|small|footnotesize|scriptsize|tiny|"
        r"bfseries|sffamily|itshape|rmfamily|centering|raggedright|raggedleft)\b\s*"
    )
    font_pattern = re.compile(r"\{(\s*" + font_switches + r")")
    while True:
        m = font_pattern.search(tex)
        if not m:
            break
        start_idx = m.start()
        depth = 1
        cur = start_idx + 1
        while cur < len(tex) and depth > 0:
            if tex[cur] == "{":
                depth += 1
            elif tex[cur] == "}":
                depth -= 1
            cur += 1
        if depth != 0:
            break
        inner = tex[start_idx + 1 : cur - 1]
        is_bold = r"\bfseries" in inner
        inner = re.sub(font_switches, "", inner).strip()
        rep = f"<strong>{inner}</strong>" if is_bold and inner else inner
        tex = tex[:start_idx] + rep + tex[cur:]
    tex = re.sub(font_switches, "", tex)

    # Refs & labels
    tex = re.sub(r"\\ref\{([^}]+)\}", r"\1", tex)
    tex = re.sub(r"\\label\{[^}]*\}", "", tex)

    # Inline formatting
    for _ in range(3):
        tex = re.sub(r"\\textbf\{([^{}]+)\}", r"<strong>\1</strong>", tex)
        tex = re.sub(r"\\(?:textit|emph)\{([^{}]+)\}", r"<em>\1</em>", tex)
        tex = re.sub(r"\\texttt\{([^{}]+)\}", r"<code>\1</code>", tex)
        tex = re.sub(r"\\underline\{\s*\}", '<span class="blank">_______</span>', tex)
        tex = re.sub(r"\\underline\{([^{}]+)\}", r"<u>\1</u>", tex)
        tex = re.sub(r"\\textsuperscript\{([^{}]+)\}", r"<sup>\1</sup>", tex)

    # Titlepage
    def repl_titlepage(m: re.Match[str]) -> str:
        gm = re.search(r"\\includegraphics(?:\[[^\]]*\])?\{([^}]+)\}", m.group(1))
        if not gm:
            return ""
        img_name = Path(gm.group(1)).name
        return store_block(f'<div class="titlepage-cover"><img src="{image_rel_prefix}{img_name}" alt="Capa" class="kindle-img"/></div>')

    tex = re.sub(r"\\begin\{titlepage\}(.*?)\\end\{titlepage\}", repl_titlepage, tex, flags=re.S)

    # \bookfigure{path}{caption}
    for start, end, (path, caption) in reversed(extract_macro_args(tex, "bookfigure", 2)):
        fname = Path(path.strip()).name
        cap = caption.strip()
        fig_html = (
            f'<figure class="kindle-figure">'
            f'<img src="{image_rel_prefix}{fname}" alt="{html.escape(re.sub(r"<[^>]+>", "", cap))}" class="kindle-img"/>'
            f"<figcaption>{cap}</figcaption></figure>"
        )
        tex = tex[:start] + store_block(fig_html) + tex[end:]

    # \begin{figure}[htbp] ... \end{figure} (supports optional placement spec!)
    def repl_fig_env(m: re.Match[str]) -> str:
        inner = m.group(1)
        cap_m = re.search(r"\\caption\{([^}]+)\}", inner)
        caption = cap_m.group(1).strip() if cap_m else ""
        img_m = re.search(r"\\includegraphics(?:\[[^\]]*\])?\{([^}]+)\}", inner)
        if not img_m:
            return ""
        fname = Path(img_m.group(1).strip()).name
        cap_html = f"<figcaption>{caption}</figcaption>" if caption else ""
        alt_txt = html.escape(re.sub(r"<[^>]+>", "", caption) or "Figura")
        return store_block(
            f'<figure class="kindle-figure"><img src="{image_rel_prefix}{fname}" alt="{alt_txt}" class="kindle-img"/>{cap_html}</figure>'
        )

    tex = re.sub(r"\\begin\{figure\}(?:\[[^\]]*\])?(.*?)\\end\{figure\}", repl_fig_env, tex, flags=re.S)

    # Standalone \includegraphics
    tex = re.sub(
        r"\\includegraphics(?:\[[^\]]*\])?\{([^}]+)\}",
        lambda m: store_block(
            f'<div class="figure-container"><img src="{image_rel_prefix}{Path(m.group(1).strip()).name}" alt="Figura" class="kindle-img"/></div>'
        ),
        tex,
    )

    # Tables (escaped `\&` is safely stored as _AMP_PLACEHOLDER so column split is exact!)
    def repl_tabular(m: re.Match[str]) -> str:
        inner = m.group(1).strip()
        while inner.startswith("{"):
            depth, end_b = 0, 0
            for idx_c, ch in enumerate(inner):
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        end_b = idx_c + 1
                        break
            if end_b == 0:
                break
            inner = inner[end_b:].strip()
        inner = re.sub(
            r"\\(?:toprule|midrule|bottomrule|hline|addlinespace|small|footnotesize|centering|endfirsthead|endhead|endfoot|endlastfoot)\b",
            "",
            inner,
        )
        rows = [r.strip() for r in re.split(r"\\\\", inner) if r.strip()]
        if not rows:
            return ""
        out_rows = ['<table class="kindle-table">']
        for r_idx, row in enumerate(rows):
            cols = [c.strip() for c in row.split("&")]
            tag = "th" if r_idx == 0 else "td"
            out_rows.append("<tr>" + "".join(f"<{tag}>{c}</{tag}>" for c in cols) + "</tr>")
        out_rows.append("</table>")
        return "\n".join(out_rows)

    tex = re.sub(
        r"\\begin\{(?:tabularx|longtable|tabular)\}(.*?)\\end\{(?:tabularx|longtable|tabular)\}",
        repl_tabular,
        tex,
        flags=re.S,
    )

    def repl_table_float(m: re.Match[str]) -> str:
        inner = m.group(1).strip()
        cap_m = re.search(r"\\caption\{([^}]+)\}", inner)
        caption = cap_m.group(1).strip() if cap_m else ""
        inner = re.sub(r"\\caption\{[^}]*\}", "", inner)
        inner = re.sub(r"\\label\{[^}]*\}", "", inner)
        cap_tag = f'<div class="table-caption">{caption}</div>\n' if caption else ""
        return store_block(f'<div class="table-wrapper">\n{inner.strip()}\n{cap_tag}</div>')

    tex = re.sub(r"\\begin\{table\}(?:\[[^\]]*\])?(.*?)\\end\{table\}", repl_table_float, tex, flags=re.S)

    # Nested itemize / enumerate (innermost first)
    pattern_list = re.compile(r"\\begin\{(itemize|enumerate)\}(?:\[[^\]]*\])?")
    while True:
        begins = list(pattern_list.finditer(tex))
        if not begins:
            break
        found = False
        for b_m in reversed(begins):
            tag_type = b_m.group(1)
            end_tag = f"\\end{{{tag_type}}}"
            end_pos = tex.find(end_tag, b_m.end())
            if end_pos == -1:
                continue
            intermediate = pattern_list.search(tex, b_m.end())
            if intermediate and intermediate.start() < end_pos:
                continue
            inner = tex[b_m.end() : end_pos].strip()
            raw_items = [it.strip() for it in re.split(r"\\item\b", inner) if it.strip()]
            html_tag = "ol" if tag_type == "enumerate" else "ul"
            lis: list[str] = []
            for it in raw_items:
                paras = [p.strip() for p in re.split(r"\n\s*\n|\\par\b", it) if p.strip()]
                if len(paras) <= 1:
                    content = paras[0] if paras else ""
                else:
                    content = "".join(f"<p>{p}</p>" if not re.match(r"^@@BLOCK_\d+@@$", p) else p for p in paras)
                lis.append(f"<li>{content}</li>")
            list_html = f'<{html_tag} class="kindle-list">\n' + "\n".join(lis) + f"\n</{html_tag}>"
            tex = tex[: b_m.start()] + store_block(list_html) + tex[end_pos + len(end_tag) :]
            found = True
            break
        if not found:
            break

    # Description list
    def repl_desc(m: re.Match[str]) -> str:
        items = re.split(r"\\item\s*\[(.*?)\]", m.group(1).strip())
        out_dl = ['<dl class="kindle-description">']
        for k in range(1, len(items), 2):
            term = items[k].strip()
            defn = items[k + 1].strip() if k + 1 < len(items) else ""
            out_dl.append(f"<dt><strong>{term}</strong></dt>\n<dd>{defn}</dd>")
        out_dl.append("</dl>")
        return store_block("\n".join(out_dl))

    tex = re.sub(r"\\begin\{description\}(.*?)\\end\{description\}", repl_desc, tex, flags=re.S)

    # Pedagogical callout boxes
    tex = re.sub(
        r"\\begin\{learningoutcomes\}(.*?)\\end\{learningoutcomes\}",
        lambda m: store_block(f'<aside class="kindle-box outcomes-box"><h4 class="box-title">Objetivos de Aprendizagem</h4>\n{m.group(1).strip()}\n</aside>'),
        tex,
        flags=re.S,
    )
    tex = re.sub(
        r"\\begin\{featurebox\}\{([^}]+)\}(.*?)\\end\{featurebox\}",
        lambda m: store_block(f'<aside class="kindle-box feature-box"><h4 class="box-title">{m.group(1).strip()}</h4>\n{m.group(2).strip()}\n</aside>'),
        tex,
        flags=re.S,
    )
    tex = re.sub(
        r"\\begin\{sampletext\}(.*?)\\end\{sampletext\}",
        lambda m: store_block(f'<div class="kindle-sample">{m.group(1).strip()}</div>'),
        tex,
        flags=re.S,
    )
    tex = re.sub(
        r"\\begin\{analysisnote\}(.*?)\\end\{analysisnote\}",
        lambda m: store_block(f'<div class="kindle-analysis">{m.group(1).strip()}</div>'),
        tex,
        flags=re.S,
    )
    tex = re.sub(
        r"\\begin\{acronymbox\}(.*?)\\end\{acronymbox\}",
        lambda m: store_block(f'<aside class="kindle-box feature-box"><h4 class="box-title">Acrônimos e Siglas</h4>\n{m.group(1).strip()}\n</aside>'),
        tex,
        flags=re.S,
    )
    tex = re.sub(
        r"\\begin\{quote\}(.*?)\\end\{quote\}",
        lambda m: store_block(f'<blockquote class="kindle-quote">{m.group(1).strip()}</blockquote>'),
        tex,
        flags=re.S,
    )
    tex = re.sub(
        r"\\begin\{multicols\}\{\d+\}(.*?)\\end\{multicols\}",
        lambda m: store_block(
            '<div class="kindle-cols">\n'
            + "\n".join(f'<p class="col-item">{p.strip()}</p>' for p in re.split(r"\n\s*\n|\\par\b", m.group(1).strip()) if p.strip())
            + "\n</div>"
        ),
        tex,
        flags=re.S,
    )

    for b_env, b_default in (
        ("keyconcept", "Conceito-Chave"),
        ("warningbox", "Atenção"),
        ("examplebox", "Exemplo"),
        ("notebox", "Nota"),
    ):
        def make_repl(default_title: str):
            def _repl(m: re.Match[str]) -> str:
                opt_title = m.group(1) or default_title
                return store_block(f'<aside class="kindle-box"><h4 class="box-title">{opt_title}</h4>\n{m.group(2).strip()}\n</aside>')
            return _repl

        tex = re.sub(rf"\\begin\{{{b_env}\}}(?:\[([^\]]+)\])?(.*?)\\end\{{{b_env}\}}", make_repl(b_default), tex, flags=re.S)

    # Headings with deterministic anchors recorded into toc_entries
    def repl_heading(level: str, tag: str, cls: str, *, track_toc: bool = True):
        def _repl(m: re.Match[str]) -> str:
            title_txt = m.group(1).strip()
            aid = next_anchor(title_txt)
            if track_toc:
                toc_entries.append((level, aid, re.sub(r"<[^>]+>", "", title_txt)))
            return store_block(f'<{tag} id="{aid}" class="{cls}">{title_txt}</{tag}>')
        return _repl

    tex = re.sub(r"\\part\*?\{([^}]+)\}", repl_heading("part", "h1", "part-title"), tex)
    tex = re.sub(r"\\chapter\*?\{([^}]+)\}", repl_heading("chapter", "h1", "chapter-title"), tex)
    tex = re.sub(r"\\section\*?\{([^}]+)\}", repl_heading("section", "h2", "section-title"), tex)
    tex = re.sub(r"\\subsection\*?\{([^}]+)\}", repl_heading("subsection", "h3", "subsection-title"), tex)
    tex = re.sub(r"\\(?:subsubsection|paragraph)\*?\{([^}]+)\}", repl_heading("subsubsection", "h4", "subsubsection-title", track_toc=False), tex)

    # Alignment wrappers
    tex = re.sub(
        r"\\begin\{(?:center|flushleft|flushright)\}(.*?)\\end\{(?:center|flushleft|flushright)\}",
        lambda m: store_block(f'<div class="kindle-center">\n{m.group(1).strip()}\n</div>'),
        tex,
        flags=re.S,
    )

    # Wrap remaining paragraphs
    out_blocks: list[str] = []
    for block in re.split(r"\n\s*\n|\\par\b", tex):
        b = block.strip()
        if not b:
            continue
        if re.match(r"^@@BLOCK_\d+@@$", b):
            out_blocks.append(b)
        else:
            b = re.sub(r"\\\\", "<br/>", b)
            if b.startswith("{") and b.endswith("}"):
                b = b[1:-1].strip()
            out_blocks.append(f"<p>{b}</p>")

    full_html = "\n\n".join(out_blocks)
    while "@@BLOCK_" in full_html:
        for idx in range(len(blocks_store) - 1, -1, -1):
            full_html = full_html.replace(f"@@BLOCK_{idx}@@", blocks_store[idx])

    full_html = re.sub(r"<p>\s*</p>", "", full_html)
    full_html = re.sub(r"\{([a-zA-Z0-9\s.,;:()—–\"'áéíóúâêîôûãõçÁÉÍÓÚÂÊÎÔÛÃÕÇ-]+)\}", r"\1", full_html)
    full_html = full_html.replace(_AMP_PLACEHOLDER, "&amp;")
    full_html = full_html.replace(_LBRACE_PLACEHOLDER, "{").replace(_RBRACE_PLACEHOLDER, "}")
    return full_html, toc_entries


def build_latex_kindle_epub(
    book_dir: Path,
    cfg: BookConfig,
    output_epub: Path,
) -> dict[str, Any]:
    """Build a Kindle-safe EPUB 3 from LaTeX chapter sources."""
    book_dir = Path(book_dir).resolve()
    chapters_dir = book_dir / "source" / "chapters"
    if not chapters_dir.is_dir():
        raise FileNotFoundError(f"Chapters directory not found: {chapters_dir}")

    tex_files = sorted(chapters_dir.glob("*.tex"))
    if not tex_files:
        raise FileNotFoundError(f"No .tex chapter files found in {chapters_dir}")

    builder = EpubBuilder(
        slug=cfg.slug,
        title=cfg.title,
        author=cfg.author,
        language=cfg.language,
    )

    mime_by_ext = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".gif": "image/gif",
        ".webp": "image/webp",
        ".svg": "image/svg+xml",
    }
    cover_added = False
    for assets_dir in (book_dir / "assets" / "figures", book_dir / "assets" / "images"):
        if not assets_dir.is_dir():
            continue
        for img_file in sorted(assets_dir.rglob("*")):
            if not img_file.is_file() or img_file.suffix.lower() not in mime_by_ext:
                continue
            mtype = mime_by_ext[img_file.suffix.lower()]
            if not cover_added and any(k in img_file.stem.lower() for k in ("cover", "capa")):
                builder.set_cover(img_file.name, img_file.read_bytes(), mtype)
                cover_added = True
            else:
                builder.add_image(img_file.name, img_file.read_bytes(), mtype)

    for idx, tex_path in enumerate(tex_files, start=1):
        raw_tex = tex_path.read_text(encoding="utf-8")
        html_body, toc_entries = latex_to_html_body(raw_tex, image_rel_prefix="assets/images/")
        body_xhtml = html_to_xhtml_fragment(html_body)

        chap_title = next((t for lvl, _aid, t in toc_entries if lvl in ("chapter", "part")), "")
        if not chap_title:
            chap_title = tex_path.stem.replace("-", " ").replace("_", " ").title()

        subitems = [(aid, t) for lvl, aid, t in toc_entries if lvl == "section"]
        builder.add_chapter(
            EpubChapter(
                id=f"chap_{idx:03d}",
                filename=f"chap_{idx:03d}.xhtml",
                title=chap_title,
                body_xhtml=body_xhtml,
                toc_subitems=subitems,
            )
        )

    result = builder.build(output_epub)
    result["source_files"] = len(tex_files)
    return result
