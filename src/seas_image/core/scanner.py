"""Expand dropped files and folders into sorted, de-duplicated path lists.

Every tool shares this: users drop a mix of files and folders, and each tool
only cares about the extensions it understands. Nothing here touches the
filesystem beyond ``stat``/``glob`` - writing is the tools' business.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from seas_image.core.config import IMAGE_EXTENSIONS, PDF_EXTENSIONS


def _flatten(paths: Iterable[Path]) -> list[Path]:
    """Expand folders (recursively) into files, de-duplicate case-insensitively.

    Paths that do not exist are dropped silently - a stale drag-and-drop
    entry should never fail a run.
    """
    seen: set[str] = set()
    out: list[Path] = []
    for raw in paths:
        p = Path(raw)
        if p.is_dir():
            candidates = sorted(
                (c for c in p.rglob("*") if c.is_file()),
                key=lambda c: str(c).lower(),
            )
        elif p.is_file():
            candidates = [p]
        else:
            candidates = []
        for c in candidates:
            key = str(c.resolve()).lower()
            if key not in seen:
                seen.add(key)
                out.append(c)
    return out


def _filter(paths: Iterable[Path], extensions: frozenset[str]) -> list[Path]:
    return [p for p in paths if p.suffix.lower() in extensions]


def collect_images(paths: Iterable[Path]) -> list[Path]:
    """All image files among ``paths`` (folders expanded recursively)."""
    return _filter(_flatten(paths), IMAGE_EXTENSIONS)


def collect_pdfs(paths: Iterable[Path]) -> list[Path]:
    """All PDF files among ``paths`` (folders expanded recursively)."""
    return _filter(_flatten(paths), PDF_EXTENSIONS)


def split_by_kind(paths: Iterable[Path]) -> tuple[list[Path], list[Path], list[Path]]:
    """Split into ``(images, pdfs, unsupported)``.

    The unsupported list is what lets tools report ``skipped`` with a reason
    instead of failing silently on, say, a dropped ``.mp4``.
    """
    flat = _flatten(paths)
    images = _filter(flat, IMAGE_EXTENSIONS)
    pdfs = _filter(flat, PDF_EXTENSIONS)
    known = set(images) | set(pdfs)
    unsupported = [p for p in flat if p not in known]
    return images, pdfs, unsupported
