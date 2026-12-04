# Phase 18C.3.2.1 — Benchmark frame sequence correctness

| Status | Result |
| --- | --- |
| `INSTALLER_REGRESSION_HOST_STATUS` | PASS in the supplied host regression. The previous standalone regression passed directly on the host. |
| `PREVIOUS_BENCHMARK_STATUS` | FAIL. The inner pipeline exited 0, the benchmark and stage exited 1, and the performance target was unavailable. The matrix stopped at 320×240, 10 FPS, 10 seconds, movement, 60 Hz. |
| `FRAME_SEQUENCE_ROOT_CAUSE` | The report parser treated verification rows from the native build self-test and the positive FreeRDP peer as one sequence. |
| `AFFECTED_SEQUENCE_NUMBERS` | Self-test 5 and 9 collided with live 5 and 9. The reported backwards pair was self-test 9 followed by live 1. Live 101 was terminal. |
| `DUPLICATE_RECORD_ROOT_CAUSE` | The build and peer both emitted the same unscoped `BENCH_VERIFIED` key. The parser counted both occurrences of sequences 5 and 9. |
| `OUT_OF_ORDER_RECORD_ROOT_CAUSE` | Appending live sequence 1 after the self-test terminal sequence 9 created a decrease in the aggregated record list. |
| `CLIENT_CALLBACK_STATUS` | Native probes pass for multi-update completion, partial and corrupted pixel observations, repeated paint, and complete sequence regression. The corrected live callbacks remain pending. |
| `TERMINAL_FRAME_STATUS` | The historical live peer verified terminal 101 after the window, and both peers reported successful shutdown. Native tests confirm one terminal record per test stream. A corrected live run remains pending. |
| `REPORT_RECONCILIATION_STATUS` | PASS offline. Ordered peer identities must match the encoder handoffs and cover every published identity except explicitly recorded mailbox replacements. |
| `METRIC_VALIDATION_STATUS` | PASS offline for the measurement window, percentiles, pacing, jitter, CPU/RSS and throughput calculations, and failure serialization. Reference-host measurements remain pending. |
| `REGRESSION_REPLAY_STATUS` | The old parser reproduced FAIL with 103 rows, two duplicates, and one backwards pair on both the original evidence and a sanitized replay. The corrected collection passes the synthetic replay with 101 unique completions and 100 inside the window. The historical qualification remains FAIL. |
| `NATIVE_BUILD_STATUS` | Capture client, FreeRDP 3.32.2 client, and both native C tests built and passed. Rust 1.94.1 and the two standalone Rust envelope tests passed. The pinned Cargo build and its full example tests were blocked by GitHub DNS. All ten pinned example tests passed in the supplied host run. |
| `REGRESSION_TEST_STATUS` | 216 general and 52 experimental tests passed here. The eight UNIX-socket tests were skipped as a class after a sandbox denial. The original host run passed all 216 general and 53 experimental tests, including the UNIX-socket tests. |
| `SOURCE_INTEGRITY_STATUS` | PASS for both source manifests, the private library checksum, and the allowlisted release export. |
| `NEXT_OPERATOR_COMMAND` | Run the direct SSH baseline below and check its new summary before starting the continuation. |

## Historical event reconstruction

The complete live log and all three benchmark files were inspected. The table gives milliseconds relative to the live capture window's start, rounded to the nearest microsecond. The window closed at +10000.000 ms. The capture record carries generation, capture-ready and producer publication times. The supervisor independently records receipt and digest validation, Unix handoff, and receipt of the next encoder credit. IronRDP's separate written record gives the ordered identity, encode/write elapsed time, bytes and digest time. Its historical write records carry elapsed durations.

| Live sequence | Generated | Capture ready | Published | Supervisor receipt | Relay send complete | Post-write credit | Server write elapsed | Client verified |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | +1.023 | +20.627 | +21.392 | +21.796 | +21.952 | +22.940 | 0.625 | +23.497 |
| 5 | +403.338 | +403.349 | +403.521 | +403.773 | +403.871 | +404.703 | 0.633 | +404.965 |
| 9 | +804.528 | +804.538 | +804.726 | +805.040 | +805.187 | +805.997 | 0.476 | +806.133 |
| 100 | +9928.568 | +9928.601 | +9928.788 | +9929.087 | +9929.225 | +9929.737 | 0.226 | +9930.114 |
| 101 (terminal) | +10028.632 | +10028.638 | +10028.833 | +10029.154 | +10029.300 | — | 0.244 | +10030.198 |

- The first duplicate pair was the self-test's nonterminal sequence 5 at −59943.366 ms (private log line 5) and the live client's nonterminal sequence 5 at +404.965 ms (line 2054).
- The second duplicate pair was the self-test's terminal sequence 9 at −59936.705 ms (line 6) and the live client's nonterminal sequence 9 at +806.133 ms (line 2058).
- The sole backwards pair in the old parser input was self-test 9 (line 6) followed by live 1 (line 2050). The live peer rows at lines 2050–2150 increase from 1 to 101 in both identity and verification time. Capture, supervisor receipt, relay, and server-write streams independently have the same continuous sequence. The terminal has an IronRDP written record and requires no next credit.
- The first five verifier rows in the log matched the old native client self-test exactly in identity and flags. Rebuilding and executing that test produced `STREAM_VERIFIED` 1, 2, 3 followed by `BENCH_VERIFIED` 5 and 9, with zero draw time for both. The old launcher put those test diagnostics into the collected build log. It appended the live verification rows later from the positive client's private stderr file. This explains the extra two rows and the decrease without relying on combined stream order for causality.
- The positive case recorded `CLIENT_REQUESTED,SERVER_COMPLETE`, client and server exit 0, and process and socket cleanup PASS. The producer and namespace cleanup passed. The worker emits that case summary after collecting exit status, so its placement ahead of the peer records is a collection artifact. The historical log supplies a client verification timestamp for 101 and no exact client or server shutdown timestamp.

The anomalies are established as event ownership defects. The authoritative streams provide evidence of one live written and completed frame per sequence in this run. The old logs contain neither a paint count nor a packet trace, so they cannot establish per-frame callback counts, wire fragment counts, or bitwise duplicate graphics PDUs.

## Graphics and terminal semantics

1. An IronRDP display update can encode several changed rectangles or strips. Encoded updates can be split into Fast-Path fragments. At this revision, IronRDP iterates through all encoded updates and writes their fragments before polling the display provider for the next update. The lab records the completed write and issues the next credit from that provider. [Pinned encoder](https://raw.githubusercontent.com/Devolutions/IronRDP/bc64e60220bf0479e91fa24e3d4e1e9521d84182/crates/ironrdp-server/src/encoder/mod.rs), [pinned display loop](https://raw.githubusercontent.com/Devolutions/IronRDP/bc64e60220bf0479e91fa24e3d4e1e9521d84182/crates/ironrdp-server/src/server.rs)
2. FreeRDP dispatches a single Fast-Path update after reassembly on SINGLE or LAST. Its bitmap paint block wraps GDI dispatch in BeginPaint and EndPaint. GDI draws the bitmap rectangles into the primary framebuffer. More than one paint block can contribute pixels to one benchmark frame. [FreeRDP 3.32.2 Fast-Path receiver](https://github.com/FreeRDP/FreeRDP/blob/3.32.2/libfreerdp/core/fastpath.c), [GDI bitmap handler](https://github.com/FreeRDP/FreeRDP/blob/3.32.2/libfreerdp/gdi/gdi.c)
3. The client checks the mirrored markers and independently checks every visible RGB pixel against the workload for that sample. Partial or inconsistent pixels can be observed while updates are arriving. They produce no completed verification. A handed-off sequence that never produces independently verified pixels fails reconciliation.
4. A unique delivery is the reconciled identity handed to the encoder, written by IronRDP, and independently verified by the client. A fully checked unchanged framebuffer observed at another paint is counted separately and commits no new record.
5. A complete older sample is a sequence regression. A conflicting terminal bit on the same sequence or a different complete sample after terminal is an invalid observation. Both reject the client. Duplicate records from an authoritative source also fail reconciliation. An identical wire retransmission or repeated graphics update exposing the same pixels is indistinguishable from an unchanged observation at EndPaint. An extra server write record for a logical frame is caught by exact identity accounting.
6. The capture side advances to one terminal sample after the deadline and then closes its frame channel. A stale capture retry redamages the fixture's existing sample and preserves its identity. The server verifies the envelope and records the final write. FreeRDP commits one terminal verification after the full pixel check, leaves the receive loop, requests the normal disconnect once, and disconnects. The server requires its local TLS write-half shutdown, and qualification requires both peer exits and process, socket and namespace cleanup.

Native self-test diagnostics stay in the temporary build directory. The positive-case worker exports bounded `BENCH_PEER_*` records from the respective peer files in their original per-file order. The report uses the independently ordered streams and the common monotonic clock. A bounded client summary records total EndPaint and bitmap/surface callbacks, unchanged and incomplete observations, regressions, invalid observations, and terminal completion. The native tests simulate partial rectangle draws at the client callback boundary. Live decoding and Fast-Path reassembly still require the isolated host run.

## Report schema 2

JSON remains one report object. CSV remains one row with nested structures in JSON cells. Existing column names are retained. The `exit_code` field remains the inner pipeline status. The benchmark process exits 1 for a failed or blocked qualification.

- `measurement_status` is `QUALIFIED`, `UNQUALIFIED`, or `UNAVAILABLE` for a blocked run. Failed reconciliation leaves FPS, latency, pacing and throughput empty. The report retains available frame evidence and a `measurement_error` code.
- `frame_counts.verified` is the number of unique client completions. `verification_records` and `duplicate_verification_records` record raw authoritative emission and duplicate emission. `steady_state_verified` is the qualified count inside the window. `missing_sequence_numbers` counts unexplained gaps across the stages, excluding exact mailbox replacements. The report also carries the bounded callback summary. A prerequisite must be a qualified schema-2 report from the same source manifests.
- The half-open window includes timestamps at start and excludes timestamps at end. Generated, capture-ready and verified FPS use their own event times. Latency uses capture-ready to full verification for the same identity and includes only verifications inside the window. Median uses the usual midpoint for even sample counts, p95 and p99 use nearest rank, and maximum uses the largest latency. Pacing is based on successive timestamps in source order. Jitter is the population standard deviation of those intervals.
- `delivery_timing_basis` identifies the supervisor's post-write encoder credit timestamp as the delivery timing proxy. A write close to the window boundary may receive credit outside the window. Encrypted throughput attributes all frame payload bytes to the credit interval. Whole-connection TCP payload bytes and duration are tracked separately. Plain RDP bytes and TCP/IP headers are unavailable. Capture throughput uses complete capture-ready frames in the window.
- CPU uses the difference between the first and last in-window process samples divided by their elapsed time. RSS is the sampled peak across the run, including startup and shutdown, with the existing resolution-specific budget. Optional GPU fdinfo sampling still reports compositor render-engine time when supported. All six resolutions, workload and rate profiles, controlled slow consumption, and duration gates are preserved.

## Reference-host baseline

Run the following from Bash with `OE_REFERENCE_HOST` set to the existing unprivileged SSH destination. Set `OE_CHECKOUT`, `OE_RUST_BIN`, `OE_AQUAMARINE`, and `OE_AQUAMARINE_CHECKSUM` to the host's existing development checkout, Rust 1.94.1 bin directory, private library, and trusted checksum file. The command creates a new private report directory and runs only the baseline.

```bash
remote_args=$(printf '%q ' "${OE_CHECKOUT:?}" "${OE_RUST_BIN:?}" \
    "${OE_AQUAMARINE:?}" "${OE_AQUAMARINE_CHECKSUM:?}")
ssh -T "${OE_REFERENCE_HOST:?}" "bash -s -- $remote_args" <<'REMOTE'
set -euo pipefail
umask 077
cd -- "$1"
export PATH="$2:$PATH"
library=$3
read -r digest _ < "$4"
printf '%s  %s\n' "$digest" "$library" | sha256sum --check --quiet
sha256sum --check --quiet SOURCE-SHA256SUMS
(cd experiments/native-rdp && sha256sum --check --quiet SOURCE-SHA256SUMS)
[[ $(rustc --version) == 'rustc 1.94.1 '* && $(cargo --version) == 'cargo 1.94.1 '* ]]
runs=$(mktemp -d "${TMPDIR:-/tmp}/oe-rdp-sequence.XXXXXXXX")
report="$runs/320x240-10-10-movement"
printf 'BENCHMARK_REPORT=%s\n' "$report"
timeout -k 10s 22m /usr/bin/python3 -IB experiments/native-rdp/benchmark.py \
    --private-library "$library" --library-sha256 "$digest" \
    --size 320x240 --refresh 60 --fps 10 --duration 10 --workload movement \
    --report-dir "$report" </dev/null
REMOTE
```

The sandbox denied UNIX socketpair I/O and Bubblewrap's network namespace setup, exposes no render device, and could not resolve GitHub for the pinned Cargo workspace. The private library passed the trusted checksum. No host installer was run and no live benchmark result was rewritten.

## Staged continuation after the new baseline passes

In the same reference-host checkout and toolchain environment, set `OE_BASELINE_REPORT` to the printed baseline directory. The script rechecks the exact passing baseline from the current source, and each higher profile runs only after the preceding command succeeds. Keep the optional groups for separate invocations in the same shell.

```bash
set -euo pipefail
umask 077
cd -- "${OE_CHECKOUT:?}"
export PATH="${OE_RUST_BIN:?}:$PATH"
read -r digest _ < "${OE_AQUAMARINE_CHECKSUM:?}"
baseline="${OE_BASELINE_REPORT:?}/summary.json"
/usr/bin/python3 -B - "$baseline" <<'PY'
import runpy
import sys

bench = runpy.run_path("experiments/native-rdp/benchmark.py")
row = bench["read_prerequisite"](sys.argv[1], bench["source_manifest_sha256"]())
expected = ("320x240", 60, 10, 10, "movement", 0)
keys = ("resolution", "refresh", "fps", "duration", "workload", "slow_ms")
if tuple(row[key] for key in keys) != expected:
    raise SystemExit("The passing report must be the baseline profile.")
PY

runs=$(mktemp -d "${TMPDIR:-/tmp}/oe-rdp-continuation.XXXXXXXX")
prior=(--prior "$baseline")
bench() {
    local size=$1 fps=$2 duration=$3 workload=$4
    shift 4
    local report="$runs/$size-$fps-$duration-$workload-${#prior[@]}"
    timeout -k 10s 23m /usr/bin/python3 -IB experiments/native-rdp/benchmark.py \
        --private-library "${OE_AQUAMARINE:?}" --library-sha256 "$digest" \
        --size "$size" --fps "$fps" --duration "$duration" --workload "$workload" \
        --report-dir "$report" "${prior[@]}" "$@" </dev/null
    prior+=(--prior "$report/summary.json")
}

bench 320x240 20 10 movement
bench 320x240 30 10 movement
bench 320x240 60 10 movement
for fps in 30 60; do bench 640x480 "$fps" 10 movement; done
for fps in 10 20 30 60; do bench 1280x720 "$fps" 10 movement; done
for fps in 10 20 30 45 60; do bench 1920x1080 "$fps" 10 movement; done
```

```bash
bench 320x240 30 10 movement --slow-consumer-ms 500
for size in 1280x720 1920x1080; do
    for fps in 30 60; do bench "$size" "$fps" 30 movement; done
done
for size in 2560x1440 3840x2160; do
    for duration in 10 30; do
        for fps in 30 60; do bench "$size" "$fps" "$duration" movement --allow-high-resolution; done
    done
done
```

```bash
for size in 320x240 640x480 1280x720 1920x1080; do
    bench "$size" UNCAPPED 10 movement --allow-uncapped
done
for size in 2560x1440 3840x2160; do
    bench "$size" UNCAPPED 10 movement --allow-uncapped --allow-high-resolution
done
for workload in static text animation entropy; do
    bench 1920x1080 30 10 "$workload"
    bench 1920x1080 30 30 "$workload"
done
bench 1920x1080 30 10 movement --refresh 30 --gpu-fdinfo
bench 1920x1080 30 120 entropy --allow-stress
```
