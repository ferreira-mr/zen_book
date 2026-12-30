"""Cover extraction (PDF, AZW3, EPUB) and Kindle thumbnail injection."""

from __future__ import annotations

import contextlib
import hashlib
import io
import posixpath
import struct
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pymupdf
from PIL import Image

_OPF_NS = "{http://www.idpf.org/2007/opf}"
_CONTAINER_NS = "{urn:oasis:names:tc:opendocument:xmlns:container}"


def extract_azw3_identifiers(file_path: Path) -> set[str]:
    """Extract UUIDs and ASINs stored in an AZW3/MOBI EXTH header."""
    ids: set[str] = set()
    if not file_path.is_file() or file_path.suffix.lower() != ".azw3":
        return ids
    try:
        data = file_path.read_bytes()
        pos = data.find(b"EXTH")
        if pos == -1 or pos + 12 > len(data):
            return ids
        _length, count = struct.unpack(">II", data[pos + 4 : pos + 12])
        ptr = pos + 12
        for _ in range(count):
            if ptr + 8 > len(data):
                break
            rtype, rlen = struct.unpack(">II", data[ptr : ptr + 8])
            if rlen < 8 or ptr + rlen > len(data):
                break
            rdata = data[ptr + 8 : ptr + rlen]
            if rtype in (112, 113, 501, 504):
                text = rdata.decode("utf-8", errors="ignore").strip()
                if text:
                    ids.add(text)
                    if text.startswith("calibre:"):
                        ids.add(text.split(":", 1)[1])
            ptr += rlen
    except Exception:
        pass
    return ids


def extract_azw3_internal_cover(file_path: Path) -> Image.Image | None:
    """Extract the embedded cover image from an AZW3 file via EXTH record 201."""
    if not file_path.is_file() or file_path.suffix.lower() != ".azw3":
        return None
    try:
        data = file_path.read_bytes()
        if len(data) < 78:
            return None
        num_records = struct.unpack(">H", data[76:78])[0]
        if num_records < 2 or 78 + num_records * 8 > len(data):
            return None
        offsets = [struct.unpack(">I", data[78 + i * 8 : 82 + i * 8])[0] for i in range(num_records)]
        offsets.append(len(data))

        rec0 = data[offsets[0] : offsets[1]]
        exth_pos = rec0.find(b"EXTH")
        if exth_pos == -1 or exth_pos + 12 > len(rec0):
            return None
        _exth_len, exth_count = struct.unpack(">II", rec0[exth_pos + 4 : exth_pos + 12])
        ptr = exth_pos + 12
        cover_offset: int | None = None
        for _ in range(exth_count):
            if ptr + 8 > len(rec0):
                break
            rtype, rlen = struct.unpack(">II", rec0[ptr : ptr + 8])
            if rlen < 8 or ptr + rlen > len(rec0):
                break
            if rtype == 201 and rlen >= 12:
                cover_offset = struct.unpack(">I", rec0[ptr + 8 : ptr + 12])[0]
                break
            ptr += rlen

        if cover_offset is None:
            return None

        img_records = [
            data[offsets[i] : offsets[i + 1]]
            for i in range(1, num_records)
            if data[offsets[i] : offsets[i + 1]].startswith((b"\xff\xd8\xff", b"\x89PNG", b"GIF"))
        ]
        if cover_offset < len(img_records):
            with Image.open(io.BytesIO(img_records[cover_offset])) as img:
                return img.convert("RGB")
    except Exception:
        pass
    return None


def _extract_pdf_cover(pdf_path: Path, *, dpi: int = 180) -> Image.Image | None:
    try:
        with pymupdf.open(str(pdf_path)) as doc:
            if len(doc) == 0:
                return None
            pix = doc[0].get_pixmap(dpi=dpi, alpha=False)
            with Image.open(io.BytesIO(pix.tobytes("png"))) as img:
                return img.convert("RGB")
    except Exception:
        return None


def _extract_epub_cover(epub_path: Path) -> Image.Image | None:
    try:
        with zipfile.ZipFile(epub_path, "r") as zf:
            names = set(zf.namelist())
            # 1. Prefer explicit OPF cover-image item or <meta name="cover">
            if "META-INF/container.xml" in names:
                try:
                    c_root = ET.fromstring(zf.read("META-INF/container.xml"))
                    rf = c_root.find(f".//{_CONTAINER_NS}rootfile")
                    if rf is not None and "full-path" in rf.attrib:
                        opf_path = rf.attrib["full-path"]
                        opf_dir = posixpath.dirname(opf_path)
                        opf_root = ET.fromstring(zf.read(opf_path))
                        cover_meta = opf_root.find('.//{http://www.idpf.org/2007/opf}meta[@name="cover"]')
                        cover_id = cover_meta.attrib.get("content") if cover_meta is not None else None
                        for item in opf_root.findall(f".//{_OPF_NS}manifest/{_OPF_NS}item"):
                            props = item.attrib.get("properties", "")
                            if "cover-image" in props or (cover_id and item.attrib.get("id") == cover_id):
                                href = item.attrib.get("href", "")
                                full = posixpath.normpath(posixpath.join(opf_dir, href)) if opf_dir else href
                                if full in names:
                                    with Image.open(io.BytesIO(zf.read(full))) as img:
                                        return img.convert("RGB")
                except Exception:
                    pass

            # 2. Fallback: filename heuristic
            preferred: list[str] = []
            fallback: list[str] = []
            for name in sorted(names):
                low = name.lower()
                if not low.endswith((".jpg", ".jpeg", ".png")):
                    continue
                if any(k in low for k in ("cover", "capa", "front", "p0001")):
                    preferred.append(name)
                else:
                    fallback.append(name)

            for entry in (*preferred, *fallback[:5]):
                try:
                    with Image.open(io.BytesIO(zf.read(entry))) as img:
                        if img.width >= 200 and img.height >= 200:
                            return img.convert("RGB")
                except Exception:
                    continue
    except Exception:
        return None
    return None


def extract_cover_image(source_file: Path) -> Image.Image | None:
    """Extract a high-resolution RGB cover image from a PDF, EPUB, or AZW3 file."""
    source_file = Path(source_file)
    if not source_file.is_file():
        return None

    ext = source_file.suffix.lower()
    if ext == ".pdf":
        return _extract_pdf_cover(source_file)
    if ext == ".epub":
        return _extract_epub_cover(source_file)
    if ext == ".azw3":
        internal = extract_azw3_internal_cover(source_file)
        if internal is not None:
            return internal
        parent = source_file.parent
        book_dir = parent.parent if parent.name == "dist" else parent
        orig_dir = book_dir / "original"
        if orig_dir.is_dir():
            for pdf in sorted(orig_dir.glob("*.pdf")):
                cov = _extract_pdf_cover(pdf)
                if cov is not None:
                    return cov
        for sib in sorted(parent.glob("*.pdf")) + sorted(parent.glob("*.epub")):
            cov = extract_cover_image(sib)
            if cov is not None:
                return cov
        fig_dir = book_dir / "assets" / "figures"
        if fig_dir.is_dir():
            for pat in ("*cover*", "*capa*"):
                for img_path in sorted(fig_dir.glob(pat)):
                    if img_path.suffix.lower() in {".jpg", ".jpeg", ".png"}:
                        try:
                            with Image.open(img_path) as img:
                                return img.convert("RGB")
                        except Exception:
                            continue
    return None


def _find_sdr_hashes(kindle_drive: Path, stem: str) -> set[str]:
    hashes: set[str] = set()
    docs_dir = kindle_drive / "documents"
    if not docs_dir.is_dir():
        return hashes
    try:
        for sdr_dir in docs_dir.rglob(f"{stem}.sdr"):
            if sdr_dir.is_dir():
                for item in sdr_dir.glob(f"{stem}*"):
                    ext = item.suffix
                    rem = item.name[len(stem) : -len(ext) if ext else None]
                    if rem:
                        hashes.add(rem)
    except Exception:
        pass
    return hashes


def generate_and_inject_thumbnails(
    target_file: Path,
    cover_img: Image.Image,
    thumb_dirs: list[Path],
    *,
    asin: str = "",
    kindle_drive: Path | None = None,
) -> int:
    """Write Kindle thumbnail variants (330x470 and 1072x1448) into target directories."""
    img_thumb = cover_img.copy()
    img_thumb.thumbnail((330, 470), Image.Resampling.LANCZOS)

    img_full = cover_img.copy()
    img_full.thumbnail((1072, 1448), Image.Resampling.LANCZOS)

    ids: set[str] = set()
    if asin:
        ids.add(asin)
    ids.update(extract_azw3_identifiers(target_file))
    if kindle_drive is not None:
        ids.update(_find_sdr_hashes(kindle_drive, target_file.stem))

    raw = target_file.read_bytes() if target_file.is_file() else b""
    if raw:
        head = raw[: 1024 * 1024]
        for chunk in (head, raw):
            sha1 = hashlib.sha1(chunk).hexdigest()
            ids.add(sha1[:32])
            ids.add(sha1)
            ids.add(hashlib.md5(chunk).hexdigest())

    thumb_names = {
        f"thumbnail_{target_file.name}_portrait.jpg",
        f"thumbnail_{target_file.name}.jpg",
        f"thumbnail_{target_file.stem}_portrait.jpg",
        f"thumbnail_{target_file.stem}.jpg",
    }
    for ident in ids:
        clean = ident.replace(":", "_").replace("/", "_").replace("\\", "_")
        thumb_names.add(f"thumbnail_{clean}_EBOK_portrait.jpg")
        thumb_names.add(f"thumbnail_{clean}_PDOC_portrait.jpg")
        thumb_names.add(f"thumbnail_{clean}_portrait.jpg")
        thumb_names.add(f"thumbnail_{clean}.jpg")
        if "-" in clean:
            no_dash = clean.replace("-", "")
            thumb_names.add(f"thumbnail_{no_dash}_EBOK_portrait.jpg")
            thumb_names.add(f"thumbnail_{no_dash}_PDOC_portrait.jpg")

    written = 0
    for t_dir in thumb_dirs:
        t_dir.mkdir(parents=True, exist_ok=True)
        for name in sorted(thumb_names):
            dest = t_dir / name
            if dest.exists():
                with contextlib.suppress(OSError):
                    dest.chmod(0o666)
            img_thumb.save(str(dest), "JPEG", quality=90)
            written += 1

        if any(k in t_dir.name.lower() for k in ("bookcovers", "cover-bug")):
            hd_names = {f"{target_file.stem}.jpg"}
            for ident in ids:
                clean = ident.replace(":", "_").replace("/", "_").replace("\\", "_")
                hd_names.add(f"{clean}.jpg")
            for hd in sorted(hd_names):
                dest = t_dir / hd
                if dest.exists():
                    with contextlib.suppress(OSError):
                        dest.chmod(0o666)
                img_full.save(str(dest), "JPEG", quality=92)
    return written
