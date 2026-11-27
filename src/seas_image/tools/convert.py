"""Convert between image and PDF formats.

* Images -> PNG / JPEG / WebP / PDF (Pillow; HEIC input via pillow-heif)
* PDF    -> PNG, one file per page (Ghostscript ``png16m``)
* Multiple selected images -> one multi-page PDF (``--merge-pdf``)

Alpha channels are flattened onto white when the target format cannot store
them (JPEG, PDF). Originals are never modified.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from seas_image.core.gs import Ghostscript, GhostscriptNotFoundError, probe
from seas_image.core.scanner import split_by_kind

STATUS_DONE = "done"
STATUS_ERROR = "error"
STATUS_SKIPPED = "skipped"

ProgressCallback = Callable[[int, int, str], None]

TARGET_FORMATS = ("png", "jpg", "webp", "pdf")

_PIL_SAVE_KWARGS = {
    "JPEG": {"optimize": True},
    "WEBP": {"method": 6},
    "PNG": {"optimize": True},
}


@dataclass(frozen=True)
class ConvertResult:
    path: Path
    outputs: tuple[Path, ...]
    status: str
    message: str = ""
    before_bytes: int = 0
    after_bytes: int = 0

    @property
    def ok(self) -> bool:
        return self.status == STATUS_DONE


def _register_heif() -> bool:
    """Enable HEIC/HEIF reading when pillow-heif is importable."""
    try:
        from pillow_heif import register_heif_opener
    except ImportError:  # pragma: no cover - optional at runtime
        return False
    register_heif_opener()
    return True


def _load_image(path: Path) -> Image.Image:
    """Open ``path`` fully decoded, HEIC enabled when possible."""
    _register_heif()
    with Image.open(path) as source:
        source.load()
        return source.copy()


def _flattened(image: Image.Image, background=(255, 255, 255)) -> Image.Image:
    """Composite an image over ``background`` when it has transparency."""
    if image.mode in ("RGBA", "LA", "P"):
        base = Image.new("RGB", image.size, background)
        rgba = image.convert("RGBA")
        base.paste(rgba, mask=rgba)
        return base
    if image.mode not in ("RGB", "L"):
        return image.convert("RGB")
    return image


def _resized(image: Image.Image, max_px: int) -> Image.Image:
    """Downscale so the longest side is at most ``max_px`` (never upscale)."""
    if max_px <= 0:
        return image
    longest = max(image.size)
    if longest <= max_px:
        return image
    scale = max_px / longest
    size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    return image.resize(size, Image.LANCZOS)


def _unique(path: Path) -> Path:
    if not path.exists():
        return path
    stem, suffix = path.stem, path.suffix
    n = 2
    while True:
        candidate = path.with_name(f"{stem} ({n}){suffix}")
        if not candidate.exists():
            return candidate
        n += 1


def convert_image(
    path: Path,
    target: str,
    quality: int = 85,
    max_px: int = 0,
) -> ConvertResult:
    """Convert one image file to ``target`` (``png``/``jpg``/``webp``/``pdf``)."""
    before = path.stat().st_size
    if target not in TARGET_FORMATS:
        return ConvertResult(path, (), STATUS_SKIPPED, f"unknown target '{target}'")

    try:
        image = _load_image(path)
    except OSError as exc:
        return ConvertResult(path, (), STATUS_ERROR, f"unreadable: {exc}")

    try:
        image = _resized(image, max_px)
        out = _unique(path.with_name(f"{path.stem}.{target}"))

        if target == "pdf":
            flat = _flattened(image).convert("RGB")
            flat.save(out, format="PDF", resolution=150.0)
        else:
            pil_fmt = {"png": "PNG", "jpg": "JPEG", "webp": "WEBP"}[target]
            if pil_fmt in ("JPEG", "PDF"):
                image = _flattened(image)
            image.save(out, format=pil_fmt, quality=quality, **_PIL_SAVE_KWARGS[pil_fmt])
    except (OSError, ValueError) as exc:
        return ConvertResult(path, (), STATUS_ERROR, f"{target}: {exc}")

    after = out.stat().st_size
    note_bits = [f"quality {quality}"] if target in ("jpg", "webp") else []
    if max_px:
        note_bits.append(f"max {max_px}px")
    return ConvertResult(path, (out,), STATUS_DONE,
                         before_bytes=before, after_bytes=after,
                         message=", ".join(note_bits))


def convert_pdf_to_images(
    path: Path,
    gs: Ghostscript,
    dpi: int = 150,
) -> ConvertResult:
    """Render each PDF page to a PNG at ``dpi`` (``scan-1.png``, ``scan-2.png``...)."""
    before = path.stat().st_size
    prefix = path.with_name(f"{path.stem}-page")
    args = [
        "-sDEVICE=png16m",
        f"-o{prefix}-%d.png",
        f"-r{dpi}",
        "-dNOPAUSE", "-dBATCH", "-dSAFER",
        str(path),
    ]
    try:
        gs.run(args)
    except RuntimeError as exc:
        return ConvertResult(path, (), STATUS_ERROR, str(exc))

    outputs = sorted(path.parent.glob(f"{path.stem}-page-*.png"))
    if not outputs:
        return ConvertResult(path, (), STATUS_ERROR, "Ghostscript produced no pages")
    after = sum(o.stat().st_size for o in outputs)
    return ConvertResult(path, tuple(outputs), STATUS_DONE,
                         before_bytes=before, after_bytes=after,
                         message=f"{len(outputs)} page(s) at {dpi} dpi")


def merge_images_to_pdf(
    images: list[Path],
    dest: Path,
    quality: int = 85,
    max_px: int = 0,
) -> ConvertResult:
    """Combine several images into one multi-page PDF (never overwrites)."""
    pages: list[Image.Image] = []
    try:
        for p in images:
            image = _resized(_load_image(p), max_px)
            pages.append(_flattened(image).convert("RGB"))
    except OSError as exc:
        for page in pages:
            page.close()
        first = images[0]
        return ConvertResult(first, (), STATUS_ERROR, f"unreadable: {exc}")

    out = _unique(dest)
    try:
        first, rest = pages[0], pages[1:]
        first.save(out, format="PDF", save_all=True, append_images=rest,
                   resolution=150.0)
    except OSError as exc:
        return ConvertResult(images[0], (), STATUS_ERROR, f"pdf: {exc}")
    finally:
        for page in pages:
            page.close()

    after = out.stat().st_size
    before = sum(p.stat().st_size for p in images)
    return ConvertResult(images[0], (out,), STATUS_DONE,
                         before_bytes=before, after_bytes=after,
                         message=f"{len(images)} image(s) -> 1 PDF")


def convert(
    paths: Iterable[Path],
    target: str = "webp",
    quality: int = 85,
    max_px: int = 0,
    dpi: int = 150,
    merge_pdf: bool = False,
    gs_saved_path: str = "",
    progress: ProgressCallback | None = None,
    log: Callable[[str], None] | None = None,
) -> list[ConvertResult]:
    """Convert every supported file among ``paths`` to ``target``.

    With ``merge_pdf`` and multiple images selected, all images become a
    single multi-page PDF instead of one PDF per image.
    """
    images, pdfs, unsupported = split_by_kind(paths)
    total = len(images) + len(pdfs) + len(unsupported)
    results: list[ConvertResult] = []
    if progress and total:
        progress(0, total, "")

    for p in unsupported:
        results.append(ConvertResult(p, (), STATUS_SKIPPED, "unsupported file type"))

    gs: Ghostscript | None = None
    gs_error = ""
    if pdfs:
        try:
            gs = probe(gs_saved_path)
        except GhostscriptNotFoundError as exc:
            gs_error = str(exc)

    done = 0
    if merge_pdf and len(images) > 1:
        if log:
            log(f"merging {len(images)} image(s) into one PDF")
        results.append(merge_images_to_pdf(images,
                                           images[0].with_name(f"{images[0].stem}-combined.pdf"),
                                           quality=quality, max_px=max_px))
        done = len(images)
        if progress:
            progress(done, total, "")
    else:
        for path in images:
            results.append(convert_image(path, target, quality=quality, max_px=max_px))
            done += 1
            if progress:
                progress(done, total, path.name)
            if log:
                r = results[-1]
                if r.outputs:
                    log(f"{r.status}  {path.name} -> {r.outputs[0].name} "
                        f"({r.before_bytes // 1024} KB -> {r.after_bytes // 1024} KB)")
                else:
                    log(f"{r.status}  {path.name} ({r.message})")

    for path in pdfs:
        if target != "png":
            results.append(ConvertResult(path, (), STATUS_SKIPPED,
                                         "PDF -> PNG only in v1 (use Compress for smaller PDFs)"))
        elif gs is None:
            results.append(ConvertResult(path, (), STATUS_SKIPPED, gs_error))
        else:
            results.append(convert_pdf_to_images(path, gs, dpi=dpi))
        done += 1
        r = results[-1]
        if progress:
            progress(done, total, path.name)
        if log:
            if r.outputs:
                log(f"{r.status}  {path.name} -> {len(r.outputs)} PNG(s) "
                    f"({r.after_bytes // 1024} KB)")
            else:
                log(f"{r.status}  {path.name} ({r.message})")
    return results
