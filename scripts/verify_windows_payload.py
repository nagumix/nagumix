"""Verify runtime notices and native exclusions from a Windows candidate."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path


# Pin the reviewed notice bytes independently of both the checkout and the bundle.
RUNTIME_COMPONENTS = {
    "python312.dll", "libcrypto-3-x64.dll", "libssl-3-x64.dll", "_hashlib.pyd",
    "_ssl.pyd", "_decimal.pyd", "pyexpat.pyd", "_elementtree.pyd", "_bz2.pyd",
    "_lzma.pyd", "unicodedata.pyd",
}


def verify_runtime_notices(bundle, names):
    legal = bundle / "_internal/assets/legal"

    def require(component, filename, digest):
        relative = f"third-party/{filename}"
        notice = legal / relative
        if not notice.is_file() or sha256(notice.read_bytes()).hexdigest() != digest:
            raise SystemExit(f"Missing or incorrect {component} notice: {notice}")
        index = legal / "THIRD-PARTY-NOTICES.txt"
        entry = f"{component}: {relative}"
        if not index.is_file() or entry not in (
            line.strip() for line in index.read_text(encoding="utf-8").splitlines()
        ):
            raise SystemExit(f"Missing notice entry in {index}: {entry}")

    for name in names:
        if name.startswith("libffi") and name.endswith(".dll") and name != "libffi-8.dll":
            raise SystemExit(f"Unexpected libffi DLL, review version and notices: {name}")
    if "libffi-8.dll" in names:
        require("libffi 3.8.3", "libffi-3.8.3-LICENSE.txt",
                "17b64dc60f3b6897a60f971e288b973f655c2edcdf08b25f3c3dd5549857881c")
    if names & RUNTIME_COMPONENTS:
        require("CPython 3.12.16 native components", "CPython-3.12.16-NOTICES.txt",
                "514d159821bc9fc61a31ab99aff12537ea3b58205ef94d927117f4ce2d926067")


def verify_payload(bundle, output):
    bundle = Path(bundle).resolve(strict=True)
    all_files = [path for path in bundle.rglob("*") if path.is_file()]
    forbidden_names = {
        "msvcp140.dll",
        "vcruntime140.dll",
        "vcruntime140_1.dll",
        "ucrtbase.dll",
        "ffmpeg.exe",
        "ffprobe.exe",
    }
    forbidden_prefixes = (
        "api-ms-win-",
        "libheif-",
        "libde265-",
        "libx265-",
        "libgcc_s_seh-",
        "libstdc++-",
        "libwinpthread-",
        "_pillow_heif",
        "avcodec-",
        "avdevice-",
        "avfilter-",
        "avformat-",
        "avutil-",
        "swresample-",
        "swscale-",
        "libavcodec",
        "libavdevice",
        "libavfilter",
        "libavformat",
        "libavutil",
        "libswresample",
        "libswscale",
    )
    forbidden = []
    for path in all_files:
        name = path.name.casefold()
        if name in forbidden_names or name.startswith(forbidden_prefixes):
            forbidden.append(path)
    if forbidden:
        raise SystemExit(
            "Excluded Microsoft runtime, HEVC or FFmpeg payload found: "
            + ", ".join(str(path.relative_to(bundle)) for path in forbidden)
        )

    verify_runtime_notices(bundle, {path.name.casefold() for path in all_files})
    report = {
        "bundle": bundle.name,
        "microsoft_runtime_bundled": False,
        "hevc_heif_decoder_bundled": False,
        "excluded_native_files_found": [],
        "file_count": len(all_files),
    }
    output = Path(output).resolve()
    output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return output


def main():
    parser = ArgumentParser()
    parser.add_argument("bundle", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(verify_payload(args.bundle, args.output))


if __name__ == "__main__":
    main()
