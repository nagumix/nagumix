"""Check the actual interpreter selected for a native build or test run."""

import os
from pathlib import Path
import platform
import re
import sys


def main():
    pin = (Path(__file__).resolve().parents[1] / ".python-version").read_text(
        encoding="ascii"
    ).strip()
    if not re.fullmatch(r"3\.12\.(0|[1-9][0-9]*)", pin):
        raise SystemExit("Expected an exact stable Python 3.12.x pin")
    machine = platform.machine()
    print(platform.python_implementation(), platform.python_version(), sys.platform,
          machine, sys.executable, "base", sys.base_prefix)
    if sys.implementation.name != "cpython" or platform.python_version() != pin:
        raise SystemExit(f"Expected CPython {pin}")
    if sys.maxsize <= 2**32 or (sys.platform, machine) not in {
        ("win32", "AMD64"), ("linux", "x86_64")
    }:
        raise SystemExit("Expected native x64 Python on Windows or Linux")
    if sys.platform == "linux" and platform.libc_ver()[0] != "glibc":
        raise SystemExit("Expected GNU libc on Linux")
    install_dir = os.environ.get("UV_PYTHON_INSTALL_DIR")
    if install_dir and not Path(sys.base_prefix).resolve().is_relative_to(Path(install_dir).resolve()):
        raise SystemExit("Python is outside the managed installation directory")


if __name__ == "__main__":
    main()
