"""Drag-and-drop Windows app for three image chores:

* **Remove background** - AI segmentation (rembg) with a sketch-safe
  "seal interior" fix and optional transparent-border trim.
* **Compress** - hit a KB target per file (or a budget for a whole folder)
  for images *and* PDFs, spending only as much quality as needed.
* **Convert** - PNG/JPG/WebP/HEIC/PDF to any of PNG/JPG/WebP/PDF.

Layout mirrors ``seas-audio-tools``: the ``tools`` package is UI-free and
importable from the CLI, the ``ui`` package is a thin Qt shell over it.
"""

__version__ = "1.0.0"

__all__ = ["__version__"]
