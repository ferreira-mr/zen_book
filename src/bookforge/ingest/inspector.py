"""Inspect PDF or EPUB sources to guide agentic planning (scan vs digital, TOC, duplicates)."""

from __future__ import annotations

import hashlib
import posixpath
import re
import statistics
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

import pymupdf

_OPF_NS = "{http://www.idpf.org/2007/opf}"
_DC_NS = "{http://purl.org/dc/elements/1.1/}"
_CONTAINER_NS = "{urn:oasis:names:tc:opendocument:xmlns:container}"
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def _strip_html_words(raw_bytes: bytes) -> str:
    text = raw_bytes.decode("utf-8", errors="replace")
    text = re.sub(r"(?is)<(?:script|style|head)\b.*?</(?:script|style|head)>", " ", text)
    return _WS_RE.sub(" ", _TAG_RE.sub(" ", text)).strip()


def _page_fingerprint(page: pymupdf.Page, text: str) -> tuple[str, str]:
    norm_text = _WS_RE.sub(" ", text).strip()
    if len(norm_text) >= 40:
        return ("text", hashlib.sha1(norm_text.encode("utf-8")).hexdigest())
    pix = page.get_pixmap(matrix=pymupdf.Matrix(0.08, 0.08), colorspace=pymupdf.csGRAY, alpha=False)
    return ("img", hashlib.sha1(pix.samples).hexdigest())


def inspect_pdf(pdf_path: Path) -> dict[str, Any]:
    """Analyze a PDF to classify scanned vs digital, TOC, blank/duplicate pages, and images."""
    pdf_path = Path(pdf_path).resolve()
    char_counts: list[int] = []
    blank_pages: list[int] = []
    duplicate_pages: list[dict[str, int | str]] = []
    total_images = 0
    seen_xrefs: set[int] = set()
    prev_fp: tuple[str, str] | None = None
    prev_page = 0

    with pymupdf.open(str(pdf_path)) as doc:
        page_count = len(doc)
        raw_toc = doc.get_toc() or []
        metadata = doc.metadata or {}

        for idx in range(page_count):
            page = doc[idx]
            page_num = idx + 1
            text = page.get_text("text") or ""
            compact_len = len(_WS_RE.sub("", text))
            char_counts.append(compact_len)

            imgs = page.get_images(full=True)
            for info in imgs:
                xref = int(info[0])
                if xref not in seen_xrefs:
                    seen_xrefs.add(xref)
                    total_images += 1

            if compact_len < 5 and len(imgs) == 0:
                blank_pages.append(page_num)
                prev_fp = None
                prev_page = page_num
                continue

            fp = _page_fingerprint(page, text)
            if prev_fp is not None and fp == prev_fp:
                duplicate_pages.append({"page": page_num, "duplicate_of": prev_page, "kind": fp[0]})
            prev_fp = fp
            prev_page = page_num

    median_chars = float(statistics.median(char_counts)) if char_counts else 0.0
    is_scanned = median_chars < 80.0
    source_type = "scanned_pdf" if is_scanned else "digital_pdf"
    toc = [
        {"level": int(entry[0]), "title": str(entry[1]).strip(), "page": int(entry[2])}
        for entry in raw_toc
        if len(entry) >= 3
    ]

    return {
        "path": str(pdf_path),
        "filename": pdf_path.name,
        "format": "pdf",
        "source_type": source_type,
        "title": str(metadata.get("title") or "").strip(),
        "author": str(metadata.get("author") or "").strip(),
        "page_count": page_count,
        "median_chars_per_page": round(median_chars, 1),
        "total_images": total_images,
        "toc": toc,
        "blank_pages": blank_pages,
        "duplicate_pages": duplicate_pages,
        "recommended_engine": "typst" if is_scanned else "latex",
        "recommended_mode": "transcribe-image" if is_scanned else "translate",
        "recommended_unit_type": "page" if is_scanned or not toc else "chapter",
    }


def _find_opf_path(zf: zipfile.ZipFile) -> str:
    container_raw = zf.read("META-INF/container.xml")
    root = ET.fromstring(container_raw)
    rootfile = root.find(f".//{_CONTAINER_NS}rootfile")
    if rootfile is None:
        rootfile = root.find(".//rootfile")
    if rootfile is None or "full-path" not in rootfile.attrib:
        raise ValueError("Invalid EPUB: missing rootfile in META-INF/container.xml")
    return rootfile.attrib["full-path"]


def inspect_epub(epub_path: Path) -> dict[str, Any]:
    """Analyze an EPUB spine, metadata, chapters, word counts, and images."""
    epub_path = Path(epub_path).resolve()
    with zipfile.ZipFile(epub_path, "r") as zf:
        opf_path = _find_opf_path(zf)
        opf_dir = posixpath.dirname(opf_path)
        opf_root = ET.fromstring(zf.read(opf_path))

        title_el = opf_root.find(f".//{_DC_NS}title")
        creator_el = opf_root.find(f".//{_DC_NS}creator")
        lang_el = opf_root.find(f".//{_DC_NS}language")

        manifest_by_id: dict[str, dict[str, str]] = {}
        image_count = 0
        for item in opf_root.findall(f".//{_OPF_NS}manifest/{_OPF_NS}item"):
            iid = item.attrib.get("id", "")
            href = item.attrib.get("href", "")
            mtype = item.attrib.get("media-type", "")
            if mtype.startswith("image/"):
                image_count += 1
            manifest_by_id[iid] = {"href": href, "media_type": mtype}

        names = set(zf.namelist())
        chapters: list[dict[str, Any]] = []
        for idx, itemref in enumerate(opf_root.findall(f".//{_OPF_NS}spine/{_OPF_NS}itemref"), start=1):
            idref = itemref.attrib.get("idref", "")
            entry = manifest_by_id.get(idref)
            if not entry:
                continue
            href = entry["href"].split("#", 1)[0]
            full_href = posixpath.normpath(posixpath.join(opf_dir, href)) if opf_dir else href
            if full_href not in names:
                continue
            raw = zf.read(full_href)
            plain = _strip_html_words(raw)
            title_match = re.search(r"(?is)<h[1-2]\b[^>]*>(.*?)</h[1-2]>", raw.decode("utf-8", errors="replace"))
            chap_title = (
                _WS_RE.sub(" ", _TAG_RE.sub(" ", title_match.group(1))).strip()
                if title_match
                else posixpath.splitext(posixpath.basename(full_href))[0]
            )
            chapters.append(
                {
                    "index": idx,
                    "id": idref,
                    "href": full_href,
                    "title": chap_title[:120],
                    "word_count": len(plain.split()) if plain else 0,
                }
            )

    return {
        "path": str(epub_path),
        "filename": epub_path.name,
        "format": "epub",
        "source_type": "epub",
        "title": title_el.text.strip() if title_el is not None and title_el.text else "",
        "author": creator_el.text.strip() if creator_el is not None and creator_el.text else "",
        "language": lang_el.text.strip() if lang_el is not None and lang_el.text else "",
        "chapter_count": len(chapters),
        "chapters": chapters,
        "total_images": image_count,
        "recommended_engine": "latex",
        "recommended_mode": "translate",
        "recommended_unit_type": "chapter",
    }


def inspect_source(source_path: Path) -> dict[str, Any]:
    """Dispatch inspection for PDF or EPUB source files."""
    p = Path(source_path).resolve()
    if not p.is_file():
        raise FileNotFoundError(f"Source file not found: {p}")
    ext = p.suffix.lower()
    if ext == ".pdf":
        return inspect_pdf(p)
    if ext == ".epub":
        return inspect_epub(p)
    raise ValueError(f"Unsupported source format {ext!r}. Expected '.pdf' or '.epub'.")
