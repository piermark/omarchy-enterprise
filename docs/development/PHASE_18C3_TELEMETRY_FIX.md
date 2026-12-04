# Phase 18C.3.2.3 — Benchmark telemetry correctness

| Status | Result |
| --- | --- |
| `PREVIOUS_PIPELINE_STATUS` | PASS. The VGA 60 FPS inner pipeline exited 0 with source integrity, isolated TLS, persistent capture, terminal processing and cleanup evidence. The overall historical benchmark and matrix stage exited 1. |
| `PREVIOUS_MEASUREMENT_STATUS` | UNQUALIFIED with `MISSING_OR_INVALID_MEASUREMENT_EVIDENCE`. The saved qualification is FAIL and its performance target status is UNAVAILABLE. |
| `TELEMETRY_ROOT_CAUSE` | The report assumed that FreeRDP's local PostConnect measurement preceded the capture process opening its window. The two processes continue independently after server-side activation. FreeRDP recorded its callback 44,524 ns after the window opened and before its first full verification began. |
| `FAILED_VALIDATION_PREDICATE` | The last test in the old measurement-evidence guard, `0 < client_connect_ns <= client_active_ns <= window_start_ns`, failed at `client_active_ns <= window_start_ns`. |
| `AFFECTED_METRIC` | `rdp_client_connect_to_active_ms` from `BENCH_PEER_CLIENT_ACTIVE`. The guard withheld the report's performance metrics. |
| `AFFECTED_SEQUENCE` | The activation event is connection-scoped. The first client verification was sequence 1. Its verification start provides the independent causal upper bound. |
| `TIMESTAMP_VALIDATION_STATUS` | PASS on historical replay using the corrected causal checks. Native streams retain their event order and measurement uses `[start, end)`. A new live run is pending. |
| `DIAGNOSTIC_CAPACITY_STATUS` | No historical collector limit was reached. Profile-derived budgets and explicit raw and peer truncation diagnostics passed bounded offline tests through the 120-second UNCAPPED envelope. |
| `TELEMETRY_REPLAY_STATUS` | The original validator exactly reproduced all five saved reports and the sanitized fixture failure. The corrected validator accepts the original evidence offline and rejects missing, malformed, truncated and failed-protocol cases. |
| `FRAME_RECONCILIATION_STATUS` | PASS offline for the historical VGA-60 evidence. All five authoritative frame streams agree on 597 identities, with one terminal completion and no unexplained gaps, replacements, duplicates, regressions or invalid frames. |
| `REGRESSION_TEST_STATUS` | 216 general tests and 65 experimental tests passed here. The eight-test UNIX socket class was skipped on a permission denial. Both native C probes and two standalone Rust 1.94.1 tests passed. |
| `SOURCE_INTEGRITY_STATUS` | Both source manifests and the private library checksum verified. The release export is allowlisted. Historical reports use `ba9ac18d3f9a6fe1f6e7e99b3be8720ddec6c896ee4896c29bceef30f37c1166`. |
| `PREREQUISITE_REQUALIFICATION_REQUIRED` | YES. Run 320×240 at 10, 20 and 30 FPS, then 640×480 at 30 FPS. Use those current-source reports for the 640×480 at 60 FPS retry. |
| `NEXT_OPERATOR_COMMAND` | Run the direct SSH block below on the existing reference host. |

## Historical evidence

All five complete private logs, JSON reports and the run's live log were read. The original validator produced objects equal to all five saved JSON reports. TCP byte coverage, nonzero connection duration, singleton supervisor activation and client activation records, and in-window client verification all passed the old guard before the activation ordering comparison.

| Profile, 60 Hz refresh | Inner exit | Ordered rows per frame stream | Client active − window start (ns) | In-window verified rows | Saved qualification |
| --- | ---: | ---: | ---: | ---: | --- |
| 320×240, 20 FPS | 0 | 201 | −46,621 | 200 | PASS, 20.0 FPS |
| 320×240, 30 FPS | 0 | 300 | −246,845 | 298 | PASS, 29.8 FPS |
| 320×240, 60 FPS | 0 | 597 | −285,902 | 596 | PASS, 59.6 FPS |
| 640×480, 30 FPS | 0 | 300 | −2,311 | 298 | PASS, 29.8 FPS |
| 640×480, 60 FPS | 0 | 597 | +44,524 | 596 | FAIL, FPS withheld |

The failing window ran from `381124370823076` through `381134370823076` ns. The client connect call began at `381124263574654` ns and PostConnect recorded `381124370867600` ns. The first full-pixel verification finished at `381124400647009` ns and took `816783` ns. It began at `381124399830226` ns, 28,962,626 ns after PostConnect. The supervisor's initial-credit/start-signal measurement was `454504904` ns. The independent IronRDP transport counter was 208,386,792 TCP payload bytes over 10,151,432,924 ns. Written frame records accounted for 208,383,963 of those bytes.

| VGA-60 evidence | Finding |
| --- | --- |
| Producer, capture, publication | 597 records covering generation, capture-ready, publication completion and protocol presentation. Stream timestamp order, duration constraints and terminal flag checked. The presentation clock was checked within its own stream. |
| Supervisor receipt, relay, credit | 597 receipt and relay rows and 596 nonterminal credits. Receipt followed capture-ready, the handoff start followed validated receipt, and credits followed their relay completions. No equal or regressing consecutive clocks in these streams. |
| Written and verified | 597 IronRDP written rows, 597 ordered FreeRDP verification rows and 3,387 paint callbacks. The 2,790 incomplete framebuffer observations did not create verification records. The five logs had no verifications ahead of observed credit for the same nonterminal frame. |
| Window and terminal | 596 verifications in the half-open window. Terminal sequence 597 was generated 4,302,847 ns after window end, completed verification 49,473,055 ns after end and had no next credit. Its write, verification, normal disconnect, both zero peer exits and teardown all appear in the evidence. |
| CPU and RSS | Both CPU deltas and RSS peaks validate for all six roles. In-window sample counts were 100 each for compositor, fixture, capture and supervisor and 99 each for server and client. RSS peaks in that order were 150,448, 4,208, 7,972, 28,228, 12,112 and 51,916 KiB. No sampling boundary or process exit explains the failure. |
| Raw and peer collection | The complete raw log was 256,208 bytes under the old 16 MiB limit. Exported numeric evidence corresponds to 29,822 client bytes and 23,214 server bytes in the original peer formats. The peer scanner accepted the runs under its 4 MiB limit and found all required evidence and teardown statuses. The original anonymous peer files are unavailable after teardown, so the byte counts exclude their other stderr lines. |
| Compositor diagnostics | The two scans read 232,360 and 203,250 bytes. Both reported `scan_limit_reached=false`. The four passing profiles also reported no scan limit. |

The historical `summary.json` and `summary.csv` files retain their original status and source hash. Offline replay verifies 596 in-window records against all the other requirements and yields 59.6 FPS in the corrected calculation. That number is an offline result.

## Causal checks and reporting

- The supervisor sends the capture start byte after initial IronRDP encoder credit. The capture process opens its window after reading that byte. FreeRDP calls the local PostConnect hook within `freerdp_connect`. The benchmark requires that the client began connecting by the start of the window and that its PostConnect clock falls between that connect stamp and the first verification's start. [FreeRDP 3.32.2 connection implementation](https://raw.githubusercontent.com/FreeRDP/FreeRDP/3.32.2/libfreerdp/core/freerdp.c)
- IronRDP awaits the display update dispatch before polling the provider again. The provider records sequence, elapsed encode/write interval and TCP payload delta before issuing the next nonterminal credit. The supervisor stamps credit after its receive returns. TCP can deliver bytes and the client can verify them while the server or supervisor is waiting to run. The records give no absolute server transport completion stamp or absolute historical shutdown stamp. The verifier's causal lower bound uses the start of the same sequence's Unix handoff. [Pinned IronRDP display loop](https://raw.githubusercontent.com/Devolutions/IronRDP/bc64e60220bf0479e91fa24e3d4e1e9521d84182/crates/ironrdp-server/src/server.rs)
- `delivery_timing_basis=POST_WRITE_ENCODER_CREDIT_OBSERVED` identifies the windowing proxy used for delivery FPS, pacing and attributed encrypted throughput. The report reconciles terminal written and verified records independently of the nonterminal credits. The timing validator allows clock ties, rejects regressions, and checks implied durations in the authoritative order. The collector reads private peer files after exit and preserves each file's event order.
- JSON and CSV keep schema 2 and its existing measurements. The report adds `pipeline_status`, `frame_reconciliation_status`, `measurement_validation_status` and a bounded `measurement_diagnostic` beside `qualification_status` and `performance_target_status`. The first diagnostic carries a stable code, metric, evidence kind, affected sequence and counts when applicable, plus bounded numeric context. Pipeline success, measurement validity and target attainment have distinct statuses. Reports are staged together and the prerequisite-readable JSON is published last.

The two-frame sanitized fixture at `experiments/native-rdp/fixtures/activation-race.txt` in the development checkout rebases the monotonic origin, retains the activation offset and timing deltas from historical frames 1 and 597, and uses synthetic aggregate and process samples. The test replays the old predicate and the corrected validator. It also checks verification ahead of credit observation, ties, window endpoints, missing evidence, early process exit, peer and outer truncation, duplicate verification and replacement accounting, and report publication failure. The original validator also returned `MISSING_OR_INVALID_MEASUREMENT_EVIDENCE` on this fixture in a separate replay.

## Capacity

The cap uses 240 admitted samples per second plus one terminal slot for each profile, including capped FPS profiles. CPU/RSS sampling remains at most 10 polls per second per role, and optional compositor render-engine sampling at most 2 polls per second with up to 256 descriptor candidates per poll. The process-sample budget covers startup and drain. The capture and RDP address-space limits, CPU limits, geometry-dependent RSS limits, file descriptor limits, and existing compositor log cap still apply. The private peer files retain the 4 MiB per-file physical ceiling inside the 8 MiB tmpfs.

| Seconds | Frames per stream | CPU/RSS rows per role | GPU polls | Client file budget (bytes) | Server file budget (bytes) | Raw bytes without/with GPU |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 10 | 2,401 | 601 | 121 | 353,884 | 300,889 | 4,126,655 / 6,387,903 |
| 30 | 7,201 | 801 | 161 | 929,884 | 771,289 | 7,702,655 / 10,711,423 |
| 120 | 28,801 | 1,701 | 341 | 3,521,884 | 2,888,089 | 23,794,655 / 30,167,263 |

At 120 seconds the client collector admits 28,803 numeric records and the server admits 28,802, including their required singleton records. The raw budget covers all bounded frame event families, 10,206 process samples, up to 87,296 optional GPU rows and a 2 MiB fixed allowance for build, status and sanitized compositor output. The original 16 MiB raw ceiling could not cover the maximum admitted record shape. The parser bounds raw input and caps every retained event family before adding rows. Peer collection validates the closed files before streaming the records without keeping a second in-memory copy of all peer lines. The maximum-byte synthetic profile with 28,801 complete frames, the full process and GPU record budgets, and 30,167,263 raw bytes used 115,756 KiB peak parser RSS in this environment. This figure is an observed peak for that input. The byte and record ceilings bound the parser's workload across Python builds.

## Direct SSH requalification and continuation

Run from Bash. Set `OE_REFERENCE_HOST` to the unprivileged SSH destination. Set `OE_CHECKOUT`, `OE_RUST_BIN`, `OE_AQUAMARINE`, and `OE_AQUAMARINE_CHECKSUM` to the existing checkout, the Rust 1.94.1 toolchain's bin directory, the existing private library and the trusted checksum file on that host. The remote script stops at the first failed qualification and prints each new report directory. Its first five runs are the minimum transitive prerequisites and the requested VGA retry. `OE_STOP_AFTER_VGA=1` stops after the retry. `OE_OPTIONAL_STRESS=1` adds the separately gated 4K UNCAPPED stress profile.

```bash
remote_args=$(printf '%q ' "${OE_CHECKOUT:?}" "${OE_RUST_BIN:?}" \
    "${OE_AQUAMARINE:?}" "${OE_AQUAMARINE_CHECKSUM:?}" \
    "${OE_STOP_AFTER_VGA:-0}" "${OE_OPTIONAL_STRESS:-0}")
ssh -T "${OE_REFERENCE_HOST:?}" "bash -s -- $remote_args" <<'REMOTE'
set -euo pipefail
umask 077
cd -- "$1"
export PATH="$2:$PATH"
library=$3
read -r digest _ < "$4"
[[ $digest =~ ^[0-9a-f]{64}$ ]]
printf '%s  %s\n' "$digest" "$library" | sha256sum --check --quiet
sha256sum --check --quiet SOURCE-SHA256SUMS
(cd experiments/native-rdp && sha256sum --check --quiet SOURCE-SHA256SUMS)
[[ $(rustc --version) == 'rustc 1.94.1 '* && $(cargo --version) == 'cargo 1.94.1 '* ]]

reports=$(mktemp -d "${TMPDIR:-/tmp}/oe-rdp-telemetry.XXXXXXXX")
prior=()
bench() {
    local size=$1 fps=$2 duration=$3
    shift 3
    local report="$reports/$size-$fps-$duration-movement"
    printf 'BENCHMARK_REPORT=%s\n' "$report"
    timeout -k 10s 23m /usr/bin/python3 -IB experiments/native-rdp/benchmark.py \
        --private-library "$library" --library-sha256 "$digest" \
        --size "$size" --refresh 60 --fps "$fps" --duration "$duration" --workload movement \
        --report-dir "$report" "${prior[@]}" "$@" </dev/null
    prior+=(--prior "$report/summary.json")
}

bench 320x240 10 10
bench 320x240 20 10
bench 320x240 30 10
bench 640x480 30 10
bench 640x480 60 10
if [[ $5 == 1 ]]; then exit 0; fi

for fps in 10 20 30 60; do bench 1280x720 "$fps" 10; done
for fps in 10 20 30 45 60; do bench 1920x1080 "$fps" 10; done
for size in 2560x1440 3840x2160; do
    for fps in 30 60; do bench "$size" "$fps" 10 --allow-high-resolution; done
done
bench 320x240 60 10
for size in 320x240 640x480 1280x720 1920x1080; do
    bench "$size" UNCAPPED 10 --allow-uncapped
done
for size in 2560x1440 3840x2160; do
    bench "$size" UNCAPPED 10 --allow-uncapped --allow-high-resolution
done
if [[ $6 == 1 ]]; then
    bench 3840x2160 30 30 --allow-high-resolution
    bench 3840x2160 60 30 --allow-high-resolution
    bench 3840x2160 UNCAPPED 30 --allow-uncapped --allow-high-resolution
    bench 3840x2160 UNCAPPED 120 --allow-uncapped --allow-high-resolution --allow-stress
fi
REMOTE
```

This sandbox denies UNIX socketpair I/O and Bubblewrap's network namespace setup, exposes no render device, and could not resolve GitHub for the pinned full Cargo build. Native capture and FreeRDP 3.32.2 client binaries and their C probes built with the existing dependencies. Rust and Cargo 1.94.1 and the standalone envelope tests were available locally. Live qualification and the full pinned IronRDP example build remain reference-host work. The five workloads, supported rates and durations, slow-consumer mode, independent full-pixel verification and prerequisite source checks are preserved.
