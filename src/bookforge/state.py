"""Atomic state, manifest, glossary, and PROGRESS.md management."""

from __future__ import annotations

import errno
import json
import os
import re
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from bookforge.config import BookConfig

UnitStatus = Literal["pending", "in_progress", "completed", "verified", "skipped", "failed"]
UnitType = Literal["page", "chapter"]

DONE_STATUSES = frozenset({"completed", "verified"})
TERMINAL_STATUSES = frozenset({"completed", "verified", "skipped"})
VALID_UNIT_STATUSES = frozenset({"pending", "in_progress", "completed", "verified", "skipped", "failed"})


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{time.monotonic_ns()}.tmp")
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, path)


@contextmanager
def file_lock(lock_path: Path, *, timeout: float = 15.0, stale_after: float = 120.0) -> Iterator[None]:
    """Cross-platform exclusive file lock using atomic O_CREAT | O_EXCL."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout
    fd: int | None = None
    while fd is None:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_RDWR)
            os.write(fd, f"{os.getpid()} {utc_now_iso()}\n".encode("ascii"))
        except OSError as exc:
            if exc.errno not in (errno.EEXIST, errno.EACCES):
                raise
            try:
                age = time.time() - lock_path.stat().st_mtime
                if age > stale_after:
                    lock_path.unlink(missing_ok=True)
                    continue
            except FileNotFoundError:
                continue
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Could not acquire lock {lock_path} within {timeout}s") from exc
            time.sleep(0.05)
    try:
        yield
    finally:
        if fd is not None:
            os.close(fd)
        lock_path.unlink(missing_ok=True)


@dataclass
class UnitRecord:
    id: str
    index: int
    source_file: str
    book_page: int | None = None
    title: str = ""
    status: UnitStatus = "pending"
    worker: str | None = None
    updated_at: str = ""
    note: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> UnitRecord:
        raw_status = str(data.get("status") or "pending").strip().lower()
        status: UnitStatus = raw_status if raw_status in VALID_UNIT_STATUSES else "pending"  # type: ignore[assignment]
        bp = data.get("book_page")
        return cls(
            id=str(data["id"]),
            index=int(data.get("index") or 0),
            source_file=str(data.get("source_file") or ""),
            book_page=int(bp) if bp is not None else None,
            title=str(data.get("title") or ""),
            status=status,
            worker=str(data["worker"]) if data.get("worker") else None,
            updated_at=str(data.get("updated_at") or ""),
            note=str(data.get("note") or ""),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "index": self.index,
            "book_page": self.book_page,
            "title": self.title,
            "source_file": self.source_file,
            "status": self.status,
            "worker": self.worker,
            "updated_at": self.updated_at,
            "note": self.note,
        }


@dataclass
class BookManifest:
    schema_version: int = 2
    unit_type: UnitType = "page"
    page_offset: int = 0
    units: list[UnitRecord] = field(default_factory=list)

    def stats(self) -> dict[str, Any]:
        counts: dict[str, int] = {s: 0 for s in sorted(VALID_UNIT_STATUSES)}
        for unit in self.units:
            counts[unit.status] = counts.get(unit.status, 0) + 1
        active_total = len(self.units) - counts["skipped"]
        done = counts["completed"] + counts["verified"]
        pct = round((done / active_total) * 100.0, 1) if active_total > 0 else 0.0
        return {
            "total": len(self.units),
            "active_total": active_total,
            "completed": done,
            "pending": counts["pending"],
            "in_progress": counts["in_progress"],
            "verified": counts["verified"],
            "skipped": counts["skipped"],
            "failed": counts["failed"],
            "percent": pct,
        }

    def get_unit(self, unit_id: str) -> UnitRecord | None:
        for u in self.units:
            if u.id == unit_id:
                return u
        return None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BookManifest:
        raw_ut = str(data.get("unit_type") or "page").strip().lower()
        unit_type: UnitType = "chapter" if raw_ut == "chapter" else "page"
        units_raw = data.get("units") or []
        units = [UnitRecord.from_dict(u) for u in units_raw if isinstance(u, dict) and u.get("id")]
        return cls(
            schema_version=int(data.get("schema_version") or 2),
            unit_type=unit_type,
            page_offset=int(data.get("page_offset") or 0),
            units=units,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "unit_type": self.unit_type,
            "page_offset": self.page_offset,
            "units": [u.to_dict() for u in self.units],
        }


def _manifest_path(book_dir: Path) -> Path:
    return Path(book_dir) / "state" / "manifest.json"


def _manifest_lock_path(book_dir: Path) -> Path:
    return Path(book_dir) / "state" / ".manifest.lock"


def load_manifest(book_dir: Path) -> BookManifest:
    path = _manifest_path(book_dir)
    if not path.is_file():
        return BookManifest()
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Invalid manifest JSON in {path}")
    return BookManifest.from_dict(data)


def save_manifest(book_dir: Path, manifest: BookManifest) -> Path:
    path = _manifest_path(book_dir)
    _atomic_write_text(path, json.dumps(manifest.to_dict(), indent=2, ensure_ascii=False) + "\n")
    return path


def mutate_manifest(book_dir: Path, fn: Callable[[BookManifest], Any]) -> Any:
    """Thread/process-safe read-modify-write on state/manifest.json."""
    with file_lock(_manifest_lock_path(book_dir)):
        manifest = load_manifest(book_dir)
        result = fn(manifest)
        save_manifest(book_dir, manifest)
        return result


@dataclass
class Glossary:
    project: str
    source_language: str = "en"
    target_language: str = "pt-BR"
    terms: dict[str, str] = field(default_factory=dict)
    style_decisions: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any], *, fallback_project: str = "") -> Glossary:
        raw_terms = data.get("terms") or {}
        terms = {str(k): str(v) for k, v in raw_terms.items()} if isinstance(raw_terms, dict) else {}
        raw_style = data.get("style_decisions") or {}
        style = {str(k): str(v) for k, v in raw_style.items()} if isinstance(raw_style, dict) else {}
        return cls(
            project=str(data.get("project") or fallback_project),
            source_language=str(data.get("source_language") or "en"),
            target_language=str(data.get("target_language") or "pt-BR"),
            terms=terms,
            style_decisions=style,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "project": self.project,
            "source_language": self.source_language,
            "target_language": self.target_language,
            "terms": dict(sorted(self.terms.items(), key=lambda kv: kv[0].lower())),
            "style_decisions": self.style_decisions,
        }


def _glossary_path(book_dir: Path) -> Path:
    return Path(book_dir) / "state" / "glossary.json"


def _glossary_lock_path(book_dir: Path) -> Path:
    return Path(book_dir) / "state" / ".glossary.lock"


def load_glossary(book_dir: Path) -> Glossary:
    path = _glossary_path(book_dir)
    if not path.is_file():
        return Glossary(project=Path(book_dir).name)
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Invalid glossary JSON in {path}")
    return Glossary.from_dict(data, fallback_project=Path(book_dir).name)


def save_glossary(book_dir: Path, glossary: Glossary) -> Path:
    path = _glossary_path(book_dir)
    _atomic_write_text(path, json.dumps(glossary.to_dict(), indent=2, ensure_ascii=False) + "\n")
    return path


def set_glossary_term(book_dir: Path, source_term: str, target_term: str) -> Glossary:
    src = source_term.strip()
    dst = target_term.strip()
    if not src or not dst:
        raise ValueError("Both source and target glossary terms must be non-empty.")
    with file_lock(_glossary_lock_path(book_dir)):
        glossary = load_glossary(book_dir)
        glossary.terms[src] = dst
        save_glossary(book_dir, glossary)
        return glossary


def match_glossary_terms(glossary: Glossary, text: str) -> dict[str, str]:
    """Return only glossary entries whose source term appears in `text` (case-insensitive boundary match)."""
    if not text or not glossary.terms:
        return {}
    matched: dict[str, str] = {}
    for src, dst in glossary.terms.items():
        pattern = re.compile(rf"(?<!\w){re.escape(src)}(?!\w)", re.IGNORECASE)
        if pattern.search(text):
            matched[src] = dst
    return matched


def update_progress_md(book_dir: Path, cfg: BookConfig, manifest: BookManifest | None = None) -> Path:
    """Regenerate state/PROGRESS.md from BookConfig, BookManifest, and dist/."""
    book_dir = Path(book_dir)
    mf = manifest if manifest is not None else load_manifest(book_dir)
    st = mf.stats()

    lines = [
        f"# Progresso Editorial: *{cfg.title}*",
        f"- **Slug**: `{cfg.slug}`",
        f"- **Autor**: {cfg.author or 'Não informado'}",
        f"- **Motor**: `{cfg.engine}` | **Modo**: `{cfg.mode}`",
        f"- **Unidades ({mf.unit_type})**: {st['completed']}/{st['active_total']} concluídas ({st['percent']:.1f}%)",
        f"- **Fila**: {st['pending']} pendentes | {st['in_progress']} em andamento | {st['failed']} com falha | {st['skipped']} ignoradas",
        "",
        "## Entregáveis em `dist/`:",
    ]

    dist_dir = book_dir / "dist"
    found_files: list[Path] = []
    if dist_dir.is_dir():
        found_files = [
            f
            for f in sorted(dist_dir.iterdir())
            if f.is_file() and f.suffix.lower() in {".pdf", ".epub", ".azw3"}
        ]
    if found_files:
        for f in found_files:
            sz_mb = f.stat().st_size / (1024 * 1024)
            lines.append(f"- `dist/{f.name}` ({sz_mb:.2f} MB)")
    else:
        lines.append("- *(Nenhum entregável compilado ainda)*")

    prog_path = book_dir / "state" / "PROGRESS.md"
    _atomic_write_text(prog_path, "\n".join(lines) + "\n")
    return prog_path
