# Seas Image Tools

Drag-and-drop desktop tools for three everyday image chores on Windows -
everything runs locally, files never leave the machine:

* **Remove background** - AI segmentation (rembg) with a sketch-safe
  "seal interior" fix and transparent-border trim.
* **Compress** - hit a KB target per file (or a budget for a whole folder)
  for images *and* PDFs, spending only as much quality as needed.
* **Convert** - PNG/JPG/WebP/HEIC/PDF to PNG/JPG/WebP/PDF, with optional
  resizing and multi-image → one-PDF merging.

Built for one-handed use: drop files or whole folders from Explorer onto a
tab, press the button, double-click a result row to reveal the output.

## Install

### Download and run

No installer, no Python, no admin rights.

1. Download **`SeasImageTools-1.0.0-win64.zip`** from the
   [latest release](https://github.com/seas-tools/seas-image-tools/releases/latest).
2. Extract it anywhere, e.g. `D:\Tools\SeasImageTools`.
3. Run **`SeasImageTools.exe`**.

Keep the folder together - the `.exe` needs the `_internal` folder beside it.

### From source

Requires Python 3.11+.

```bat
git clone https://github.com/seas-tools/seas-image-tools.git seas-image-tools
cd seas-image-tools
python -m pip install -e .[dev]
```

### PDF support (optional)

PDF compression and PDF → PNG need [Ghostscript](https://ghostscript.com)
(AGPL - not bundled). Install it anywhere; the app finds `gswin64c.exe`
through `PATH` and common install locations, or set the exact path in
*File → Settings*.

### HEIC support (optional)

```bat
python -m pip install pillow-heif
```

## Use

```bat
:: GUI
seas-image-gui

:: CLI - the same tools, scriptable
seas-image probe
seas-image bgremove sketch.png --seal-interior --trim
seas-image compress scan.pdf report.docx-folder --max-kb 1000
seas-image compress a.pdf b.pdf --total-kb 2000      :: budget mode (sum)
seas-image convert photo.png --to webp --quality 80 --max-px 2000
seas-image convert page1.png page2.png --to pdf --merge-pdf
seas-image convert doc.pdf --to png --dpi 150        :: one PNG per page
```

Every command accepts files **or folders** (folders are scanned recursively)
and prints a per-file report. Exit code is non-zero when any file ended in
`error` or `over-target`. `--report out.csv` writes a spreadsheet-friendly
log.

## Behaviour you can rely on

* **Originals are never modified or deleted.** Every result is a new file:
  `photo.jpg` compressed to 200 KB becomes `photo (200kb).jpg` beside the
  original; background removal writes `photo_nobg.png`; conversion writes
  `photo.webp`. Name collisions get ` (2)`, ` (3)`, ... instead of overwriting.
* **Skip-if-already-small.** Files under the compress target are reported
  `clean` and left untouched (disable with `--no-skip-small`).
* **Ladder search, best quality first.** Both compressors try settings from
  gentle to harsh and keep the *first* that fits - so quality is never lower
  than the target demands. Images keep their format; PDFs keep their text
  layer and are downscaled by dpi, not by cropping.
* **Honest statuses.** Unsupported files are reported `skipped` with a
  reason; a file that simply cannot reach the target (e.g. pure noise)
  is written at its best effort and flagged `over-target`, never silently.
* **Background removal is offline after the first run.** The chosen model
  (~176 MB) downloads once into `~\.rembg`, then everything works without
  a network.

## Background-removal models

| Model | Best for |
| --- | --- |
| `isnet-anime` (default) | sketches, manga, illustrations |
| `isnet-general-use` | general photos, high quality |
| `u2net` | the classic default, decent everywhere |
| `u2net_human_seg` | people |

**Seal interior** fixes a common line-art failure: models score the white
paper *inside* a figure as background, leaving the face semi-transparent.
It flood-fills from the image border and re-opaques everything the flood
could not reach, while preserving the antialiased outer edge.

## Settings & data location

Settings persist as JSON in `%LOCALAPPDATA%\seas-image-tools\settings.json`
(override the folder with the `SEAS_IMAGE_HOME` environment variable). The
GUI saves the last used options on exit; the CLI always takes flags.

## Development

```bat
python -m pytest tests -q        # tests (Ghostscript-dependent ones skip if absent)
seas-image probe                 # check tool availability
```

Layout mirrors `seas-audio-tools`:

```
src/seas_image/
  core/     config (paths + settings), scanner (drop-list expansion), gs (locator)
  tools/    UI-free implementations: compress, convert, bgremove
  ui/       the PySide6 window - a thin shell over tools/
  cli.py    argparse front end over the same tools
build/       PyInstaller spec + release packager
```

The `tools` package never imports Qt, so everything the GUI can do is also
in the CLI, and tests run headless.

## Release

```bat
python -m PyInstaller build\seas-image.spec --noconfirm
python build\make_release.py --version 1.0.0
```

produces `release\SeasImageTools-1.0.0-win64.zip` - a portable folder, no
installer. Ghostscript is *not* included (AGPL); the app looks for an
existing installation at runtime.

## Licence

GPL-2.0-or-later - see [LICENSE](LICENSE). Third-party package licences are
collected in [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
