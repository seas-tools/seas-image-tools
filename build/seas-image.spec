# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Seas Image Tools (windowed, one folder).

Build with:
    python -m PyInstaller build\\seas-image.spec --noconfirm

Output lands in build\\dist\\SeasImageTools\\.

Nothing external is bundled on purpose:

* **Ghostscript is not bundled** - it is AGPL; the app finds an existing
  installation through core/gs.py instead.
* **rembg model weights are not bundled** (~176 MB each) - they download once
  into ``~\\.rembg`` on first use and stay cached afterwards.

rembg registers every segmentation session statically inside
``rembg.sessions``, so listing that package as a hidden import is enough;
PyInstaller's hooks pick up onnxruntime and OpenCV from there.
"""

from pathlib import Path

PROJECT = Path(SPECPATH).resolve().parent
SOURCE = PROJECT / "src"
NAME = "SeasImageTools"

analysis = Analysis(
    [str(SOURCE / "seas_image" / "ui" / "app.py")],
    pathex=[str(SOURCE)],
    binaries=[],
    datas=[],
    hiddenimports=[
        "rembg",
        "rembg.sessions",
        "rembg.sessions.base",
        "rembg.sessions.u2net",
        "rembg.sessions.u2net_human_seg",
        "rembg.sessions.dis_anime",        # isnet-anime
        "rembg.sessions.dis_general_use",  # isnet-general-use
        "onnxruntime",
        "pillow_heif",
        "cv2",
        "pooch",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # The Qt WebEngine/Pdf/3D modules are unused (this app only needs
    # QtCore/QtGui/QtWidgets); tkinter and the dev tooling are likewise dead
    # weight in a frozen build. pandas/scipy/numba/pyarrow/sklearn/matplotlib
    # never appear in this app's import chain - they only exist as optional
    # dependencies of other installed packages, and PyInstaller would bundle
    # them (~350 MB) unless excluded. rembg's alpha-matting path is the only
    # thing that could import pymatting/scipy, and this app never enables it.
    excludes=[
        "tkinter",
        "pytest",
        "setuptools",
        "pip",
        "pandas",
        "pyarrow",
        "scipy",
        "numba",
        "llvmlite",
        "sklearn",
        "matplotlib",
        "pymatting",
        "IPython",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtWebChannel",
        "PySide6.QtPdf",
        "PySide6.QtPdfWidgets",
        "PySide6.Qt3DCore",
        "PySide6.Qt3DRender",
        "PySide6.QtCharts",
        "PySide6.QtDataVisualization",
    ],
    noarchive=False,
)

pyz = PYZ(analysis.pure)

exe = EXE(
    pyz,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name=NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
)

collect = COLLECT(
    exe,
    analysis.binaries,
    analysis.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name=NAME,
)
