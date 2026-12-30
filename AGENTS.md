# AGENTS.md — BookForge 2.0 Agent Harness (Agent-First)

Este arquivo define o protocolo operacional determinístico para qualquer agente de IA (Antigravity, Gemini CLI, Claude Code, Codex etc.) atuando no repositório **BookForge 2.0**.

---

## 1. Os 10 Guardrails Inegociáveis

1. **`ZERO_TRUNCATION`:** Nunca resuma, abrevie, corte parágrafos ou deixe marcadores como `[...]`, `[continua]`, `TODO`, `FIXME` ou `% traduzir depois`.
2. **`NO_ARTIFICIAL_LABELS`:** Nunca adicione prefixos inventados (`Nota:`, `Dica:`, `Aviso:`) ou emojis (`ℹ️`, `💡`, `⚠️`) antes de títulos existentes no original.
3. **`CLEAN_PAGE_CHROME`:** Remova cabeçalhos repetitivos e URLs promocionais (ex.: `Access for free at openstax.org`). PDFs finais têm `header: none` e rodapé exclusivamente com o número da página no canto inferior direito. Não use `#set page(...)` dentro de unidades individuais.
4. **`ZERO_MICROFONTS` / `FLUID_KINDLE`:** Nunca reduza fontes para menos de `8.5pt` em unidades nem comprima páginas inteiras no Kindle. O `Kindle.pdf` flui em `105x140mm` com `10.5pt` vetorial nativo.
5. **`MICRO_CHUNKED_EXECUTION`:** Processe sempre em micro-lotes através da fila atômica (`bookforge batch next --size 4`). Nunca tente converter um capítulo longo inteiro de uma só vez.
6. **`CLEAN_REPOSITORY`:** Versione apenas código, templates, testes, docs e `library/exemplo-livro-modelo`. Nunca use `git add -f` em `original/`, `intermediate/` ou `dist/`.
7. **`GLOSSARY_FIRST`:** Consulte `glossary_matches` retornado por `bookforge batch next` e persista novas decisões terminológicas com `bookforge glossary set`.
8. **`IMAGE_BOOK_RESTORATION`:** Em scans, converta fórmulas para `$ ... $` (Typst) ou `\begin{equation}` (LaTeX), recrie tabelas reais e extraia/recorte figuras genuínas em `assets/figures/`.
9. **Imutabilidade de Código e Sintaxe:** Comandos de terminal, variáveis, funções, palavras-chave e URLs permanecem no idioma original; traduza apenas comentários e prosa.
10. **`KINDLE_MATH_SAFETY`:** Nunca deixe `<math>` cru nem glifos Unicode de Plano 1 (`U+1D400`–`U+1D7FF`) em EPUB/AZW3. O pipeline (`bookforge.epub.math_kindle`) converte tudo para `.bf-frac` / `<i>` / `<b>` e protege blocos matemáticos antes de qualquer limpeza HTML.

---

## 2. Protocolo Agêntico Determinístico (`--json`)

Use sempre `uv run bookforge ... --json`. Exit codes padronizados:
- `0`: sucesso
- `1`: erro operacional
- `2`: violação de guardrail ou falha de validação

### Fluxo Padrão de Conversão de uma Obra

```powershell
# 1. Inicializar obra e inspecionar fonte (scan vs digital, TOC, duplicatas)
uv run bookforge init <slug> --file "caminho/obra.pdf" --title "Título" --author "Autor" --engine typst --mode transcribe-image --json
uv run bookforge inspect <slug> --json

# 2. Gerar fila atômica de unidades (páginas ou capítulos)
uv run bookforge plan <slug> --unit-type auto --page-offset 0 --json

# 3. Extrair figuras incorporadas (opcional, recomendado)
uv run bookforge extract-figures <slug> --json

# 4. Loop de micro-lotes (suporta subagentes paralelos via --worker)
uv run bookforge batch next <slug> --size 4 --worker agent-1 --json
#    -> Para cada item em `batch`:
#       - Leia `input_image` (scan) ou `input_text` (digital/EPUB)
#       - Respeite `glossary_matches`
#       - Escreva `output_file` (.typ ou .tex)
#       - Valide mecanicamente a unidade:
uv run bookforge check <slug> <unit_id> --json
#       - Se exit code == 2, corrija os itens em `issues` e repita `check`
#       - Quando todas as unidades do lote passarem:
uv run bookforge batch complete <slug> <unit_id_1> <unit_id_2> ... --json

# 5. Compilar todos os entregáveis e validar mecanicamente
uv run bookforge build <slug> --target all --json
uv run bookforge validate <slug> --json
```

### Execução Paralela com Subagentes
- Múltiplos workers podem chamar `bookforge batch next <slug> --size 4 --worker w1 --json` e `--worker w2 --json` simultaneamente: o manifesto usa *file lock* exclusivo (`O_CREAT | O_EXCL`), garantindo lotes disjuntos sem colisão.
- Se um worker falhar ou for interrompido, libere suas unidades com `bookforge batch release <slug> --worker w1 --json`.

---

## 3. Recuperação de Erros (`check` / `validate`)

| Regra no JSON | Causa | Ação do Agente |
| :--- | :--- | :--- |
| `ZERO_TRUNCATION` | Marcador `[...]`, `TODO`, ou saída `<35%` da fonte | Restaurar o trecho integral a partir da imagem/texto original. |
| `NO_ARTIFICIAL_LABELS` | Prefixo `Nota:`/`Dica:` ou emoji | Remover o prefixo/emoji mantendo apenas o título original. |
| `ZERO_MICROFONTS` | `#set text(size: <8.5pt)` ou PDF Kindle `<9.5pt` | Remover override de tamanho; deixar o tema fluir em `10.5pt`. |
| `CLEAN_PAGE_CHROME` | `#set page(...)` em unidade ou URL promocional | Remover diretiva/chrome da unidade; o tema controla paginação. |
| `MISSING_ASSET` | Imagem referenciada ausente em `assets/figures/` | Extrair/recortar a imagem ou corrigir o caminho relativo. |
| `TYPST_COMPILE` | Erro de sintaxe Typst na unidade | Corrigir a linha indicada e rodar `check <slug> <unit_id> --json`. |
| `LATEX_SYNTAX` | `\begin`/`\end` desbalanceado ou `%` não escapado | Fechar/escapar corretamente e revalidar. |
| `EPUB_VALIDATION` | XML inválido, `<math>` cru ou Plano 1 Unicode | Verificar macros matemáticas/HTML e recompilar `build --target kindle`. |

---

## 4. Arquitetura do Repositório

- `src/bookforge/` — Pacote principal Python (`cli.py`, `config.py`, `state.py`, `ingest/`, `workflow/`, `engines/`, `epub/`, `imaging/`, `kindle/`).
- `templates/` — Fonte única de templates (`typst/base.typ`, `typst/theme.typ`, `latex/preamble-base.tex` + 3 templates, `epub/kindle.css`, `config/`).
- `library/<slug>/` — Obras isoladas (`book.yaml`, `original/`, `assets/figures/`, `intermediate/`, `source/`, `state/`, `dist/`).
- `tests/` — Suíte `pytest` cobrindo guardrails, matemática Kindle, reflow XML-safe, ingestão, workflow paralelo e build real.

### Padrão de Nomenclatura em `dist/`
`{Título} ({Autor}) - {Edição}.{ext}` (sanitizado para Windows/macOS/Linux):
- `Screen.pdf` (`185x260mm`, creme `#FAF8F5`, `11pt`)
- `Print-A4.pdf` (`210x297mm`, branco, medianiz `25/20mm`, `10.5pt`)
- `Kindle.pdf` (`105x140mm`, P&B E-Ink, `10.5pt` fluido)
- `Kindle.epub` (EPUB 3 refluxável, `kindle.css`, matemática `.bf-frac`)
- `Kindle.azw3` (KF8 nativo via Calibre, quando disponível)

### Comandos de Desenvolvimento
```powershell
uv sync --python 3.12
uv run ruff check src tests
uv run mypy src
uv run pytest -v
uv run bookforge doctor --json
```
