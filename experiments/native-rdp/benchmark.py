#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Run the isolated, staged native Wayland RDP benchmark and export sanitized metrics."""

import argparse
from dataclasses import asdict
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import re
import runpy
import select
import signal
import stat
import statistics
import subprocess
import tempfile
import time

DIRECTORY = Path(__file__).resolve().parent
ROOT = DIRECTORY.parents[1]
POLICY = runpy.run_path(str(ROOT / "tools/oe_lab_profiles.py"))
Profile = POLICY["Profile"]
RESOLUTIONS = tuple(POLICY["RESOLUTIONS"])
NS = 10**9
U64_MAX = (1 << 64) - 1
SCHEMA = 2
BUILD_READY = b"\nBENCHMARK_BUILD_STATUS=PASS\n"
# Reserve startup, activation, drain and teardown time from the original
# duration+1200-second outer budget, even after a slow cold build.
RUN_OVERHEAD_SECONDS = 120
BUILD_SECONDS = 1200 - RUN_OVERHEAD_SECONDS
PIPELINE_EVIDENCE = (
    b"BENCHMARK_PIPELINE_STATUS=PASS", b"SOURCE_INTEGRITY_STATUS=PASS",
    b"RDP_CASE_WRONG_PIN=PASS", b"RDP_CASE_WRONG_IDENTITY=PASS", b"RDP_CASE_POSITIVE=PASS",
    b"RDP_NAMESPACE_TEARDOWN=PASS", b"NETWORK_ISOLATION_STATUS=PASS_LIVE",
    b"CLEANUP_STATUS=PASS_LIVE", b"TLS_STATUS=PASS_LIVE",
)


class EvidenceError(ValueError):
    def __init__(self, code, metric, *, kind="INVALID", sequence=None,
                 expected_count=None, observed_count=None, **values):
        super().__init__(code)
        self.details = {"code": code, "metric": metric, "kind": kind, "sequence": sequence,
                        "expected_count": expected_count, "observed_count": observed_count,
                        "values": values}


def require_evidence(condition, code, metric, **details):
    if not condition:
        raise EvidenceError(code, metric, **details)


def require_count(rows, expected, metric, sequence=None):
    observed = len(rows)
    require_evidence(observed == expected, "RECORD_COUNT_MISMATCH", metric,
                     kind="MISSING" if observed < expected else "INVALID", sequence=sequence,
                     expected_count=expected, observed_count=observed)


def numbers(log, key, columns, maximum=None):
    pattern = rb"(?m)^" + key.encode() + rb"=([^\n]*)(\n|\Z)"
    records = []
    for match in re.finditer(pattern, log):
        if maximum is not None and len(records) >= maximum:
            raise EvidenceError("RECORD_LIMIT_EXCEEDED", key,
                                expected_count=maximum, observed_count=maximum + 1)
        if match.start(2) - match.start(1) > columns * 21 - 1 or not match[2]:
            raise EvidenceError("INVALID_NUMERIC_RECORD", key, expected_count=columns)
        fields = match[1].split(b",")
        if len(fields) != columns or not all(0 < len(field) <= 20 and field.isdigit() for field in fields):
            raise EvidenceError("INVALID_NUMERIC_RECORD", key,
                                expected_count=columns, observed_count=len(fields))
        record = tuple(map(int, fields))
        if any(value > U64_MAX for value in record):
            raise EvidenceError("NUMERIC_FIELD_OVERFLOW", key, maximum=U64_MAX)
        records.append(record)
    return records


def percentile(sorted_samples, fraction):
    """Nearest rank, with the median calculated separately."""
    return sorted_samples[max(0, math.ceil(len(sorted_samples) * fraction) - 1)]


def timing(samples):
    ordered = sorted(samples)
    if not ordered:
        return None
    if ordered[0] < 0:
        raise ValueError("Non-monotonic benchmark timing")
    return {name: round(value / 10**6, 6) for name, value in (
        ("median_ms", statistics.median(ordered)), ("p95_ms", percentile(ordered, 0.95)),
        ("p99_ms", percentile(ordered, 0.99)), ("max_ms", ordered[-1]),
    )}


def cadence(timestamps):
    intervals = [later - earlier for earlier, later in zip(timestamps, timestamps[1:])]
    return {"intervals": timing(intervals),
            "jitter_stddev_ms": round(statistics.pstdev(intervals) / 10**6, 6) if intervals else None}


def process_usage(log, profile, start, end, result):
    rows = {role: [] for role in profile.rss_budget_kib}
    usage_format = re.compile(rb"([a-z]{1,10}),([0-9]{1,20}),([0-9]+\.[0-9]+),([0-9]{1,12})")
    for line in re.finditer(rb"(?m)^BENCH_USAGE=([^\n]*)\n", log):
        match = usage_format.fullmatch(log, *line.span(1)) if line.end(1) - line.start(1) <= 67 else None
        require_evidence(match is not None, "INVALID_PROCESS_SAMPLE", "BENCH_USAGE")
        role, timestamp, cpu, rss = match.groups()
        role = role.decode()
        require_evidence(role in rows, "INVALID_PROCESS_ROLE", "BENCH_USAGE")
        samples = rows[role]
        require_evidence(len(samples) < profile.max_usage_samples, "RECORD_LIMIT_EXCEEDED", role,
                         expected_count=profile.max_usage_samples, observed_count=len(samples) + 1)
        require_evidence(len(cpu) <= 20 and 0 < int(timestamp) <= U64_MAX,
                         "INVALID_PROCESS_SAMPLE", role)
        samples.append((int(timestamp), float(cpu), int(rss)))
    stopped = {}
    stop_format = re.compile(rb"([a-z]{1,10}),([0-9]{1,20})")
    for line in re.finditer(rb"(?m)^BENCH_USAGE_STOPPED=([^\n]*)\n", log):
        match = stop_format.fullmatch(log, *line.span(1))
        require_evidence(match is not None, "INVALID_PROCESS_STOP_RECORD", "BENCH_USAGE_STOPPED")
        role, when = match[1].decode(), int(match[2])
        require_evidence(role in rows, "INVALID_PROCESS_ROLE", "BENCH_USAGE_STOPPED")
        require_evidence(role not in stopped and 0 < when <= U64_MAX and
                         (not rows[role] or rows[role][-1][0] <= when),
                         "INVALID_PROCESS_STOP_RECORD", role, stop_observed_ns=when)
        stopped[role] = when
    report = result["process_usage"] = {}
    for role, samples in rows.items():
        for earlier, later in zip(samples, samples[1:]):
            require_evidence(earlier[0] < later[0] and earlier[1] <= later[1],
                             "PROCESS_SAMPLE_REGRESSION", role, previous_ns=earlier[0],
                             observed_ns=later[0], previous_cpu_seconds=earlier[1], cpu_seconds=later[1])
        window = [sample for sample in samples if start <= sample[0] < end]
        peak = max((sample[2] for sample in samples), default=None)
        cpu, utilization = None, None
        if len(window) > 1:
            cpu = round(window[-1][1] - window[0][1], 6)
            utilization = round(cpu * NS * 100 / (window[-1][0] - window[0][0]), 3)
        report[role] = {"sampled_cpu_seconds": cpu, "sampled_cpu_percent": utilization,
                        "sampled_peak_rss_kib": peak, "rss_budget_kib": profile.rss_budget_kib[role],
                        "steady_state_samples": len(window)}
        if role in stopped:
            require_evidence(stopped[role] >= end, "PROCESS_STOPPED_IN_WINDOW", role,
                             expected_count=2, observed_count=len(window), stop_observed_ns=stopped[role],
                             window_end_ns=end)
        require_evidence(len(window) >= 2, "PROCESS_SAMPLES_MISSING", role, kind="MISSING",
                         expected_count=2, observed_count=len(window))
        require_evidence(peak <= profile.rss_budget_kib[role], "PROCESS_RSS_BUDGET_EXCEEDED", role,
                         expected_count=2, observed_count=len(window), rss_kib=peak,
                         budget_kib=profile.rss_budget_kib[role])
    return report


def gpu_usage(log, profile, start, end):
    if not profile.gpu_fdinfo:
        return None
    clients = {}
    for timestamp, client, busy_ns in numbers(
            log, "BENCH_GPU", 3, profile.max_gpu_samples * POLICY["GPU_CLIENT_LIMIT"]):
        if start <= timestamp < end:
            samples = clients.setdefault(client, [])
            require_evidence(len(clients) <= POLICY["GPU_CLIENT_LIMIT"] and len(samples) < profile.max_gpu_samples,
                             "GPU_RECORD_LIMIT_EXCEEDED", "BENCH_GPU")
            samples.append((timestamp, busy_ns))
    utilization = 0
    if not clients:
        return None
    for samples in clients.values():
        first, last = samples[0], samples[-1]
        if len(samples) < 2 or last[0] <= first[0] or last[1] < first[1]:
            return None
        utilization += 100 * (last[1] - first[1]) / (last[0] - first[0])
    return {"compositor_render_engine_percent": round(utilization, 3), "drm_clients": len(clients)}


def sequence_faults(sequences):
    return len(sequences) - len(set(sequences)), sum(a > b for a, b in zip(sequences, sequences[1:]))


def report_base(profile, exit_code, source_hash):
    return {
        "schema": SCHEMA, "source_manifest_sha256": source_hash, **asdict(profile),
        "target_fps": profile.fps or "UNCAPPED", "frame_bytes": profile.frame_bytes,
        "requested_output_refresh_hz": profile.refresh, "requested_fixture_fps": profile.fps or "UNCAPPED",
        "qualification_status": "FAIL", "measurement_status": "UNQUALIFIED",
        "pipeline_status": "FAIL", "frame_reconciliation_status": "NOT_EVALUATED",
        "measurement_validation_status": "NOT_EVALUATED", "measurement_diagnostic": None,
        "first_frame_failure": None,
        "performance_target_status": "UNAVAILABLE",
        "exit_code": exit_code, "loopback_only": True, "actual_output_refresh_hz": None,
        "compositor_reported_refresh_hz": None,
        "actual_generated_fps": None, "actual_fixture_fps": None, "actual_captured_fps": None,
        "actual_delivered_fps": None, "actual_verified_fps": None, "frame_counts": None,
        "frame_replacement_rate": None, "frame_loss_rate": None, "latency": None, "stage_timings": None,
        "frame_pacing": None, "process_usage": None, "raw_capture_bytes_per_second": None,
        "tls_transport_bytes_per_second": None, "rdp_application_bytes_per_second": None,
        "gpu_utilization": None, "thermal_throttling": None, "identified_bottleneck": "UNDETERMINED",
        "slowest_observed_stage": None, "connection_tcp_tx_bytes": None, "connection_duration_ns": None,
        "delivery_timing_basis": None,
        "rdp_activation_wait_ms": None, "rdp_client_connect_to_active_ms": None,
        "compositor_startup_seconds": None, "compositor_idle_sample": None, "measurement_error": None,
    }


def has_line(log, line):
    return re.search(rb"(?m)^" + re.escape(line) + rb"\n", log) is not None


def first_frame_failure(log):
    # Peer diagnostics are exported on process exit. Compare observation times,
    # with a teardown cancellation used only if there is no preceding failure.
    first = None
    order = None
    marker = re.escape(POLICY["FRAME_FAILURE_RECORD"])
    for match in re.finditer(rb"(?m)^" + marker + rb"[^\n]{0,255}\n", log):
        failure = POLICY["parse_frame_failure"](match[0])
        if failure is None:
            continue
        timestamp = failure["monotonic_ns"]
        key = (failure["code"] == "FRAME_CHANNEL_CANCELLED", timestamp is None, timestamp or 0)
        if order is None or key < order:
            first, order = failure, key
    return first


def summarize(profile, log, exit_code, source_hash):
    result = report_base(profile, exit_code, source_hash)
    result["first_frame_failure"] = first_frame_failure(log)
    if exit_code and (b"bwrap: loopback:" in log or b'"status": "BLOCKED"' in log):
        result.update(pipeline_status="BLOCKED", qualification_status="BLOCKED",
                      measurement_status="UNAVAILABLE", measurement_validation_status="UNAVAILABLE")
        return result

    try:
        require_evidence(len(log) <= profile.raw_log_bytes and (not log or log.endswith(b"\n")),
                         "RAW_LOG_TRUNCATED", "raw_log", kind="TRUNCATED",
                         expected_bytes=profile.raw_log_bytes, observed_bytes=len(log))
        missing_pipeline = next((line for line in PIPELINE_EVIDENCE if not has_line(log, line)), None)
        if not exit_code and missing_pipeline is None and result["first_frame_failure"] is None:
            result["pipeline_status"] = "PASS"
        for code in ("RAW_LOG_TRUNCATED", "BUILD_TIMEOUT", "RUN_TIMEOUT", "RUN_IO_ERROR"):
            if has_line(log, f"BENCHMARK_RUN_ERROR={code}".encode()):
                raise EvidenceError(code, "raw_log", kind="TRUNCATED" if code == "RAW_LOG_TRUNCATED" else "MISSING",
                                    expected_bytes=profile.raw_log_bytes, observed_bytes=len(log))
        if exit_code:
            worker_exit = re.search(
                rb'(?m)^\{"stage": "sandbox_exit", "status": "FAIL", "code": (null|-?[0-9]{1,3})\}\n', log)
            if worker_exit:
                status = worker_exit[1]
                raise EvidenceError("CAPTURE_WORKER_FAILED", "sandbox_exit",
                                    worker_exit_code=None if status == b"null" else int(status))
        peer_error = re.search(rb"(?m)^BENCH_DIAGNOSTIC_ERROR=([^\n]*)\n", log)
        if peer_error:
            error = None
            if peer_error.end(1) - peer_error.start(1) <= 140:
                error = re.fullmatch(
                    rb"(client|server),DIAGNOSTIC_(BYTE_LIMIT|INCOMPLETE_LINE|RECORD_LIMIT|INVALID_RECORD|MISSING_RECORD),"
                    rb"(BYTES|VERIFIED|CLIENT_ACTIVE|PAINT_COUNTS|WRITTEN|TCP_TX),([0-9]{1,8}),([0-9]{1,8})",
                    peer_error[1])
            require_evidence(error is not None, "INVALID_DIAGNOSTIC_STATUS", "peer_diagnostics")
            role, category, event, expected, observed = error.groups()
            kind = ("TRUNCATED" if category in (b"BYTE_LIMIT", b"INCOMPLETE_LINE")
                    else "MISSING" if category == b"MISSING_RECORD" else "INVALID")
            details = ({"expected_count": int(expected), "observed_count": int(observed)} if event != b"BYTES"
                       else {"expected_bytes": int(expected), "observed_bytes": int(observed)})
            raise EvidenceError("DIAGNOSTIC_" + category.decode(), event.decode(), kind=kind,
                                peer=role.decode(), **details)
        return validate_measurements(profile, log, result, missing_pipeline)
    except EvidenceError as exc:
        result.update(measurement_error=exc.details["code"], measurement_diagnostic=exc.details,
                      measurement_validation_status="FAIL")
        return result


def require_sequences(actual, expected, metric):
    if actual == expected:
        return
    mismatch = next(((a, e) for a, e in zip(actual, expected) if a != e), None)
    if mismatch is None:
        index = min(len(actual), len(expected))
        mismatch = (actual[index] if index < len(actual) else None,
                    expected[index] if index < len(expected) else None)
    observed_id, expected_id = mismatch
    require_evidence(False, "FRAME_SEQUENCE_MISMATCH", metric,
                     kind="MISSING" if len(actual) < len(expected) else "INVALID",
                     sequence=expected_id if expected_id is not None else observed_id,
                     expected_count=len(expected), observed_count=len(actual),
                     expected_sequence=expected_id, observed_sequence=observed_id)


def validate_measurements(profile, log, result, missing_pipeline):
    def records(key, columns, maximum):
        return numbers(log, "BENCH_" + key, columns, maximum)

    def peer_records(role, key):
        columns, cap = POLICY["peer_events"](role, profile.max_sequence)[key]
        return records("PEER_" + key, columns, max(cap, 2))

    def singleton(key):
        return records(key, POLICY["SINGLETON_EVENTS"][key], 2)

    result["frame_reconciliation_status"] = "FAIL"
    frames = {key: records(key, columns, profile.max_sequence) for key, columns in POLICY["FRAME_EVENTS"].items()}
    capture, received, relay, replacements, stale = (frames[key] for key in
                                                     ("CAPTURE", "RECEIVED", "RELAY", "REPLACED", "STALE_READBACK"))
    verified = peer_records("client", "VERIFIED")
    written = peer_records("server", "WRITTEN")
    paint = peer_records("client", "PAINT_COUNTS")
    producer, invalid_envelopes = singleton("PRODUCER_COUNTS"), singleton("INVALID_ENVELOPE")
    totals = []
    totals_format = re.compile(rb"produced=([0-9]{1,20}) delivered=([0-9]{1,20}) replaced=([0-9]{1,20})"
                               rb" peak_pending_depth=([0-9]{1,20})")
    for line in re.finditer(rb"(?m)^STREAM_TOTALS ([^\n]*)\n", log):
        require_evidence(len(totals) < 2, "RECORD_LIMIT_EXCEEDED", "STREAM_TOTALS",
                         expected_count=1, observed_count=len(totals) + 1)
        match = totals_format.fullmatch(log, *line.span(1))
        require_evidence(match is not None, "INVALID_NUMERIC_RECORD", "STREAM_TOTALS")
        totals.append(match.groups())
    sequences = [[record[0] for record in rows] for rows in (capture, received, relay, written, verified)]
    captured_seq, received_seq, relayed_seq, written_seq, verified_seq = sequences
    received_ids = set(received_seq)
    verified_ids = set(verified_seq)
    replaced_seq = [old for old, new in replacements if new == old + 1 and new in received_ids]
    duplicates, out_of_order = map(sum, zip(*(sequence_faults(values) for values in sequences)))
    expected_captures = set(captured_seq)
    if len(producer) == 1 and 0 < producer[0][0] <= profile.max_sequence:
        expected_captures.update(range(1, producer[0][0] + 1))
    expected_deliveries = expected_captures.difference(replaced_seq)
    missing = (expected_captures.difference(captured_seq)
               | expected_captures.difference(received_seq)
               | expected_deliveries.difference(relayed_seq)
               | expected_deliveries.difference(written_seq)
               | expected_deliveries.difference(verified_seq))
    counts = result["frame_counts"] = {
        "generated": None, "captured": None, "published": None, "producer_publications": None,
        "handed_to_encoder": len(relay), "delivered": len(written), "verified": len(verified_ids),
        "steady_state_verified": None,
        "verification_records": len(verified), "duplicate_verification_records": sequence_faults(verified_seq)[0],
        "missing_sequence_numbers": len(missing),
        "duplicate_sequence_records": duplicates, "out_of_order_sequence_records": out_of_order,
        "invalid_frames": None, "capture_failures": None, "stale_readbacks_retried": len(stale),
        "replaced_pending": None, "peak_pending_depth": None,
    }
    paint_fields = ("paint_callbacks", "graphics_update_callbacks", "repeated_framebuffer_observations",
                    "incomplete_framebuffer_observations", "sequence_regressions", "invalid_client_observations",
                    "terminal_completions")
    counts.update(zip(paint_fields, paint[0] if len(paint) == 1 else [None] * len(paint_fields), strict=True))
    if len(producer) == 1:
        counts.update(zip(("generated", "captured", "producer_publications", "capture_failures", "invalid_frames"),
                          producer[0], strict=True))
    failure = result["first_frame_failure"]
    invalid_transport = failure is not None and failure["stage"] in (
        "capture_header", "capture_payload", "capture_terminal", "server_header", "server_payload"
    ) and failure["code"] in (
        "FRAME_HEADER_INVALID", "FRAME_GEOMETRY_INVALID", "FRAME_LENGTH_INVALID",
        "FRAME_SEQUENCE_INVALID", "FRAME_TIMESTAMP_INVALID", "FRAME_DIGEST_MISMATCH"
    )
    observed_invalid = ((counts["invalid_frames"] or 0) + max(len(invalid_envelopes), int(invalid_transport))
                        + (counts["invalid_client_observations"] or 0))
    counts["invalid_frames"] = observed_invalid if observed_invalid or len(producer) == len(paint) == 1 else None
    if len(totals) == 1:
        produced, handed, replaced, depth = map(int, totals[0])
        counts.update({"published": produced, "replaced_pending": replaced, "peak_pending_depth": depth})

    require_count(totals, 1, "STREAM_TOTALS")
    require_count(producer, 1, "BENCH_PRODUCER_COUNTS")
    require_count(paint, 1, "BENCH_PEER_PAINT_COUNTS")
    require_evidence(1 < produced <= profile.max_sequence, "INVALID_PRODUCER_COUNT", "captured",
                     expected_count=profile.max_sequence, observed_count=produced, minimum=2)
    require_sequences(captured_seq, list(range(1, produced + 1)), "BENCH_CAPTURE")
    require_sequences(received_seq, captured_seq, "BENCH_RECEIVED")
    require_evidence(len(replaced_seq) == len(replacements), "INVALID_REPLACEMENT_RECORD", "BENCH_REPLACED",
                     expected_count=len(replaced_seq), observed_count=len(replacements))
    require_evidence(len(replacements) == replaced and produced == handed + replaced and
                     (not profile.slow_ms or replaced > 0) and depth == 1,
                     "REPLACEMENT_ACCOUNTING_MISMATCH", "STREAM_TOTALS",
                     expected_count=produced, observed_count=handed + replaced,
                     replacement_records=len(replacements), reported_replacements=replaced, peak_pending_depth=depth)
    replaced_ids = set(replaced_seq)
    require_sequences(replaced_seq, [seq for seq in captured_seq if seq in replaced_ids], "BENCH_REPLACED")
    require_evidence(handed > 0 and handed == len(relay), "ENCODER_HANDOFF_COUNT_MISMATCH", "BENCH_RELAY",
                     kind="MISSING" if len(relay) < handed else "INVALID", expected_count=handed,
                     observed_count=len(relay))
    require_sequences(relayed_seq, [seq for seq in captured_seq if seq not in replaced_ids], "BENCH_RELAY")
    require_sequences(written_seq, relayed_seq, "BENCH_PEER_WRITTEN")
    require_sequences(verified_seq, written_seq, "BENCH_PEER_VERIFIED")
    terminal_seq = captured_seq[-1]
    require_evidence(verified_seq[-1] == terminal_seq, "TERMINAL_FRAME_MISSING", "BENCH_PEER_VERIFIED",
                     kind="MISSING", sequence=terminal_seq, expected_count=1, observed_count=0)
    for rows, column, metric in ((capture, 8, "BENCH_CAPTURE"), (received, 3, "BENCH_RECEIVED"),
                                 (verified, 3, "BENCH_PEER_VERIFIED")):
        for row in rows:
            expected_flag = int(row[0] == terminal_seq)
            require_evidence(row[column] == expected_flag, "TERMINAL_FLAG_MISMATCH", metric,
                             sequence=row[0], expected_flag=expected_flag, observed_flag=row[column])
    raw_paints, _, repeated, incomplete, regressions, invalid, terminal = paint[0]
    require_evidence(terminal == 1 and relay[-1][3] == 0, "TERMINAL_COMPLETION_MISMATCH",
                     "terminal_lifecycle", sequence=terminal_seq, expected_count=1, observed_count=terminal,
                     credit_ns=relay[-1][3])
    require_evidence(not regressions and not invalid and raw_paints == len(verified) + repeated + incomplete,
                     "CLIENT_OBSERVATION_MISMATCH", "BENCH_PEER_PAINT_COUNTS",
                     expected_count=len(verified) + repeated + incomplete, observed_count=raw_paints,
                     sequence_regressions=regressions, invalid_observations=invalid)
    require_evidence(producer == [(produced, produced, produced, 0, 0)] and not invalid_envelopes,
                     "PRODUCER_ACCOUNTING_MISMATCH", "BENCH_PRODUCER_COUNTS", expected_count=produced,
                     observed_count=producer[0][0], captured=producer[0][1], published=producer[0][2],
                     capture_failures=producer[0][3], invalid_frames=producer[0][4],
                     invalid_envelopes=len(invalid_envelopes))
    require_evidence(len(stale) == len(set(stale)) and all(2 <= seq <= produced for seq, in stale),
                     "INVALID_STALE_READBACK_RECORD", "BENCH_STALE_READBACK")
    result["frame_reconciliation_status"] = "PASS"

    require_evidence(not result["exit_code"] and missing_pipeline is None and result["first_frame_failure"] is None,
                     "PIPELINE_REQUIREMENTS_FAILED",
                     missing_pipeline.split(b"=")[0].decode() if missing_pipeline else "pipeline",
                     kind="MISSING" if not result["exit_code"] else "INVALID",
                     exit_code=result["exit_code"])
    windows = singleton("WINDOW")
    require_count(windows, 1, "BENCH_WINDOW")
    start, end, protocol_refresh = windows[0]
    require_evidence(0 < start and end - start == profile.duration * NS and protocol_refresh <= 1_000_000,
                     "INVALID_MEASUREMENT_WINDOW", "BENCH_WINDOW", start_ns=start, end_ns=end,
                     expected_duration_ns=profile.duration * NS, protocol_refresh_millihz=protocol_refresh)
    require_evidence(capture[-1][1] >= end, "TERMINAL_BEFORE_WINDOW_END", "BENCH_CAPTURE",
                     sequence=terminal_seq, generated_ns=capture[-1][1], end_ns=end)

    capture_by_seq = {row[0]: row for row in capture}
    received_by_seq = {row[0]: row for row in received}
    relay_by_seq = {row[0]: row for row in relay}
    checks = ((capture, 1, "producer_generation"), (capture, 2, "capture_ready"),
              (capture, 6, "producer_publication"), (capture, 7, "capture_presentation"),
              (received, 1, "supervisor_receipt"), (relay, 1, "relay_completion"),
              (relay[:-1], 3, "credit_observation"), (verified, 1, "client_verification"))
    for rows, index, metric in checks:
        for previous, row in zip(rows, rows[1:]):
            require_evidence(previous[index] <= row[index], "TIMESTAMP_REGRESSION", metric, sequence=row[0],
                             previous_ns=previous[index], observed_ns=row[index])
    for seq, generated, ready, cycle, conversion, digest, publish, presentation, _ in capture:
        require_evidence(start <= ready - cycle <= generated <= ready <= publish and presentation > 0
                         and conversion + digest <= publish - ready,
                         "INVALID_CAPTURE_TIMING", "BENCH_CAPTURE", sequence=seq, window_start_ns=start,
                         generated_ns=generated, ready_ns=ready, publication_ns=publish,
                         capture_cycle_ns=cycle, conversion_ns=conversion, digest_ns=digest,
                         presentation_ns=presentation)
    for seq, observed, digest, _ in received:
        ready = capture_by_seq[seq][2]
        # Publication is logged after send returns. Reception can be observed first.
        require_evidence(ready <= observed - digest, "INVALID_RECEIPT_TIMING", "BENCH_RECEIVED",
                         sequence=seq, capture_ready_ns=ready, receipt_ns=observed, digest_ns=digest)
    for seq, sent, duration, credit in relay:
        receipt = received_by_seq[seq][1]
        require_evidence(receipt <= sent - duration, "INVALID_RELAY_TIMING", "BENCH_RELAY",
                         sequence=seq, receipt_ns=receipt, sent_ns=sent, duration_ns=duration)
        if seq != terminal_seq:
            require_evidence(sent <= credit, "INVALID_CREDIT_TIMING", "credit_observation",
                             sequence=seq, relay_completion_ns=sent, credit_observed_ns=credit)
    for previous, row in zip(relay, relay[1:]):
        handoff_start = row[1] - row[2]
        require_evidence(previous[3] <= handoff_start, "HANDOFF_BEFORE_CREDIT", "credit_observation",
                         sequence=row[0], previous_sequence=previous[0], credit_observed_ns=previous[3],
                         handoff_start_ns=handoff_start)
    for seq, observed, duration, _, _ in verified:
        sent, relay_duration = relay_by_seq[seq][1:3]
        # A client can process bytes before the supervisor resumes after handoff
        # or observes the encoder's next credit.
        require_evidence(sent - relay_duration <= observed - duration, "INVALID_VERIFICATION_TIMING",
                         "client_verification", sequence=seq, handoff_start_ns=sent - relay_duration,
                         verification_ns=observed, verification_duration_ns=duration)
    result["actual_output_refresh_hz"] = protocol_refresh / 1000 if protocol_refresh else None
    for match in re.finditer(rb'(?m)^\{"stage": "(?:virtual_output|startup|idle)"[^\n]{0,2048}\n', log):
        line = match[0]
        try:
            event = json.loads(line)
        except (ValueError, UnicodeError) as exc:
            raise EvidenceError("INVALID_COMPOSITOR_RECORD", "compositor") from exc
        if line.startswith(b'{"stage": "virtual_output"'):
            refresh = event.get("actual_refresh_hz")
            if type(refresh) in (float, int) and 0 < refresh <= 1000:
                result["compositor_reported_refresh_hz"] = refresh
        if line.startswith(b'{"stage": "startup"'):
            startup = event.get("seconds")
            if type(startup) in (float, int) and 0 <= startup <= 10:
                result["compositor_startup_seconds"] = startup
        if line.startswith(b'{"stage": "idle"'):
            cpu, rss = event.get("cpu_seconds"), event.get("rss_kib")
            if type(cpu) in (float, int) and 0 <= cpu <= 60 and type(rss) is int and rss > 0:
                result["compositor_idle_sample"] = {"cpu_seconds": cpu, "rss_kib": rss, "wall_seconds": 1}
    refresh_evidence = [result[key] for key in ("actual_output_refresh_hz", "compositor_reported_refresh_hz")
                        if result[key] is not None]
    if not protocol_refresh:
        result["actual_output_refresh_hz"] = result["compositor_reported_refresh_hz"]
    def in_window(timestamp):
        return start <= timestamp < end

    generated_window = [row for row in capture if not row[8] and in_window(row[1])]
    captured_window = [row for row in capture if not row[8] and in_window(row[2])]
    received_window = [row for row in received if not row[3] and in_window(row[1])]
    sent_window = [row for row in relay if row[3] and in_window(row[1])]
    credited_window = [row for row in relay if in_window(row[3])]
    verified_window = [row for row in verified if not row[3] and in_window(row[1])]
    tx = peer_records("server", "TCP_TX")
    activation = singleton("ACTIVATION")
    client_active = peer_records("client", "CLIENT_ACTIVE")
    require_evidence(bool(verified_window), "NO_IN_WINDOW_VERIFICATIONS", "verified_fps", kind="MISSING",
                     expected_count=1, observed_count=0, start_ns=start, end_ns=end)
    require_count(tx, 1, "BENCH_PEER_TCP_TX")
    tx_bytes, connection_duration = tx[0]
    written_bytes = sum(row[2] for row in written)
    require_evidence(tx_bytes >= written_bytes, "TCP_PAYLOAD_UNDERCOUNT", "connection_tcp_tx_bytes",
                     written_bytes=written_bytes, connection_tcp_tx_bytes=tx_bytes)
    require_evidence(connection_duration > 0, "INVALID_CONNECTION_DURATION", "connection_duration_ns",
                     duration_ns=connection_duration)
    for seq, encode_write_ns, _, digest_ns in written:
        require_evidence(encode_write_ns + digest_ns <= connection_duration,
                         "INVALID_SERVER_WRITE_DURATION", "BENCH_PEER_WRITTEN", sequence=seq,
                         encode_write_ns=encode_write_ns, digest_ns=digest_ns, connection_duration_ns=connection_duration)
    require_count(activation, 1, "BENCH_ACTIVATION")
    require_count(client_active, 1, "BENCH_PEER_CLIENT_ACTIVE")
    connection_start, active_at = client_active[0]
    first_sequence, first_verified, first_duration, _, _ = verified[0]
    verification_start = first_verified - first_duration
    # The window starts when capture receives GO after server encoder readiness.
    # FreeRDP's local PostConnect completes independently before its verifier runs.
    require_evidence(0 < connection_start <= start and connection_start <= active_at <= verification_start,
                     "INVALID_CLIENT_ACTIVATION_TIMING", "rdp_client_connect_to_active_ms", sequence=first_sequence,
                     expected_count=1, observed_count=len(client_active),
                     connection_start_ns=connection_start, client_active_ns=active_at,
                     first_verification_start_ns=verification_start, window_start_ns=start)

    process_usage(log, profile, start, end, result)
    result["gpu_utilization"] = gpu_usage(log, profile, start, end)

    generated_times = [row[1] for row in generated_window]
    captured_times = [row[2] for row in captured_window]
    credited_times = [row[3] for row in credited_window]
    verified_times = [row[1] for row in verified_window]
    counts["steady_state_verified"] = len(verified_times)
    for name, times in (("generated", generated_times), ("fixture", generated_times),
                        ("captured", captured_times), ("delivered", credited_times),
                        ("verified", verified_times)):
        result[f"actual_{name}_fps"] = len(times) / profile.duration
    result["frame_replacement_rate"] = replaced / produced
    result["frame_loss_rate"] = len(missing) / produced
    result["raw_capture_bytes_per_second"] = len(captured_times) * profile.frame_bytes / profile.duration
    result["frame_pacing"] = {"fixture": cadence(generated_times), "capture": cadence(captured_times),
                              "delivered": cadence(credited_times), "verified": cadence(verified_times)}
    result["latency"] = timing([row[1] - capture_by_seq[row[0]][2] for row in verified_window])
    # Post-write encoder credit times bound transport completion from above.
    # Attribute a frame's whole encrypted payload to its credit interval.
    result["delivery_timing_basis"] = "POST_WRITE_ENCODER_CREDIT_OBSERVED"
    credited_ids = {row[0] for row in credited_window}
    written_window = [row for row in written if row[0] in credited_ids]
    result["tls_transport_bytes_per_second"] = sum(row[2] for row in written_window) / profile.duration
    result["connection_tcp_tx_bytes"], result["connection_duration_ns"] = tx[0]
    result["rdp_activation_wait_ms"] = activation[0][0] / 10**6
    result["rdp_client_connect_to_active_ms"] = (active_at - connection_start) / 10**6
    result["stage_timings"] = {
        "capture_cycle": timing([row[3] for row in captured_window]),
        "pixel_conversion": timing([row[4] for row in captured_window]),
        "producer_sha256": timing([row[5] for row in captured_window]),
        "supervisor_sha256": timing([row[2] for row in received_window]),
        "server_sha256": timing([row[3] for row in written_window]),
        "capture_ready_to_publication": timing([row[6] - row[2] for row in captured_window]),
        "unix_relay_write": timing([row[2] for row in sent_window]),
        "encode_and_transport_write": timing([row[1] for row in written_window]),
        "full_pixel_verification": timing([row[2] for row in verified_window]),
        "freerdp_bitmap_decode_and_draw_callbacks": timing([row[4] for row in verified_window if row[4]]),
        "capture_protocol_presentation_cadence": cadence([row[7] for row in captured_window]),
    }
    result.update(qualification_status="PASS", measurement_status="QUALIFIED", measurement_validation_status="PASS")
    if profile.fps:
        met = result["actual_verified_fps"] >= profile.fps and all(
            rate >= profile.fps for rate in refresh_evidence)
        result["performance_target_status"] = "MET" if met else "MISSED"
    else:
        result["performance_target_status"] = "UNCAPPED"
    if profile.slow_ms:
        result["identified_bottleneck"] = "CONTROLLED_ENCODER_CREDIT_DELAY"
    elif profile.fps and any(rate < profile.fps for rate in refresh_evidence):
        result["identified_bottleneck"] = "OBSERVED_OUTPUT_REFRESH_SHORTFALL"
    elif replaced:
        result["identified_bottleneck"] = "DOWNSTREAM_ENCODER_OR_TRANSPORT_BACKPRESSURE"
    # This is a candidate based on measured time, not an attribution between
    # overlapping stages or between encoding and TLS writes.
    comparable = ("capture_cycle", "pixel_conversion", "producer_sha256", "supervisor_sha256",
                  "server_sha256", "unix_relay_write", "encode_and_transport_write", "freerdp_bitmap_decode_and_draw_callbacks", "full_pixel_verification")
    result["slowest_observed_stage"] = max(comparable, key=lambda stage: (
        (result["stage_timings"][stage] or {}).get("median_ms", -1)))
    return result


def source_manifest_sha256():
    digest = hashlib.sha256()
    for path in (ROOT / "SOURCE-SHA256SUMS", DIRECTORY / "SOURCE-SHA256SUMS"):
        digest.update(path.read_bytes())
    return digest.hexdigest()


def read_prerequisite(path, source_hash):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        metadata = os.fstat(stream.fileno())
        if (not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != os.getuid()
                or metadata.st_mode & 0o077 or metadata.st_size > 64 * 1024):
            raise ValueError("Prerequisite must be a private benchmark summary")
        row = json.load(stream)
    if (not isinstance(row, dict) or row.get("schema") != SCHEMA or row.get("qualification_status") != "PASS"
            or row.get("measurement_status") != "QUALIFIED"
            or row.get("source_manifest_sha256") != source_hash):
        raise ValueError("Prerequisite requires a passing benchmark from the current source")
    return row


def required_prerequisites(profile):
    """Return prerequisite profile fields that must each be satisfied."""
    requirements = []
    index = RESOLUTIONS.index(profile.resolution)
    if index:
        requirements.append({"resolution": RESOLUTIONS[index - 1], "fps": 30, "slow_ms": 0})
    if profile.resolution == RESOLUTIONS[0] and profile.fps in (20, 30):
        requirements.append({"resolution": profile.resolution, "fps": {20: 10, 30: 20}[profile.fps], "slow_ms": 0})
    if profile.fps == 0 or profile.fps > 30:
        requirements.append({"resolution": profile.resolution, "fps": 30 if profile.fps else 60, "slow_ms": 0})
    if profile.duration > 10:
        settings = asdict(profile)
        settings.pop("gpu_fdinfo")
        requirements.append(settings | {"duration": {30: 10, 120: 30}[profile.duration]})
    return requirements


def gate(profile, prerequisites, args):
    if (profile.resolution in RESOLUTIONS[-2:] and not args.allow_high_resolution
            or profile.fps == 0 and not args.allow_uncapped
            or profile.duration == 120 and not args.allow_stress):
        raise ValueError("QHD/4K, uncapped and 120-second benchmarks require their explicit opt-in")
    for requirement in required_prerequisites(profile):
        if not any(all(row.get(key) == value for key, value in requirement.items()) for row in prerequisites):
            raise ValueError("Missing passing prerequisite with " + ", ".join(
                f"{key}={value}" for key, value in requirement.items()))


def validate_admission(profile, args):
    source_hash = source_manifest_sha256()
    gate(profile, [read_prerequisite(path, source_hash) for path in args.prior], args)
    return source_hash


class RawLogLimitError(RuntimeError):
    pass


class BenchmarkTimeout(TimeoutError):
    def __init__(self, stage):
        super().__init__(f"Benchmark {stage.lower()} deadline expired")
        self.code = f"{stage}_TIMEOUT"


def capture_log(command, output, timeout, maximum, *, run_timeout=None):
    start = time.monotonic()
    deadline = start + timeout
    lifecycle_deadline = deadline + (run_timeout or 0)
    stage = "BUILD" if run_timeout is not None else "RUN"
    tail = b"\n"
    with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, start_new_session=True) as process:
        try:
            remaining_bytes = maximum
            while time.monotonic() < deadline:
                if not select.select((process.stdout,), (), (), max(0, deadline - time.monotonic()))[0]:
                    break
                chunk = os.read(process.stdout.fileno(), min(65536, remaining_bytes + 1))
                if not chunk:
                    try:
                        return process.wait(timeout=max(0, deadline - time.monotonic()))
                    except subprocess.TimeoutExpired as exc:
                        raise BenchmarkTimeout(stage) from exc
                if len(chunk) > remaining_bytes:
                    output.write(chunk[:remaining_bytes])
                    raise RawLogLimitError
                output.write(chunk)
                remaining_bytes -= len(chunk)
                if stage == "BUILD":
                    combined = tail + chunk
                    if BUILD_READY in combined:
                        stage = "RUN"
                        deadline = min(lifecycle_deadline, time.monotonic() + run_timeout)
                    tail = combined[-(len(BUILD_READY) - 1):]
            raise BenchmarkTimeout(stage)
        finally:
            if process.poll() is None:
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=2)
                except ProcessLookupError:
                    process.wait(timeout=2)


def serialize(report, directory):
    with tempfile.TemporaryDirectory(dir=directory) as staging:
        staged = Path(staging)
        with (staged / "summary.json").open("x", encoding="utf-8") as file:
            json.dump(report, file, indent=2, sort_keys=True, allow_nan=False)
            file.write("\n")
        # Publish the prerequisite-readable JSON only after both reports are ready.
        with (staged / "summary.csv").open("x", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=report.keys())
            writer.writeheader()
            writer.writerow({key: json.dumps(value, sort_keys=True, allow_nan=False)
                             if isinstance(value, dict) else value for key, value in report.items()})
        os.link(staged / "summary.csv", directory / "summary.csv")
        try:
            os.link(staged / "summary.json", directory / "summary.json")
        except OSError:
            (directory / "summary.csv").unlink()
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--private-library", required=True, type=Path)
    parser.add_argument("--library-sha256", required=True)
    parser.add_argument("--report-dir", required=True, type=Path, help="New mode-0700 directory for this run")
    parser.add_argument("--size", choices=RESOLUTIONS, default=RESOLUTIONS[0])
    parser.add_argument("--refresh", choices=POLICY["RATES"], type=int, default=60)
    parser.add_argument("--fps", choices=(*map(str, POLICY["RATES"]), "UNCAPPED"), default="10")
    parser.add_argument("--duration", choices=POLICY["DURATIONS"], type=int, default=10)
    parser.add_argument("--workload", choices=POLICY["WORKLOADS"], default="movement")
    parser.add_argument("--slow-consumer-ms", choices=(0, 100, 250, 500, 1000), type=int, default=0)
    parser.add_argument("--gpu-fdinfo", action="store_true")
    parser.add_argument("--prior", type=Path, action="append", default=[])
    parser.add_argument("--allow-high-resolution", action="store_true")
    parser.add_argument("--allow-uncapped", action="store_true")
    parser.add_argument("--allow-stress", action="store_true")
    args = parser.parse_args()
    fps = 0 if args.fps == "UNCAPPED" else args.fps
    spec = (f"{args.size}:{args.refresh}:{fps}:{args.duration}:{args.workload}:"
            f"{args.slow_consumer_ms}:{int(args.gpu_fdinfo)}")
    try:
        if os.getuid() == 0 or not re.fullmatch("[0-9a-f]{64}", args.library_sha256):
            raise ValueError("Expected an unprivileged operator and a lowercase library SHA256")
        profile = Profile.parse(spec)
        source_hash = validate_admission(profile, args)
        library = args.private_library.resolve(strict=True)
        os.umask(0o077)
        args.report_dir.mkdir(mode=0o700)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    command = ["bash", str(DIRECTORY / "run.sh"), "--experimental-wayland-stream",
               str(library), args.library_sha256, "--benchmark", spec]
    for prior in args.prior:
        command += ["--prior", str(prior.resolve(strict=True))]
    for enabled, flag in ((args.allow_high_resolution, "--allow-high-resolution"),
                          (args.allow_uncapped, "--allow-uncapped"), (args.allow_stress, "--allow-stress")):
        if enabled:
            command.append(flag)
    raw = args.report_dir / "private.log"
    with raw.open("xb") as file:
        try:
            exit_code = capture_log(command, file, BUILD_SECONDS, profile.raw_log_bytes - 128,
                                    run_timeout=profile.duration + RUN_OVERHEAD_SECONDS)
        except (OSError, RawLogLimitError, subprocess.SubprocessError) as exc:
            # Keep raw diagnostics in the owned directory. Do not copy error paths into summaries.
            error = ("RAW_LOG_TRUNCATED" if isinstance(exc, RawLogLimitError) else
                     exc.code if isinstance(exc, BenchmarkTimeout) else "RUN_IO_ERROR")
            file.write(f"\nBENCHMARK_RUN_ERROR={error}\n".encode())
            exit_code = 1
    with raw.open("rb") as file:
        report = summarize(profile, file.read(profile.raw_log_bytes + 1), exit_code, source_hash)
    try:
        serialize(report, args.report_dir)
    except (OSError, ValueError, TypeError):
        print("REPORT_SERIALIZATION_STATUS=FAIL")
        return 1
    for key in ("pipeline_status", "frame_reconciliation_status", "measurement_validation_status",
                "qualification_status", "performance_target_status"):
        print(f"{key.upper()}={report[key]}")
    if report["measurement_error"]:
        print(f"MEASUREMENT_ERROR={report['measurement_error']}")
    if report["first_frame_failure"]:
        print("FIRST_FRAME_FAILURE=" + json.dumps(report["first_frame_failure"], sort_keys=True))
    if report["qualification_status"] == "PASS":
        print("FRAME_SEQUENCE_STATUS=PASS_LIVE")
    if report["actual_verified_fps"] is not None:
        print(f"ACTUAL_VERIFIED_FPS={report['actual_verified_fps']:.3f}")
    return int(report["qualification_status"] != "PASS")


if __name__ == "__main__":
    raise SystemExit(main())
