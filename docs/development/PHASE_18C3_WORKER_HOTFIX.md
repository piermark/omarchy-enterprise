# Phase 18C.3.2.5 worker hotfix

| Status | Result |
| --- | --- |
| `ROOT_CAUSE` | The VGA baseline log from `18C3-telemetry-live-20261130-214747` shows `capture_stream` raising `NameError` on `PROFILES` in `/lab/worker.py`. The capture process was reaped, the compositor exited zero, and scratch cleanup passed. The worker crash prevented completion and publication of `STREAM_TOTALS`. |
| `UNDEFINED_NAME_FIX_STATUS` | The worker uses its existing `STREAM_PROFILES` namespace for all three telemetry constants. Benchmark CPU/RSS polling stays at 0.1 s, optional GPU polling stays at 0.5 s with 256 descriptor candidates, and the original streaming mode sleeps 0.05 s. A Python symbol-table scan found no undefined global references in the four reviewed modules. |
| `ISOLATED_WORKER_IMPORT_STATUS` | Passed under Python `-I` with the production worker staged as `worker.py` beside `oe_lab_profiles.py`. Live Bubblewrap execution is blocked in the Codex sandbox. |
| `EXECUTABLE_REGRESSION_STATUS` | The staged test reproduced the original `NameError` before the fix and passes afterward in benchmark, original and GPU-telemetry modes. The test uses mock sockets, processes, sampling, clocks and cleanup while executing the production capture loop. |
| `PIPELINE_DIAGNOSTIC_STATUS` | An explicit failed capture `sandbox_exit` on a failed run reports `CAPTURE_WORKER_FAILED` with the bounded worker exit code. Blocked isolation and granular measurement diagnostics are preserved, including the mandatory `STREAM_TOTALS` check. |
| `REGRESSION_TEST_STATUS` | 216 general tests and 66 experimental Python tests passed locally. The sandbox denied UNIX socketpair I/O, so one class containing eight experimental tests was skipped. Both native C probes and two standalone Rust 1.94.1 tests passed. The recorded reference run passed all 73 previous experimental Python tests and all 10 pinned IronRDP tests. The full pinned build and live hotfix benchmark were unavailable here. |
| `SOURCE_INTEGRITY_STATUS` | Both SHA-256 manifests, Phase 15 export manifest parity, and `git diff --check` passed. |

Supported resolutions, FPS rates, workloads, durations, slow-consumer options, resource budgets and causal timestamp validation retain their existing policy.

## NEXT_OPERATOR_COMMAND

Set `OE_REFERENCE_HOST` to the unprivileged SSH destination. The command uses the existing checkout, toolchain, private library and trusted checksum from the reference run. It writes the VGA baseline results to a fresh private directory and prints its path. Subsequent gated profiles require passing summaries from the updated source.

```bash
ssh -T "${OE_REFERENCE_HOST:?}" 'bash -s' <<'REMOTE'
set -euo pipefail
umask 077
ulimit -c 0
cd -- "$HOME/Projects/omarchy-enterprise-next-20261130-111639"
export PATH="$HOME/oe-runs/rust-1.94.1.nA2BAYKM/rustup/toolchains/1.94.1-x86_64-unknown-linux-gnu/bin:$PATH"
library=/tmp/oe-aquamarine-compact.SII6CUWH/libaquamarine.so.0.15.1
checksum="$HOME/oe-runs/18B7-compact-20261130-163736/PRIVATE_LIBRARY.sha256"
read -r digest _ < "$checksum"
[[ $digest =~ ^[0-9a-f]{64}$ ]]
printf '%s  %s\n' "$digest" "$library" | sha256sum --check --quiet
sha256sum --check --quiet SOURCE-SHA256SUMS
(cd experiments/native-rdp && sha256sum --check --quiet SOURCE-SHA256SUMS)
[[ $(rustc --version) == 'rustc 1.94.1 '* && $(cargo --version) == 'cargo 1.94.1 '* ]]

run_dir=$(mktemp -d "${TMPDIR:-/tmp}/oe-rdp-worker-hotfix.XXXXXXXX")
report="$run_dir/320x240-10-10-movement"
printf 'BENCHMARK_REPORT=%s\n' "$report"
timeout -k 10s 23m /usr/bin/python3 -IB experiments/native-rdp/benchmark.py \
    --private-library "$library" --library-sha256 "$digest" \
    --size 320x240 --refresh 60 --fps 10 --duration 10 --workload movement \
    --report-dir "$report" </dev/null
REMOTE
```
