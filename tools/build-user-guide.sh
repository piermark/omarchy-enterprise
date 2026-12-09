#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Build the PDF user guide from docs/ (see docs/guide/README.md).
#   tools/build-user-guide.sh OUTPUT.pdf
# Needs python3 with the venv module, network access to PyPI (unless the pinned packages are already
# installed in the active Python) and the Liberation Sans/Mono fonts.
set -euo pipefail
[[ $# -eq 1 ]] || { echo "usage: $0 OUTPUT.pdf" >&2; exit 2; }
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
out=$(realpath -m "$1")
python=python3
if ! python3 -c 'import weasyprint, markdown_it' 2>/dev/null; then
    venv=$(mktemp -d)
    trap 'rm -rf "$venv"' EXIT
    python3 -m venv "$venv"
    "$venv/bin/pip" install --quiet --require-virtualenv -r "$root/docs/guide/requirements.txt"
    python="$venv/bin/python"
fi
cd "$root"
"$python" docs/guide/build.py "$out"
echo "$out"
