# Diretrizes de Aprimoramento e Restauração de Livros em Imagem

1. **Diagnóstico:** execute `uv run bookforge inspect <slug> --json` para detectar `scanned_pdf`, páginas em branco e duplicatas consecutivas.
2. **Renderização e Limpeza:** use `uv run bookforge batch next <slug> --deskew --clean --dpi 160 --json` (ou manualmente `render-pages` + `enhance`).
   - Os modos de limpeza disponíveis são `enhanced_grayscale`, `pure_white_bg` e `binarized`.
   - Toda leitura/escrita OpenCV usa `bookforge.imaging.io` (segura para caminhos acentuados no Windows).
3. **Extração de Figuras:** execute `uv run bookforge extract-figures <slug> --json` (deduplica por `xref` e compõe máscara de transparência `smask`).
4. **Transcrição Vetorial:** nunca recorte fórmulas matemáticas como imagem — transcreva para `$ ... $` ou `\begin{equation}` e recrie tabelas em `#table(...)` ou `booktabs`.
