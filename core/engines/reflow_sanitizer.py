"""
reflow_sanitizer.py — Higienizador Semântico de Quebras de Linha e Desdobramento (Unwrapping)
para E-books Refluxáveis (EPUB e AZW3) no BookForge.

Corrige o problema crônico em que conversões de PDF (via Calibre PDF Reflow)
quebram enunciados de exercícios, listas numeradas e parágrafos contínuos
em múltiplas tags <p> isoladas por causa da indentação francesa (hanging indent).
"""

from __future__ import annotations

import os
import re
import html
import shutil
import zipfile
import tempfile
from pathlib import Path
from typing import Optional, Tuple

RE_LIST_MARKER = re.compile(
    r'^\s*(?:'
    r'<b>\s*(?:[0-9]{1,3}\.|\([0-9]{1,3}\)|[a-zA-Z]\)|\([a-zA-Z]\)|[IVXLCDM]+\.)\s*</b>|'
    r'<span[^>]*>\s*<b>\s*(?:[0-9]{1,3}\.|\([0-9]{1,3}\)|[a-zA-Z]\)|\([a-zA-Z]\)|[IVXLCDM]+\.)\s*</b>\s*</span>|'
    r'(?:[0-9]{1,3}\.|\([0-9]{1,3}\)|[a-zA-Z]\)|\([a-zA-Z]\)|[IVXLCDM]+\.)|'
    r'[▶•\-*§]'
    r')\s*',
    re.I
)

RE_BLOCK_OR_HEADING = re.compile(
    r'^(?:Figura|Tabela|Quadro|Gráfico|Exercício|Capítulo|Seção|Apêndice)\s+[0-9A-Za-z\.]',
    re.I
)


def strip_tags(html_str: str) -> str:
    """Extrai texto visível sem tags HTML."""
    return html.unescape(re.sub(r'<[^>]+>', '', html_str)).strip()


def is_list_item_start(p_html: str) -> bool:
    """Verifica se o parágrafo inicia um novo item de lista/exercício."""
    plain = strip_tags(p_html)
    if RE_BLOCK_OR_HEADING.match(plain):
        return False
    return bool(re.match(r'^(?:[0-9]{1,3}\.|\([0-9]{1,3}\)|[a-zA-Z]\)|\([a-zA-Z]\)|[IVXLCDM]+\.|▶|•|-|\*|§)\s', plain))


def is_terminal_punct(text: str) -> bool:
    """Verifica se o texto termina com pontuação de fim de sentença (. ! ?)."""
    return bool(re.search(r'[\.!\?]["\'”’)]?\s*$', text))


def clean_para_content(inner_html: str) -> str:
    """Normaliza espaços redundantes dentro do corpo do parágrafo."""
    return re.sub(r'[ \t\r\n]+', ' ', inner_html).strip()


def unwrap_html_paragraphs(content: str) -> Tuple[str, int]:
    """
    Desdobra e unifica parágrafos que foram indevidamente fragmentados por quebras
    de linha físicas do layout de PDF ou de conversões com hanging indents.
    
    Retorna (conteudo_limpo, total_juncoes).
    """
    pattern = re.compile(r'(<p\b([^>]*)>(.*?)</p>)', re.DOTALL)
    
    parts = []
    last_end = 0
    merges_count = 0
    
    matches = list(pattern.finditer(content))
    if not matches:
        return content, 0
        
    i = 0
    while i < len(matches):
        full_match, p_attr, p_body = matches[i].groups()
        start_idx = matches[i].start()
        
        parts.append(content[last_end:start_idx])
        
        cur_attr = p_attr
        cur_body = clean_para_content(p_body)
        cur_text = strip_tags(cur_body)
        in_list_item = is_list_item_start(cur_body)
        
        j = i + 1
        while j < len(matches):
            next_full, next_attr, next_body = matches[j].groups()
            between = content[matches[j-1].end():matches[j].start()].strip()
            
            # Se houver elementos de quebra estrutural entre parágrafos, não une
            if re.search(r'<(?:img|h[1-6]|table|hr|pre|div\s+class=["\']calibre_pb)\b', between, re.I):
                break
                
            next_body_clean = clean_para_content(next_body)
            next_text = strip_tags(next_body_clean)
            
            # Parágrafo vazio (espaçador de parágrafo) interrompe o encadeamento
            if not next_text:
                break
                
            # Novo item de lista nunca deve ser fundido com o anterior
            if is_list_item_start(next_body_clean):
                break
                
            # Legendas e títulos não devem ser fundidos com parágrafos anteriores
            if RE_BLOCK_OR_HEADING.match(next_text):
                break
                
            should_merge = False
            
            # Se o parágrafo anterior NÃO terminou em pontuação terminal (. ! ?):
            if not is_terminal_punct(cur_text):
                # Caso A: Linha seguinte começa em minúscula ou pontuação de continuação
                if next_text[0].islower() or next_text[0] in '([{\'"“‘':
                    should_merge = True
                # Caso B: Estamos dentro de enunciado de exercício/lista
                elif in_list_item:
                    if cur_text.endswith(':'):
                        if next_text[0].islower():
                            should_merge = True
                    else:
                        should_merge = True
                # Caso C: Termina em vírgula, ponto-e-vírgula ou travessão
                elif re.search(r'[,;–—]\s*$', cur_text):
                    should_merge = True
                # Caso D: Linha seguinte é apenas uma palavra final ou fórmula curta
                elif len(next_text.split()) <= 3 and is_terminal_punct(next_text):
                    should_merge = True

            if should_merge:
                # Trata hifenização ao fim da linha anterior
                if cur_text.endswith('-'):
                    if re.match(r'^(?:se|me|te|nos|vos|lhe|lhes|o|a|os|as)\b', next_text, re.I):
                        # Clítico pronominal (ex: deve-se): mantém o hífen
                        cur_body = cur_body + next_body_clean
                    else:
                        # Separação silábica (ex: sub-rotinas -> subrotinas): remove o hífen mantendo todas as tags de fechamento
                        cur_body = re.sub(r'-(?=(\s*(?:</[^>]+>\s*)*$))', '', cur_body) + next_body_clean
                else:
                    cur_body = cur_body + ' ' + next_body_clean
                
                cur_text = strip_tags(cur_body)
                merges_count += 1
                j += 1
            else:
                break
                
        # Corrige alinhamento: listas e enunciados não devem ser centralizados (calibre3)
        if in_list_item and 'calibre3' in cur_attr:
            cur_attr = cur_attr.replace('calibre3', 'calibre1')
            
        parts.append(f'<p{cur_attr}>{cur_body}</p>')
        last_end = matches[j-1].end()
        i = j
        
    parts.append(content[last_end:])
    return ''.join(parts), merges_count


def sanitize_reflow_epub(input_epub: Path, output_epub: Optional[Path] = None) -> Tuple[bool, int]:
    """
    Processa um arquivo .epub, higienizando todas as páginas XHTML/HTML
    para remover quebras de linhas artificiais de exercícios e listas.
    
    Retorna (sucesso: bool, total_juncoes: int).
    """
    input_epub = Path(input_epub).resolve()
    if not input_epub.is_file():
        return False, 0
        
    target_out = Path(output_epub).resolve() if output_epub else input_epub
    
    temp_dir = Path(tempfile.mkdtemp(prefix="bookforge_reflow_"))
    temp_out = temp_dir / "sanitized.epub"
    
    total_merges = 0
    try:
        with zipfile.ZipFile(input_epub, "r") as zin:
            with zipfile.ZipFile(temp_out, "w") as zout:
                # 1. Garante que 'mimetype' seja gravado sem compressão e primeiro (EPUB 3)
                if "mimetype" in zin.namelist():
                    zout.writestr("mimetype", zin.read("mimetype"), compress_type=zipfile.ZIP_STORED)
                
                for item in zin.infolist():
                    if item.filename == "mimetype":
                        continue
                        
                    data = zin.read(item.filename)
                    if item.filename.lower().endswith((".html", ".xhtml", ".htm")):
                        try:
                            text = data.decode("utf-8")
                            clean_text, n_merges = unwrap_html_paragraphs(text)
                            total_merges += n_merges
                            data = clean_text.encode("utf-8")
                        except Exception:
                            pass
                            
                    zout.writestr(item, data, compress_type=zipfile.ZIP_DEFLATED)
                    
        # Substituição atômica ou cópia para destino
        target_out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(temp_out, target_out)
        return True, total_merges
    except Exception as e:
        print(f"[REFLOW-SANITIZER] Erro ao higienizar EPUB: {e}")
        return False, 0
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
