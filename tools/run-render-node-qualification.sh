#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Run as the authorized unprivileged operator in a direct SSH session.
set -euo pipefail
umask 077
export LC_ALL=C PATH=/usr/bin
ulimit -c 0

if [[ $# -lt 1 || $# -gt 2 || $1 != --authorized-lab || $EUID == 0 ]] ||
   [[ $# == 2 && $2 != --gpu-discovery ]]; then
    printf 'Usage (as the authorized lab user): bash %s --authorized-lab [--gpu-discovery]\n' "$0" >&2
    exit 2
fi

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
logs=$(mktemp -d /tmp/oe-render-node-ssh.XXXXXXXX)
printf 'Private result log %s\n' "$logs/run.log"

(
    sha256sum --check --quiet SOURCE-SHA256SUMS || exit 2
    git diff --check || exit 2
    pacman -Q mesa libdrm libglvnd bubblewrap || exit 2
    status=0
    /usr/bin/python -I tools/headless-qualification.py --authorized-lab render-node "${@:2}" || status=$?
    printf 'RENDER_NODE_QUALIFICATION_EXIT_CODE=%s\n' "$status"
    exit "$status"
) 2>&1 | tee -- "$logs/run.log"
