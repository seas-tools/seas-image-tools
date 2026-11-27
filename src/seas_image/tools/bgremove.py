"""AI background removal with sketch-safe post-processing.

Wraps rembg. Two extras exist because generic segmentation models assume
*photos*, and sketches/doodles break that assumption:

* **Seal interior** - models often score the white paper *inside* a line-art
  figure as background, leaving the face semi-transparent. Thresholding the
  alpha, closing small gaps in the lines and flood-filling from the border
  recovers a solid silhouette while keeping the soft outer edges.
* **Trim** - crop the result tightly to the figure's bounding box.

Model weights download once per model (~176 MB) into rembg's own cache on
first use; every later run is fully offline. All post-processing functions
are pure numpy/cv2 and testable without the model.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

STATUS_DONE = "done"
STATUS_ERROR = "error"
STATUS_SKIPPED = "skipped"

ProgressCallback = Callable[[int, int, str], None]

# Sessions are expensive to build (and lazily download their model), so each
# model is built once per process and reused across files.
_SESSIONS: dict[str, object] = {}


@dataclass(frozen=True)
class BgRemoveResult:
    path: Path
    output: Path | None
    status: str
    message: str = ""
    before_bytes: int = 0
    after_bytes: int = 0

    @property
    def ok(self) -> bool:
        return self.status == STATUS_DONE


# ---------------------------------------------------------------------------
# pure mask post-processing (unit-testable without rembg)
# ---------------------------------------------------------------------------

def seal_interior(alpha: np.ndarray, threshold: int = 128,
                  kernel: int = 7, iterations: int = 2) -> np.ndarray:
    """Make the inside of a sketch silhouette fully opaque.

    1. ``alpha > threshold`` marks strong ink as a barrier; softer pixels
       (antialiasing, faint pencil) stay fillable.
    2. Morphological closing bridges small gaps between sketch lines so the
       flood in step 3 cannot leak through them.
    3. A flood from the image border marks everything reachable as *outside*;
       anything not reachable - the white paper inside the figure - is a hole.
    4. Holes become fully opaque. Everything else keeps its original value,
       so the antialiased outer edge stays soft.

    ``alpha`` is a uint8 HxW array; the return is the same shape.
    """
    if alpha.size == 0 or alpha.ndim != 2:
        raise ValueError("alpha must be a non-empty 2-D uint8 array")

    hard = (alpha > threshold).astype(np.uint8) * 255
    struct = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (kernel, kernel))
    closed = cv2.morphologyEx(hard, cv2.MORPH_CLOSE, struct, iterations=iterations)

    flood = closed.copy()
    mask = np.zeros((closed.shape[0] + 2, closed.shape[1] + 2), np.uint8)
    cv2.floodFill(flood, mask, (0, 0), 255)
    holes = flood == 0  # not reachable from the border -> inside the figure
    return np.where(holes, 255, alpha)


def trim_transparent(image: Image.Image, threshold: int = 0) -> Image.Image:
    """Crop the image tightly to its non-transparent bounding box."""
    alpha = image.convert("RGBA").split()[3]
    if threshold:
        alpha = alpha.point(lambda v: 255 if v > threshold else 0)
    box = alpha.getbbox()
    if box is None:
        return image
    return image.crop(box)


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


# ---------------------------------------------------------------------------
# model plumbing
# ---------------------------------------------------------------------------

def get_session(model: str):
    """Return the cached rembg session for ``model`` (building it on first use).

    The first call for a given model downloads its weights (~176 MB) unless
    they are already cached; everything after that is offline.
    """
    if model in _SESSIONS:
        return _SESSIONS[model]
    from rembg import new_session  # imported lazily: heavy, and optional at CLI level

    session = new_session(model)
    _SESSIONS[model] = session
    return session


def remove_background(
    source: Image.Image,
    model: str = "isnet-anime",
    seal: bool = False,
) -> Image.Image:
    """Run segmentation and apply the sketch fixes, returning an RGBA image."""
    session = get_session(model)
    from rembg import remove  # lazy for the same reason as new_session

    result = remove(source, session=session)
    rgba = result.convert("RGBA")
    if seal:
        alpha = np.array(rgba.split()[3])
        sealed = seal_interior(alpha)
        rgba.putalpha(Image.fromarray(sealed))
    return rgba


# ---------------------------------------------------------------------------
# file entry point
# ---------------------------------------------------------------------------

def bgremove_file(
    path: Path,
    model: str = "isnet-anime",
    suffix: str = "_nobg",
    seal: bool = False,
    trim: bool = False,
    output_dir: Path | None = None,
) -> BgRemoveResult:
    """Remove the background from one image, writing ``<stem><suffix>.png``.

    PNG is always used unless the input is WebP (which keeps alpha too), so
    the transparency survives no matter what the source format was.
    """
    before = path.stat().st_size
    ext = path.suffix.lower()
    if ext not in (".png", ".jpg", ".jpeg", ".jpe", ".webp", ".bmp", ".tif", ".tiff",
                   ".heic", ".heif"):
        return BgRemoveResult(path, None, STATUS_SKIPPED,
                              f"unsupported image format {ext}")

    try:
        try:
            from pillow_heif import register_heif_opener
            register_heif_opener()
        except ImportError:
            pass
        with Image.open(path) as source:
            source.load()
            image = source.copy()
    except OSError as exc:
        return BgRemoveResult(path, None, STATUS_ERROR, f"unreadable: {exc}")

    try:
        result = remove_background(image, model=model, seal=seal)
    except Exception as exc:  # rembg raises bare RuntimeError subclasses
        return BgRemoveResult(path, None, STATUS_ERROR,
                              f"{model}: {exc.__class__.__name__}: {exc}")
    finally:
        image.close()

    if trim:
        result = trim_transparent(result)

    target_ext = ".webp" if ext == ".webp" else ".png"
    folder = output_dir if output_dir is not None else path.parent
    out = _unique(folder / f"{path.stem}{suffix}{target_ext}")
    try:
        if target_ext == ".webp":
            result.save(out, format="WEBP", quality=95)
        else:
            result.save(out, format="PNG", optimize=True)
    except OSError as exc:
        return BgRemoveResult(path, None, STATUS_ERROR, f"write failed: {exc}")

    return BgRemoveResult(path, out, STATUS_DONE,
                          before_bytes=before, after_bytes=out.stat().st_size)
