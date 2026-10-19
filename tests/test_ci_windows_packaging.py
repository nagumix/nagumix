"""Exercise fail-closed CI provenance and archive verification without a build."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from scripts import prepare_release_inputs as inputs
from scripts import finalize_windows_package as outputs
from scripts.verify_windows_payload import verify_payload


class CommittedSourceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.git("init", "-q")
        (self.root / "pyproject.toml").write_text('[project]\nversion = "0.5.0"\n')
        self.git("add", ".")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                 "commit", "-qm", "fixture")
        self.commit = self.git("rev-parse", "HEAD").strip()
        self.patch = patch.object(inputs, "ROOT", self.root)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, text=True)

    def test_ci_manifest_uses_committed_tree_without_private_commit(self):
        path = inputs.create_source_inputs(self.root / "out", self.commit)
        manifest = json.loads(path.read_text())
        self.assertEqual(manifest["source_tree"], self.git("rev-parse", "HEAD^{tree}").strip())
        self.assertNotIn("source_head", manifest)
        self.assertFalse(manifest["source_url_verified"])
        expected = {f'NaguMIX-0.5.0/{p["path"]}': p["sha256"] for p in manifest["files"]}
        outputs.verify_archive(path.parent / manifest["source_archive"], expected)

    def test_rejects_wrong_commit(self):
        with self.assertRaises(SystemExit):
            inputs.require_committed_source("0" * 40)

    def test_rejects_staged_change(self):
        (self.root / "pyproject.toml").write_text('[project]\nversion = "9.0.0"\n')
        self.git("add", ".")
        with self.assertRaises(SystemExit):
            inputs.require_committed_source(self.commit)

    def test_rejects_unstaged_change(self):
        (self.root / "pyproject.toml").write_text("dirty")
        with self.assertRaises(SystemExit):
            inputs.require_committed_source(self.commit)

    def test_rejects_untracked_source(self):
        (self.root / "unexpected.py").write_text("# unexpected")
        with self.assertRaises(SystemExit):
            inputs.require_committed_source(self.commit)

    def test_finalization_checks_folder_zip_and_hashes(self):
        # Generated output is ignored, as in the CI checkout.
        (self.root / ".git/info/exclude").write_text("out/\n")
        candidate = self.root / "out"
        inputs.create_source_inputs(candidate, self.commit)
        bundle = candidate / "NaguMIX"
        internal = bundle / "_internal"
        internal.mkdir(parents=True)
        (bundle / "NaguMIX.exe").write_bytes(b"synthetic fixture, not an executable")
        verify_payload(bundle, candidate / "PAYLOAD-PROVENANCE.json")
        (internal / "PAYLOAD-PROVENANCE.json").write_bytes((candidate / "PAYLOAD-PROVENANCE.json").read_bytes())
        archive = candidate / "NaguMIX-0.5.0-windows-x64.zip"
        with ZipFile(archive, "w") as zipped:
            for file in bundle.rglob("*"):
                if file.is_file():
                    zipped.write(file, file.relative_to(candidate).as_posix())
        outputs.finalize(candidate, self.commit)
        self.assertIn(sha256(archive.read_bytes()).hexdigest(), (candidate / "SHA256SUMS.txt").read_text())
        with self.assertRaisesRegex(ValueError, "Installer provenance missing"):
            outputs.finalize(candidate, self.commit, require_installer=True)
        outputs.finalize(candidate, self.commit)
        self.assertNotIn("  SHA256SUMS.txt", (candidate / "SHA256SUMS.txt").read_text())
        # A byte changed in the folder must fail against the completed zip.
        (bundle / "NaguMIX.exe").write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError, "Archive content mismatch"):
            outputs.finalize(candidate, self.commit)


class OutputIntegrityTests(unittest.TestCase):
    def test_rejects_wrong_hash_extra_missing_and_duplicate_zip_entries(self):
        for entries in ([('a', b'wrong')], [('b', b'good')], [], [('a', b'good'), ('a', b'good')]):
            with self.subTest(entries=entries), tempfile.TemporaryDirectory() as temporary:
                archive = Path(temporary) / "test.zip"
                with ZipFile(archive, "w") as zipped:
                    for name, data in entries:
                        zipped.writestr(name, data)
                with self.assertRaises(ValueError):
                    outputs.verify_archive(archive, {'a': sha256(b'good').hexdigest()})

    def test_preserves_payload_exclusions(self):
        for name in ('MSVCP140.dll', 'ucrtbase.dll', 'api-ms-win-core.dll',
                     'libheif-1.dll', 'libde265-0.dll', 'libx265-1.dll',
                     'libwinpthread-1.dll', '_pillow_heif.pyd'):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                (root / name).write_bytes(b'forbidden')
                with self.assertRaises(SystemExit):
                    verify_payload(root, root / 'report.json')


if __name__ == '__main__':
    unittest.main()
