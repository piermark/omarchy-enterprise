# Phase 19J compatibility qualification

The approved reference host built IronRDP `bc64e60220bf0479e91fa24e3d4e1e9521d84182`. That revision remains the default. The separate configuration for `a6ed971711d392f3446d7bae2b634e24577c2c12` is ready to exercise on the approved host. Candidate qualification is **BLOCKED** pending build, security and license evidence. Supervised mstsc acceptance is **OPERATOR_REQUIRED**.

## Preserved reference build

- Run directory `/tmp/oe-rdp-engineering-k49dfs7a`
- Artifact directory `/tmp/oe-rdp-engineering-k49dfs7a/build-omvxn6in`
- Recorded source digest `7cc26db4206dd59a42e538938053a6365e36e8eecaf762907f95d3fc0b4c929d`
- Checkpoint SHA-256 `64c959e30ac5ac06f12f4a32f00b67425746acacd9d605df3cbad20a250d1125`
- Rust and Cargo 1.94.1. The checkpoint records `preflight PASS_OFFLINE`, `test PASS_OFFLINE` and `build PASS_BUILD`. It records 241 general Python, 147 native RDP Python and 17 integrated Rust tests passed, with zero skipped Python tests.

| Private artifact | Verified SHA-256 |
| --- | --- |
| `server` | `012f5d8735152f501a224185451dac17baf9da61f119be82b76003199dc68a2b` |
| `capture` | `3026159465485e961a2cc3b35ae7e3a7c2421cb04d7ba4ea33e59afbd370b973` |
| `input` | `ec27da28889616377e99067377fedebf4d52a0c1770bcd7938ad1a82e6c3c31a` |

The checkpoint and all three existing mode-`0500` binaries matched their saved hashes. The engineering status command reports the old source digest as stale for the updated checkout. A new supervised session requires a fresh guarded baseline build.

## Phase 19J verification

| Area | Result |
| --- | --- |
| Focused regressions | **PASS_OFFLINE**. 59 distinct Python cases across the affected engineering, direct and qualification suites, with zero skips. They cover candidate run separation, missing evidence, refusal to resume an isolation denial, and the synthetic certificate path and cleanup. Unchanged general, native build and integrated results come from the saved reference checkpoint. |
| Source integrity | **PASS_OFFLINE**. Root and native source manifests, Python and Bash syntax, tracked whitespace, and allowlist parity for the 196-file reviewed export. |
| Candidate preparation | **PASS_OFFLINE**. The private checkpoint records both exact revisions and lock blobs plus matching upstream license and toolchain blobs. The upstream comparison confirms the candidate descends from the baseline by 66 commits. |
| Candidate integrated build | **BLOCKED** here. The earlier official guard stopped at `NETLINK_ROUTE: Operation not permitted`. That operation was left stopped. The new candidate build, frozen tests and private transport suite await actual output from the approved reference host. |
| Candidate license and security | **BLOCKED**. The workflow collects a host-target Cargo closure and runs upstream acceptor and application fixtures after the guarded build. Transitive and native license review, Linux CredSSP v5+ enforcement, incorrect TLS binding rejection, SPNEGO MIC, confidentiality and end-to-end delegated authorization remain open. |
| Certificate readiness | **PASS_OFFLINE** with a synthetic CA and leaf. The local check verifies explicit trust, SAN, matching key, sufficient validity for the bounded trial and required server extensions, and records the leaf SHA-256. Real operator materials and Windows trust are **OPERATOR_REQUIRED**. |
| Live mstsc | **OPERATOR_REQUIRED**. One-shot lab port 13389 remains gated on a current default-pin build, certificate readiness and foreground authorization. The retained revision only supports the documented bare-NTLM lab path on Linux. Production port 3389 and enterprise sign-in remain outside the lab workflow. |

The candidate uses upstream's Rust CredSSP provider and keeps the existing server builder, inherited stream, TLS, validator and binder interfaces. The locked upstream acceptor tests cover wrapped NTLM, credential rejection and provenance. The existing private-loopback application fixture covers TLS pin rejection, wrong identity, frame delivery, disconnect and cleanup. Direct-mode mstsc NLA remains a supervised acceptance gate. The release export continues to use its existing allowlist. [Exact revision comparison and migration criteria](PHASE_19_COMPATIBILITY.md) · [Upstream acceptor tests](https://github.com/Devolutions/IronRDP/blob/a6ed971711d392f3446d7bae2b634e24577c2c12/crates/ironrdp-testsuite-core/tests/server/acceptor.rs)

## Reference-host qualification

Run from the updated development checkout on the approved reference host with the existing Rust and Cargo 1.94.1 on PATH.

```bash
tools/rdp-engineering.sh --mode reference --qualify-candidate
```

The command runs preparation, source checks, regressions, and the guarded candidate build and synthetic tests. Save the printed directory as `oe_candidate_run`. Inspect the checkpoint and stop on an isolation denial. A completed automated run can report `candidate-build PASS_BUILD` and still exits nonzero while `candidate-review BLOCKED` is outstanding. Promotion and rollback require reviewed changes and fresh guarded artifacts. [Promotion, rollback and license review](PHASE_19_COMPATIBILITY.md#reversible-qualification)

```bash
tools/rdp-engineering.sh --status --run-dir "$oe_candidate_run"
tools/rdp-engineering.sh --report --run-dir "$oe_candidate_run"
```

For baseline validation and a fresh supervised-test artifact, use `tools/rdp-engineering.sh --mode reference --full`. Save that separate passing directory as `oe_run`. Offline candidate preparation is available as `tools/rdp-engineering.sh --prepare-candidate`. Use `--resume --run-dir` to continue an interrupted plan for the same source. The tool refuses to resume a recorded isolation denial.

## Separately authorized mstsc trial

Use the passing baseline `oe_run` with approved endpoint/source and material variables from the Windows runbook. Local certificate readiness can be checked independently with the command in that runbook. The trial repeats the checks and requires the operator to type `START` before the listener opens. Record the Windows peer verification, authentication, activation, visible frame, input, disconnect and cleanup for that same attempt. [PKI inputs, variable definitions and operator worksheet](PHASE_19_WINDOWS_ACCEPTANCE.md)

```bash
tools/rdp-engineering.sh --mode supervised --supervised-trial --run-dir "$oe_run" \
  --bind-ip "$oe_bind" --client-ip "$oe_client" --credential-domain "$oe_computer" \
  --certificate-name "$oe_endpoint" --trusted-tls "$oe_chain" "$oe_key" "$oe_ca" \
  --private-library "$oe_aquamarine" --library-sha256 "$oe_library_sha256"
```
