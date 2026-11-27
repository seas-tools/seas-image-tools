"""Compress images and PDFs to a KB target, spending as little quality as needed.

Two strategies, both ladder searches that keep the *first* result that fits -
which by construction is the highest-quality one:

* **Images** (Pillow): walk quality downward at full size, then step the scale
  down and repeat. PNG gets palette-quantization steps before scaling, since
  PNG is lossless and a quality knob alone never helps it.
* **PDFs** (Ghostscript ``pdfwrite``): walk image resolution (dpi) downward,
  recompressing embedded JPEGs at rising QFactor. Higher dpi always wins over
  higher QFactor, and the text layer is preserved throughout
  (``-dPassThroughJPEGImages=false`` forces a real re-encode rather than
  passing the original JPEG streams through unchanged).

Budget mode applies one uniform "effort level" to every file so that the *sum*
of the outputs fits the target - what upload forms that cap a whole attachment
set want. Levels are tuned so image and PDF quality degrade in lockstep.

Originals are never modified: every result is a new file, and a file already
under the target is reported ``clean`` and left untouched.
"""

from __future__ import annotations

import io
import os
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from seas_image.core.gs import Ghostscript, GhostscriptNotFoundError, probe
from seas_image.core.scanner import split_by_kind

STATUS_DONE = "done"
STATUS_CLEAN = "clean"  # already under target - untouched
STATUS_OVER = "over-target"  # best effort still above target
STATUS_ERROR = "error"
STATUS_SKIPPED = "skipped"

ProgressCallback = Callable[[int, int, str], None]

# Scale steps for raster images, from untouched down.
SCALE_STEPS: tuple[float, ...] = (1.0, 0.9, 0.8, 0.7, 0.6, 0.5, 0.4, 0.35)

# JPEG/WebP quality steps at each scale - first fit wins, so these run from
# high to low.
QUALITY_STEPS: tuple[int, ...] = (92, 85, 78, 70, 62, 54, 46, 38)

# PNG palette sizes tried at each scale (0 = keep full colour).
PNG_PALETTE_STEPS: tuple[int, ...] = (0, 256, 128, 64)

# PDF ladders: dpi dominates quality, QFactor is fine adjustment within a
# resolution level. In Ghostscript's DCT encoder, higher QFactor = smaller.
PDF_DPI_STEPS: tuple[int, ...] = (300, 200, 150, 120, 100, 88, 78, 66, 56)
PDF_QFACTOR_STEPS: tuple[float, ...] = (0.30, 0.40, 0.50, 0.60, 0.70, 0.80, 0.90, 0.95)

# Uniform effort levels for budget mode: gentler to harsher. Each level gives
# (image_scale, image_quality) and (pdf_dpi, pdf_qfactor) that degrade in
# comparable steps, so a mixed image+PDF set stays visually consistent.
EFFORT_LEVELS: tuple[tuple[float, int, int, float], ...] = (
    (1.00, 92, 300, 0.30),
    (1.00, 78, 200, 0.30),
    (0.90, 85, 150, 0.30),
    (0.90, 70, 120, 0.40),
    (0.80, 78, 100, 0.50),
    (0.80, 62, 96, 0.60),
    (0.70, 70, 88, 0.65),
    (0.70, 54, 78, 0.70),
    (0.60, 62, 72, 0.80),
    (0.60, 46, 66, 0.85),
    (0.50, 54, 56, 0.90),
    (0.40, 46, 48, 0.95),
)


@dataclass(frozen=True)
class CompressResult:
    path: Path
    output: Path | None
    status: str
    message: str = ""
    before_bytes: int = 0
    after_bytes: int = 0
    note: str = ""

    @property
    def ok(self) -> bool:
        return self.status in (STATUS_DONE, STATUS_CLEAN)


# ---------------------------------------------------------------------------
# naming / output helpers
# ---------------------------------------------------------------------------

def _tagged_name(path: Path, tag: str) -> Path:
    """``doc.pdf`` with tag ``1000kb`` -> ``doc (1000kb).pdf`` beside the original.

    The ``(tag)`` form matches Windows' own "copy" naming and keeps compressed
    twins next to their originals, ready for side-by-side use.
    """
    return path.with_name(f"{path.stem} ({tag}){path.suffix}")


def _unique(path: Path) -> Path:
    """Never overwrite: append `` (2)``, ``(3)``... until the name is free."""
    if not path.exists():
        return path
    stem, suffix = path.stem, path.suffix
    n = 2
    while True:
        candidate = path.with_name(f"{stem} ({n}){suffix}")
        if not candidate.exists():
            return candidate
        n += 1


def _fmt_of(path: Path) -> str:
    ext = path.suffix.lower().lstrip(".")
    return {"jpg": "JPEG", "jpeg": "JPEG", "jpe": "JPEG"}.get(ext, ext.upper())


# ---------------------------------------------------------------------------
# raster images
# ---------------------------------------------------------------------------

def _encode(
    image: Image.Image,
    fmt: str,
    quality: int | None,
    palette: int,
) -> bytes:
    """Encode ``image`` to ``fmt`` bytes with the given knobs."""
    buffer = io.BytesIO()
    working = image
    if fmt == "JPEG":
        if working.mode != "RGB":
            working = working.convert("RGB")
        working.save(buffer, format=fmt, quality=quality if quality is not None else 85,
                     optimize=True)
    elif fmt == "WEBP":
        working.save(buffer, format=fmt, quality=quality if quality is not None else 85,
                     method=6)
    elif fmt == "PNG":
        if palette:
            quantized = working.convert("RGB").quantize(colors=palette)
            quantized.save(buffer, format=fmt, optimize=True)
        else:
            working.save(buffer, format=fmt, optimize=True)
    else:  # pragma: no cover - guarded by callers
        working.save(buffer, format=fmt)
    return buffer.getvalue()


def _scaled(image: Image.Image, scale: float) -> Image.Image:
    if scale >= 1.0:
        return image
    size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    return image.resize(size, Image.LANCZOS)


def compress_image_file(path: Path, target_bytes: int) -> CompressResult:
    """Compress one raster image to ``target_bytes``, same format out."""
    before = path.stat().st_size
    fmt = _fmt_of(path)
    if fmt not in ("JPEG", "PNG", "WEBP", "BMP", "TIFF"):
        return CompressResult(path, None, STATUS_SKIPPED,
                              f"unsupported image format .{path.suffix.lower()}")

    try:
        with Image.open(path) as source:
            source.load()
            image = source.copy()
    except OSError as exc:
        return CompressResult(path, None, STATUS_ERROR, f"unreadable: {exc}")

    tag = f"{max(1, target_bytes // 1024)}kb"
    best: tuple[int, bytes, str] | None = None  # (bytes, data, note)
    for scale in SCALE_STEPS:
        scaled = _scaled(image, scale)
        palettes = PNG_PALETTE_STEPS if fmt == "PNG" else (0,)
        qualities = QUALITY_STEPS if fmt in ("JPEG", "WEBP") else (None,)
        for palette in palettes:
            for quality in qualities:
                data = _encode(scaled, fmt, quality, palette)
                note_parts = []
                if scale < 1.0:
                    note_parts.append(f"scaled to {int(scale * 100)}%")
                if palette:
                    note_parts.append(f"{palette}-colour palette")
                if quality is not None:
                    note_parts.append(f"quality {quality}")
                note = ", ".join(note_parts) or "re-encoded"
                if len(data) <= target_bytes:
                    out = _unique(_tagged_name(path, tag))
                    out.write_bytes(data)
                    return CompressResult(path, out, STATUS_DONE,
                                          before_bytes=before,
                                          after_bytes=len(data), note=note)
                if best is None or len(data) < best[0]:
                    best = (len(data), data, note)

    # Nothing fit: write the smallest attempt anyway, flagged over-target.
    size, data, note = best  # type: ignore[misc]
    out = _unique(_tagged_name(path, tag))
    out.write_bytes(data)
    return CompressResult(path, out, STATUS_OVER,
                          before_bytes=before, after_bytes=size,
                          note=f"best effort ({note}); still above target")


# ---------------------------------------------------------------------------
# PDFs (Ghostscript)
# ---------------------------------------------------------------------------

def gs_compress_pdf(
    gs: Ghostscript,
    source: Path,
    dest: Path,
    dpi: int,
    qfactor: float,
) -> None:
    """Rewrite ``source`` with images downsampled to ``dpi`` at ``qfactor``."""
    args = [
        "-sDEVICE=pdfwrite",
        f"-sOutputFile={dest}",
        "-dNOPAUSE", "-dBATCH", "-dSAFER",
        "-dPassThroughJPEGImages=false",
        "-dDownsampleColorImages=true", f"-dColorImageResolution={dpi}",
        "-dColorImageDownsampleThreshold=1.0", "-dColorImageDownsampleType=/Bicubic",
        "-dDownsampleGrayImages=true", f"-dGrayImageResolution={dpi}",
        "-dGrayImageDownsampleThreshold=1.0", "-dGrayImageDownsampleType=/Bicubic",
        "-dDownsampleMonoImages=true", f"-dMonoImageResolution={min(600, dpi * 2)}",
        "-dAutoFilterColorImages=false", "-dColorImageFilter=/DCTEncode",
        "-dAutoFilterGrayImages=false", "-dGrayImageFilter=/DCTEncode",
        "-c",
        f"<</ColorImageDict<</QFactor {qfactor}>>/GrayImageDict<</QFactor {qfactor}>>>> setdistillerparams",
        "-f", str(source),
    ]
    gs.run(args)


def compress_pdf_file(
    path: Path,
    target_bytes: int,
    gs: Ghostscript | None = None,
    gs_saved_path: str = "",
) -> CompressResult:
    """Compress one PDF under ``target_bytes`` via the dpi x QFactor ladder."""
    if gs is None:
        try:
            gs = probe(gs_saved_path)
        except GhostscriptNotFoundError as exc:
            return CompressResult(path, None, STATUS_SKIPPED, str(exc))

    before = path.stat().st_size
    if before <= target_bytes:
        return CompressResult(path, None, STATUS_CLEAN,
                              before_bytes=before, after_bytes=before,
                              note="already under target")

    tmp = path.parent / f".seas-candidate-{path.stem}-{os.getpid()}.pdf"
    tag = f"{max(1, target_bytes // 1024)}kb"
    best: tuple[int, int, float] | None = None  # (bytes, dpi, qfactor)
    try:
        for dpi in PDF_DPI_STEPS:
            for q in PDF_QFACTOR_STEPS:
                try:
                    gs_compress_pdf(gs, path, tmp, dpi, q)
                except RuntimeError as exc:
                    return CompressResult(path, None, STATUS_ERROR, str(exc))
                size = tmp.stat().st_size
                if size <= target_bytes:
                    out = _unique(_tagged_name(path, tag))
                    tmp.replace(out)
                    return CompressResult(path, out, STATUS_DONE,
                                          before_bytes=before, after_bytes=size,
                                          note=f"{dpi} dpi, QFactor {q}")
                if best is None or size < best[0]:
                    best = (size, dpi, q)
        # Nothing fit - keep the smallest attempt, flagged over-target.
        size, dpi, q = best  # type: ignore[misc]
        out = _unique(_tagged_name(path, tag))
        tmp.replace(out)
        return CompressResult(path, out, STATUS_OVER,
                              before_bytes=before, after_bytes=size,
                              note=f"best effort ({dpi} dpi, QFactor {q}); "
                                   f"still above target")
    finally:
        tmp.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# budget mode (one uniform effort level, sum of outputs under the target)
# ---------------------------------------------------------------------------

def _budget_settings(level: int) -> tuple[float, int, int, float]:
    return EFFORT_LEVELS[min(level, len(EFFORT_LEVELS) - 1)]


def _compress_budget(
    files: list[Path],
    target_bytes: int,
    gs: Ghostscript | None,
    gs_error: str,
    progress: ProgressCallback | None,
    log: Callable[[str], None] | None,
) -> list[CompressResult]:
    """One uniform effort level for all files so the *sum* fits ``target_bytes``."""
    images = [p for p in files if p.suffix.lower() != ".pdf"]
    pdfs = [p for p in files if p.suffix.lower() == ".pdf"]
    results: list[CompressResult] = []

    pdf_failed: dict[Path, str] = {}
    if pdfs and gs is None:
        for p in pdfs:
            pdf_failed[p] = gs_error
        pdfs = []
    if not files:
        return results

    total_before = sum(p.stat().st_size for p in files)
    if log:
        log(f"budget: {len(files)} file(s), {total_before // 1024} KB total, "
            f"target {target_bytes // 1024} KB")

    tag = f"{max(1, target_bytes // 1024)}kb"
    # Pre-open images once; encodings then never re-read the disk.
    opened: dict[Path, Image.Image] = {}
    try:
        for p in images:
            with Image.open(p) as source:
                source.load()
                opened[p] = source.copy()

        candidates: dict[Path, tuple[bytes | Path, str]] = {}
        chosen_level: int | None = None

        for level in range(len(EFFORT_LEVELS)):
            scale, quality, dpi, q = _budget_settings(level)
            total = 0
            candidates = {}
            fits = True
            for p in images:
                data = _encode(_scaled(opened[p], scale), _fmt_of(p), quality, 0)
                candidates[p] = (data, f"{int(scale * 100)}%, quality {quality}")
                total += len(data)
                if total > target_bytes:
                    fits = False
                    break
            if fits:
                for p in pdfs:
                    tmp = p.parent / f".seas-budget-{p.stem}-{os.getpid()}.pdf"
                    try:
                        gs_compress_pdf(gs, p, tmp, dpi, q)  # type: ignore[arg-type]
                        size = tmp.stat().st_size
                        candidates[p] = (tmp, f"{dpi} dpi, QFactor {q}")
                        total += size
                    except RuntimeError as exc:
                        pdf_failed[p] = str(exc)
                    finally:
                        # keep the file only if it is the chosen candidate;
                        # budget re-runs earlier levels, so delete until chosen
                        if p not in candidates:
                            tmp.unlink(missing_ok=True)
                    if p in candidates and total > target_bytes:
                        fits = False
                        break
            if fits and total <= target_bytes:
                chosen_level = level
                break
            # discard losing candidates (temp pdfs already removed above)
            for p, (cand, _n) in list(candidates.items()):
                if isinstance(cand, Path):
                    cand.unlink(missing_ok=True)
            if progress:
                progress(0, len(files), f"searching (level {level + 1})")

        if chosen_level is None:
            # Nothing fit even at max effort: rerun the last level and keep it,
            # flagged over-target.
            scale, quality, dpi, q = _budget_settings(len(EFFORT_LEVELS) - 1)
            for p in images:
                data = _encode(_scaled(opened[p], scale), _fmt_of(p), quality, 0)
                candidates[p] = (data, f"{int(scale * 100)}%, quality {quality}")
            for p in pdfs:
                tmp = p.parent / f".seas-budget-{p.stem}-{os.getpid()}.pdf"
                gs_compress_pdf(gs, p, tmp, dpi, q)  # type: ignore[arg-type]
                candidates[p] = (tmp, f"{dpi} dpi, QFactor {q}")

        # Materialise every output.
        for i, p in enumerate([*images, *pdfs]):
            before = p.stat().st_size
            if p in pdf_failed:
                results.append(CompressResult(p, None, STATUS_SKIPPED,
                                              pdf_failed[p], before_bytes=before))
                continue
            if p not in candidates:
                results.append(CompressResult(p, None, STATUS_SKIPPED,
                                              "unsupported file type",
                                              before_bytes=before))
                continue
            cand, note = candidates[p]
            over = chosen_level is None
            if isinstance(cand, Path):
                out = _unique(_tagged_name(p, tag))
                cand.replace(out)
                size = out.stat().st_size
            else:
                out = _unique(_tagged_name(p, tag))
                out.write_bytes(cand)
                size = len(cand)
            results.append(CompressResult(
                p, out,
                STATUS_OVER if over else STATUS_DONE,
                before_bytes=before, after_bytes=size, note=note,
            ))
            if progress:
                progress(i + 1, len(files), p.name)
            if log:
                log(f"{results[-1].status}  {p.name} -> {out.name} "
                    f"({before // 1024} KB -> {size // 1024} KB)")
        return results
    finally:
        for im in opened.values():
            im.close()


# ---------------------------------------------------------------------------
# batch entry point
# ---------------------------------------------------------------------------

def compress(
    paths: Iterable[Path],
    target_bytes: int,
    use_budget: bool = False,
    skip_small: bool = True,
    gs_saved_path: str = "",
    progress: ProgressCallback | None = None,
    log: Callable[[str], None] | None = None,
) -> list[CompressResult]:
    """Compress every image/PDF among ``paths``.

    ``use_budget`` treats ``target_bytes`` as a ceiling for the *sum* of all
    outputs (one uniform setting, searched once). Otherwise each file gets its
    own ladder under ``target_bytes``, and with ``skip_small`` files already
    under the target are reported ``clean`` and left untouched.
    """
    images, pdfs, unsupported = split_by_kind(paths)
    files = [*images, *pdfs]
    total = len(files) + len(unsupported)
    results: list[CompressResult] = []
    if progress and total:
        progress(0, total, "")

    for p in unsupported:
        results.append(CompressResult(p, None, STATUS_SKIPPED, "unsupported file type"))

    gs: Ghostscript | None = None
    gs_error = ""
    if pdfs:
        try:
            gs = probe(gs_saved_path)
        except GhostscriptNotFoundError as exc:
            gs_error = str(exc)

    if use_budget:
        results.extend(_compress_budget(files, target_bytes, gs, gs_error,
                                        progress, log))
        return results

    for i, path in enumerate(files):
        before = path.stat().st_size
        if skip_small and before <= target_bytes:
            results.append(CompressResult(path, None, STATUS_CLEAN,
                                          before_bytes=before, after_bytes=before,
                                          note="already under target"))
            if log:
                log(f"clean  {path.name} ({before // 1024} KB, under target)")
        elif path.suffix.lower() == ".pdf":
            if gs is None:
                results.append(CompressResult(path, None, STATUS_SKIPPED, gs_error))
            else:
                results.append(compress_pdf_file(path, target_bytes, gs=gs))
        else:
            results.append(compress_image_file(path, target_bytes))
        r = results[-1]
        if progress:
            progress(i + 1, total, path.name)
        if log:
            if r.output is not None:
                log(f"{r.status}  {path.name} -> {r.output.name} "
                    f"({r.before_bytes // 1024} KB -> {r.after_bytes // 1024} KB)")
            else:
                log(f"{r.status}  {path.name} ({r.message or r.note})")
    return results
