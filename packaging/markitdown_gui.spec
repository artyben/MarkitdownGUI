# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller specification — specification §10.1.

**One-folder, not one-file.** One-file mode unpacks the whole application into %TEMP% on every
launch: slow, leaves transient files on disk, and is a well-known trigger for application-control
and endpoint-detection heuristics. One-folder avoids all three. The user still receives a single
installer executable (Inno Setup wraps this folder).

**Exclusions are a security control, not an optimisation** (Requirement A1, control 2). The
modules backing the network-capable converters are excluded so the capability is not present on
disk at all, and can be shown to be absent by inspecting the installed directory.
"""

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

PROJECT_ROOT = Path(SPECPATH).parent
SRC = PROJECT_ROOT / "src"
RESOURCES = PROJECT_ROOT / "resources"

# --- Requirement A1, control 2: keep network-capable code out of the package ------------------
EXCLUDED_MODULES = [
    # Converters that fetch remote content
    "markitdown.converters._youtube_converter",
    "markitdown.converters._wikipedia_converter",
    "markitdown.converters._bing_serp_converter",
    # Converters that upload the user's document to Azure.
    # NOTE the real module name is _cu_converter, not _content_understanding_converter.
    "markitdown.converters._doc_intel_converter",
    "markitdown.converters._cu_converter",
    # Audio: speech-to-text routes to a web API and needs an external ffmpeg binary (§2.3/§2.4)
    "markitdown.converters._audio_converter",
    "markitdown.converters._transcribe_audio",
    "speech_recognition",
    "pydub",
    # Cloud SDKs
    "azure",
    "azure.ai",
    "azure.ai.documentintelligence",
    "azure.ai.contentunderstanding",
    "azure.identity",
    "youtube_transcript_api",
    "openai",
    # Development/test tooling that must never ship
    "pytest",
    "fpdf",
    "_pytest",
    "IPython",
    "jupyter",
    "notebook",
    # Heavy unused GUI/plotting stacks that hooks sometimes drag in
    "matplotlib",
    "PyQt5",
    "PyQt6",
    "PySide2",
    "PySide6",
    "tkinter.test",
    "test",
]

# --- data files --------------------------------------------------------------------------------
datas = []

# Bundled OCR + table models (Requirement A1, control 4). Placed at "models/" so that
# ocr.engine.model_dir() finds them first in a frozen build.
for model in sorted((RESOURCES / "models").glob("*")):
    if model.is_file():
        datas.append((str(model), "models"))

# Licence texts, installed in _internal\licences. They are not shown in the interface.
licences = RESOURCES / "licences"
if licences.is_dir():
    for item in sorted(licences.glob("*")):
        if item.is_file():
            datas.append((str(item), "licences"))

# Library data these packages resolve at runtime.
datas += collect_data_files("magika")
datas += collect_data_files("rapidocr", excludes=["**/*.onnx"])       # models bundled above
datas += collect_data_files("rapid_table", excludes=["**/*.onnx"])
datas += collect_data_files("pdfminer")

hiddenimports = []
hiddenimports += collect_submodules("markitdown.converters")
hiddenimports += collect_submodules("rapidocr")
hiddenimports += collect_submodules("rapid_table")
hiddenimports += [
    "pypdfium2",
    "pdfplumber",
    "openpyxl",
    "xlrd",
    "olefile",
    "mammoth",
    "pptx",
    "onnxruntime",
    "cv2",
    "PIL.Image",
    "shapely",
    "pyclipper",
    "omegaconf",
]
# Do not let a collected submodule reintroduce an excluded converter.
hiddenimports = [m for m in hiddenimports if m not in EXCLUDED_MODULES]


a = Analysis(
    # Not markitdown_gui/__main__.py: PyInstaller runs the entry script with no package
    # context, so its relative imports fail. See packaging/launcher.py.
    [str(PROJECT_ROOT / "packaging" / "launcher.py")],
    pathex=[str(SRC)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    # Installs stub modules for the excluded converters so the library imports cleanly while
    # their real code stays out of the package. See rthook_block_converters.py.
    runtime_hooks=[str(PROJECT_ROOT / "packaging" / "rthook_block_converters.py")],
    excludes=EXCLUDED_MODULES,
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="MarkItDownGUI",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,          # UPX compression is a strong AV false-positive trigger. Never enable.
    console=False,      # GUI application: no console window
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(RESOURCES / "app.ico") if (RESOURCES / "app.ico").is_file() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="MarkItDownGUI",
)
