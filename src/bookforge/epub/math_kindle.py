"""KINDLE_MATH_SAFETY: single semantic math converter for Kindle KF8 / AZW3.

Kindle KF8 readers do not support MathML and native Kindle fonts (Bookerly, Caecilia)
lack Plane 1 Mathematical Alphanumeric Symbols (U+1D400..U+1D7FF). This module converts
both MathML (from Typst HTML export) and LaTeX math expressions into pure HTML5/CSS3
using `.bf-frac`, ASCII `<i>`/`<b>` identifiers, and universally supported symbols.
"""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET

_GREEK_UPPER = "ΑΒΓΔΕΖΗΘΙΚΛΜΝΞΟΠΡΘΣΤΥΦΧΨΩ"
_GREEK_LOWER = "αβγδεζηθικλμνξοπςστυφχψω"
_GREEK_LOWER_FULL = "αβγδεζηθικλμνξοπρςστυφχψω"

# Ranges covering ALL Mathematical Alphanumeric Symbols (U+1D400..U+1D7FF)
_LATIN_STYLE_RANGES: list[tuple[int, int, str, int]] = [
    # Bold A-Z, a-z
    (0x1D400, 0x1D419, "b", ord("A")),
    (0x1D41A, 0x1D433, "b", ord("a")),
    # Italic A-Z, a-z
    (0x1D434, 0x1D44D, "i", ord("A")),
    (0x1D44E, 0x1D467, "i", ord("a")),
    # Bold Italic A-Z, a-z
    (0x1D468, 0x1D481, "bi", ord("A")),
    (0x1D482, 0x1D49B, "bi", ord("a")),
    # Script A-Z, a-z
    (0x1D49C, 0x1D4B5, "i", ord("A")),
    (0x1D4B6, 0x1D4CF, "i", ord("a")),
    # Bold Script A-Z, a-z
    (0x1D4D0, 0x1D4E9, "bi", ord("A")),
    (0x1D4EA, 0x1D503, "bi", ord("a")),
    # Fraktur A-Z, a-z
    (0x1D504, 0x1D51D, "i", ord("A")),
    (0x1D51E, 0x1D537, "i", ord("a")),
    # Double-Struck A-Z, a-z
    (0x1D538, 0x1D551, "b", ord("A")),
    (0x1D552, 0x1D56B, "b", ord("a")),
    # Bold Fraktur A-Z, a-z
    (0x1D56C, 0x1D585, "bi", ord("A")),
    (0x1D586, 0x1D59F, "bi", ord("a")),
    # Sans-Serif A-Z, a-z
    (0x1D5A0, 0x1D5B9, "", ord("A")),
    (0x1D5BA, 0x1D5D3, "", ord("a")),
    # Sans-Serif Bold A-Z, a-z
    (0x1D5D4, 0x1D5ED, "b", ord("A")),
    (0x1D5EE, 0x1D607, "b", ord("a")),
    # Sans-Serif Italic A-Z, a-z
    (0x1D608, 0x1D621, "i", ord("A")),
    (0x1D622, 0x1D63B, "i", ord("a")),
    # Sans-Serif Bold Italic A-Z, a-z
    (0x1D63C, 0x1D655, "bi", ord("A")),
    (0x1D656, 0x1D66F, "bi", ord("a")),
    # Monospace A-Z, a-z
    (0x1D670, 0x1D689, "", ord("A")),
    (0x1D68A, 0x1D6A3, "", ord("a")),
]

_BMP_SPECIAL: dict[int, str] = {
    0x2115: "<b>N</b>",  # ℕ
    0x2124: "<b>Z</b>",  # ℤ
    0x211A: "<b>Q</b>",  # ℚ
    0x211D: "<b>R</b>",  # ℝ
    0x2102: "<b>C</b>",  # ℂ
    0x2119: "<b>P</b>",  # ℙ
    0x210E: "<i>h</i>",  # ℎ
    0x2300: "Ø",         # ⌀
    0x2212: "-",         # − minus sign
}

_GREEK_STYLE_BLOCKS: list[tuple[int, str]] = [
    (0x1D6A8, "b"),
    (0x1D6E2, "i"),
    (0x1D71C, "bi"),
    (0x1D756, "b"),
    (0x1D790, "bi"),
]

_GREEK_SYMBOLS = "∂ϵϑϰϕϱϖ"

_MATH_FUNCS = {
    "det", "sen", "sin", "cos", "tg", "tan", "cotg", "cot", "sec", "cossec", "csc",
    "log", "ln", "lim", "max", "min", "mdc", "mmc", "exp", "mod",
}

_BIN_OPS = {
    "+", "-", "=", "×", "÷", "⋅", "·", "→", "←", "↔", "⇒", "⇔",
    "∈", "∉", "∪", "∩", "⊂", "⊆", "⊄", "≠", "≤", "≥", "<", ">", "±", "∓", "≈", "≡",
}


def _wrap_style(ch: str, style: str) -> str:
    if style == "b":
        return f"<b>{ch}</b>"
    if style == "i":
        return f"<i>{ch}</i>"
    if style == "bi":
        return f"<b><i>{ch}</i></b>"
    return ch


def _map_plane1_char(cp: int) -> str:
    for start, end, style, base in _LATIN_STYLE_RANGES:
        if start <= cp <= end:
            return _wrap_style(chr(base + (cp - start)), style)

    if cp == 0x1D6A4:
        return "<i>ı</i>"
    if cp == 0x1D6A5:
        return "<i>ȷ</i>"

    for block_start, style in _GREEK_STYLE_BLOCKS:
        if block_start <= cp <= block_start + 57:
            offset = cp - block_start
            if offset < 25:
                return _wrap_style(_GREEK_UPPER[offset], style)
            if offset == 25:
                return _wrap_style("∇", style)
            if 26 <= offset < 51:
                return _wrap_style(_GREEK_LOWER_FULL[offset - 26], style)
            return _wrap_style(_GREEK_SYMBOLS[offset - 51], style)

    if cp == 0x1D7CA:
        return "<b>Ϝ</b>"
    if cp == 0x1D7CB:
        return "<b>ϝ</b>"

    # Bold digits (0x1D7CE..0x1D7D7)
    if 0x1D7CE <= cp <= 0x1D7D7:
        return f"<b>{chr(ord('0') + (cp - 0x1D7CE))}</b>"
    # Remaining digit styles (0x1D7D8..0x1D7FF)
    if 0x1D7D8 <= cp <= 0x1D7FF:
        return chr(ord("0") + ((cp - 0x1D7CE) % 10))
    return ""


def sanitize_math_unicode(text: str) -> str:
    """Escape XML chars first, then map Plane 1 and special math glyphs to safe HTML."""
    out: list[str] = []
    for ch in text:
        cp = ord(ch)
        if ch == "&":
            out.append("&amp;")
        elif ch == "<":
            out.append("&lt;")
        elif ch == ">":
            out.append("&gt;")
        elif cp in _BMP_SPECIAL:
            out.append(_BMP_SPECIAL[cp])
        elif 0x1D400 <= cp <= 0x1D7FF:
            out.append(_map_plane1_char(cp))
        else:
            out.append(ch)
    return "".join(out)


def mathml_element_to_html(el: ET.Element) -> str:
    """Recursively convert a MathML element tree to Kindle-safe semantic HTML."""
    tag = el.tag.split("}", 1)[-1] if "}" in el.tag else el.tag
    raw_text = (el.text or "").strip()

    def children_html() -> list[str]:
        return [mathml_element_to_html(c) for c in el]

    inner_parts: list[str] = []
    if el.text:
        inner_parts.append(sanitize_math_unicode(el.text))
    for child in el:
        inner_parts.append(mathml_element_to_html(child))
        if child.tail:
            inner_parts.append(sanitize_math_unicode(child.tail))
    inner = "".join(inner_parts).strip()

    if tag == "math":
        display = el.attrib.get("display", "inline")
        if display == "block":
            return f'<div class="bf-math-block">{inner}</div>'
        return f'<span class="bf-math-inline">{inner}</span>'

    if tag == "mfrac":
        kids = children_html()
        num = kids[0] if len(kids) >= 1 else inner
        den = kids[1] if len(kids) >= 2 else ""
        if den:
            return f'<span class="bf-frac"><span class="bf-num">{num}</span><span class="bf-den">{den}</span></span>'
        return f'<span class="bf-frac"><span class="bf-num">{num}</span></span>'

    if tag == "msup":
        kids = children_html()
        if len(kids) >= 2:
            return f"{kids[0]}<sup>{kids[1]}</sup>"
        return f"<sup>{inner}</sup>"

    if tag == "msub":
        kids = children_html()
        if len(kids) >= 2:
            return f"{kids[0]}<sub>{kids[1]}</sub>"
        return f"<sub>{inner}</sub>"

    if tag == "msubsup":
        kids = children_html()
        if len(kids) >= 3:
            return f"{kids[0]}<sub>{kids[1]}</sub><sup>{kids[2]}</sup>"
        return inner

    if tag == "msqrt":
        return f"√({inner})"

    if tag == "mroot":
        kids = children_html()
        if len(kids) >= 2:
            return f"<sup>{kids[1]}</sup>√({kids[0]})"
        return f"√({inner})"

    if tag in ("mover", "munder"):
        kids = children_html()
        return kids[0] if kids else inner

    if tag == "mi":
        if raw_text in _MATH_FUNCS:
            return f'<span class="bf-math-func">{html.escape(raw_text)}</span>'
        if inner and "<i" not in inner and "<b" not in inner and "<span" not in inner:
            return f"<i>{inner}</i>"
        return inner

    if tag == "mo":
        val_raw = raw_text
        if val_raw == "−":
            val_raw = "-"
        elif val_raw == "⌀":
            val_raw = "Ø"
        escaped = sanitize_math_unicode(val_raw)
        if val_raw in _BIN_OPS:
            return f" {escaped} "
        return escaped

    if tag in ("mn", "mtext", "mrow"):
        return inner

    if tag == "mspace":
        return "&#160;"

    if tag == "mtable":
        return f'<table class="bf-math-table">{inner}</table>'
    if tag == "mtr":
        return f"<tr>{inner}</tr>"
    if tag == "mtd":
        return f"<td>{inner}</td>"

    return inner


def mathml_to_kindle_html(
    html_text: str,
    *,
    placeholder_store: list[str] | None = None,
) -> str:
    """Replace all <math>...</math> blocks with Kindle-safe HTML.

    When `placeholder_store` is supplied, converted math fragments are replaced by
    `@@BF_MATH_{i}@@` tokens so subsequent HTML regex cleanups CANNOT touch math tags.
    """

    def repl(match: re.Match[str]) -> str:
        raw = match.group(0)
        to_parse = raw if "xmlns=" in raw else raw.replace("<math", '<math xmlns="http://www.w3.org/1998/Math/MathML"', 1)
        try:
            root = ET.fromstring(to_parse)
            converted = mathml_element_to_html(root)
        except ET.ParseError:
            converted = f'<span class="bf-math-inline">{sanitize_math_unicode(re.sub(r"<[^>]+>", "", raw))}</span>'

        if placeholder_store is not None:
            idx = len(placeholder_store)
            placeholder_store.append(converted)
            return f"@@BF_MATH_{idx}@@"
        return converted

    return re.sub(r"<math\b[\s\S]*?</math>", repl, html_text)


def restore_math_placeholders(html_text: str, placeholder_store: list[str]) -> str:
    """Restore math placeholders inserted by `mathml_to_kindle_html`."""
    for idx, fragment in enumerate(placeholder_store):
        html_text = html_text.replace(f"@@BF_MATH_{idx}@@", fragment)
    return html_text


# ------------------------------------------------------------------------------
# Recursive LaTeX Math -> Kindle-safe Semantic HTML converter
# ------------------------------------------------------------------------------

_LATEX_SYMBOLS: dict[str, str] = {
    "times": " × ",
    "cdot": " · ",
    "div": " ÷ ",
    "pm": " ± ",
    "mp": " ∓ ",
    "neq": " ≠ ",
    "ne": " ≠ ",
    "leq": " ≤ ",
    "le": " ≤ ",
    "geq": " ≥ ",
    "ge": " ≥ ",
    "approx": " ≈ ",
    "equiv": " ≡ ",
    "to": " → ",
    "rightarrow": " → ",
    "leftarrow": " ← ",
    "leftrightarrow": " ↔ ",
    "Rightarrow": " ⇒ ",
    "Leftrightarrow": " ⇔ ",
    "in": " ∈ ",
    "notin": " ∉ ",
    "cup": " ∪ ",
    "cap": " ∩ ",
    "subset": " ⊂ ",
    "subseteq": " ⊆ ",
    "emptyset": "Ø",
    "varnothing": "Ø",
    "infty": "∞",
    "forall": "∀",
    "exists": "∃",
    "land": " ∧ ",
    "wedge": " ∧ ",
    "lor": " ∨ ",
    "vee": " ∨ ",
    "neg": "¬",
    "circ": "°",
    "deg": "°",
    "alpha": "α",
    "beta": "β",
    "gamma": "γ",
    "delta": "δ",
    "epsilon": "ε",
    "varepsilon": "ε",
    "zeta": "ζ",
    "eta": "η",
    "theta": "θ",
    "lambda": "λ",
    "mu": "μ",
    "nu": "ν",
    "xi": "ξ",
    "pi": "π",
    "rho": "ρ",
    "sigma": "σ",
    "tau": "τ",
    "phi": "φ",
    "varphi": "φ",
    "chi": "χ",
    "psi": "ψ",
    "omega": "ω",
    "Gamma": "Γ",
    "Delta": "Δ",
    "Theta": "Θ",
    "Lambda": "Λ",
    "Xi": "Ξ",
    "Pi": "Π",
    "Sigma": "Σ",
    "Phi": "Φ",
    "Psi": "Ψ",
    "Omega": "Ω",
    "sum": "∑",
    "prod": "∏",
    "int": "∫",
    "partial": "∂",
    "nabla": "∇",
    "ldots": "…",
    "cdots": "…",
    "dots": "…",
    "quad": "&#160;&#160;",
    "qquad": "&#160;&#160;&#160;&#160;",
}

_LATEX_SET_MAP = {"N": "N", "Z": "Z", "Q": "Q", "R": "R", "C": "C", "P": "P"}


def _read_braced(s: str, pos: int) -> tuple[str, int]:
    """Read `{...}` starting at or after whitespace at `pos` with balanced braces."""
    n = len(s)
    while pos < n and s[pos].isspace():
        pos += 1
    if pos >= n:
        return ("", pos)
    if s[pos] != "{":
        return (s[pos], pos + 1)
    depth = 1
    start = pos + 1
    pos += 1
    while pos < n and depth > 0:
        if s[pos] == "{":
            depth += 1
        elif s[pos] == "}":
            depth -= 1
        pos += 1
    return (s[start : pos - 1] if depth == 0 else s[start:], pos)


def _read_optional(s: str, pos: int) -> tuple[str | None, int]:
    n = len(s)
    cur = pos
    while cur < n and s[cur].isspace():
        cur += 1
    if cur < n and s[cur] == "[":
        end = s.find("]", cur + 1)
        if end != -1:
            return (s[cur + 1 : end], end + 1)
    return (None, pos)


def _convert_latex_math_inner(expr: str) -> str:
    out: list[str] = []
    i = 0
    n = len(expr)
    while i < n:
        ch = expr[i]
        if ch == "\\":
            if i + 1 >= n:
                break
            nxt = expr[i + 1]
            if not nxt.isalpha():
                if nxt in (" ", ",", ";", ":"):
                    out.append("&#160;" if nxt in (" ", ";") else "")
                elif nxt in ("{", "}", "%", "$", "_", "#"):
                    out.append(html.escape(nxt))
                i += 2
                continue
            j = i + 1
            while j < n and expr[j].isalpha():
                j += 1
            cmd = expr[i + 1 : j]
            i = j

            if cmd in ("frac", "dfrac", "tfrac"):
                num, i = _read_braced(expr, i)
                den, i = _read_braced(expr, i)
                num_h = _convert_latex_math_inner(num)
                den_h = _convert_latex_math_inner(den)
                out.append(
                    f'<span class="bf-frac"><span class="bf-num">{num_h}</span>'
                    f'<span class="bf-den">{den_h}</span></span>'
                )
            elif cmd == "sqrt":
                idx_opt, i = _read_optional(expr, i)
                rad, i = _read_braced(expr, i)
                rad_h = _convert_latex_math_inner(rad)
                if idx_opt:
                    out.append(f"<sup>{_convert_latex_math_inner(idx_opt)}</sup>√({rad_h})")
                else:
                    out.append(f"√({rad_h})")
            elif cmd in ("text", "textrm", "mathrm"):
                arg, i = _read_braced(expr, i)
                out.append(sanitize_math_unicode(arg))
            elif cmd in ("mathbf", "textbf"):
                arg, i = _read_braced(expr, i)
                out.append(f"<b>{sanitize_math_unicode(arg)}</b>")
            elif cmd == "mathbb":
                arg, i = _read_braced(expr, i)
                mapped = "".join(f"<b>{_LATEX_SET_MAP.get(c, c)}</b>" for c in arg.strip())
                out.append(mapped)
            elif cmd in ("left", "right"):
                continue
            elif cmd in _MATH_FUNCS:
                out.append(f'<span class="bf-math-func">{cmd}</span>')
            elif cmd in _LATEX_SYMBOLS:
                out.append(_LATEX_SYMBOLS[cmd])
            else:
                out.append(sanitize_math_unicode(cmd))
        elif ch == "^":
            arg, i = _read_braced(expr, i + 1)
            out.append(f"<sup>{_convert_latex_math_inner(arg)}</sup>")
        elif ch == "_":
            arg, i = _read_braced(expr, i + 1)
            out.append(f"<sub>{_convert_latex_math_inner(arg)}</sub>")
        elif ch == "{":
            arg, i = _read_braced(expr, i)
            out.append(_convert_latex_math_inner(arg))
        elif ch == "}":
            i += 1
        elif ch.isascii() and ch.isalpha():
            # Keep multi-letter words un-italicized; single variables in italic.
            j = i + 1
            while j < n and expr[j].isascii() and expr[j].isalpha():
                j += 1
            word = expr[i:j]
            if len(word) == 1:
                out.append(f"<i>{word}</i>")
            elif word in _MATH_FUNCS:
                out.append(f'<span class="bf-math-func">{word}</span>')
            else:
                out.append("".join(f"<i>{c}</i>" for c in word))
            i = j
        elif ch in ("+", "-", "=", "<", ">"):
            sym = sanitize_math_unicode(ch)
            out.append(f" {sym} ")
            i += 1
        else:
            out.append(sanitize_math_unicode(ch))
            i += 1
    result = "".join(out)
    result = re.sub(r"[ \t]+", " ", result).strip()
    return result


def latex_math_to_kindle_html(expr: str, *, display: bool = False) -> str:
    """Convert a LaTeX math expression into Kindle-safe HTML without double <em> wrappers."""
    inner = _convert_latex_math_inner(expr.strip())
    if display:
        return f'<div class="bf-math-block">{inner}</div>'
    return f'<span class="bf-math-inline">{inner}</span>'
