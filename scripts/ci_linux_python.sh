#!/usr/bin/env bash
set -euo pipefail

uv=$1
version=$("$uv" --version)
echo "$version"
[[ $version == "uv $UV_VERSION" || $version == "uv $UV_VERSION "* ]]
pin=$(cat .python-version)
[[ $pin =~ ^3\.12\.(0|[1-9][0-9]*)$ ]] || { echo 'Expected a stable Python 3.12.x pin' >&2; exit 1; }
request="cpython-$pin-linux-x86_64-gnu"
export UV_PYTHON_INSTALL_DIR="$PWD/.cache/ci-python"
export UV_PYTHON_DOWNLOADS=never
UV_PYTHON_DOWNLOADS=manual "$uv" python install --no-bin "$request"
"$uv" sync --managed-python --python "$request" --locked --no-build --no-dev --no-install-project
.venv/bin/python scripts/check_python.py
