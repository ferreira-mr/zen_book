"""Configuration, paths, slug validation, and Windows-safe deliverable naming."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

VALID_ENGINES = ("typst", "latex")
VALID_MODES = ("transcribe-image", "translate", "remaster")

_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_ILLEGAL_WIN_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED_WIN_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def find_project_root(start: Path | None = None) -> Path:
    """Locate the BookForge workspace root (overrideable via BOOKFORGE_ROOT)."""
    env_root = os.environ.get("BOOKFORGE_ROOT")
    if env_root:
        return Path(env_root).resolve()

    candidates: list[Path] = []
    if start is not None:
        candidates.append(Path(start).resolve())
    candidates.append(Path.cwd().resolve())
    candidates.append(Path(__file__).resolve().parent)

    for cand in candidates:
        for parent in (cand, *cand.parents):
            if (parent / "templates").is_dir() and (parent / "pyproject.toml").is_file():
                return parent
    return Path(__file__).resolve().parents[2]


def get_library_dir(root: Path | None = None) -> Path:
    return (Path(root).resolve() if root is not None else find_project_root()) / "library"


def get_templates_dir(root: Path | None = None) -> Path:
    return (Path(root).resolve() if root is not None else find_project_root()) / "templates"


def validate_slug(slug: str) -> str:
    """Ensure slug is lowercase kebab-case without path traversal characters."""
    cleaned = slug.strip()
    if not _SLUG_RE.match(cleaned):
        raise ValueError(
            f"Invalid book slug {slug!r}. Use lowercase letters, digits, and hyphens only (e.g. 'clean-code')."
        )
    return cleaned


def sanitize_filename(name: str, *, replacement: str = " - ") -> str:
    """Sanitize a filename stem or name so it is safe on Windows, macOS, and Linux."""
    s = name.replace(":", replacement)
    s = _ILLEGAL_WIN_CHARS_RE.sub(" ", s)
    s = re.sub(r"\s+", " ", s).strip()
    s = s.strip(" .")
    if not s:
        s = "untitled"
    stem = s.split(".", 1)[0].upper()
    if stem in _RESERVED_WIN_NAMES:
        s = f"_{s}"
    return s


def get_book_dir(slug: str, root: Path | None = None, *, must_exist: bool = True) -> Path:
    safe_slug = validate_slug(slug)
    book_dir = get_library_dir(root) / safe_slug
    if must_exist and not book_dir.is_dir():
        raise FileNotFoundError(f"Book '{safe_slug}' not found in {book_dir.parent}")
    return book_dir


@dataclass
class KindleConfig:
    category: str = ""
    asin: str = ""

    @classmethod
    def from_dict(cls, data: Any) -> KindleConfig:
        if not isinstance(data, dict):
            return cls()
        return cls(
            category=str(data.get("category") or "").strip(),
            asin=str(data.get("asin") or "").strip(),
        )

    def to_dict(self) -> dict[str, str]:
        return {"category": self.category, "asin": self.asin}


@dataclass
class BookConfig:
    slug: str
    title: str
    author: str = ""
    engine: str = "typst"
    mode: str = "transcribe-image"
    original_file: str = ""
    language: str = "pt-BR"
    source_language: str = "en"
    isbn: str = ""
    publisher: str = ""
    edition: str = ""
    kindle: KindleConfig = field(default_factory=KindleConfig)

    def validate(self) -> None:
        validate_slug(self.slug)
        if not self.title.strip():
            raise ValueError("BookConfig.title must not be empty.")
        if self.engine not in VALID_ENGINES:
            raise ValueError(f"Invalid engine {self.engine!r}. Expected one of {VALID_ENGINES}.")
        if self.mode not in VALID_MODES:
            raise ValueError(f"Invalid mode {self.mode!r}. Expected one of {VALID_MODES}.")

    @classmethod
    def from_dict(cls, data: dict[str, Any], *, fallback_slug: str = "") -> BookConfig:
        slug = str(data.get("slug") or fallback_slug).strip()
        engine = str(data.get("engine") or "typst").strip().lower()
        raw_mode = str(data.get("mode") or "").strip().lower()
        mode = raw_mode if raw_mode in VALID_MODES else ("transcribe-image" if engine == "typst" else "translate")
        cfg = cls(
            slug=slug,
            title=str(data.get("title") or slug.replace("-", " ").title()).strip(),
            author=str(data.get("author") or "").strip(),
            engine=engine,
            mode=mode,
            original_file=str(data.get("original_file") or "").strip(),
            language=str(data.get("language") or "pt-BR").strip(),
            source_language=str(data.get("source_language") or "en").strip(),
            isbn=str(data.get("isbn") or "").strip(),
            publisher=str(data.get("publisher") or "").strip(),
            edition=str(data.get("edition") or "").strip(),
            kindle=KindleConfig.from_dict(data.get("kindle")),
        )
        cfg.validate()
        return cfg

    def to_dict(self) -> dict[str, Any]:
        return {
            "slug": self.slug,
            "title": self.title,
            "author": self.author,
            "engine": self.engine,
            "mode": self.mode,
            "original_file": self.original_file,
            "language": self.language,
            "source_language": self.source_language,
            "isbn": self.isbn,
            "publisher": self.publisher,
            "edition": self.edition,
            "kindle": self.kindle.to_dict(),
        }


def load_book_config(book_dir: Path) -> BookConfig:
    cfg_file = Path(book_dir) / "book.yaml"
    if not cfg_file.is_file():
        raise FileNotFoundError(f"Missing book.yaml in {book_dir}")
    raw = yaml.safe_load(cfg_file.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"Invalid YAML structure in {cfg_file}")
    return BookConfig.from_dict(raw, fallback_slug=Path(book_dir).name)


def save_book_config(book_dir: Path, cfg: BookConfig) -> Path:
    cfg.validate()
    cfg_file = Path(book_dir) / "book.yaml"
    cfg_file.parent.mkdir(parents=True, exist_ok=True)
    text = yaml.safe_dump(cfg.to_dict(), allow_unicode=True, sort_keys=False)
    tmp = cfg_file.with_suffix(".yaml.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, cfg_file)
    return cfg_file


def deliverable_filename(cfg: BookConfig, target: str, ext: str) -> str:
    """Return canonical Windows-safe deliverable name: '{Title} ({Author}) - {Target}.{ext}'."""
    clean_title = sanitize_filename(cfg.title or cfg.slug)
    clean_author = sanitize_filename(cfg.author) if cfg.author.strip() else ""
    base = f"{clean_title} ({clean_author})" if clean_author else clean_title
    clean_ext = ext.lstrip(".").lower()
    return f"{base} - {target}.{clean_ext}"


def find_original_source(book_dir: Path, cfg: BookConfig | None = None) -> Path | None:
    """Locate the primary original source file (PDF or EPUB) inside original/."""
    orig_dir = Path(book_dir) / "original"
    if not orig_dir.is_dir():
        return None
    if cfg and cfg.original_file:
        explicit = orig_dir / cfg.original_file
        if explicit.is_file():
            return explicit
    for pattern in ("*.pdf", "*.epub"):
        matches = sorted(orig_dir.glob(pattern))
        if matches:
            return matches[0]
    return None
