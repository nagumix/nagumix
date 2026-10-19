"""Prepare WiX source from an accepted CI payload; never build or run binaries."""
from argparse import ArgumentParser
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import re
import sys
from urllib.parse import urlsplit
from uuid import UUID, uuid5
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.finalize_windows_package import digest
from scripts.verify_windows_payload import verify_payload

WXS = "http://wixtoolset.org/schemas/v4/wxs"
ET.register_namespace("", WXS)
OFFICIAL_HOSTS = {"download.visualstudio.microsoft.com", "download.microsoft.com"}
USER_COMPONENT_NAMESPACE = UUID("5365d071-8df3-499b-bac6-ce9ea583d20a")


def version_tuple(value):
    if not re.fullmatch(r"\d+\.\d+\.\d+\.\d+", value):
        raise ValueError("Expected a four-part numeric runtime version")
    return tuple(map(int, value.split(".")))


def validate_runtime(runtime):
    url = urlsplit(runtime["url"])
    if (url.scheme != "https" or url.hostname not in OFFICIAL_HOSTS or
            url.username or url.password or url.fragment or
            any(c in runtime["url"] for c in ('"', "<", ">", "\r", "\n"))):
        raise ValueError("Runtime must use a resolved official Microsoft HTTPS URL")
    version = version_tuple(runtime["version"])
    if version[0] != 14 or version < (14, 51, 0, 0):
        raise ValueError("Runtime predates the observed MSVC 14.51 payload toolchain")
    if runtime["signature_status"] != "Valid" or runtime["publisher"] != "Microsoft Corporation":
        raise ValueError("Runtime signature/publisher not verified")
    if not re.fullmatch(r"[a-fA-F0-9]{128}", runtime["sha512"]) or runtime["size"] <= 0:
        raise ValueError("Invalid remote runtime identity")
    return version


def present_condition(version):
    """Burn uses numeric registry DWORDs, including the revision; never string order."""
    major, minor, build, revision = version
    return (f"VCInstalled = 1 AND VCMajor = {major} AND (VCMinor > {minor} OR "
            f"(VCMinor = {minor} AND (VCBld > {build} OR "
            f"(VCBld = {build} AND VCRbld >= {revision}))))")


def file_id(path):
    return "F" + sha256(path.encode("utf-8")).hexdigest()[:32]


def accepted_files(candidate):
    candidate = Path(candidate).resolve(strict=True)
    if (candidate / "NaguMIX").is_symlink() or (candidate / "NaguMIX").is_junction():
        raise ValueError("Linked payload root is not an installer input")
    expected = json.loads((candidate / "BUNDLE-MANIFEST.json").read_text(encoding="utf-8"))
    actual = {}
    for path in (candidate / "NaguMIX").rglob("*"):
        if path.is_symlink() or path.is_junction():
            raise ValueError("Links are not installer inputs")
        if path.is_file():
            actual[path.relative_to(candidate).as_posix()] = digest(path)
    if actual != expected:
        raise ValueError("Payload differs from accepted CI bundle manifest")
    for name in expected:
        path = PurePosixPath(name)
        if (not name.startswith("NaguMIX/") or ".." in path.parts or
                "\\" in name or ":" in name or path.is_absolute()):
            raise ValueError("Unsafe payload path")
    if "NaguMIX/NaguMIX.exe" not in expected:
        raise ValueError("Application entry point absent")
    return expected


def inspect_linkers(candidate, expected, runtime_version):
    import pefile
    families = set()
    for name in expected:
        path = Path(candidate) / name
        if path.suffix.lower() not in (".exe", ".dll", ".pyd"):
            continue
        pe = pefile.PE(str(path), fast_load=True)
        try:
            family = (pe.OPTIONAL_HEADER.MajorLinkerVersion, pe.OPTIONAL_HEADER.MinorLinkerVersion)
            families.add(family)
            # MSVC's 14.x family has a shared v14 runtime. A newer family's
            # build must be reviewed instead of inheriting an obsolete baseline.
            if family[0] == 14 and family > runtime_version[:2]:
                raise ValueError(f"Runtime is older than payload linker: {name}")
        finally:
            pe.close()
    return sorted(families)


def prepare(candidate, runtime, output):
    candidate, output = Path(candidate).resolve(strict=True), Path(output)
    minimum = validate_runtime(runtime)
    expected = accepted_files(candidate)
    output.mkdir(parents=True, exist_ok=False)
    verify_payload(candidate / "NaguMIX", output / "payload-check.json")
    families = inspect_linkers(candidate, expected, minimum)
    root = ET.Element(f"{{{WXS}}}Wix")
    fragment = ET.SubElement(root, f"{{{WXS}}}Fragment")
    install = ET.SubElement(fragment, f"{{{WXS}}}DirectoryRef", Id="INSTALLFOLDER")
    group = ET.SubElement(fragment, f"{{{WXS}}}ComponentGroup", Id="AcceptedPayload")
    directories = {(): install}
    for name in sorted(expected):
        relative = PurePosixPath(name).relative_to("NaguMIX")
        parts = ()
        for part in relative.parts[:-1]:
            parent = parts
            parts = (*parts, part)
            if parts not in directories:
                directories[parts] = ET.SubElement(directories[parent], f"{{{WXS}}}Directory",
                    Id="D" + file_id("/".join(parts))[1:], Name=part)
        ident = file_id(name)
        # Profile files require HKCU key paths (ICE38). Their component GUIDs must
        # be explicit and stable across versions, independent of temporary paths.
        component = ET.SubElement(directories[parts], f"{{{WXS}}}Component", Id="C" + ident[1:],
                                  Guid=str(uuid5(USER_COMPONENT_NAMESPACE, name)))
        ET.SubElement(component, f"{{{WXS}}}File", Id=ident, Source=str(candidate / name),
                      Name=relative.name)
        ET.SubElement(component, f"{{{WXS}}}RegistryValue", Root="HKCU",
                      Key=r"Software\NaguMIX\Installer\Files", Name=ident,
                      Type="integer", Value="1", KeyPath="yes")
        ET.SubElement(group, f"{{{WXS}}}ComponentRef", Id="C" + ident[1:])
    # ICE64: remove only empty binary directories, never recursively delete user
    # content. The settings directory is outside this tree and is never authored.
    cleanup = next(root.iter(f"{{{WXS}}}Component"))
    for parts, directory in directories.items():
        directory_id = "INSTALLFOLDER" if not parts else directory.attrib["Id"]
        ET.SubElement(cleanup, f"{{{WXS}}}RemoveFolder", Id="R" + directory_id,
                      Directory=directory_id, On="uninstall")
    ET.SubElement(cleanup, f"{{{WXS}}}RemoveFolder", Id="RUserProgramsFolder",
                  Directory="UserProgramsFolder", On="uninstall")
    ET.indent(root)
    ET.ElementTree(root).write(output / "Payload.wxs", encoding="utf-8", xml_declaration=True)
    definitions = {"RuntimeMinimum": runtime["version"], "RuntimePresent": present_condition(minimum),
                   "RuntimeUrl": runtime["url"], "RuntimeSha512": runtime["sha512"], "RuntimeSize": str(runtime["size"])}
    # Processing instructions contain raw text. The WiX preprocessor escapes
    # definitions when expanding them into XML attributes.
    (output / "Runtime.wxi").write_text(
        '<Include xmlns="http://wixtoolset.org/schemas/v4/wxs">\n' +
        "".join(f'  <?define {key} = "{value}" ?>\n' for key, value in definitions.items()) +
        '</Include>\n', encoding="utf-8")
    source = json.loads((candidate / "SOURCE-MANIFEST.json").read_text(encoding="utf-8"))
    metadata = {"source_tree": source["source_tree"],
                "installation_scope": "perUser", "default_no_elevate": True,
                "all_users_enabled": False, "install_directory": r"%LOCALAPPDATA%\Programs\NaguMIX",
                "source_manifest_sha256": digest(candidate / "SOURCE-MANIFEST.json"),
                "bundle_manifest_sha256": digest(candidate / "BUNDLE-MANIFEST.json"),
                "runtime": runtime, "runtime_baseline_kind": "conservative approved Microsoft package, not earliest compatible version",
                "payload_linker_families": families, "wix": "7.0.0", "dotnet_sdk": "8.0.425",
                "acceptance": "pending hosted and clean-machine verification", "source_url_verified": False}
    (output / "INSTALLER-METADATA.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")


def verify_extracted(candidate, decompiled):
    """Compare every MSI File entry's extracted bytes with the accepted payload."""
    expected = accepted_files(candidate)
    decompiled = Path(decompiled).resolve(strict=True)
    root = ET.parse(decompiled)
    package = root.find(f"{{{WXS}}}Package")
    if package is None or package.attrib.get("Scope") != "perUser":
        raise ValueError("Extracted MSI must have fixed per-user scope")
    if any(n.attrib.get("Root") != "HKCU" for n in root.iter(f"{{{WXS}}}RegistryValue")):
        raise ValueError("Extracted MSI writes outside HKCU")
    found = {}
    for node in root.iter(f"{{{WXS}}}File"):
        source = Path(node.attrib["Source"])
        if not source.is_absolute():
            source = decompiled.parent / source
        found[node.attrib["Id"]] = digest(source)
    if found != {file_id(name): value for name, value in expected.items()}:
        raise ValueError("Extracted MSI payload differs from accepted CI bytes")


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--runtime", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--decompiled", type=Path)
    args = parser.parse_args()
    if os.environ.get("GITLAB_CI") != "true" or os.environ.get("NAGUMIX_WINDOWS_INSTALLER") != "1":
        raise SystemExit("Installer source preparation is restricted to the opted-in CI job")
    if args.decompiled:
        verify_extracted(args.candidate, args.decompiled)
    else:
        prepare(args.candidate, json.loads(args.runtime.read_text(encoding="utf-8-sig")), args.output)
