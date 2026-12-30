---
name: convert-book
description: >-
  Orquestrador agêntico unificado do BookForge 2.0 para converter, traduzir ou remasterizar
  livros PDF (digitais ou escaneados) e EPUB em edições Screen PDF, Print A4, Kindle PDF,
  Kindle EPUB 3 e AZW3 usando micro-lotes com validação automática de guardrails.
---

# Skill: Conversão Agêntica Unificada (`convert-book`)

Execute este protocolo determinístico usando sempre `--json`.

---

## Passo 1: Inicialização e Inspeção

```powershell
uv run bookforge doctor --json
uv run bookforge init <slug> --file "caminho/obra.pdf" --title "Título" --author "Autor" --json
uv run bookforge inspect <slug> --json
```

Use o retorno de `inspect` para confirmar/ajustar `engine` e `mode` em `library/<slug>/book.yaml`:
- `scanned_pdf` → `engine: typst`, `mode: transcribe-image`, `unit_type: page`
- `digital_pdf` / `epub` → `engine: latex` (ou `typst`), `mode: translate`, `unit_type: chapter`

## Passo 2: Planejamento e Figuras

```powershell
uv run bookforge plan <slug> --unit-type auto --page-offset 0 --json
uv run bookforge extract-figures <slug> --json
```

## Passo 3: Loop de Micro-Lotes (Single ou Multi-Agente)

Repita até `remaining_pending == 0` e `batch == []`:

1. **Reivindicar e preparar o lote:**
   ```powershell
   uv run bookforge batch next <slug> --size 4 --worker <worker-id> --json
   ```
   *(Para subagentes paralelos, atribua `--worker w1`, `--worker w2`, etc. — os locks garantem lotes disjuntos.)*
2. **Processar cada item de `batch`:**
   - Se houver `input_image`: leia visualmente e transcreva para `output_file` (Typst vetorial com `$ ... $`, tabelas reais, `#feature-box`, `#book-fig`).
   - Se houver `input_text`: traduza integralmente para `output_file` respeitando `glossary_matches` e os 10 Hard Guardrails de `AGENTS.md`.
   - Registre novos termos técnicos com `uv run bookforge glossary set <slug> "<origem>" "<destino>" --json`.
3. **Validar mecanicamente antes de concluir:**
   ```powershell
   uv run bookforge check <slug> <unit_id> --json
   ```
   Se retornar exit code `2`, corrija todos os `issues` e execute `check` novamente.
4. **Concluir o lote e sincronizar includes:**
   ```powershell
   uv run bookforge batch complete <slug> <unit_id_1> <unit_id_2> ... --json
   ```
   *(Se um worker falhar, libere suas unidades com `uv run bookforge batch release <slug> --worker <worker-id> --json`.)*

## Passo 4: Compilação e Validação Final

```powershell
uv run bookforge build <slug> --target all --json
uv run bookforge validate <slug> --json
```

Só considere a obra concluída quando `validate` retornar `"ok": true` (exit code `0`).
