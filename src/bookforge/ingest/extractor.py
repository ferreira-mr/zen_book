"""Structured text extraction (PDF/EPUB) and deduplicated figure extraction."""

from __future__ import annotations

import hashlib
import io
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Iterable
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pymupdf
from PIL import Image

from bookforge.ingest.inspector import _OPF_NS, _find_opf_path


def extract_pdf_text_pages(
    pdf_path: Path,
    pages: Iterable[int],
    output_dir: Path,
    *,
    overwrite: bool = False,
) -> dict[int, Path]:
    """Extract raw text for the specified 1-indexed PDF pages into text_raw/page_XXXX.txt."""
    pdf_path = Path(pdf_path).resolve()
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    results: dict[int, Path] = {}

    with pymupdf.open(str(pdf_path)) as doc:
        total = len(doc)
        for page_num in pages:
            if page_num < 1 or page_num > total:
                raise ValueError(f"Page {page_num} out of bounds (1..{total}) for {pdf_path.name}")
            out_txt = output_dir / f"page_{page_num:04d}.txt"
            if not out_txt.is_file() or overwrite:
                text = (doc[page_num - 1].get_text("text") or "").strip()
                out_txt.write_text(text + ("\n" if text else ""), encoding="utf-8")
            results[page_num] = out_txt
    return results


class _StructuredHTMLTextExtractor(HTMLParser):
    """Convert XHTML chapter content into lightweight structured text for AI agents."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_depth = 0
        self._in_pre = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in ("script", "style", "head"):
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if t in ("h1", "h2", "h3", "h4"):
            level = int(t[1])
            self.parts.append(f"\n\n{'#' * level} ")
        elif t == "p":
            self.parts.append("\n\n")
        elif t == "br":
            self.parts.append("\n")
        elif t == "li":
            self.parts.append("\n- ")
        elif t == "blockquote":
            self.parts.append("\n\n> ")
        elif t == "pre":
            self._in_pre = True
            self.parts.append("\n\n```\n")
        elif t == "img":
            attr_map = dict(attrs)
            src = attr_map.get("src") or ""
            alt = (attr_map.get("alt") or "").strip()
            name = posixpath.basename(src) if src else "image"
            self.parts.append(f"\n[IMAGE: {name}" + (f" | {alt}" if alt else "") + "]\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("script", "style", "head") and self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if self._skip_depth:
            return
        if t == "pre" and self._in_pre:
            self._in_pre = False
            self.parts.append("\n```\n\n")
        elif t in ("h1", "h2", "h3", "h4", "p", "blockquote"):
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        if self._in_pre:
            self.parts.append(data)
        else:
            collapsed = re.sub(r"[ \t\r\n]+", " ", data)
            if collapsed:
                self.parts.append(collapsed)

    def get_text(self) -> str:
        raw = "".join(self.parts)
        raw = re.sub(r"[ \t]+\n", "\n", raw)
        raw = re.sub(r"\n{3,}", "\n\n", raw)
        return raw.strip()


def extract_epub_chapters(
    epub_path: Path,
    output_dir: Path,
    *,
    chapter_indices: set[int] | None = None,
    overwrite: bool = False,
) -> list[dict[str, Any]]:
    """Extract EPUB spine chapters into structured plain text files for agentic translation."""
    epub_path = Path(epub_path).resolve()
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    extracted: list[dict[str, Any]] = []

    with zipfile.ZipFile(epub_path, "r") as zf:
        opf_path = _find_opf_path(zf)
        opf_dir = posixpath.dirname(opf_path)
        opf_root = ET.fromstring(zf.read(opf_path))

        manifest_by_id = {
            item.attrib.get("id", ""): item.attrib.get("href", "")
            for item in opf_root.findall(f".//{_OPF_NS}manifest/{_OPF_NS}item")
        }
        names = set(zf.namelist())

        for idx, itemref in enumerate(opf_root.findall(f".//{_OPF_NS}spine/{_OPF_NS}itemref"), start=1):
            if chapter_indices is not None and idx not in chapter_indices:
                continue
            href = manifest_by_id.get(itemref.attrib.get("idref", ""), "").split("#", 1)[0]
            if not href:
                continue
            full_href = posixpath.normpath(posixpath.join(opf_dir, href)) if opf_dir else href
            if full_href not in names:
                continue
            out_txt = output_dir / f"ch_{idx:04d}.txt"
            if not out_txt.is_file() or overwrite:
                parser = _StructuredHTMLTextExtractor()
                parser.feed(zf.read(full_href).decode("utf-8", errors="replace"))
                txt = parser.get_text()
                out_txt.write_text(txt + ("\n" if txt else ""), encoding="utf-8")
            extracted.append({"index": idx, "href": full_href, "file": str(out_txt)})
    return extracted


def extract_pdf_embedded_images(
    pdf_path: Path,
    output_dir: Path,
    *,
    min_width: int = 150,
    min_height: int = 150,
) -> list[dict[str, Any]]:
    """Extract embedded images deduplicated by xref, composing smask alpha when present."""
    pdf_path = Path(pdf_path).resolve()
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    extracted: list[dict[str, Any]] = []
    seen_xrefs: set[int] = set()

    with pymupdf.open(str(pdf_path)) as doc:
        for page_idx in range(len(doc)):
            page = doc[page_idx]
            for img_idx, img_info in enumerate(page.get_images(full=True), start=1):
                xref = int(img_info[0])
                smask = int(img_info[1]) if len(img_info) > 1 else 0
                if xref in seen_xrefs:
                    continue
                seen_xrefs.add(xref)

                if smask > 0:
                    pix_base = pymupdf.Pixmap(doc, xref)
                    pix_mask = pymupdf.Pixmap(doc, smask)
                    if pix_base.n - pix_base.alpha > 3:
                        pix_base = pymupdf.Pixmap(pymupdf.csRGB, pix_base)
                    pix = pymupdf.Pixmap(pix_base, pix_mask)
                    width, height = pix.width, pix.height
                    if width < min_width or height < min_height:
                        continue
                    fname = f"page_{page_idx + 1:04d}_img_{img_idx:02d}.png"
                    out_file = output_dir / fname
                    pix.save(str(out_file))
                else:
                    base_image = doc.extract_image(xref)
                    width = int(base_image["width"])
                    height = int(base_image["height"])
                    if width < min_width or height < min_height:
                        continue
                    ext = str(base_image["ext"]).lower()
                    fname = f"page_{page_idx + 1:04d}_img_{img_idx:02d}.{ext}"
                    out_file = output_dir / fname
                    out_file.write_bytes(base_image["image"])

                extracted.append(
                    {
                        "page": page_idx + 1,
                        "xref": xref,
                        "width": width,
                        "height": height,
                        "file": out_file.name,
                    }
                )
    return extracted


def extract_epub_images(
    epub_path: Path,
    output_dir: Path,
    *,
    min_width: int = 150,
    min_height: int = 150,
) -> list[dict[str, Any]]:
    """Extract unique image assets from an EPUB archive above minimum dimensions."""
    epub_path = Path(epub_path).resolve()
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    extracted: list[dict[str, Any]] = []
    seen_hashes: set[str] = set()

    with zipfile.ZipFile(epub_path, "r") as zf:
        for name in sorted(zf.namelist()):
            ext = posixpath.splitext(name)[1].lower()
            if ext not in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"}:
                continue
            data = zf.read(name)
            digest = hashlib.sha1(data).hexdigest()
            if digest in seen_hashes:
                continue
            seen_hashes.add(digest)

            if ext == ".svg":
                width, height = 0, 0
            else:
                try:
                    with Image.open(io.BytesIO(data)) as img:
                        width, height = img.size
                except Exception:
                    continue
                if width < min_width or height < min_height:
                    continue

            fname = posixpath.basename(name)
            out_file = output_dir / fname
            if out_file.exists():
                stem = posixpath.splitext(fname)[0]
                out_file = output_dir / f"{stem}_{digest[:6]}{ext}"
            out_file.write_bytes(data)
            extracted.append({"source": name, "width": width, "height": height, "file": out_file.name})
    return extracted


def extract_source_figures(
    source_path: Path,
    output_dir: Path,
    *,
    min_width: int = 150,
    min_height: int = 150,
) -> list[dict[str, Any]]:
    """Dispatch figure extraction for PDF or EPUB source files."""
    p = Path(source_path).resolve()
    ext = p.suffix.lower()
    if ext == ".pdf":
        return extract_pdf_embedded_images(p, output_dir, min_width=min_width, min_height=min_height)
    if ext == ".epub":
        return extract_epub_images(p, output_dir, min_width=min_width, min_height=min_height)
    raise ValueError(f"Unsupported source format {ext!r} for figure extraction.")


def crop_scanned_figure(
    page_img_path: Path,
    bbox: tuple[int, int, int, int],
    output_path: Path,
) -> Path:
    """Crop a region (x0, y0, x1, y1) from a scanned page image and save it."""
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(page_img_path) as img:
        cropped = img.crop(bbox)
        cropped.save(output_path, quality=95)
    return output_path
