"""Locate and probe a Ghostscript executable.

The compress tool needs ``gswin64c`` (or ``gs``). Rather than bundling
Ghostscript - which is AGPL - the app looks for an existing installation in
the same spirit as ``core/fpcalc.py`` in seas-audio-tools:

1. the path saved in settings (``Settings.ghostscript_path``)
2. ``PATH``
3. well-known install locations on Windows

``probe()`` also runs ``--version`` once so a wrong path is caught up front
instead of deep inside a compression run.
"""

from __future__ import annotations

import glob
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

_EXECUTABLES = ("gswin64c", "gswin32c", "gs")

_WELL_KNOWN_GLOBS = (
    r"C:\Program Files\gs\gs*\bin\gswin64c.exe",
    r"C:\Program Files (x86)\gs\gs*\bin\gswin32c.exe",
    r"C:\Program Files (x86)\gs\gs*\bin\gswin64c.exe",
    r"D:\Program Files\gs\gs*\bin\gswin64c.exe",
    r"D:\ghostscript\gs*\bin\gswin64c.exe",
    r"E:\ghostscript\gs*\bin\gswin64c.exe",
)


class GhostscriptNotFoundError(RuntimeError):
    """Raised when no usable Ghostscript executable can be found."""


@dataclass(frozen=True)
class Ghostscript:
    """A verified Ghostscript command."""

    exe: Path
    version: str = ""

    def run(self, args: list[str]) -> None:
        """Run Ghostscript with ``args``; raise on a non-zero exit."""
        cmd = [str(self.exe), *args]
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
        if proc.returncode != 0:
            tail = proc.stdout.decode("utf-8", "replace").strip().splitlines()
            detail = tail[-1] if tail else f"exit code {proc.returncode}"
            raise RuntimeError(f"Ghostscript failed: {detail}")


def _version(exe: Path) -> str:
    try:
        proc = subprocess.run(
            [str(exe), "--version"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
        out = proc.stdout.decode("utf-8", "replace").strip()
        return out.splitlines()[0].strip() if out else ""
    except OSError:
        return ""


def _from_well_known() -> Path | None:
    for pattern in _WELL_KNOWN_GLOBS:
        for hit in sorted(glob.glob(pattern), reverse=True):
            return Path(hit)
    return None


def find(saved_path: str = "") -> Path:
    """Best-effort locate a Ghostscript executable.

    Order: explicit saved path -> PATH -> well-known install locations.
    Raises :class:`GhostscriptNotFoundError` when nothing works.
    """
    if saved_path:
        candidate = Path(saved_path)
        if candidate.is_file():
            return candidate
        found = shutil.which(saved_path)
        if found:
            return Path(found)

    for name in _EXECUTABLES:
        found = shutil.which(name)
        if found:
            return Path(found)

    from_well_known = _from_well_known()
    if from_well_known:
        return from_well_known

    raise GhostscriptNotFoundError(
        "Ghostscript not found. Install it from https://ghostscript.com or set "
        "its location in Settings (PDF compression needs gswin64c.exe)."
    )


def probe(saved_path: str = "") -> Ghostscript:
    """Find Ghostscript and verify it runs, returning its version."""
    exe = find(saved_path)
    return Ghostscript(exe=exe, version=_version(exe))


def friendly_status(saved_path: str = "") -> str:
    """One-line status for the GUI/CLI: version found or the reason it isn't."""
    try:
        gs = probe(saved_path)
    except GhostscriptNotFoundError as exc:
        return f"not found - {exc}"
    return f"{gs.version} at {gs.exe}"
