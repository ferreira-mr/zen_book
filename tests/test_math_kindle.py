"""Tests for KINDLE_MATH_SAFETY (MathML, Plane 1 Unicode, LaTeX math, tag protection)."""

from __future__ import annotations

import re

from bookforge.engines.typst_epub import sanitize_typst_html_fragment
from bookforge.epub.math_kindle import (
    latex_math_to_kindle_html,
    mathml_to_kindle_html,
    sanitize_math_unicode,
)

_PLANE1_RE = re.compile(r"[\U0001D400-\U0001D7FF]")


def test_sanitize_math_unicode_strips_all_plane1_and_escapes_xml() -> None:
    sample = "𝑥 + 𝐲 ∈ ℕ ∪ ℝ & a < b > c − ⌀ 𝟎"
    out = sanitize_math_unicode(sample)
    assert not _PLANE1_RE.search(out)
    assert "<i>x</i>" in out
    assert "<b>y</b>" in out
    assert "<b>N</b>" in out
    assert "<b>R</b>" in out
    assert "&amp;" in out
    assert "&lt;" in out
    assert "&gt;" in out
    assert "Ø" in out
    assert "<b>0</b>" in out


def test_mathml_mfrac_and_xml_escape() -> None:
    mml = '<math display="block"><mfrac><mi>𝑥</mi><mtext>a &amp; b &lt; c</mtext></mfrac></math>'
    out = mathml_to_kindle_html(mml)
    assert 'class="bf-math-block"' in out
    assert 'class="bf-frac"' in out
    assert 'class="bf-num"' in out
    assert 'class="bf-den"' in out
    assert "a &amp; b &lt; c" in out
    assert not _PLANE1_RE.search(out)
    assert "<math" not in out


def test_clean_typst_html_never_merges_tags_inside_math() -> None:
    frag = (
        '<p><i>foo</i> <i>bar</i> '
        '<math display="inline"><mfrac><mi>𝑥</mi><mi>𝑦</mi></mfrac></math></p>'
    )
    out = sanitize_typst_html_fragment(frag)
    # Regular text outside math can still merge adjacent <i>
    assert "<i>foo bar</i>" in out
    # Fraction structure MUST remain strictly intact
    assert '<span class="bf-num"><i>x</i></span><span class="bf-den"><i>y</i></span>' in out
    assert not _PLANE1_RE.search(out)


def test_latex_math_nested_frac_no_double_em() -> None:
    out = latex_math_to_kindle_html(r"\frac{\frac{a}{b}}{c} + \sqrt{x^2 + 1}", display=True)
    assert out.count('class="bf-frac"') == 2
    assert "<em>" not in out
    assert "√(" in out
    assert "<sup>2</sup>" in out
