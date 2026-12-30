"""Tests for LaTeX -> Kindle-safe EPUB conversion."""

from __future__ import annotations

from pathlib import Path

from bookforge.config import BookConfig
from bookforge.engines.latex_epub import build_latex_kindle_epub, latex_to_html_body
from bookforge.epub.xhtml import validate_epub_archive


def test_latex_tabular_with_escaped_ampersand_keeps_columns() -> None:
    tex = r"""
\begin{table}[H]
\begin{tabular}{ll}
\toprule
Nome & Descrição \\
\midrule
P\&D & Pesquisa \& Desenvolvimento \\
\bottomrule
\end{tabular}
\caption{Áreas}
\end{table}
"""
    html_out, _toc = latex_to_html_body(tex)
    assert html_out.count("<td>") == 2
    assert "P&amp;D" in html_out
    assert "Pesquisa &amp; Desenvolvimento" in html_out


def test_latex_figure_with_float_spec_and_math_and_toc() -> None:
    tex = r"""
\chapter{Introdução}
\section{Equações}
A fórmula \[\frac{-b \pm \sqrt{b^2 - 4ac}}{2a}\] é fundamental.
\begin{figure}[htbp]
\includegraphics[width=0.8\textwidth]{assets/figures/fig1.png}
\caption{Exemplo de figura}
\end{figure}
"""
    html_out, toc = latex_to_html_body(tex)
    assert "<figure class=\"kindle-figure\">" in html_out
    assert "fig1.png" in html_out
    assert 'class="bf-frac"' in html_out
    assert "<em>" not in html_out
    assert any(lvl == "chapter" for lvl, _, _ in toc)
    assert any(lvl == "section" for lvl, _, _ in toc)


def test_build_latex_kindle_epub_valid_archive(tmp_path: Path) -> None:
    book_dir = tmp_path / "latex-demo"
    (book_dir / "source" / "chapters").mkdir(parents=True)
    (book_dir / "source" / "chapters" / "01-intro.tex").write_text(
        r"\chapter{Início}\section{Base}Texto com P\&D e $\frac{a}{b}$.", encoding="utf-8"
    )
    cfg = BookConfig(slug="latex-demo", title="Demo LaTeX", author="Autor", engine="latex", mode="translate")
    out_epub = book_dir / "dist" / "demo.epub"
    rep = build_latex_kindle_epub(book_dir, cfg, out_epub)
    assert rep["chapters"] == 1
    val = validate_epub_archive(out_epub)
    assert val["ok"] is True
