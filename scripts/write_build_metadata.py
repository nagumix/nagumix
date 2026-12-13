"""Write provenance metadata consumed by the Windows PyInstaller spec."""

from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from importlib.metadata import version
from pathlib import Path
import platform
import subprocess
import sys
import tomllib


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = Path(os.environ.get("NAGUMIX_BUILD_DATA", ROOT / "build" / "windows")) / "BUILD-METADATA.json"
INPUTS = (
    ".python-version",
    "scripts/windows_python.ps1",
    "scripts/check_python.py",
    "pyproject.toml",
    "uv.lock",
    "packaging/nagumix-windows.spec",
    "scripts/build_windows.ps1",
    "scripts/prepare_release_inputs.py",
    "scripts/verify_windows_payload.py",
    "scripts/write_build_metadata.py",
    "scripts/ci_windows_package.ps1",
    "scripts/finalize_windows_package.py",
    "scripts/ci_windows_installer.ps1",
    "scripts/windows_installer_inputs.py",
    "packaging/installer/Product.wxs",
    "packaging/installer/Bundle.wxs",
    "packaging/installer/Setup.en-us.wxl",
    "packaging/installer/SetupTheme.xml",
    "assets/branding/masters/nagumix-logo-light-original.png",
    "assets/legal/third-party/WiX-7.0.0-LICENSE.txt",
    "assets/legal/third-party/libffi-3.8.3-LICENSE.txt",
    "assets/legal/third-party/CPython-3.12.16-NOTICES.txt",
    "assets/legal/THIRD-PARTY-NOTICES.txt",
)


def run_git(*args):
    return subprocess.run(
        ["git", *args], cwd=ROOT, check=True, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    ).stdout.strip()


def digest(relative):
    return sha256((ROOT / relative).read_bytes()).hexdigest()


def main():
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    status = run_git("status", "--short", "--untracked-files=all").splitlines()
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    source_manifest_path = Path(sys.argv[1]).resolve()
    source_manifest = json.loads(source_manifest_path.read_text(encoding="utf-8"))
    if source_manifest["version"] != project["project"]["version"]:
        raise SystemExit("Source manifest version does not match pyproject.toml")
    if source_manifest["source_tree"] != run_git("write-tree"):
        raise SystemExit("Source manifest tree no longer matches the staged tree")
    payload = {
        "artifact_kind": source_manifest["candidate_status"],
        "built_at_utc": datetime.now(timezone.utc).isoformat(),
        "version": project["project"]["version"],
        "source_tree": source_manifest["source_tree"],
        "source_manifest": source_manifest_path.name,
        "source_manifest_sha256": sha256(source_manifest_path.read_bytes()).hexdigest(),
        "source_archive": source_manifest["source_archive"],
        "source_archive_sha256": source_manifest["source_archive_sha256"],
        "windows_prerequisite": "Microsoft Visual C++ v14 Redistributable (x64)",
        "microsoft_runtime_bundled": False,
        "hevc_heif_decoder_bundled": False,
        "intended_tag": source_manifest["intended_tag"],
        "intended_source_url": source_manifest["intended_source_url"],
        "source_url_verified": source_manifest["source_url_verified"],
        "input_sha256": {path: digest(path) for path in INPUTS},
        "python": sys.version,
        "platform": platform.platform(),
        "tools": {name: version(name) for name in
                  ("pyinstaller", "pyinstaller-hooks-contrib", "Pillow", "wxPython")},
        "uv": os.environ.get("UV_VERSION", "not recorded"),
    }
    if not os.environ.get("NAGUMIX_CI_COMMIT"):
        payload.update(source_head=run_git("rev-parse", "HEAD"),
                       source_branch=run_git("branch", "--show-current"), source_status=status)
    OUTPUT.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
