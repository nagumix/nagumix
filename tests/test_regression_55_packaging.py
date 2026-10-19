"""Focused frozen-path and packaging-definition checks."""

from pathlib import Path
import logging
import json
import os
import tempfile
import unittest
from unittest import mock
from zipfile import ZipFile

from src import runtime_paths
from src.app import configure_logging
from src.settings_manager import SettingsManager
from src.package_diagnostics import write_package_diagnostics
from scripts import prepare_release_inputs


ROOT = Path(__file__).resolve().parents[1]


class FrozenRuntimePathTests(unittest.TestCase):
    def test_source_settings_path_preserves_cwd_behavior(self):
        with mock.patch.object(runtime_paths.sys, "frozen", False, create=True):
            self.assertEqual(runtime_paths.settings_path(), Path("nagumix_settings.ini"))

    def test_frozen_settings_are_isolated_from_cwd_and_round_trip(self):
        with tempfile.TemporaryDirectory() as user_root, tempfile.TemporaryDirectory() as cwd:
            old = os.getcwd()
            try:
                os.chdir(cwd)
                with (mock.patch.object(runtime_paths.sys, "frozen", True, create=True),
                      mock.patch.dict(os.environ, {"LOCALAPPDATA": user_root})):
                    manager = SettingsManager()
                    manager.set_setting("Test", "key", "packaged")
                    manager.save()
                    expected = Path(user_root) / "NaguMIX" / "nagumix_settings.ini"
                    self.assertEqual(Path(manager.loaded_path), expected)
                    self.assertTrue(expected.is_file())
                    self.assertFalse((Path(cwd) / "nagumix_settings.ini").exists())
                    self.assertEqual(SettingsManager().get_setting("Test", "key"), "packaged")
            finally:
                os.chdir(old)

    def test_frozen_logging_works_without_console_streams(self):
        with tempfile.TemporaryDirectory() as user_root:
            with (mock.patch.object(runtime_paths.sys, "frozen", True, create=True),
                  mock.patch.dict(os.environ, {"LOCALAPPDATA": user_root}),
                  mock.patch.object(runtime_paths.sys, "stdout", None),
                  mock.patch.object(runtime_paths.sys, "stderr", None)):
                path = configure_logging()
                logging.getLogger().warning("packaged diagnostic")
                logging.shutdown()
                self.assertEqual(path, Path(user_root) / "NaguMIX" / "nagumix.log")
                self.assertIn("packaged diagnostic", path.read_text(encoding="utf-8"))
        configure_logging()


class PackagingDefinitionTests(unittest.TestCase):
    def test_spec_collects_required_assets_and_is_windowed_one_folder(self):
        spec = (ROOT / "packaging" / "nagumix-windows.spec").read_text(encoding="utf-8")
        for name in ("branding", "icons", "legal"):
            self.assertIn(f'assets / "{name}"', spec)
        self.assertIn("console=False", spec)
        self.assertIn("COLLECT(", spec)
        self.assertIn("SOURCE-MANIFEST.json", spec)
        for name in ("msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll"):
            self.assertIn(name, spec)
        for name in ("libheif-", "libde265-", "libx265-", "libwinpthread-"):
            self.assertIn(name, spec)
        self.assertIn("excluded_names", spec)
        self.assertIn("excluded_prefixes", spec)
        self.assertIn("hiddenimports=[]", spec)

    def test_windows_build_uses_canonical_version_and_distinct_candidate_path(self):
        script = (ROOT / "scripts" / "build_windows.ps1").read_text(encoding="utf-8")
        self.assertNotIn("NaguMIX-0.1.0-windows-x64.zip", script)
        self.assertIn("pyproject.toml", script)
        self.assertIn("dist\\candidates", script)
        self.assertIn("prepare_release_inputs.py", script)
        self.assertIn("verify_windows_payload.py", script)

    def test_default_dependencies_and_payload_omit_hevc_implementation(self):
        import tomllib
        metadata = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertNotIn(
            "pillow-heif",
            {requirement.split("=")[0].split(">")[0] for requirement in metadata["project"]["dependencies"]},
        )
        verifier = (ROOT / "scripts" / "verify_windows_payload.py").read_text(
            encoding="utf-8"
        )
        for name in ("libheif-", "libde265-", "libx265-", "_pillow_heif"):
            self.assertIn(name, verifier)

    def test_release_input_version_comes_from_project_metadata(self):
        metadata = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn(f'version = "{prepare_release_inputs.project_version()}"', metadata)

    def test_release_inputs_capture_the_exact_staged_tree(self):
        with tempfile.TemporaryDirectory() as temporary:
            manifest_path = prepare_release_inputs.create_source_inputs(
                Path(temporary) / "candidate"
            )
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["source_tree"], prepare_release_inputs.staged_tree())
            self.assertFalse(manifest["source_url_verified"])
            archive = manifest_path.parent / manifest["source_archive"]
            self.assertEqual(prepare_release_inputs.sha256(archive.read_bytes()).hexdigest(),
                             manifest["source_archive_sha256"])
            with ZipFile(archive) as source_zip:
                prefix = f'NaguMIX-{manifest["version"]}/'
                self.assertTrue(all(name.startswith(prefix) for name in source_zip.namelist()))

    def test_package_diagnostics_decode_pixels_and_find_resources(self):
        with tempfile.TemporaryDirectory() as temporary:
            from PIL import Image
            source = Path(temporary) / "alpha.png"
            report = Path(temporary) / "report.json"
            Image.new("RGBA", (3, 2), (10, 20, 30, 40)).save(source)
            gif = ROOT / "tests" / "fixtures" / "regression_27_random_seek.gif"
            self.assertEqual(write_package_diagnostics(report, [source, gif]), 0)
            import json
            payload = json.loads(report.read_text(encoding="utf-8"))
            self.assertEqual(payload["images"][0]["size"], [3, 2])
            self.assertEqual(payload["images"][0]["mode"], "RGBA")
            self.assertGreater(payload["images"][1]["frame_count"], 1)
            self.assertTrue(payload["images"][1]["frame_2_rgba_sha256"])
            self.assertTrue(all(payload["resources"].values()))


if __name__ == "__main__":
    unittest.main()
