"""Verify excluded native components are absent from a Windows candidate."""

from argparse import ArgumentParser
import json
from pathlib import Path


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
