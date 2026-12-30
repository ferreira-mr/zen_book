---
name: translate-book
description: >-
  Pipeline agêntico determinístico para traduzir integralmente obras digitais (PDF ou EPUB)
  em micro-lotes para LaTeX modular com glossário filtrado, validação automática e geração
  de Screen PDF, Print A4, Kindle PDF, EPUB 3 e AZW3.
---

# Skill: Tradução Integral em Micro-Lotes (`translate-book`)

1. **Inicializar, inspecionar e planejar capítulos:**
   ```powershell
   uv run bookforge init <slug> --file "caminho/original.pdf" --title "Título" --author "Autor" --engine latex --mode translate --json
   uv run bookforge inspect <slug> --json
   uv run bookforge plan <slug> --unit-type chapter --json
   uv run bookforge extract-figures <slug> --json
   ```

2. **Loop de tradução por capítulo/unidade:**
   ```powershell
   uv run bookforge batch next <slug> --size 1 --worker tr-1 --json
   ```
   - Leia `input_text` em `intermediate/text_raw/` e aplique rigorosamente `glossary_matches`.
   - Registre novos termos em `uv run bookforge glossary set <slug> "<origem>" "<destino>" --json`.
   - Escreva `output_file` (`source/chapters/XX.tex`) sem omitir parágrafos, sem prefixos `"Nota:"`, escapando `%`, `&`, `#`, `$`, `_` na prosa.
   - Valide a unidade:
     ```powershell
     uv run bookforge check <slug> <unit_id> --json
     ```
   - Marque concluído:
     ```powershell
     uv run bookforge batch complete <slug> <unit_id> --json
     ```

3. **Compilar e validar entregáveis:**
   ```powershell
   uv run bookforge build <slug> --target all --json
   uv run bookforge validate <slug> --json
   ```
