"""DOM-safe XHTML paragraph reflow sanitizer for EPUB files.

Operates on parsed XML trees rather than regex over <p>...</p>, making it impossible
to drop intermediate structural tags (</div>, </aside>, </blockquote>, <figure>).
"""

from __future__ import annotations

import os
import re
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from bookforge.epub.xhtml import validate_xhtml

_XHTML_NS = "http://www.w3.org/1999/xhtml"
_EPUB_NS = "http://www.idpf.org/2007/ops"

ET.register_namespace("", _XHTML_NS)
ET.register_namespace("epub", _EPUB_NS)

_RE_BLOCK_OR_HEADING = re.compile(
    r"^(?:Figura|Tabela|Quadro|Gráfico|Exercício|Capítulo|Seção|Apêndice)\s+[0-9A-Za-z.]",
    re.I,
)
_RE_LIST_START = re.compile(
    r"^(?:[0-9]{1,3}\.|\([0-9]{1,3}\)|[a-zA-Z]\)|\([a-zA-Z]\)|[IVXLCDM]+\.|▶|•|-|\*|§)\s"
)
_RE_TERMINAL_PUNCT = re.compile(r'[.!?]["\'”’)]?\s*$')
_RE_CLITIC_START = re.compile(r"^(?:se|me|te|nos|vos|lhe|lhes|o|a|os|as)\b", re.I)
_PT_HYPHEN_PREFIXES = (
    "pré-", "pós-", "pró-", "sub-", "anti-", "auto-", "co-", "ex-", "inter-",
    "super-", "micro-", "macro-", "multi-", "semi-", "ultra-", "infra-", "extra-",
    "contra-", "e-", "bem-", "mal-", "recém-", "além-", "aquém-", "vice-", "não-",
)


def _local_tag(tag: str) -> str:
    return tag.split("}", 1)[-1].lower() if "}" in tag else tag.lower()


def _element_text(el: ET.Element) -> str:
    return re.sub(r"\s+", " ", "".join(el.itertext())).strip()


def _is_list_item_start(text: str) -> bool:
    if _RE_BLOCK_OR_HEADING.match(text):
        return False
    return bool(_RE_LIST_START.match(text))


def _should_merge_paragraphs(cur_text: str, next_text: str, *, in_list_item: bool) -> bool:
    if not cur_text or not next_text:
        return False
    if _is_list_item_start(next_text) or _RE_BLOCK_OR_HEADING.match(next_text):
        return False
    if _RE_TERMINAL_PUNCT.search(cur_text):
        return False

    if next_text[0].islower() or next_text[0] in "([{'\"“‘":
        return True
    if in_list_item:
        return next_text[0].islower() if cur_text.endswith(":") else True
    if re.search(r"[,;–—]\s*$", cur_text):
        return True
    return bool(len(next_text.split()) <= 3 and _RE_TERMINAL_PUNCT.search(next_text))


def _strip_trailing_hyphen(el: ET.Element) -> None:
    """Remove a soft-break hyphen from the last non-empty text node inside `el`."""
    nodes = list(el.iter())
    for node in reversed(nodes):
        if node is not el and node.tail and node.tail.rstrip():
            node.tail = re.sub(r"-\s*$", "", node.tail)
            return
        if node.text and node.text.rstrip():
            node.text = re.sub(r"-\s*$", "", node.text)
            return


def _preserve_hyphen(cur_text: str, next_text: str) -> bool:
    if _RE_CLITIC_START.match(next_text):
        return True
    last_word = cur_text.rstrip().rsplit(" ", 1)[-1].lower()
    return any(last_word.endswith(prefix) for prefix in _PT_HYPHEN_PREFIXES)


def _merge_element_into(target: ET.Element, source: ET.Element, *, separator: str) -> None:
    """Append all text and inline child elements of `source` into `target`."""
    src_text = (source.text or "").replace("\u00ad", "")
    if len(target) == 0:
        base = (target.text or "").replace("\u00ad", "").rstrip()
        target.text = f"{base}{separator}{src_text.lstrip()}"
    else:
        last_child = target[-1]
        base = (last_child.tail or "").replace("\u00ad", "").rstrip()
        last_child.tail = f"{base}{separator}{src_text.lstrip()}"

    for child in list(source):
        target.append(child)


def _process_container(parent: ET.Element) -> int:
    merges = 0
    i = 0
    while i < len(parent):
        el = parent[i]
        if _local_tag(el.tag) != "p":
            merges += _process_container(el)
            i += 1
            continue

        cur_text = _element_text(el)
        in_list = _is_list_item_start(cur_text)

        while i + 1 < len(parent):
            # Only merge strictly adjacent sibling <p> elements with no stray text between them.
            if (el.tail or "").strip():
                break
            nxt = parent[i + 1]
            if _local_tag(nxt.tag) != "p":
                break
            next_text = _element_text(nxt)
            if not _should_merge_paragraphs(cur_text, next_text, in_list_item=in_list):
                break

            if cur_text.endswith("\u00ad"):
                if len(el) == 0 and el.text:
                    el.text = el.text.rstrip().rstrip("\u00ad")
                elif len(el) > 0 and el[-1].tail:
                    el[-1].tail = el[-1].tail.rstrip().rstrip("\u00ad")
                sep = ""
            elif cur_text.endswith("-"):
                if _preserve_hyphen(cur_text, next_text):
                    sep = ""
                else:
                    _strip_trailing_hyphen(el)
                    sep = ""
            else:
                sep = " "

            _merge_element_into(el, nxt, separator=sep)
            el.tail = nxt.tail
            parent.remove(nxt)
            cur_text = _element_text(el)
            merges += 1
        i += 1
    return merges


def unwrap_xhtml_paragraphs(xhtml: str) -> tuple[str, int]:
    """Safely unwrap broken sibling <p> elements inside a well-formed XHTML document."""
    xml_decl = '<?xml version="1.0" encoding="UTF-8"?>\n' if xhtml.lstrip().startswith("<?xml") else ""
    doctype_m = re.search(r"<!DOCTYPE[^>]+>", xhtml, re.I)
    doctype = f"{doctype_m.group(0)}\n" if doctype_m else ""

    root = ET.fromstring(xhtml.encode("utf-8"))
    merges = _process_container(root)
    if merges == 0:
        return xhtml, 0
    body = ET.tostring(root, encoding="unicode", method="xml")
    return f"{xml_decl}{doctype}{body}\n", merges


def sanitize_reflow_epub(input_epub: Path, output_epub: Path | None = None) -> tuple[bool, int]:
    """Sanitize broken sibling paragraphs across all XHTML files in an EPUB archive."""
    input_epub = Path(input_epub).resolve()
    if not input_epub.is_file():
        return False, 0

    target_out = Path(output_epub).resolve() if output_epub is not None else input_epub
    total_merges = 0

    with tempfile.TemporaryDirectory(prefix="bf_reflow_") as tmp:
        temp_out = Path(tmp) / "sanitized.epub"
        try:
            with zipfile.ZipFile(input_epub, "r") as zin, zipfile.ZipFile(temp_out, "w") as zout:
                if "mimetype" in zin.namelist():
                    zout.writestr("mimetype", zin.read("mimetype"), compress_type=zipfile.ZIP_STORED)

                for item in zin.infolist():
                    if item.filename == "mimetype":
                        continue
                    data = zin.read(item.filename)
                    if item.filename.lower().endswith((".xhtml", ".html", ".htm")):
                        text = data.decode("utf-8")
                        cleaned, merges = unwrap_xhtml_paragraphs(text)
                        if merges > 0:
                            err = validate_xhtml(cleaned, item.filename)
                            if err:
                                raise RuntimeError(f"Reflow sanitizer produced invalid XML: {err}")
                            data = cleaned.encode("utf-8")
                            total_merges += merges
                    zout.writestr(item, data, compress_type=zipfile.ZIP_DEFLATED)

            target_out.parent.mkdir(parents=True, exist_ok=True)
            # Atomic move across filesystems via temp copy + os.replace in target dir
            staged = target_out.with_name(f".{target_out.name}.tmp")
            staged.write_bytes(temp_out.read_bytes())
            os.replace(staged, target_out)
            return True, total_merges
        except Exception:
            return False, 0
