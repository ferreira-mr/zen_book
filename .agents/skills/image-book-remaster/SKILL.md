---
name: image-book-remaster
description: >-
  Pipeline agêntico para remasterização de livros escaneados apenas em imagem (scans sem OCR)
  em Typst 100% vetorial usando micro-lotes (`batch`), `deskew`/`clean` e validação automática (`check`/`validate`).
---

# Skill: Remasterização de Livros em Imagem (`image-book-remaster`)

1. **Inicializar, inspecionar e planejar:**
   ```powershell
   uv run bookforge init <slug> --file "caminho/scan.pdf" --title "Título" --author "Autor" --engine typst --mode transcribe-image --json
   uv run bookforge inspect <slug> --json
   uv run bookforge plan <slug> --unit-type page --page-offset 0 --json
   uv run bookforge extract-figures <slug> --json
   ```

2. **Loop de micro-lotes com limpeza de imagem sob demanda:**
   ```powershell
   uv run bookforge batch next <slug> --size 4 --worker scan-1 --deskew --clean --dpi 160 --json
   ```
   Para cada unidade em `batch`:
   - Abra `input_image` via leitura multimodal.
   - Crie `output_file` (`source/pages/page_XXXX.typ`) iniciando com:
     ```typst
     #import "../template.typ": *
     #book-page(NUMERO_LIVRO, section: "TITULO")
     ```
   - Transcreva integralmente textos, tabelas reais, versaletes (`#smallcaps(...)`) e equações vetoriais (`$ frac(a, b) $`).
   - **Proibido** usar `#set page(...)` ou `#set text(size: <8.5pt)` dentro da página.
   - Valide cada unidade:
     ```powershell
     uv run bookforge check <slug> <unit_id> --json
     ```
   - Conclua o lote (sincroniza `source/main.typ` automaticamente):
     ```powershell
     uv run bookforge batch complete <slug> <unit_id_1> ... --json
     ```

3. **Compilar e validar todos os formatos:**
   ```powershell
   uv run bookforge build <slug> --target all --json
   uv run bookforge validate <slug> --json
   ```
