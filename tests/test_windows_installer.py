"""Bounded installer policy/source checks; no compiler, downloader or GUI execution."""
from hashlib import sha256
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

from scripts import windows_installer_inputs as installer
from scripts.write_build_metadata import INPUTS

ROOT = Path(__file__).resolve().parents[1]
W = {"w": installer.WXS, "bal": installer.WXS + "/bal", "util": installer.WXS + "/util"}


def runtime(**changes):
    return {"url": "https://download.visualstudio.microsoft.com/example/vc_redist.x64.exe",
            "version": "14.51.36247.0", "sha512": "a" * 128, "size": 100,
            "signature_status": "Valid", "publisher": "Microsoft Corporation", **changes}


class InstallerPolicyTests(unittest.TestCase):
    def test_numeric_registry_condition_for_representative_states(self):
        condition = installer.present_condition((14, 51, 36247, 1))
        python = re.sub(r"(?<![><=])=(?!=)", "==", condition).replace("AND", "and").replace("OR", "or")
        for installed, version, expected in (
            (0, (0, 0, 0, 0), False), (0, (14, 51, 36247, 1), False),  # missing / x86-only
            (1, (14, 29, 30157, 0), False), (1, (14, 51, 36247, 0), False),
            (1, (14, 51, 36247, 1), True), (1, (14, 51, 36247, 2), True),
            (1, (14, 51, 40000, 0), True), (1, (14, 52, 1, 0), True),
            (1, (14, 100, 1, 0), True), (1, (15, 0, 0, 0), False)):
            with self.subTest(installed=installed, version=version):
                values = dict(zip(("VCMajor", "VCMinor", "VCBld", "VCRbld"), version), VCInstalled=installed)
                self.assertEqual(eval(python, {"__builtins__": {}}, values), expected)

    def test_rejects_unverified_or_non_microsoft_runtime_and_bad_version(self):
        for change in ({"url": "https://example.com/vc.exe"}, {"url": "http://download.microsoft.com/a"},
                       {"url": "https://download.microsoft.com/a?x=\"bad\""},
                       {"signature_status": "UnknownError"}, {"publisher": "Someone else"},
                       {"version": "14.50.1.0"}, {"version": "v14.51.36247.0"}, {"sha512": "a" * 64}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                installer.validate_runtime(runtime(**change))

    def test_native_search_consent_and_return_code_configuration(self):
        bundle = ET.parse(ROOT / "packaging/installer/Bundle.wxs")
        searches = [n for n in bundle.findall(".//util:RegistrySearch", W) if n.attrib["Key"].endswith("\\x64")]
        self.assertEqual({n.attrib["Value"] for n in searches}, {"Installed", "Major", "Minor", "Bld", "Rbld"})
        self.assertTrue(all(n.attrib["Bitness"] == "always64" and n.attrib["Key"].endswith("\\x64") for n in searches))
        package = bundle.find(".//w:ExePackage", W)
        self.assertEqual(package.attrib["InstallArguments"], "/install /norestart")
        self.assertEqual(package.attrib["InstallCondition"], "WixBundleUILevel = 4 AND NoElevate = 0")
        policy = bundle.find('.//w:Variable[@Name="NoElevate"]', W)
        self.assertEqual(policy.attrib["Value"], "1")
        self.assertEqual(policy.attrib[f'{{{W["bal"]}}}Overridable'], "yes")
        self.assertEqual(package.attrib["Permanent"], "yes")
        payload = package.find("w:ExePackagePayload", W)
        self.assertEqual(payload.attrib["Compressed"], "no")
        self.assertNotIn("SourceFile", payload.attrib)
        codes = {n.attrib.get("Value"): n.attrib["Behavior"] for n in package.findall("w:ExitCode", W)}
        self.assertEqual(codes, {"0": "success", "3010": "scheduleReboot", "1641": "forceReboot", None: "error"})
        for code in (1602, 1223, 1603, 1638):  # cancel, elevation denied, failure, newer-version race
            self.assertEqual(codes.get(str(code), codes[None]), "error")
        conditions = bundle.findall(".//bal:Condition", W)
        self.assertTrue(any(n.attrib["Condition"] == "WixBundleAuthoredScope = 4" for n in conditions))
        self.assertTrue(any("RuntimePresent" in n.attrib["Condition"] and "WixBundleUILevel = 4" in n.attrib["Condition"] for n in conditions))
        no_elevate = next(n.attrib["Condition"] for n in conditions if "RuntimePresent" in n.attrib["Condition"] and "NoElevate" in n.attrib["Condition"])
        expression = no_elevate.replace("$(var.RuntimePresent)", "RuntimePresent")
        expression = expression.replace("=", "==").replace("OR", "or")
        install = package.attrib["InstallCondition"].replace("=", "==").replace("AND", "and")
        for installed in (False, True):
            for runtime_present in (False, True):
                for forbidden in (0, 1):
                    for level in (2, 3, 4):
                        values = dict(WixBundleInstalled=installed, RuntimePresent=runtime_present,
                                      NoElevate=forbidden, WixBundleUILevel=level)
                        allowed = eval(expression, {"__builtins__": {}}, values)
                        planned = eval(install, {"__builtins__": {}}, values)
                        if forbidden and not installed and not runtime_present:
                            self.assertFalse(allowed)
                        if forbidden or level != 4:
                            self.assertFalse(planned)
                        if not forbidden and level == 4:
                            self.assertTrue(planned)
        ui = bundle.find(".//bal:WixStandardBootstrapperApplication", W)
        self.assertNotIn("LaunchTarget", ui.attrib)

    def test_msi_identity_uninstall_and_default_shortcuts(self):
        product = ET.parse(ROOT / "packaging/installer/Product.wxs")
        self.assertEqual(product.find("w:Package", W).attrib["Scope"], "perUser")
        self.assertIsNotNone(product.find('.//w:StandardDirectory[@Id="LocalAppDataFolder"]/w:Directory[@Name="Programs"]/w:Directory[@Id="INSTALLFOLDER"]', W))
        self.assertFalse(product.findall('.//w:StandardDirectory[@Id="ProgramFiles64Folder"]', W))
        self.assertTrue(all(n.attrib["Root"] == "HKCU" for n in product.findall(".//w:RegistryValue", W)))
        self.assertTrue(any(n.attrib["Condition"] == "NOT ALLUSERS" for n in product.findall(".//w:Launch", W)))
        props = product.findall(".//w:ShortcutProperty", W)
        self.assertEqual(len(props), 2)
        self.assertTrue(all(n.attrib == {"Key": "System.AppUserModel.ID", "Value": "nagumix.canvas"} for n in props))
        self.assertEqual(product.find('.//w:Property[@Id="DESKTOPSHORTCUT"]', W).attrib["Value"], "0")
        condition = product.findall(".//w:Launch", W)[-1]
        self.assertIn('REMOVE = "ALL"', condition.attrib["Condition"])
        self.assertIn('VCR_INSTALLED = "#1"', condition.attrib["Condition"])
        self.assertEqual(len(product.findall(".//w:FileSearch", W)), 3)
        for search in product.findall(".//w:DirectorySearch", W):
            file = search.find("w:FileSearch", W)
            self.assertEqual(search.attrib["Path"], "[System64Folder]")
            # Keep the file signature directly on the system-directory locator.
            self.assertEqual(file.attrib.get("Id", search.attrib["Id"]), search.attrib["Id"])
            # An equal-version localized DLL does not match a NULL language.
            self.assertEqual(file.attrib["Languages"], "1033")
            self.assertEqual(file.attrib["MinVersion"], "$(var.RuntimeMinimum)")
            self.assertNotIn("ShortName", file.attrib)
        self.assertFalse(product.findall(".//w:RemoveFile", W))
        text = (ROOT / "packaging/installer/Setup.en-us.wxl").read_text()
        for phrase in ("I accept the license terms", "Offline:", "Settings", "https://aka.ms/vc14/vc_redist.x64.exe"):
            self.assertIn(phrase, text)
        ET.fromstring(text)

    def test_theme_bindings_localization_and_fixed_destination(self):
        theme_path = ROOT / "packaging/installer/SetupTheme.xml"
        theme = ET.parse(theme_path)
        ns = {"t": "http://wixtoolset.org/schemas/v4/thmutil"}
        pages = {p.attrib["Name"]: p for p in theme.findall(".//t:Page", ns)}
        required = {
            "Loading": {"CheckingForUpdatesLabel"}, "Help": {"HelpCloseButton"},
            "Install": {"NaguMIXInstallPath", "EulaHyperlink", "EulaAcceptCheckbox", "InstallButton", "InstallCancelButton",
                        "InstallUpdateButton", "OptionsButton"},
            "Options": {"InstallFolder", "BrowseButton", "WixStdBAScope", "OptionsOkButton", "OptionsCancelButton"},
            "Progress": {"OverallProgressPackageText", "OverallCalculatedProgressbar", "ProgressCancelButton"},
            "Modify": {"RepairButton", "UninstallButton", "ModifyUpdateButton", "ModifyCancelButton"},
            "Success": {"LaunchButton", "SuccessRestartButton", "SuccessCloseButton"},
            "Failure": {"FailureMessageText", "FailureLogFileLink", "FailureRestartButton", "FailureCloseButton"},
        }
        self.assertEqual(set(pages), set(required))
        names = [n.attrib["Name"] for n in theme.iter() if "Name" in n.attrib]
        self.assertEqual(len(names), len(set(names)))
        for page, controls in required.items():
            self.assertTrue(controls <= {n.attrib.get("Name") for n in pages[page].iter()}, page)
        window = theme.find("t:Window", ns)
        version = window.find('t:Label[@Name="InstallVersion"]', ns)
        version_right = int(version.attrib["X"]) + int(version.attrib["Width"])
        for button in theme.findall(".//t:Button", ns):
            if int(button.attrib["X"]) < 0 and int(button.attrib["Y"]) < 0:
                left = int(window.attrib["Width"]) + int(button.attrib["X"]) - int(button.attrib["Width"])
                self.assertLess(version_right, left, button.attrib["Name"])
        for name in ("EulaHyperlink", "EulaAcceptCheckbox", "InstallButton", "InstallCancelButton"):
            control = next(n for n in pages["Install"].iter() if n.attrib.get("Name") == name)
            self.assertEqual(control.attrib["TabStop"], "yes")
        self.assertIsNotNone(pages["Install"].find('.//t:Button[@Name="InstallCancelButton"]/t:CloseWindowAction', ns))
        strings = {n.attrib["Id"]: n.attrib["Value"] for n in
                   ET.parse(ROOT / "packaging/installer/Setup.en-us.wxl").getroot()}
        references = set(re.findall(r"#\(loc\.([^)]+)\)", theme_path.read_text()))
        self.assertFalse(references - strings.keys())
        welcome = " ".join(strings[key] for key in references if key.startswith("Install"))
        for implementation_detail in ("NoElevate", "administrator", "runtime", "just for me"):
            self.assertNotIn(implementation_detail, welcome)
        self.assertIn("[WixBundleVersion]", strings["InstallVersion"])
        product = ET.parse(ROOT / "packaging/installer/Product.wxs")
        destination = product.find('.//w:StandardDirectory[@Id="LocalAppDataFolder"]', W)
        folders = destination.findall(".//w:Directory", W)
        bundle = ET.parse(ROOT / "packaging/installer/Bundle.wxs")
        display = bundle.find('.//w:Variable[@Name="NaguMIXInstallPath"]', W)
        self.assertEqual(display.attrib["Value"], "[LocalAppDataFolder]" + "\\".join(n.attrib["Name"] for n in folders))
        self.assertEqual(display.attrib["Type"], "formatted")
        self.assertNotIn(f'{{{W["bal"]}}}Overridable', display.attrib)
        self.assertFalse(any("NaguMIXInstallPath" in p.attrib["Value"] for p in bundle.findall(".//w:MsiProperty", W)))
        path = pages["Install"].find('t:Editbox[@Name="NaguMIXInstallPath"]', ns)
        self.assertTrue(int(path.attrib["HexStyle"], 16) & 0x0800)  # ES_READONLY
        self.assertIsNone(path.text)  # WiX edit boxes do not format literal text.
        self.assertIsNotNone(pages["Help"].find('t:Label', ns))
        self.assertFalse(pages["Help"].findall('t:Editbox', ns))
        self.assertIn("[NaguMIXRuntimeMinimum]", strings["HelpText"])
        ui = bundle.find(".//bal:WixStandardBootstrapperApplication", W)
        self.assertEqual(ui.attrib["SuppressOptionsUI"], "yes")
        for attribute in ("ThemeFile", "LocalizationFile", "LogoFile"):
            relative = ui.attrib[attribute].removeprefix("$(var.SourceRoot)/")
            self.assertTrue((ROOT / relative).is_file(), relative)
            self.assertIn(relative, INPUTS)
        self.assertEqual({n.attrib["ImageFile"] for n in theme.findall(".//t:ImageControl", ns)}, {"logo.png"})
        # WiX 7 action values differ from older built-in large-theme text bindings.
        for page, prefix in (("Success", "Success"), ("Failure", "Failure")):
            for action, operation in ((4, "Uninstall"), (6, "Install"), (8, "Repair")):
                label = pages[page].find(f'.//t:Text[@Condition="WixBundleAction = {action}"]', ns)
                self.assertEqual(label.text, f"#(loc.{prefix}{operation}Header)")
        self.assertNotIn("runtime", strings["FailureHyperlinkLogText"])
        for condition in ET.parse(ROOT / "packaging/installer/Bundle.wxs").findall(".//bal:Condition", W):
            if "RuntimePresent" in condition.attrib["Condition"]:
                self.assertIn("A required Windows component is missing.", condition.attrib["Message"])
                self.assertIn("https://aka.ms/vc14/vc_redist.x64.exe", condition.attrib["Message"])

    def test_ci_approval_pins_and_no_local_build_entry(self):
        script = (ROOT / "scripts/ci_windows_installer.ps1").read_text()
        for token in ("NAGUMIX_WIX_EULA_ACCEPTED", "NAGUMIX_VC_ACQUISITION_APPROVED", "CI_COMMIT_REF_PROTECTED",
                      "--version 7.0.0", "8.0.425", "-Algorithm SHA512", "Get-AuthenticodeSignature",
                      "--decompiled", "--require-installer", "burn extract", "Microsoft Corporation"):
            self.assertIn(token, script)
        self.assertLess(script.index("NAGUMIX_WIX_EULA_ACCEPTED"), script.index("Receive-MicrosoftFile $sdkUrl"))
        self.assertNotIn("& $runtimeFile", script)
        self.assertNotIn("-g WixToolset", script)


class InstallerInputTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.candidate = self.root / "candidate"
        bundle = self.candidate / "NaguMIX"
        (bundle / "_internal/assets with spaces").mkdir(parents=True)
        (bundle / "NaguMIX.exe").write_bytes(b"synthetic fixture, not an executable")
        (bundle / "_internal/assets with spaces/logo.png").write_bytes(b"fixture")
        self.expected = {p.relative_to(self.candidate).as_posix(): sha256(p.read_bytes()).hexdigest()
                         for p in bundle.rglob("*") if p.is_file()}
        (self.candidate / "BUNDLE-MANIFEST.json").write_text(json.dumps(self.expected))
        (self.candidate / "SOURCE-MANIFEST.json").write_text(json.dumps({"source_tree": "a" * 40}))

    def test_generates_every_accepted_file_and_rejects_changed_extra_or_excluded_files(self):
        with patch.object(installer, "inspect_linkers", return_value=[(14, 51)]):
            installer.prepare(self.candidate, runtime(), self.root / "generated")
        generated = ET.parse(self.root / "generated/Payload.wxs")
        self.assertEqual({n.attrib["Id"] for n in generated.findall(".//w:File", W)},
                         {installer.file_id(name) for name in self.expected})
        components = generated.findall(".//w:Component", W)
        for component in components:
            self.assertNotEqual(component.attrib["Guid"], "*")
            marker = component.find('w:RegistryValue[@KeyPath="yes"]', W)
            self.assertEqual(marker.attrib["Root"], "HKCU")
            self.assertNotIn("KeyPath", component.find("w:File", W).attrib)
        removed = {n.attrib["Directory"] for n in generated.findall(".//w:RemoveFolder", W)}
        self.assertEqual(removed, {"INSTALLFOLDER", "UserProgramsFolder"} |
                         {n.attrib["Id"] for n in generated.findall(".//w:Directory", W)})
        self.assertTrue(all(n.attrib["On"] == "uninstall" for n in generated.findall(".//w:RemoveFolder", W)))
        metadata = json.loads((self.root / "generated/INSTALLER-METADATA.json").read_text())
        self.assertFalse(metadata["source_url_verified"])
        self.assertNotIn("source_commit", metadata)
        self.assertEqual(metadata["installation_scope"], "perUser")
        self.assertTrue(metadata["default_no_elevate"])
        self.assertFalse(metadata["all_users_enabled"])
        (self.candidate / "NaguMIX/NaguMIX.exe").write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError, "Payload differs"):
            installer.accepted_files(self.candidate)
        (self.candidate / "NaguMIX/NaguMIX.exe").write_bytes(b"synthetic fixture, not an executable")
        (self.candidate / "NaguMIX/extra.dll").write_bytes(b"extra")
        with self.assertRaisesRegex(ValueError, "Payload differs"):
            installer.accepted_files(self.candidate)
        (self.candidate / "NaguMIX/extra.dll").unlink()
        for index, name in enumerate(("MSVCP140.dll", "ffmpeg.exe", "avcodec-62.dll")):
            with self.subTest(excluded=name):
                excluded = self.candidate / "NaguMIX" / name
                excluded.write_bytes(b"excluded")
                self.expected[f"NaguMIX/{name}"] = sha256(b"excluded").hexdigest()
                (self.candidate / "BUNDLE-MANIFEST.json").write_text(json.dumps(self.expected))
                with self.assertRaises(SystemExit):
                    installer.prepare(self.candidate, runtime(), self.root / f"excluded-{index}")
                excluded.unlink()
                del self.expected[f"NaguMIX/{name}"]

    def test_verifies_extracted_msi_bytes_and_file_set(self):
        root = ET.Element(f"{{{installer.WXS}}}Wix")
        package = ET.SubElement(root, f"{{{installer.WXS}}}Package", Scope="perUser")
        extracted = self.root / "SourceDir/File"
        extracted.mkdir(parents=True)
        for name in self.expected:
            ident = installer.file_id(name)
            (extracted / ident).write_bytes((self.candidate / name).read_bytes())
            ET.SubElement(package, f"{{{installer.WXS}}}File", Id=ident,
                          Source=f"SourceDir/File/{ident}")
        decompiled = self.root / "decompiled.wxs"
        ET.ElementTree(root).write(decompiled)
        installer.verify_extracted(self.candidate, decompiled)
        package.set("Scope", "perMachine")
        ET.ElementTree(root).write(decompiled)
        with self.assertRaisesRegex(ValueError, "per-user scope"):
            installer.verify_extracted(self.candidate, decompiled)
        package.set("Scope", "perUser")
        marker = ET.SubElement(package, f"{{{installer.WXS}}}RegistryValue", Root="HKLM")
        ET.ElementTree(root).write(decompiled)
        with self.assertRaisesRegex(ValueError, "outside HKCU"):
            installer.verify_extracted(self.candidate, decompiled)
        package.remove(marker)
        ET.ElementTree(root).write(decompiled)
        entry = extracted / installer.file_id("NaguMIX/NaguMIX.exe")
        original = entry.read_bytes()
        entry.write_bytes(b"tampered extracted bytes")
        with self.assertRaisesRegex(ValueError, "Extracted MSI payload"):
            installer.verify_extracted(self.candidate, decompiled)
        entry.write_bytes(original)
        package.remove(package[0])
        ET.ElementTree(root).write(decompiled)
        with self.assertRaisesRegex(ValueError, "Extracted MSI payload"):
            installer.verify_extracted(self.candidate, decompiled)
