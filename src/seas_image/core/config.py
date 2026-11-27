"""Application paths and persisted user settings.

Everything the tools write (models cache aside, which rembg manages itself)
is funnelled through :class:`AppPaths` so it never lands next to the scripts
or inside the user's photo folders.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

APP_NAME = "seas-image-tools"
APP_TITLE = "Seas Image Tools"

#: Raster formats the tools accept as input.
IMAGE_EXTENSIONS = frozenset(
    {".png", ".jpg", ".jpeg", ".jpe", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif"}
)

#: Documents handled by the compress/convert tools via Ghostscript.
PDF_EXTENSIONS = frozenset({".pdf"})

#: Formats the background remover can write (anything with an alpha channel).
BGREMOVE_EXTENSIONS = frozenset({".png", ".webp"})

#: Models exposed in the UI/CLI, in dropdown order. rembg downloads each on
#: first use (~176 MB) into its own cache; afterwards everything is offline.
BGREMOVE_MODELS: tuple[str, ...] = (
    "isnet-anime",        # manga/anime art - best for sketches and illustrations
    "isnet-general-use",  # general photos, high quality
    "u2net",              # the classic default, decent everywhere
    "u2net_human_seg",    # people-focused
)
DEFAULT_BGREMOVE_MODEL = "isnet-anime"

#: Output format of the background remover when the input is not already
#: PNG/WebP (JPEG has no alpha channel, so it is never a valid target).
DEFAULT_BGREMOVE_FORMAT = "png"

DEFAULT_COMPRESS_TARGET_KB = 1000

#: Conversion targets the tools can write.
CONVERT_FORMATS: tuple[str, ...] = ("png", "jpg", "webp", "pdf")
DEFAULT_CONVERT_FORMAT = "webp"
DEFAULT_CONVERT_QUALITY = 85


def _env_home() -> Path | None:
    override = os.environ.get("SEAS_IMAGE_HOME")
    if override:
        return Path(override).expanduser()
    return None


@dataclass
class Settings:
    """User-tunable knobs, persisted as JSON.

    These are the *defaults* the GUI starts with; each run can still override
    them, and the GUI saves the last used values back on exit.
    """

    ghostscript_path: str = ""
    default_model: str = DEFAULT_BGREMOVE_MODEL
    bgremove_suffix: str = "_nobg"
    bgremove_seal_interior: bool = False
    bgremove_trim: bool = False
    compress_target_kb: int = DEFAULT_COMPRESS_TARGET_KB
    compress_use_budget: bool = False
    compress_skip_small: bool = True
    convert_format: str = DEFAULT_CONVERT_FORMAT
    convert_quality: int = DEFAULT_CONVERT_QUALITY
    convert_max_px: int = 0  # 0 = do not resize

    @classmethod
    def load(cls, path: Path) -> "Settings":
        """Read settings, falling back to defaults on any problem."""
        try:
            raw = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()

        if not isinstance(raw, dict):
            return cls()

        known = {f.name for f in fields(cls)}
        clean = {k: v for k, v in raw.items() if k in known and v is not None}
        try:
            return cls(**clean)
        except TypeError:
            return cls()

    def save(self, path: Path) -> None:
        """Write settings atomically."""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
        os.replace(tmp, target)


@dataclass(frozen=True)
class AppPaths:
    """Every directory the app writes to."""

    data_dir: Path
    cache_dir: Path
    report_dir: Path

    @classmethod
    def default(cls, base: Path | None = None) -> "AppPaths":
        if base is None:
            base = _env_home()
        if base is None:
            local = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
            base = Path(local) / APP_NAME if local else Path.home() / f".{APP_NAME}"
        base = Path(base)
        return cls(
            data_dir=base,
            cache_dir=base / "cache",
            report_dir=base / "reports",
        )

    @property
    def settings_file(self) -> Path:
        return self.data_dir / "settings.json"

    def ensure(self) -> "AppPaths":
        """Create the directories if they are missing."""
        for directory in (self.data_dir, self.cache_dir, self.report_dir):
            directory.mkdir(parents=True, exist_ok=True)
        return self

    def report_path(self, name: str) -> Path:
        return self.report_dir / name
