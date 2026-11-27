"""Command line entry point: ``seas-image <command> ...``.

The GUI is a shell over these same tool functions, so anything scriptable
here is exactly what a button click does there.
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from seas_image import __version__
from seas_image.core.config import (
    BGREMOVE_MODELS,
    CONVERT_FORMATS,
    DEFAULT_BGREMOVE_MODEL,
    DEFAULT_COMPRESS_TARGET_KB,
    DEFAULT_CONVERT_QUALITY,
    AppPaths,
)
from seas_image.core.gs import friendly_status
from seas_image.tools import bgremove, compress, convert


def _write_csv(path: Path, rows: list[dict], fieldnames: list[str]) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return path


@contextlib.contextmanager
def _progress(total: int, description: str, enabled: bool) -> Iterator[Any]:
    """tqdm only when it can render; otherwise a no-op."""
    if not enabled or total <= 0:
        yield None
        return
    try:
        from tqdm import tqdm
    except ImportError:  # pragma: no cover - tqdm is a declared dependency
        yield None
        return
    with tqdm(total=total, desc=description, unit="item") as bar:
        yield bar


def _report_progress(bar: Any, done: int, _total: int) -> None:
    if bar is None:
        return
    bar.update(max(0, done - bar.n))


def _echo(enabled: bool, message: str) -> None:
    if enabled:
        print(message)


def _emit_results(results: list, quiet: bool) -> None:
    for r in results:
        target = r.output.name if getattr(r, "output", None) else "-"
        size = (f"{r.before_bytes // 1024} KB -> {r.after_bytes // 1024} KB"
                if r.before_bytes or r.after_bytes else "")
        _echo(quiet is False,
              f"{r.status:9} {Path(r.path).name:40} {target:30} {size}")


def _add_target_kb(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--max-kb", type=int, default=DEFAULT_COMPRESS_TARGET_KB,
                        metavar="N",
                        help=f"per-file target in KB (default {DEFAULT_COMPRESS_TARGET_KB})")
    parser.add_argument("--total-kb", type=int, default=0, metavar="N",
                        help="treat N KB as a ceiling for the SUM of all outputs")


def _cmd_compress(args: argparse.Namespace) -> int:
    paths = [Path(p) for p in args.paths]
    use_budget = args.total_kb > 0
    target_kb = args.total_kb or args.max_kb
    bar_ctx = _progress(len(paths), "compress", not args.quiet)
    with bar_ctx as bar:
        results = compress.compress(
            paths,
            target_bytes=target_kb * 1024,
            use_budget=use_budget,
            skip_small=not args.no_skip_small,
            gs_saved_path=args.ghostscript or "",
            progress=lambda done, _t, _n: _report_progress(bar, done, _t),
            log=lambda m: _echo(not args.quiet, m),
        )
    _emit_results(results, args.quiet)

    failures = [r for r in results if r.status in (compress.STATUS_ERROR,
                                                   compress.STATUS_OVER)]
    if args.report:
        path = _write_csv(
            Path(args.report),
            [{"file": str(r.path), "status": r.status, "output": str(r.output or ""),
              "before_kb": r.before_bytes // 1024, "after_kb": r.after_bytes // 1024,
              "note": r.message or r.note} for r in results],
            ["file", "status", "output", "before_kb", "after_kb", "note"],
        )
        _echo(not args.quiet, f"report: {path}")
    return 1 if failures else 0


def _cmd_bgremove(args: argparse.Namespace) -> int:
    paths = [Path(p) for p in args.paths]
    bar_ctx = _progress(len(paths), "bgremove", not args.quiet)
    with bar_ctx as bar:
        results = []
        for i, path in enumerate(paths):
            results.append(bgremove.bgremove_file(
                path,
                model=args.model,
                suffix=args.suffix,
                seal=args.seal_interior,
                trim=args.trim,
            ))
            _report_progress(bar, i + 1, len(paths))
            r = results[-1]
            if r.output is not None:
                _echo(not args.quiet,
                      f"{r.status:9} {path.name} -> {r.output.name} "
                      f"({r.before_bytes // 1024} KB -> {r.after_bytes // 1024} KB)")
            else:
                _echo(not args.quiet, f"{r.status:9} {path.name} ({r.message})")

    if args.report:
        path = _write_csv(
            Path(args.report),
            [{"file": str(r.path), "status": r.status, "output": str(r.output or ""),
              "before_kb": r.before_bytes // 1024, "after_kb": r.after_bytes // 1024,
              "note": r.message} for r in results],
            ["file", "status", "output", "before_kb", "after_kb", "note"],
        )
        _echo(not args.quiet, f"report: {path}")
    failures = [r for r in results if r.status == bgremove.STATUS_ERROR]
    return 1 if failures else 0


def _cmd_convert(args: argparse.Namespace) -> int:
    paths = [Path(p) for p in args.paths]
    bar_ctx = _progress(len(paths), "convert", not args.quiet)
    with bar_ctx as bar:
        results = convert.convert(
            paths,
            target=args.to,
            quality=args.quality,
            max_px=args.max_px,
            dpi=args.dpi,
            merge_pdf=args.merge_pdf,
            gs_saved_path=args.ghostscript or "",
            progress=lambda done, _t, _n: _report_progress(bar, done, _t),
            log=lambda m: _echo(not args.quiet, m),
        )
    _emit_results(results, args.quiet)

    failures = [r for r in results if r.status == convert.STATUS_ERROR]
    return 1 if failures else 0


def _cmd_probe(_args: argparse.Namespace) -> int:
    print(f"seas-image-tools {_version_line()}")
    print(f"ghostscript: {friendly_status()}")
    try:
        import onnxruntime  # noqa: F401
        print("onnxruntime: available")
    except ImportError:
        print("onnxruntime: MISSING (background removal disabled)")
    try:
        import rembg  # noqa: F401
        print("rembg:       available")
    except ImportError:
        print("rembg:       MISSING (background removal disabled)")
    try:
        import pillow_heif  # noqa: F401
        print("pillow-heif: available (HEIC supported)")
    except ImportError:
        print("pillow-heif: not installed (HEIC unsupported)")
    return 0


def _version_line() -> str:
    return __version__


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="seas-image",
        description="Background removal, compression and conversion for images and PDFs.",
    )
    parser.add_argument("--version", action="version",
                        version=f"seas-image-tools {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_bg = sub.add_parser("bgremove", help="remove image backgrounds (rembg)")
    p_bg.add_argument("paths", nargs="+", help="files or folders")
    p_bg.add_argument("--model", default=DEFAULT_BGREMOVE_MODEL,
                      choices=BGREMOVE_MODELS, help="segmentation model")
    p_bg.add_argument("--suffix", default="_nobg", help="output name suffix")
    p_bg.add_argument("--seal-interior", action="store_true",
                      help="keep sketch/line-art interiors opaque")
    p_bg.add_argument("--trim", action="store_true",
                      help="crop transparent border")
    p_bg.add_argument("--report", metavar="CSV", help="write a CSV report")
    p_bg.add_argument("--quiet", action="store_true", help="suppress output")
    p_bg.set_defaults(func=_cmd_bgremove)

    p_co = sub.add_parser("compress", help="compress images/PDFs to a KB target")
    p_co.add_argument("paths", nargs="+", help="files or folders")
    _add_target_kb(p_co)
    p_co.add_argument("--no-skip-small", action="store_true",
                      help="recompress files already under the target too")
    p_co.add_argument("--ghostscript", metavar="PATH",
                      help="explicit gswin64c.exe location")
    p_co.add_argument("--report", metavar="CSV", help="write a CSV report")
    p_co.add_argument("--quiet", action="store_true", help="suppress output")
    p_co.set_defaults(func=_cmd_compress)

    p_cv = sub.add_parser("convert", help="convert between formats")
    p_cv.add_argument("paths", nargs="+", help="files or folders")
    p_cv.add_argument("--to", default="webp", choices=CONVERT_FORMATS,
                      help="target format (default: webp)")
    p_cv.add_argument("--quality", type=int, default=DEFAULT_CONVERT_QUALITY,
                      help="JPEG/WebP quality (default 85)")
    p_cv.add_argument("--max-px", type=int, default=0,
                      help="cap the longest side at N pixels (0 = original size)")
    p_cv.add_argument("--dpi", type=int, default=150,
                      help="raster dpi for PDF -> PNG (default 150)")
    p_cv.add_argument("--merge-pdf", action="store_true",
                      help="combine all selected images into one PDF")
    p_cv.add_argument("--ghostscript", metavar="PATH",
                      help="explicit gswin64c.exe location")
    p_cv.add_argument("--quiet", action="store_true", help="suppress output")
    p_cv.set_defaults(func=_cmd_convert)

    sub.add_parser("probe", help="show tool availability (ghostscript, models, HEIC)") \
        .set_defaults(func=_cmd_probe)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
