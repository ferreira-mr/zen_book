# BookForge 2.0 — Plataforma Agêntica de Conversão e Editoração de Livros

O **BookForge 2.0** é um *harness* determinístico **agent-first** projetado para que agentes de IA (Antigravity, Gemini CLI, Claude Code, Codex etc.) convertam, traduzam e restaurem livros PDF e EPUB com **zero omissão**, **baixo consumo de contexto** e **validação mecânica automática**.

---

## Como Funciona o Modo Agêntico

```text
init -> inspect --json -> plan -> batch next --json -> [IA escreve unidade]
     -> check <unit> --json -> batch complete -> build --target all --json
     -> validate --json
```

1. **Ingestão Automática (`inspect`):** classifica PDFs *scan rasterizado* vs *texto digital* e analisa EPUBs (spine, contagem de palavras, TOC, páginas em branco/duplicadas e figuras).
2. **Fila Atômica de Micro-Lotes (`plan` / `batch`):** reserva lotes pequenos com *file lock* exclusivo para suportar **subagentes paralelos (`--worker`)**, renderiza PNGs (com *deskew*/limpeza opcional) ou extrai texto bruto sob demanda e devolve apenas os termos relevantes do glossário.
3. **Validação Mecânica dos Guardrails (`check` / `validate`):** compila cada unidade isoladamente e bloqueia truncamento, prefixos artificiais, microfontes, chrome vazado, assets ausentes, XML inválido e Unicode matemático de Plano 1 no Kindle.
4. **Saídas Multi-Formato Reais:** a partir de uma única fonte (`source/main.typ` + `templates/typst/theme.typ` ou `source/chapters/*.tex` + `templates/latex/`), gera edições efetivamente distintas:

| Entregável em `dist/` | Geometria | Perfil |
| :--- | :--- | :--- |
| **`{Título} ({Autor}) - Screen.pdf`** | `185mm × 260mm` | Fundo creme `#FAF8F5`, `11pt`, links azuis, topo limpo |
| **`{Título} ({Autor}) - Print-A4.pdf`** | `210mm × 297mm` (A4) | Fundo branco, medianiz `25/20mm`, `10.5pt`, links pretos |
| **`{Título} ({Autor}) - Kindle.pdf`** | `105mm × 140mm` (3:4) | Alto contraste P&B E-Ink, `10.5pt` fluido sem microfontes |
| **`{Título} ({Autor}) - Kindle.epub`** | Refluxável (EPUB 3) | `kindle.css`, frações `.bf-frac` (sem MathML/Plano 1) |
| **`{Título} ({Autor}) - Kindle.azw3`** | KF8 nativo (Calibre) | Gerado automaticamente quando `ebook-convert` está instalado |

---

## Instalação Rápida

Requisitos: **Python 3.12** gerenciado automaticamente via **`uv`**. LaTeX (`tectonic` ou `pdflatex`) e Calibre (`ebook-convert`) são opcionais.

```powershell
uv sync --python 3.12
uv run bookforge doctor --json
```

### Teste Rápido com o Livro Modelo

```powershell
uv run bookforge check exemplo-livro-modelo --json
uv run bookforge build exemplo-livro-modelo --target all --json
uv run bookforge validate exemplo-livro-modelo --json
```

---

## Comandos Principais da CLI (`bookforge`)

Todos os comandos suportam `--json` (antes ou depois do subcomando) e retornam exit codes determinísticos (`0` sucesso, `1` erro operacional, `2` violação de guardrail/validação).

```powershell
# Diagnóstico e listagem
uv run bookforge doctor --json
uv run bookforge list --json
uv run bookforge status <slug> --json

# Inicialização, inspeção e planejamento
uv run bookforge init <slug> --file "caminho/obra.pdf" --title "Título" --author "Autor" --engine typst --mode transcribe-image
uv run bookforge inspect <slug> --json
uv run bookforge plan <slug> --unit-type auto --page-offset 0 --json

# Fila agêntica de micro-lotes (segura para subagentes paralelos)
uv run bookforge batch next <slug> --size 4 --worker w1 --json
uv run bookforge batch complete <slug> page_0001 page_0002 --json
uv run bookforge batch release <slug> --worker w1 --json

# Glossário atômico com filtragem por contexto
uv run bookforge glossary list <slug> --json
uv run bookforge glossary set <slug> "Learning Outcomes" "Objetivos de Aprendizagem" --json
uv run bookforge glossary match <slug> --unit ch_0001 --json

# Guardrails, compilação e validação final
uv run bookforge check <slug> [unit_id] --json
uv run bookforge build <slug> --target all --json
uv run bookforge validate <slug> --json

# Processamento de imagem e utilitários EPUB/AZW3
uv run bookforge render-pages <slug> --start 1 --end 20 --dpi 160
uv run bookforge enhance <slug> --deskew --clean --mode enhanced_grayscale
uv run bookforge extract-figures <slug>
uv run bookforge convert-azw3 <slug> [--sanitize-reflow]
uv run bookforge sanitize-reflow <slug> [--output caminho.epub]

# Transferência USB e sincronização de capas no Kindle
uv run bookforge kindle send <slug> --drive E: --format both
uv run bookforge kindle sync-covers --drive E:
```

---

## Estrutura do Repositório

```text
zen_book/
├── pyproject.toml                  # Pacote Hatchling src-layout, CLI `bookforge`, ruff, mypy, pytest
├── AGENTS.md                       # Harness operacional e 10 Hard Guardrails
├── .github/workflows/ci.yml        # ruff + mypy + pytest + smoke build
├── .agents/
│   ├── rules/                      # Diretrizes editoriais e de imagem
│   └── skills/
│       ├── convert-book/           # Orquestrador agêntico unificado (single e multi-agente)
│       ├── image-book-remaster/    # Remasterização de scans em Typst vetorial
│       └── translate-book/         # Tradução integral em micro-lotes
├── templates/                      # Fonte única de templates
│   ├── typst/{base,theme}.typ
│   ├── latex/{preamble-base,template-screen,template-print-a4,template-kindle}.tex
│   ├── epub/kindle.css
│   └── config/{book,glossary}.template.*
├── src/bookforge/
│   ├── cli.py                      # CLI agent-first (--json, exit codes 0/1/2)
│   ├── config.py                   # BookConfig, slug validation, nomes seguros no Windows
│   ├── state.py                    # File lock atômico, BookManifest v2, Glossary, PROGRESS.md
│   ├── ingest/                     # Inspector & Extractor para PDF e EPUB
│   ├── workflow/                   # Planner, Batch Queue e Guardrails mecânicos
│   ├── epub/                       # XHTML, math_kindle, EpubBuilder, reflow XML-safe, AZW3
│   ├── engines/                    # Typst PDF/EPUB e LaTeX PDF/EPUB
│   ├── imaging/                    # OpenCV Unicode-safe, deskew, clean, renderização PDF em lote
│   └── kindle/                     # Detecção USB, capas PDF/EPUB/AZW3 e transferência
├── library/
│   └── exemplo-livro-modelo/       # Obra aberta de validação end-to-end
└── tests/                          # Suíte completa pytest
```

---

## Desenvolvimento e Testes

```powershell
uv run ruff check src tests
uv run mypy src
uv run pytest -v
```
