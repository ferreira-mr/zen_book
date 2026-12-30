"""Shared EPUB 3 package builder used by both Typst and LaTeX engines."""

from __future__ import annotations

import html
import shutil
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from bookforge.config import get_templates_dir
from bookforge.epub.xhtml import report_leaks, validate_xhtml, write_epub_zip, xhtml_document


@dataclass
class EpubChapter:
    id: str
    filename: str
    title: str
    body_xhtml: str
    toc_subitems: list[tuple[str, str]] = field(default_factory=list)  # (anchor_id, label)
    properties: list[str] = field(default_factory=list)


class EpubBuilder:
    """Build valid EPUB 3 archives with canonical CSS, TOC, cover, and XML validation."""

    def __init__(
        self,
        *,
        slug: str,
        title: str,
        author: str = "",
        language: str = "pt-BR",
        extra_css: str = "",
    ) -> None:
        self.slug = slug
        self.title = title
        self.author = author or "Autor Desconhecido"
        self.language = language or "pt-BR"
        self.extra_css = extra_css
        self.book_id = f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_DNS, f'bookforge:{slug}')}"
        self.chapters: list[EpubChapter] = []
        self.images: dict[str, tuple[bytes, str]] = {}  # filename -> (data, media_type)
        self.cover: tuple[str, bytes, str] | None = None  # (filename, data, media_type)

    def set_cover(self, filename: str, data: bytes, media_type: str) -> None:
        self.cover = (filename, data, media_type)

    def add_image(self, filename: str, data: bytes, media_type: str) -> None:
        if filename not in self.images:
            self.images[filename] = (data, media_type)

    def add_chapter(self, chapter: EpubChapter) -> None:
        self.chapters.append(chapter)

    def _load_base_css(self) -> str:
        css_path = get_templates_dir() / "epub" / "kindle.css"
        if css_path.is_file():
            base = css_path.read_text(encoding="utf-8")
        else:
            base = 'body { font-family: "Bookerly", Georgia, serif; line-height: 1.45; }\n'
        return f"{base}\n{self.extra_css}" if self.extra_css else base

    def build(self, output_epub: Path) -> dict[str, Any]:
        output_epub = Path(output_epub).resolve()
        with tempfile.TemporaryDirectory(prefix="bf_epub_") as tmp:
            staging = Path(tmp)
            meta_inf = staging / "META-INF"
            oebps = staging / "OEBPS"
            img_dir = oebps / "assets" / "images"
            meta_inf.mkdir(parents=True, exist_ok=True)
            img_dir.mkdir(parents=True, exist_ok=True)

            (staging / "mimetype").write_text("application/epub+zip", encoding="ascii")
            (meta_inf / "container.xml").write_text(
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n'
                "    <rootfiles>\n"
                '        <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>\n'
                "    </rootfiles>\n"
                "</container>\n",
                encoding="utf-8",
            )
            (oebps / "kindle.css").write_text(self._load_base_css(), encoding="utf-8")

            manifest_items: list[str] = [
                '<item id="css" href="kindle.css" media-type="text/css"/>',
                '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
                '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
            ]
            spine_items: list[str] = []
            xhtml_docs: dict[str, str] = {}
            nav_items: list[str] = []
            ncx_points: list[str] = []
            play_order = 1
            cover_meta = ""

            if self.cover is not None:
                cname, cdata, cmime = self.cover
                (img_dir / cname).write_bytes(cdata)
                manifest_items.append(
                    f'<item id="cover-image" href="assets/images/{html.escape(cname)}" '
                    f'media-type="{cmime}" properties="cover-image"/>'
                )
                cover_doc = xhtml_document(
                    self.title,
                    f'<div class="bf-cover"><img src="assets/images/{html.escape(cname)}" '
                    f'alt="{html.escape(self.title)}"/></div>',
                    body_attrs='epub:type="cover"',
                    lang=self.language,
                )
                (oebps / "cover.xhtml").write_text(cover_doc, encoding="utf-8")
                xhtml_docs["cover.xhtml"] = cover_doc
                manifest_items.append('<item id="cover" href="cover.xhtml" media-type="application/xhtml+xml"/>')
                spine_items.append('<itemref idref="cover" linear="no"/>')
                cover_meta = '<meta name="cover" content="cover-image"/>'

            for idx, (iname, (idata, imime)) in enumerate(sorted(self.images.items()), start=1):
                (img_dir / iname).write_bytes(idata)
                manifest_items.append(
                    f'<item id="img_{idx:04d}" href="assets/images/{html.escape(iname)}" media-type="{imime}"/>'
                )

            for chap in self.chapters:
                doc = xhtml_document(
                    chap.title,
                    f'<section class="chapter-content" epub:type="bodymatter">\n{chap.body_xhtml}\n</section>',
                    lang=self.language,
                )
                (oebps / chap.filename).write_text(doc, encoding="utf-8")
                xhtml_docs[chap.filename] = doc
                prop_attr = f' properties="{" ".join(chap.properties)}"' if chap.properties else ""
                manifest_items.append(
                    f'<item id="{html.escape(chap.id)}" href="{html.escape(chap.filename)}" '
                    f'media-type="application/xhtml+xml"{prop_attr}/>'
                )
                spine_items.append(f'<itemref idref="{html.escape(chap.id)}"/>')

                if chap.toc_subitems:
                    sub_nav = "".join(
                        f'<li><a href="{html.escape(chap.filename)}#{html.escape(aid)}">{html.escape(label)}</a></li>'
                        for aid, label in chap.toc_subitems
                    )
                    nav_items.append(
                        f'<li><a href="{html.escape(chap.filename)}">{html.escape(chap.title)}</a>'
                        f"<ol>{sub_nav}</ol></li>"
                    )
                else:
                    nav_items.append(
                        f'<li><a href="{html.escape(chap.filename)}">{html.escape(chap.title)}</a></li>'
                    )

                chap_po = play_order
                play_order += 1
                sub_ncx: list[str] = []
                for aid, label in chap.toc_subitems:
                    sub_ncx.append(
                        f'        <navPoint id="np_{play_order}" playOrder="{play_order}">'
                        f"<navLabel><text>{html.escape(label)}</text></navLabel>"
                        f'<content src="{html.escape(chap.filename)}#{html.escape(aid)}"/></navPoint>'
                    )
                    play_order += 1
                nested = ("\n" + "\n".join(sub_ncx) + "\n    ") if sub_ncx else ""
                ncx_points.append(
                    f'    <navPoint id="np_{chap_po}" playOrder="{chap_po}">'
                    f"<navLabel><text>{html.escape(chap.title)}</text></navLabel>"
                    f'<content src="{html.escape(chap.filename)}"/>{nested}</navPoint>'
                )

            nav_xhtml = xhtml_document(
                "Sumário",
                '<nav epub:type="toc" id="toc">\n    <h1>Sumário</h1>\n    <ol>\n        '
                + "\n        ".join(nav_items)
                + "\n    </ol>\n</nav>",
                lang=self.language,
            )
            (oebps / "nav.xhtml").write_text(nav_xhtml, encoding="utf-8")
            xhtml_docs["nav.xhtml"] = nav_xhtml

            ncx_depth = 2 if any(c.toc_subitems for c in self.chapters) else 1
            toc_ncx = (
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">\n'
                "    <head>\n"
                f'        <meta name="dtb:uid" content="{html.escape(self.book_id)}"/>\n'
                f'        <meta name="dtb:depth" content="{ncx_depth}"/>\n'
                '        <meta name="dtb:totalPageCount" content="0"/>\n'
                '        <meta name="dtb:maxPageNumber" content="0"/>\n'
                "    </head>\n"
                f"    <docTitle><text>{html.escape(self.title)}</text></docTitle>\n"
                f"    <docAuthor><text>{html.escape(self.author)}</text></docAuthor>\n"
                "    <navMap>\n"
                + "\n".join(ncx_points)
                + "\n    </navMap>\n"
                "</ncx>\n"
            )
            (oebps / "toc.ncx").write_text(toc_ncx, encoding="utf-8")

            errors = [err for err in (validate_xhtml(c, n) for n, c in xhtml_docs.items()) if err]
            if errors:
                raise RuntimeError("Invalid XHTML generated for EPUB:\n  " + "\n  ".join(errors[:10]))

            leaks = report_leaks(
                {n: c for n, c in xhtml_docs.items() if n not in ("nav.xhtml", "cover.xhtml")}
            )

            modified = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            content_opf = (
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<package xmlns="http://www.idpf.org/2007/opf" unique-identifier="BookId" version="3.0" '
                f'xml:lang="{html.escape(self.language)}">\n'
                '    <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
                f'        <dc:identifier id="BookId">{html.escape(self.book_id)}</dc:identifier>\n'
                f"        <dc:title>{html.escape(self.title)}</dc:title>\n"
                f"        <dc:creator>{html.escape(self.author)}</dc:creator>\n"
                f"        <dc:language>{html.escape(self.language)}</dc:language>\n"
                f'        <meta property="dcterms:modified">{modified}</meta>\n'
                + (f"        {cover_meta}\n" if cover_meta else "")
                + "    </metadata>\n"
                "    <manifest>\n        "
                + "\n        ".join(manifest_items)
                + "\n    </manifest>\n"
                '    <spine toc="ncx">\n        '
                + "\n        ".join(spine_items)
                + "\n    </spine>\n"
                "</package>\n"
            )
            (oebps / "content.opf").write_text(content_opf, encoding="utf-8")

            write_epub_zip(staging, output_epub)
            # TemporaryDirectory cleans up staging automatically.
            _ = shutil  # keep explicit awareness of cleanup

        return {
            "output_epub": str(output_epub),
            "size_bytes": output_epub.stat().st_size,
            "chapters": len(self.chapters),
            "images": len(self.images) + (1 if self.cover else 0),
            "leaks": leaks,
        }
