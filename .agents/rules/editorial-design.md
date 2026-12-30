# Regras de Design Editorial do BookForge 2.0

## 1. Cabeçalhos e Rodapés (`CLEAN_PAGE_CHROME`)
- **Cabeçalho:** sempre vazio (`header: none`) em `Screen.pdf`, `Print-A4.pdf` e `Kindle.pdf`.
- **Rodapé:** exclusivamente o número da página no canto inferior direito.
- **Unidades individuais:** nunca chamam `#set page(...)`. Toda a paginação é controlada por `templates/typst/theme.typ` (Typst) ou `templates/latex/preamble-base.tex` (LaTeX).

## 2. Fidelidade aos Títulos (`NO_ARTIFICIAL_LABELS`)
- Nunca adicione `"Nota:"`, `"Dica:"`, `"Aviso:"` ou emojis (`ℹ️`, `💡`, `⚠️`) antes de títulos existentes no original.

## 3. Especificações por Formato
- **Screen (`185x260mm`):** fundo creme `#FAF8F5`, `11pt`, margens `22mm`, links azuis (`#1D4ED8`).
- **Print-A4 (`210x297mm`):** fundo branco, medianiz `inside: 25mm, outside: 20mm`, `10.5pt`, links pretos.
- **Kindle PDF (`105x140mm`):** fundo branco, margens `8mm/9mm`, `10.5pt` fluido vetorial P&B (`ZERO_MICROFONTS`).
- **Kindle EPUB / AZW3:** estilizado exclusivamente via `templates/epub/kindle.css`.

## 4. Matemática Segura para Kindle (`KINDLE_MATH_SAFETY`)
- O módulo `src/bookforge/epub/math_kindle.py` é a fonte única de conversão MathML/LaTeX → HTML semântico (`.bf-frac`, `<i>`, `<b>`).
- Nenhum pós-processamento HTML pode atuar dentro de blocos matemáticos protegidos por placeholders.
- `uv run bookforge validate <slug> --json` bloqueia qualquer `<math>` cru ou caractere de Plano 1 (`U+1D400`–`U+1D7FF`).
