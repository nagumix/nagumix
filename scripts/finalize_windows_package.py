"""Validate completed archives and record hashes; never marks acceptance complete."""
from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile

import os
import tempfile
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.prepare_release_inputs import require_committed_source
from scripts.verify_windows_payload import verify_payload


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def verify_archive(archive, expected):
    with ZipFile(archive) as zipped:
        files = [entry for entry in zipped.infolist() if not entry.is_dir()]
        if len(files) != len(expected) or {entry.filename for entry in files} != set(expected):
            raise ValueError("Archive file set differs from manifest/folder")
        for entry in files:
            if sha256(zipped.read(entry)).hexdigest() != expected[entry.filename]:
                raise ValueError(f"Archive content mismatch: {entry.filename}")


def finalize(candidate, ci_commit, require_installer=False):
    tree = require_committed_source(ci_commit)
    candidate = Path(candidate)
    manifest = json.loads((candidate / "SOURCE-MANIFEST.json").read_text(encoding="utf-8"))
    if manifest["source_tree"] != tree or manifest["source_url_verified"]:
        raise ValueError("Unexpected source tree or public source claim")
    archive = candidate / manifest["source_archive"]
    if digest(archive) != manifest["source_archive_sha256"]:
        raise ValueError("Source archive checksum mismatch")
    expected = {f'NaguMIX-{manifest["version"]}/{entry["path"]}': entry["sha256"]
                for entry in manifest["files"]}
    verify_archive(archive, expected)
    bundle = candidate / "NaguMIX"
    with tempfile.TemporaryDirectory() as scratch:
        report_path = Path(scratch) / "payload.json"
        verify_payload(bundle, report_path)
        report = json.loads(report_path.read_text())
    embedded = json.loads((bundle / "_internal/PAYLOAD-PROVENANCE.json").read_text())
    if (candidate / "PAYLOAD-PROVENANCE.json").read_bytes() != (bundle / "_internal/PAYLOAD-PROVENANCE.json").read_bytes():
        raise ValueError("Payload report mismatch")
    if report != {**embedded, "file_count": embedded["file_count"] + 1}:
        raise ValueError("Payload changed after initial verification")
    files = {p.relative_to(candidate).as_posix(): digest(p)
             for p in bundle.rglob("*") if p.is_file()}
    verify_archive(candidate / f'NaguMIX-{manifest["version"]}-windows-x64.zip', files)
    (candidate / "BUNDLE-MANIFEST.json").write_text(json.dumps(files, indent=2) + "\n", encoding="utf-8")
    installer_metadata = candidate / "INSTALLER-METADATA.json"
    if require_installer and not installer_metadata.is_file():
        raise ValueError("Installer provenance missing")
    if require_installer:
        proof = json.loads(installer_metadata.read_text(encoding="utf-8"))
        if (proof["source_tree"] != tree or proof["source_url_verified"] or
                proof["bundle_manifest_sha256"] != digest(candidate / "BUNDLE-MANIFEST.json") or
                proof["source_manifest_sha256"] != digest(candidate / "SOURCE-MANIFEST.json")):
            raise ValueError("Installer provenance mismatch")
        for suffix in (".msi", "-setup.exe"):
            installer = candidate / f'NaguMIX-{manifest["version"]}-windows-x64{suffix}'
            if not installer.is_file() or installer.stat().st_size == 0:
                raise ValueError("Installer artifact missing")
    artifacts = {p.name: digest(p) for p in sorted(candidate.iterdir())
                 if p.is_file() and p.name != "SHA256SUMS.txt"}
    (candidate / "SHA256SUMS.txt").write_text(
        "".join(f"{checksum}  {name}\n" for name, checksum in artifacts.items()), encoding="utf-8")


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--require-installer", action="store_true")
    args = parser.parse_args()
    finalize(args.candidate, os.environ["NAGUMIX_CI_COMMIT"], args.require_installer)
