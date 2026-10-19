"""Create a deterministic archive and manifest for the staged source tree."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import subprocess
import tomllib
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parents[1]
FIXED_ZIP_TIME = (1980, 1, 1, 0, 0, 0)


def run_git(*args, text=True):
    return subprocess.run(
        ["git", *args], cwd=ROOT, check=True, text=text,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    ).stdout


def project_version():
    metadata = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return metadata["project"]["version"]


def staged_tree():
    return run_git("write-tree").strip()


def require_index_matches_worktree():
    changed = run_git("diff", "--name-only").splitlines()
    if changed:
        raise SystemExit(
            "Tracked working-tree changes are not staged: " + ", ".join(changed)
        )


def index_entries():
    raw = run_git("ls-files", "--cached", "--stage", "-z", text=False)
    entries = []
    for part in raw.split(b"\0"):
        if not part:
            continue
        metadata, encoded_path = part.split(b"\t", 1)
        mode = metadata.split(b" ", 1)[0].decode("ascii")
        entries.append((mode, encoded_path.decode("utf-8")))
    return entries


def index_bytes(path):
    return run_git("show", f":{path}", text=False)


def require_committed_source(expected_commit):
    """CI source must be precisely the checkout GitLab selected, never a staged draft."""
    head = run_git("rev-parse", "HEAD").strip()
    tree = run_git("rev-parse", "HEAD^{tree}").strip()
    if head != expected_commit or staged_tree() != tree:
        raise SystemExit("CI commit/index mismatch")
    require_index_matches_worktree()
    if run_git("ls-files", "--others", "--exclude-standard", "-z", text=False):
        raise SystemExit("Unexpected untracked CI source files")
    return tree


def create_source_inputs(output_directory, ci_commit=None):
    require_index_matches_worktree()
    if ci_commit:
        require_committed_source(ci_commit)
    version = project_version()
    tree = staged_tree()
    tag = f"v{version}"
    output = Path(output_directory).resolve()
    if output.exists():
        raise SystemExit(f"Refusing to replace existing candidate directory: {output}")
    output.mkdir(parents=True)

    archive = output / f"NaguMIX-{version}-source.zip"
    prefix = PurePosixPath(f"NaguMIX-{version}")
    files = []
    with ZipFile(archive, "w", compression=ZIP_DEFLATED, compresslevel=9) as bundle:
        for mode, path in index_entries():
            content = index_bytes(path)
            files.append({"path": path, "sha256": sha256(content).hexdigest()})
            info = ZipInfo(str(prefix / PurePosixPath(path)), FIXED_ZIP_TIME)
            info.compress_type = ZIP_DEFLATED
            permissions = 0o100755 if mode == "100755" else 0o100644
            info.external_attr = permissions << 16
            bundle.writestr(info, content, compresslevel=9)

    manifest = {
        "candidate_status": ("unsigned CI development candidate; acceptance pending"
                             if ci_commit else "local diagnostic candidate; not distributed"),
        "version": version,
        "intended_tag": tag,
        "intended_source_url": f"https://github.com/nagumix/nagumix/tree/{tag}",
        "source_url_verified": False,
        "source_tree": tree,
        "source_archive": archive.name,
        "source_archive_sha256": sha256(archive.read_bytes()).hexdigest(),
        "file_count": len(files),
        "files": files,
    }
    if not ci_commit:
        manifest["source_head"] = run_git("rev-parse", "HEAD").strip()
    manifest_path = output / "SOURCE-MANIFEST.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest_path


def main():
    parser = ArgumentParser()
    parser.add_argument("output_directory", type=Path)
    parser.add_argument("--ci-commit")
    args = parser.parse_args()
    print(create_source_inputs(args.output_directory, args.ci_commit))


if __name__ == "__main__":
    main()
