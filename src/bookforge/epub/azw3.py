"""Portable Calibre EPUB -> AZW3 (KF8) converter without mutating the source EPUB."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from bookforge.epub.reflow_sanitizer import sanitize_reflow_epub


def find_ebook_convert() -> Path | None:
    """Locate Calibre's `ebook-convert` binary across platforms."""
    env_bin = os.environ.get("CALIBRE_EBOOK_CONVERT")
    if env_bin and Path(env_bin).is_file():
        return Path(env_bin).resolve()

    which_cmd = shutil.which("ebook-convert") or shutil.which("ebook-convert.exe")
    if which_cmd:
        return Path(which_cmd).resolve()

    if os.name == "nt":
        candidates = [
            Path(r"C:\Program Files\Calibre2\ebook-convert.exe"),
            Path(r"C:\Program Files (x86)\Calibre2\ebook-convert.exe"),
        ]
        for env_key in ("LOCALAPPDATA", "ProgramFiles"):
            val = os.environ.get(env_key)
            if val:
                candidates.append(Path(val) / ("Programs/Calibre2/ebook-convert.exe" if env_key == "LOCALAPPDATA" else "Calibre2/ebook-convert.exe"))
        for cand in candidates:
            if cand.is_file():
                return cand.resolve()
    else:
        for cand in (
            Path("/Applications/calibre.app/Contents/MacOS/ebook-convert"),
            Path("/usr/bin/ebook-convert"),
            Path("/usr/local/bin/ebook-convert"),
            Path.home() / ".local" / "bin" / "ebook-convert",
        ):
            if cand.is_file():
                return cand.resolve()
    return None


def _find_cover_candidate(epub_path: Path) -> Path | None:
    book_dir = epub_path.parent.parent if epub_path.parent.name == "dist" else epub_path.parent
    fig_dir = book_dir / "assets" / "figures"
    for name in ("capa.jpg", "cover.jpg", "capa.jpeg", "cover.jpeg", "capa.png", "cover.png"):
        cand = fig_dir / name
        if cand.is_file():
            return cand
    return None


def convert_epub_to_azw3(
    epub_path: Path,
    azw3_path: Path | None = None,
    *,
    title: str | None = None,
    author: str | None = None,
    cover_path: Path | None = None,
    no_inline_toc: bool = True,
    output_profile: str = "kindle_pw3",
    sanitize_reflow: bool = False,
) -> tuple[bool, Path | None, str]:
    """Convert an EPUB file into AZW3 (KF8) without mutating the original EPUB."""
    epub_path = Path(epub_path).resolve()
    if not epub_path.is_file():
        return False, None, f"EPUB file not found: {epub_path}"

    converter_bin = find_ebook_convert()
    if converter_bin is None:
        return (
            False,
            None,
            "Calibre ('ebook-convert') not found. Install Calibre or set CALIBRE_EBOOK_CONVERT.",
        )

    target_azw3 = Path(azw3_path).resolve() if azw3_path is not None else epub_path.with_suffix(".azw3")
    target_azw3.parent.mkdir(parents=True, exist_ok=True)
    effective_cover = Path(cover_path) if cover_path else _find_cover_candidate(epub_path)

    with tempfile.TemporaryDirectory(prefix="bf_azw3_") as tmp:
        source_epub = epub_path
        if sanitize_reflow:
            sanitized_copy = Path(tmp) / epub_path.name
            ok_san, _ = sanitize_reflow_epub(epub_path, sanitized_copy)
            if ok_san and sanitized_copy.is_file():
                source_epub = sanitized_copy

        cmd = [
            str(converter_bin),
            str(source_epub),
            str(target_azw3),
            f"--output-profile={output_profile}",
        ]
        if no_inline_toc:
            cmd.append("--no-inline-toc")
        if title:
            cmd.extend(["--title", title])
        if author:
            cmd.extend(["--authors", author])
        if effective_cover and effective_cover.is_file():
            cmd.extend(["--cover", str(effective_cover)])

        try:
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
        except OSError as exc:
            return False, None, f"Failed to execute Calibre: {exc}"

    if res.returncode == 0 and target_azw3.is_file() and target_azw3.stat().st_size > 0:
        return True, target_azw3, "AZW3 conversion succeeded."
    err = res.stderr.strip() or res.stdout.strip() or f"Exit code {res.returncode}"
    return False, None, f"AZW3 conversion failed: {err}"
