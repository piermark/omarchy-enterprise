# Phase 18C.3.2.7 — Full HD frame transport reliability

| Status | Result |
| --- | --- |
| `HISTORICAL_HD_60_STATUS` | `PASS_LIVE_HISTORICAL`. 597 generated and 597 independently verified. 59.4 verified FPS, median 12.797804 ms, P95 26.846782 ms, 37,026,312 TLS bytes/s. |
| `HISTORICAL_FULL_HD_10_STATUS` | `PASS_LIVE_HISTORICAL`. 101 generated and 101 independently verified. 10.0 verified FPS, median 21.808516 ms, P95 22.41486 ms. |
| `FULL_HD_20_FAILURE_STATUS` | `FAIL_LIVE_HISTORICAL`. Movement at 60 Hz with a 10 s window and 8,294,400-byte frames. 179 written, 179 verified, one historical invalid-envelope marker, one unreconciled sequence and zero terminal completions. Both peers exited 1. Process and socket cleanup passed. Performance is unqualified. |
| `FRAME_TRANSPORT_ROOT_CAUSE` | `UNDETERMINED_FROM_HISTORICAL_LOG`. The historical capture-to-supervisor path validated sequence 180. The gap begins between validated receipt and the next completed relay credit, encoder write or client verification. |
| `FIRST_CAUSAL_FAILURE` | `UNDETERMINED`. The first recorded abnormal peer outcome is `CONNECTION_RESET`. The other recorded transport symptom is the receiver’s untimed `BENCH_INVALID_ENVELOPE=1`. The historical output cannot establish the initiating event or distinguish a primary reset from a reset during teardown. |
| `AFFECTED_SEQUENCE` | `180_FIRST_UNRECONCILED`. Sequence 179 was the last verified frame. Sequence 180 was fully received and digest-validated. The receiver’s next expected capture was 181. The wire sequence associated with the generic marker is unknown. |
| `ENVELOPE_VALIDATION_STATUS` | `PRESERVED`. Both receivers validate the complete fixed header before allocating the allowlisted payload and verify SHA-256 over metadata and pixels before publication. The Python producer-side receiver requires exact contiguous sequences. The Rust encoder-side receiver accepts strictly increasing sequences because the mailbox can replace pending frames. FreeRDP independently checks the decoded pixels. |
| `DEADLINE_AUDIT_STATUS` | `PROFILE_BOUNDED`. The nine-second Rust deadline belongs to the short-session mode. Benchmark lifetime and measurement budgets are distinct. Fixed startup, progress and teardown limits remain bounded. |
| `PARTIAL_IO_STATUS` | `PASS_OFFLINE`. The production transfer paths assemble complete frames, retain byte progress across short I/O, and distinguish between a stalled operation, a lifecycle expiration and a truncated message. |
| `BUFFER_OWNERSHIP_STATUS` | `PASS_OFFLINE`. Tests exercise producer buffer reuse and pending replacement while the consumer owns an earlier frame. |
| `LARGE_FRAME_STATUS` | `PASS_OFFLINE` for fragmented Full HD, QHD and 4K framing. Live large-frame qualification is pending. |
| `FAILURE_DIAGNOSTIC_STATUS` | `IMPLEMENTED`. Bounded capture, fixture, supervisor, relay, Rust receiver/connection and FreeRDP records feed `first_frame_failure`. Independent measurement diagnostics retain mandatory `STREAM_TOTALS` validation. |
| `REGRESSION_REPRODUCTION_STATUS` | `FAILURE_BRANCHES_REPRODUCED_OFFLINE`. Includes a fully validated sequence 180 followed by lost encoder credit and a separate receiver-cancellation case. Historical telemetry is insufficient to identify an exact defect to reproduce. |
| `REGRESSION_TEST_STATUS` | 216 general and 76 experimental Python tests passed locally. The experimental suite discovered 85 tests, including nine requiring UNIX socketpair I/O blocked here. Both native C probes and two standalone Rust 1.94.1 tests passed. |
| `SOURCE_INTEGRITY_STATUS` | Both SHA-256 manifests and Phase 15 release export parity verified. |
| `PREREQUISITE_REQUALIFICATION_REQUIRED` | `YES`. Five current-source reports are needed transitively before the Full HD 20 FPS target. |
| `NEXT_OPERATOR_COMMAND` | Run the **Full HD 20 FPS** block below in the checkout on the reference host. |

## Historical evidence

The original run’s combined source-manifest SHA-256 was `bc02e6625ab5549c0718f5b7a055c657e46618ab84508671ed7b51b0948e058b`. The complete `LIVE.log`, `MAXIMUM_PERFORMANCE.json`, failed `private.log` and ten succeeding private logs were reviewed. The failed private log has 2,575 lines and 123,101 bytes with SHA-256 `5a3d37bb3b7238d908bd43d6a5850ad39729783e824142e31515943e411b863f`. The original reports and raw evidence remain in the operator’s private run directory.

All ten historical PASS reports recorded zero unexplained missing sequences and zero pending replacements. Measured values are for the isolated local loopback lab.

| Resolution | Target FPS | Verified FPS |
| --- | ---: | ---: |
| 320×240 | 10 | 10.0 |
| 320×240 | 20 | 20.0 |
| 320×240 | 30 | 29.8 |
| 640×480 | 30 | 29.9 |
| 640×480 | 60 | 59.5 |
| 1280×720 | 10 | 10.0 |
| 1280×720 | 20 | 19.9 |
| 1280×720 | 30 | 29.9 |
| 1280×720 | 60 | 59.4 |
| 1920×1080 | 10 | 10.0 |

The failed run’s `BENCH_WINDOW` at line 1119 starts at 384126516806369 monotonic ns and ends at 384136516806369 ns. Values below are seconds after window start. The Rust write records for 177–179 are on lines 2568–2570. Those records contain durations and byte deltas.

| Sequence | Published | Validated receipt | Relay write | Next credit | FreeRDP verified |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 177 | 8.843785 | 8.847415 | 8.849653 | 8.854768 | 8.859750 |
| 178 | 8.894329 | 8.897946 | 8.900054 | 8.905124 | 8.910149 |
| 179 | 8.944676 | 8.948311 | 8.950377 | 8.955499 | 8.960528 |
| 180 | 8.993477 | 8.997216 | — | — | — |

Lines 2195–2196 show publication and validated receipt of 180. The historical relay emitted a nonterminal `BENCH_RELAY` record only after the next encoder credit, so its absence cannot say whether the UNIX write for 180 started or finished. The raw log contains zero producer publications for 181 or later, zero replacement records, and zero terminal records. At 9.025077 s after the window opened, the sampler observed that the client had stopped. The server stop sample follows about 25 µs later. The order of those polls cannot establish actual exit order. The server reports a connection age of 9,106,713,729 ns and 173,487,543 transmitted bytes. Its timer starts before negotiation and includes activation. The passing Full HD 10 and HD 60 connection ages were 10,165,026,710 ns and 10,178,363,646 ns, respectively.

In the original `qualify.py`, only `BenchmarkReceiver.run` emitted `BENCH_INVALID_ENVELOPE`, for any caught `EOFError` or `ValueError`. These included EOF before the next header, EOF during a header or payload, invalid magic or pixel format, invalid geometry or stride, bad length, bad sequence or generation, invalid timestamps, wrong digest, an invalid benchmark frame at construction or publication, extra bytes after terminal and exhaustion of the sequence budget. Socket timeouts, an expired deadline and ordinary socket I/O errors are `OSError` paths. Closing the mailbox raises `RuntimeError`. These paths did not directly emit the generic marker.

The marker is at line 2573, after the peer summaries and peer worker stop message and before scratch cleanup. The receiver flushed the marker before assigning its failure flag. On the recorded output order, a supervisor cancellation triggered by that flag cannot explain the already-exported reset. An independent relay or worker cancellation could still explain both symptoms. The historical supervisor closed the producer socket during teardown, which could produce the marker through EOF. Capture or consumer failure, a relay interruption, and bad or incomplete bytes for the next expected sequence cannot be distinguished from these records. There is no positive evidence of a digest failure, a buffer overwrite, or a deadline firing. In the pinned Rust server, a display future remains active while the session drive waits on other branches, and it can be dropped when another branch ends the session. A routine incoming PDU alone does not restart the frame read. [Pinned IronRDP session loop](https://github.com/Devolutions/IronRDP/blob/bc64e60220bf0479e91fa24e3d4e1e9521d84182/crates/ironrdp-server/src/server.rs#L4501)

## Deadlines and ownership

`D` is the validated measurement duration in seconds. Fixed bounds below cover individual operations. Values for duration-dependent deadlines are shown in 10, 30 and 120 s profile order.

| Stage | Bound |
| --- | --- |
| Build | 1,080 s for isolation admission, native builds, the pinned Cargo build and tests. The build marker switches the outer watchdog to `D+120` s (130, 150, 240). Both caps share the original `D+1200` s ceiling. |
| Startup | Supervisor waits 42 s for capture readiness. The headless worker bounds fixture compilation to 12 s, compositor and fixture readiness to 8 s each, ordinary control commands to 5 s, and the Wayland connect to 2 s. Native capture uses 3 s per Wayland synchronization or ready dispatch. |
| TLS handshake | The accepted-socket case has a 3 s TCP accept bound. IronRDP drives TLS inside its connection future. The benchmark supervisor’s separate 18 s activation/first-credit bound contains that handshake. There is no lab-specific independent TLS timer. The pinned server’s 30 s finalize timer applies to the handshake pass. FreeRDP’s connect and activation occur before its receive budget begins. [Pinned IronRDP finalization](https://github.com/Devolutions/IronRDP/blob/bc64e60220bf0479e91fa24e3d4e1e9521d84182/crates/ironrdp-server/src/server.rs#L5432) |
| Activation | 18 s waiting for first encoder credit after starting the RDP worker. Native capture waits up to 25 s for the start byte after publishing readiness. The receiver’s measurement lifecycle starts after activation. |
| Measurement | Native producer uses a monotonic window of exactly `D`. The native fixture receives the validated duration and clips every poll to its `D+60` s absolute lifetime (70, 90, 180). The individual fixture poll remains bounded at 25 s. Capture and fixture CPU limits are `D+20` s, and RDP worker children have `D+25` s CPU limits. Those are CPU ceilings. |
| UNIX progress | Producer frame and fixture operations have 2 s I/O bounds. Python waits at most 20 s for the first header byte after activation and 8 s for later frames. It shares a 2 s bound across the remaining header and payload. The relay shares one 2 s write budget across header and payload and waits up to 5 s for the next credit. Rust bounds the credit and assembly by one 8 s frame deadline. These bounds cannot grow with short I/O or retries. |
| Terminal drain | Relay uses one `D+12` s budget (22, 42, 132) from the start command, including the terminal frame. Capture-side receive uses `D+15` s (25, 45, 135) from start and caps terminal EOF wait at 8 s. The producer explicitly half-closes its write direction after the final frame and final fixture command so inherited descriptors cannot delay EOF. Trailing data after the terminal frame fails the run. |
| RDP disconnect | FreeRDP uses `D+12` s (22, 42, 132) after connect for terminal verification with event waits capped at 200 ms. It requests MCS disconnect after terminal verification. The Rust server checks the completed update and TCP write-half shutdown after TLS. The supervisor allows 5 s for consumer completion, followed by up to 8 s for the capture namespace. The RDP worker permits 3 s to reap the server after the client exits, within the case budget. |
| Absolute worker lifecycle | The accepted Rust benchmark connection is capped at `D+18` s (28, 48, 138). The positive RDP case is capped at `D+22` s (32, 52, 142). The native capture worker sampler uses `D+42` s (52, 72, 162) from producer launch. The headless Bubblewrap invocation is bounded at `D+90` s (100, 120, 210). The short RDP connection uses 9 s and negative cases stay separately limited. |
| Process cleanup | Stage verification precedes success. Headless owned children use 2 s TERM and 2 s KILL waits. Relay cleanup sets cancellation before socket shutdown, joins the reader and sampler with 3 s and 2 s limits, and uses bounded process waits. The outer runner uses 5 s TERM and 2 s KILL grace for its process group. |

BGRX8888 occupies exactly 307,200, 1,228,800, 3,686,400, 8,294,400, 14,745,600 and 33,177,600 bytes at the six supported resolutions. Geometry is allowlisted before allocation. C uses fixed products that fit signed Wayland pool and stride values. Rust checks the wire products and allocation. UNIX socket buffers are requested at 256 KiB and remain kernel-bounded. C retries interrupted or temporarily unavailable transfers and completes the synchronous producer write before reusing its conversion buffer. Python assembles into a fresh buffer, publishes a read-only view with no retained writable alias and never reuses a published buffer. Rust owns a `Vec` until it moves its bytes into the encoder update. The encoder asks for another credit only after completing the previous update. The mailbox still holds one pending frame.

`BENCH_FRAME_FAILURE` contains an allowlisted code, stage, direction and detail plus bounded numeric context. It records the expected and observed sequence when known, expected bytes, transferred bytes, validated frame size, monotonic timestamp and time left on the applicable deadline. For connection-level records, the Rust sequence is the last encoder-accepted frame and the FreeRDP sequence is the last independently verified frame. Peer records are forwarded even if their measurement telemetry fails independently. Reports order the causal candidates by monotonic observation time and use an explicit cancellation only when there is no non-cancellation failure. When investigating another failure, compare `capture_header`/`capture_payload` to `relay_header`, `relay_payload`, `relay_credit`, `server_header`, `server_payload`, `server_connection`, and `client_receive`. A `relay_credit` failure with a sequence establishes that both UNIX writes for that sequence finished. It does not establish that the encoder or client completed the frame.

## Local verification

The changed source was tested with staged Python `-I` imports, deterministic transport channels and both native C probes. The reference run passed all 74 then-current experimental Python tests and 10 pinned Rust tests. The Codex sandbox denied UNIX socketpair I/O and Bubblewrap loopback setup. The pinned Cargo checkout and dependencies were unavailable offline, and DNS for GitHub was blocked. The updated pinned example build, live transport and performance require the reference host.

## Full HD 20 FPS

Use the unprivileged reference host in the updated development checkout. Set `OE_RUST_BIN` to the verified Rust 1.94.1 toolchain’s bin directory, `OE_PRIVATE_LIBRARY` to the existing Aquamarine library, and `OE_TRUSTED_CHECKSUM` to its trusted SHA-256 file. This block builds the experiment with its original pinned inputs and stops if any stage fails. It uses six fresh private report directories. Historical summaries remain untouched.

```bash
set -euo pipefail
umask 077
ulimit -c 0
export PATH="${OE_RUST_BIN:?}:$PATH"
lab_library=${OE_PRIVATE_LIBRARY:?}
read -r lab_digest _ < "${OE_TRUSTED_CHECKSUM:?}"
[[ $lab_digest =~ ^[0-9a-f]{64}$ ]]
printf '%s  %s\n' "$lab_digest" "$lab_library" | sha256sum --check --quiet
[[ $(rustc --version) == 'rustc 1.94.1 '* && $(cargo --version) == 'cargo 1.94.1 '* ]]
sha256sum --check --quiet SOURCE-SHA256SUMS
(cd experiments/native-rdp && sha256sum --check --quiet SOURCE-SHA256SUMS)

run_dir=$(mktemp -d "${TMPDIR:-/tmp}/oe-18c3-frame-transport.XXXXXXXX")
printf 'REPORT_ROOT=%s\n' "$run_dir"
qualify_profile() {
    local name=$1 size=$2 fps=$3 seconds=$4 workload=$5
    shift 5
    timeout -k 10s 23m /usr/bin/python3 -IB experiments/native-rdp/benchmark.py \
        --private-library "$lab_library" --library-sha256 "$lab_digest" \
        --size "$size" --refresh 60 --fps "$fps" --duration "$seconds" --workload "$workload" \
        --report-dir "$run_dir/$name" "$@" </dev/null
}

qualify_profile vga10 320x240 10 10 movement
qualify_profile vga20 320x240 20 10 movement --prior "$run_dir/vga10/summary.json"
qualify_profile vga30 320x240 30 10 movement --prior "$run_dir/vga20/summary.json"
qualify_profile sd30 640x480 30 10 movement --prior "$run_dir/vga30/summary.json"
qualify_profile hd30 1280x720 30 10 movement --prior "$run_dir/sd30/summary.json"
qualify_profile fhd20 1920x1080 20 10 movement --prior "$run_dir/hd30/summary.json"
```

The Full HD 20 FPS profile directly requires HD 30 FPS. Its transitive chain is SD 30 FPS, then VGA 30, 20 and 10 FPS. The gate does not require the historical Full HD 10 FPS or HD 60 FPS profile. An optional HD 60 FPS comparison uses `qualify_profile hd60 1280x720 60 10 movement --prior "$run_dir/sd30/summary.json" --prior "$run_dir/hd30/summary.json"`.

For an operator-only stability check after the first Full HD 20 FPS PASS, use three additional independent runs. Keep each result even if one of the repetitions fails.

```bash
for attempt in 1 2 3; do
    if ! qualify_profile "fhd20-repeat-$attempt" 1920x1080 20 10 movement \
            --prior "$run_dir/hd30/summary.json"; then
        printf 'FHD20_REPEAT_FAILED=%s\n' "$attempt"
    fi
done
```

## Progressive follow-up

After the Full HD 20 FPS PASS, run the following in the same shell. Each profile supplies just its direct same-source prerequisites. A failure stops this sequence. The 120 s stress stage is optional and uses the matching passing 30 s report.

```bash
qualify_profile fhd30 1920x1080 30 10 movement --prior "$run_dir/hd30/summary.json"
for rate in 45 60; do
    qualify_profile "fhd$rate" 1920x1080 "$rate" 10 movement \
        --prior "$run_dir/hd30/summary.json" --prior "$run_dir/fhd30/summary.json"
done
qualify_profile qhd30 2560x1440 30 10 movement --allow-high-resolution --prior "$run_dir/fhd30/summary.json"
qualify_profile qhd60 2560x1440 60 10 movement --allow-high-resolution \
    --prior "$run_dir/fhd30/summary.json" --prior "$run_dir/qhd30/summary.json"
qualify_profile uhd30 3840x2160 30 10 movement --allow-high-resolution --prior "$run_dir/qhd30/summary.json"
qualify_profile uhd60 3840x2160 60 10 movement --allow-high-resolution \
    --prior "$run_dir/qhd30/summary.json" --prior "$run_dir/uhd30/summary.json"
qualify_profile fhd-uncapped 1920x1080 UNCAPPED 10 movement --allow-uncapped \
    --prior "$run_dir/hd30/summary.json" --prior "$run_dir/fhd60/summary.json"
qualify_profile qhd-uncapped 2560x1440 UNCAPPED 10 movement --allow-high-resolution --allow-uncapped \
    --prior "$run_dir/fhd30/summary.json" --prior "$run_dir/qhd60/summary.json"
qualify_profile uhd-uncapped 3840x2160 UNCAPPED 10 movement --allow-high-resolution --allow-uncapped \
    --prior "$run_dir/qhd30/summary.json" --prior "$run_dir/uhd60/summary.json"
qualify_profile fhd20-sustained 1920x1080 20 30 movement \
    --prior "$run_dir/hd30/summary.json" --prior "$run_dir/fhd20/summary.json"
qualify_profile fhd60-sustained 1920x1080 60 30 movement --prior "$run_dir/hd30/summary.json" \
    --prior "$run_dir/fhd30/summary.json" --prior "$run_dir/fhd60/summary.json"
if [[ ${OE_RUN_STRESS:-0} == 1 ]]; then
    qualify_profile fhd20-stress 1920x1080 20 120 movement --allow-stress \
        --prior "$run_dir/hd30/summary.json" --prior "$run_dir/fhd20-sustained/summary.json"
fi
qualify_profile fhd20-slow 1920x1080 20 10 movement --slow-consumer-ms 250 --prior "$run_dir/hd30/summary.json"
# The initial fhd20 report covers movement.
for workload in static text animation entropy; do
    qualify_profile "fhd20-$workload" 1920x1080 20 10 "$workload" --prior "$run_dir/hd30/summary.json"
done
```
