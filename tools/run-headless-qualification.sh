#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Run from a direct SSH session, optionally inside tmux.
set -u
set -o pipefail
umask 077
export LC_ALL=C
ulimit -c 0

if [[ $# != 1 || $1 != --authorized-lab || $EUID == 0 ]]; then
    printf 'Usage (as an unprivileged lab user): bash %s --authorized-lab\n' "$0" >&2
    exit 2
fi

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." || exit 2
logs=$(mktemp -d /tmp/oe-headless-ssh.XXXXXXXX) || exit 2
printf 'Private result directory %s\nFollow with tail -f %q\n' "$logs" "$logs/run.log"
exec > >(tee -- "$logs/run.log") 2>&1

preflight=SKIPPED
software=SKIPPED
gpu=SKIPPED
source_integrity=SKIPPED
diff_check=SKIPPED
nested=SKIPPED
report_exit() {
    printf 'SOURCE_INTEGRITY_EXIT_CODE=%s\nGIT_DIFF_CHECK_EXIT_CODE=%s\n' \
        "$source_integrity" "$diff_check"
    printf 'PREFLIGHT_EXIT_CODE=%s\nSOFTWARE_EXIT_CODE=%s\nGPU_EXIT_CODE=%s\nNESTED_EXIT_CODE=%s\n' \
        "$preflight" "$software" "$gpu" "$nested"
    printf 'RESULT_DIRECTORY=%s\n' "$logs"
}
trap report_exit EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

sha256sum --check --quiet SOURCE-SHA256SUMS
source_integrity=$?
git diff --check >/dev/null 2>&1
diff_check=$?
if (( source_integrity || diff_check )); then
    printf 'Stopped at source integrity or diff validation.\n'
    exit 2
fi

pacman -Q hyprland aquamarine mesa libdrm bubblewrap
run_mode() {
    local mode=$1 status
    printf '\nRunning %s\n' "$mode"
    /usr/bin/python -I tools/headless-qualification.py --authorized-lab "$mode" > "$logs/$mode.log" 2>&1
    status=$?
    cat -- "$logs/$mode.log"
    return "$status"
}

has_isolation() {
    grep -Fq '{"stage": "isolation", "status": "PASS",' "$logs/$1.log"
}

has_cleanup() {
    grep -Fxq '{"stage": "scratch_cleanup", "status": "PASS"}' "$logs/$1.log"
}

run_mode preflight
preflight=$?
if (( preflight )) || ! has_isolation preflight || ! has_cleanup preflight; then
    printf 'Stopped at isolation preflight or scratch cleanup.\n'
    exit 2
fi

run_mode software
software=$?
if ! has_isolation software || ! has_cleanup software; then
    printf 'Stopped after software isolation or scratch cleanup could not be verified.\n'
    exit 2
fi

run_mode gpu
gpu=$?
if grep -Eq '"stage": "(isolation|sandbox_exit)", "status": "BLOCKED"' "$logs/gpu.log" \
    || { has_isolation gpu && ! has_cleanup gpu; }; then
    printf 'GPU isolation or scratch cleanup could not be verified.\n'
    exit 2
fi

printf 'NESTED_STATUS=BLOCKED_BY_DRM_DISCOVERY_BOUNDARY\n'
if (( gpu == 2 )) || ! has_isolation gpu || ! has_cleanup gpu; then
    exit 2
fi
if (( software || gpu )); then
    exit 1
fi
