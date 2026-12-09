#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# SOURCE-SHA256SUMS lists the SHA-256 of every tracked file except itself, sorted bytewise.
#   tools/source-checksums.sh --write   regenerate SOURCE-SHA256SUMS (run last, after all other changes are committed or staged)
#   tools/source-checksums.sh --check   fail with a diff if SOURCE-SHA256SUMS is stale (used by CI)
# The file contents are read from the working tree; commit first, or run on a clean checkout, for a reproducible result.
set -euo pipefail
mode=${1:-}
[[ $mode == --write || $mode == --check ]] || { echo "usage: $0 --write|--check" >&2; exit 2; }
cd "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export LC_ALL=C
generate() {
    git ls-files -z | sort -z | while IFS= read -r -d '' path; do
        [[ $path == SOURCE-SHA256SUMS ]] && continue
        case $path in *[$'\n\\']*) echo "unsupported file name: $path" >&2; exit 1 ;; esac
        sha256sum -- "$path"
    done
}
tmp=$(mktemp)
trap 'rm -f "$tmp"' EXIT
generate > "$tmp"
if [[ $mode == --write ]]; then
    cp "$tmp" SOURCE-SHA256SUMS
    echo "SOURCE-SHA256SUMS written ($(wc -l < SOURCE-SHA256SUMS) files)"
elif cmp -s "$tmp" SOURCE-SHA256SUMS; then
    echo "SOURCE-SHA256SUMS is up to date ($(wc -l < SOURCE-SHA256SUMS) files)"
else
    diff -u SOURCE-SHA256SUMS "$tmp" | head -60 >&2 || true
    echo "SOURCE-SHA256SUMS is stale: run tools/source-checksums.sh --write and commit the result" >&2
    exit 1
fi
