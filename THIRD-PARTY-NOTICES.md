# Third-party notices

Seas Image Tools is licensed under the GNU GPL v2 or later (see `LICENSE`).
It builds on the following outstanding projects; this file collects their
licence summaries as they ship with the release. Where a package is
"GPL-compatible", its terms permit redistribution inside a GPL work; consult
each project's repository for the full text.

## Runtime dependencies

| Package | Licence | Role |
| --- | --- | --- |
| [PySide6](https://code.qt.io/cgit/pyside/pyside-setup.git/) | LGPL-3.0 (GPL-compatible) | Qt 6 GUI toolkit |
| [Pillow](https://python-pillow.org) | MIT-CMU (HPND) | image decode/encode, PDF pages |
| [numpy](https://numpy.org) | BSD-3-Clause | array math |
| [OpenCV (opencv-python)](https://github.com/opencv/opencv-python) | Apache-2.0 | mask morphology for "seal interior" |
| [rembg](https://github.com/danielgatis/rembg) | MIT | background-removal front end |
| [onnxruntime](https://github.com/microsoft/onnxruntime) | MIT | neural-network inference |
| [pooch](https://www.fatiando.org/pooch/) | BSD-3-Clause | model download/cache |
| [tqdm](https://github.com/tqdm/tqdm) | MPL-2.0 (GPL-compatible) | CLI progress bars |
| [pillow-heif](https://github.com/bigcat88/pillow_heif) | LGPL-2.1 (optional) | HEIC/HEIF reading |
| [PyInstaller](https://pyinstaller.org) | GPL-2.0-or-later with bootloader exception | frozen builds (dev only) |

### Model weights

The segmentation models (`u2net`, `u2net_human_seg`, `isnet-general-use`,
`isnet-anime`) are downloaded on first use from the rembg model registry.
They are research models distributed under their own terms - see
[rembg's model documentation](https://github.com/danielgatis/rembg#models)
and the original papers (Qin et al. 2020, U^2-Net; Lee et al. 2020,
IS-Net/DIS). They are **not** distributed with the app; the app only caches
them at the user's request.

## Not bundled on purpose

* **Ghostscript** (AGPL-3.0) is *not* bundled or distributed with releases.
  The app detects an existing user installation at runtime. If you install
  Ghostscript yourself, its AGPL terms apply to *it*, not to this project.
* **model weights** (see above) are downloaded by the user, not shipped.

## Build/test dependencies (not shipped)

pytest, pip, setuptools - per their PyPI metadata.
