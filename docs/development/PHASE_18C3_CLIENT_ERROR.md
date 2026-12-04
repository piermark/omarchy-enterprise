# Phase 18C.3 — FreeRDP client error reporting

When `freerdp_check_event_handles` returns `FALSE`, the client immediately reads `freerdp_get_last_error` and then calls `freerdp_error_info` with the FreeRDP instance through the installed 3.32.2 public API. It writes one `BENCH_FREERDP_ERROR=<last_error>,<error_info>` line to stderr, at most 42 bytes including the newline. The saved last error still selects `CLIENT_TRANSPORT` or `EVENT_PROCESSING`.

The case collector exports the line from client stderr during cleanup, including failed cases. It accepts a single complete record containing two decimal unsigned 32-bit values and discards malformed or duplicate records in the bounded scan. The error record is optional and has no effect on acceptance. Existing diagnostic limits, FreeRDP logging policy (`WLOG_LEVEL=OFF`), callback returns, and session behavior are preserved.

## Verification

- General Python suite passed all 216 tests. The native RDP Python suite passed 80 tests, including the four new collector tests. Sandbox restrictions on Unix socket I/O blocked one test and one eight-test class.
- The C client compiled and linked against installed FreeRDP and WinPR 3.32.2 with the runner's warning flags. Both native C self-tests passed. A temporary linked probe verified accessor order, numeric output, both failure classifications, and successful event processing without an error line.
- The two standalone Rust frame tests passed using the existing test binary. The pinned IronRDP build and live session were not run here. Bubblewrap could not open a `NETLINK_ROUTE` socket for the private network namespace.
- The root and native RDP source checksum manifests verified. The development report is included in the existing source export allowlist.

## Operator command

From the development checkout on the authorized lab host, use the existing Rust and Cargo 1.94.1 toolchain and set `OE_AQUAMARINE` and `OE_AQUAMARINE_SHA256` to the existing private library path and its trusted digest. This example uses the entry benchmark profile. To reproduce a failure from another profile, use its original arguments and the required passing prerequisite reports from the current source.

```bash
(
    set -eu
    umask 077
    report=$(mktemp -d "${TMPDIR:-/tmp}/oe-rdp-client-error.XXXXXXXX")/run
    status=0
    /usr/bin/python3 -IB experiments/native-rdp/benchmark.py \
        --private-library "${OE_AQUAMARINE:?}" --library-sha256 "${OE_AQUAMARINE_SHA256:?}" \
        --size 320x240 --refresh 60 --fps 10 --duration 10 --workload movement \
        --report-dir "$report" || status=$?
    printf 'BENCHMARK_REPORT=%s\n' "$report"
    if [[ -f $report/private.log ]]; then
        awk '/^BENCH_FREERDP_ERROR=/' "$report/private.log"
    fi
    exit "$status"
)
```

An empty result means the bounded log contains no valid event-processing error record. Failures before the event check or records lost to truncation can leave the line absent. Either library field can be zero.
