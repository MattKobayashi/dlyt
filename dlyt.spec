from pathlib import Path

from PyInstaller.building.build_main import Analysis, BUNDLE, COLLECT, EXE, PYZ
from PyInstaller.utils.hooks import collect_all


# PyInstaller evaluates spec files without defining ``__file__``. The build
# command is documented from the project root, so the working directory is the
# stable project location here.
PROJECT_ROOT = Path.cwd().resolve()
ICON_PATH = PROJECT_ROOT / "assets" / "dlyt.icns"
YT_DLP_DATAS, YT_DLP_BINARIES, YT_DLP_HIDDEN_IMPORTS = collect_all("yt_dlp")


analysis = Analysis(
    [str(PROJECT_ROOT / "main.py")],
    pathex=[str(PROJECT_ROOT)],
    binaries=YT_DLP_BINARIES,
    datas=YT_DLP_DATAS,
    hiddenimports=YT_DLP_HIDDEN_IMPORTS,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(analysis.pure)
executable = EXE(
    pyz,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="dlyt",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    icon=str(ICON_PATH),
)
collected = COLLECT(
    executable,
    analysis.binaries,
    analysis.datas,
    strip=False,
    upx=False,
    name="dlyt",
)
app = BUNDLE(
    collected,
    name="dlyt.app",
    icon=str(ICON_PATH),
    bundle_identifier="com.dlyt.app",
    info_plist={
        "CFBundleDisplayName": "dlyt",
        "CFBundleName": "dlyt",
        "CFBundleShortVersionString": "0.1.0",
        "CFBundleVersion": "0.1.0",
        "NSHighResolutionCapable": True,
    },
)
