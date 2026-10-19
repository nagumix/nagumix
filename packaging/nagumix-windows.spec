# Maintained Windows x64 one-folder build definition.
from pathlib import Path
from importlib.metadata import distribution
import sys
import os


root = Path(SPEC).resolve().parent.parent
assets = root / "assets"
build_data = Path(os.environ.get("NAGUMIX_BUILD_DATA", root / "build" / "windows"))
metadata = build_data / "BUILD-METADATA.json"
source_manifest = build_data / "SOURCE-MANIFEST.json"
pyinstaller_license = distribution("pyinstaller").locate_file(
    "pyinstaller-6.22.3.dist-info/licenses/COPYING.txt")
hooks_license = distribution("pyinstaller-hooks-contrib").locate_file(
    "pyinstaller_hooks_contrib-2026.7.dist-info/licenses/LICENSE")

datas = [
    (str(assets / "branding"), "assets/branding"),
    (str(assets / "icons"), "assets/icons"),
    (str(assets / "legal"), "assets/legal"),
    (str(metadata), "."),
    (str(source_manifest), "."),
    (str(Path(sys.base_prefix) / "LICENSE.txt"), "assets/legal/third-party"),
    (str(pyinstaller_license), "assets/legal/third-party"),
    (str(hooks_license), "assets/legal/third-party"),
]

a = Analysis(
    [str(root / "main.py")],
    pathex=[str(root)],
    binaries=[],
    datas=datas,
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "unittest", "tkinter"],
    noarchive=False,
    optimize=0,
)

# The portable application requires the current Microsoft Visual C++ v14
# Redistributable (x64) to be installed. Do not redistribute Microsoft runtime
# DLLs from the build machine. The default Windows package also omits the
# optional HEVC/HEIF implementation and its MinGW closure.
excluded_names = {
    "msvcp140.dll",
    "vcruntime140.dll",
    "vcruntime140_1.dll",
    "ucrtbase.dll",
}
excluded_prefixes = (
    "api-ms-win-",
    "libheif-",
    "libde265-",
    "libx265-",
    "libgcc_s_seh-",
    "libstdc++-",
    "libwinpthread-",
)
a.binaries = [
    entry for entry in a.binaries
    if entry[0].casefold() not in excluded_names
    and not entry[0].casefold().startswith(excluded_prefixes)
]
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="NaguMIX",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=str(assets / "icons" / "nagumix-app.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="NaguMIX",
)
