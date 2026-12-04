# Phase 20 final report

**Production Active Directory RDP and standalone RDP are BLOCKED.** The
reviewed backends provide pieces of the required stack. The missing production
interface is a maintained Linux server acceptor that can require modern CredSSP,
bind Kerberos to the intended service and TLS peer, and hand the verified
principal to authorization before opening the desktop. Keep the existing
IronRDP lab pin `bc64e60220bf0479e91fa24e3d4e1e9521d84182`. Candidate
`a6ed971711d392f3446d7bae2b634e24577c2c12` remains blocked from promotion.
[Backend decision and smallest supported integration](PHASE_20_BACKEND_DECISION.md)

## Delivered and verified

- Extended `tools/rdp-engineering.sh` through its existing Python driver with
  a resumable metadata-only domain readiness workflow. It checks the short
  name, FQDN, approved DNS addresses, exact SPN ownership and separate
  administrator attestations. It rejects ambiguous input and stores redacted
  findings. The workflow launches no RDP service and is ineligible as build
  evidence for a supervised trial.
- The readiness plan passed four metadata fixture and twelve existing broker
  tests (**PASS_SYNTHETIC**). The full focused engineering suite passed 13
  tests, including CLI input, redaction, resume and trial rejection. Both
  source manifests, Python and shell syntax, and the 196-file reviewed export
  passed (**PASS_OFFLINE**).
- A compile-only check confirmed the installed FreeRDP/WinPR 3.32.2 peer
  callback and NLA and Kerberos configuration declarations. ELF metadata
  confirmed WinPR links `libkrb5.so.3` (**PASS_OFFLINE**). Service ticket
  acceptance and mechanism/identity handoff are **NOT_TESTED**.
- Recomputed checkpoint and artifact hashes for both preserved reference
  builds. The saved candidate records **PASS_BUILD** for its original source,
  with 241 general and 151 native Python, 17 integrated Rust and 80 upstream
  acceptor passes. It records wrapped NTLM, negative credentials and synthetic
  transport including wrong identity, wrong pin and cleanup. Application
  transport uses TLS-only in that fixture. Those artifacts qualify only the
  saved source and provider. [Baseline evidence](PHASE_19J_FINAL_REPORT.md) · [Candidate evidence and hashes](PHASE_19K_FINAL_REPORT.md)
- A current-source guarded Rust build was **NOT_TESTED** in Phase 20. This
  phase changes the Python readiness workflow and reports. The earlier guarded
  operation denied by isolation was left stopped. The lab runner requires a
  current-source guarded baseline build before a new supervised trial.

## Candidate review result

| Gate | Decision |
| --- | --- |
| Resolved Cargo declarations | **PASS_OFFLINE** for the declaration inventory. The verified TSV contains 283 distinct entries with license and repository declarations. The prior exact-lock review found no mandatory reciprocal Cargo declaration. Preserve required license, attribution and NOTICE material, including Unicode data and the cumulative terms in AWS-LC. [Resolved closure review](PHASE_19K_FINAL_REPORT.md) · [AWS-LC license](https://github.com/aws/aws-lc-rs/blob/aws-lc-sys/v0.46.0/aws-lc-sys/LICENSE) |
| Native and bundled notices | **BLOCKED** for distribution. Read-only ELF inspection confirmed glibc and libgcc dependencies for the server, OpenSSL and Wayland client dependencies for capture, and Wayland client and xkbcommon for input. Exact version and transitive native provenance, static components and per-file notice closure still require reconciliation. The private Aquamarine library has a separate provenance and notice gate. |
| Upstream security policy | **BLOCKED**. The Linux provider uses legacy public-key binding below CredSSP v5. Advertising v6 does not enforce a peer minimum. The candidate's validator is reached after the exchange has run. The review requires v5+ enforcement before delegation. [Microsoft security considerations](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-cssp/57c0f867-a053-4c11-b47f-dff91c647405) · [Pinned acceptor](https://github.com/Devolutions/IronRDP/blob/a6ed971711d392f3446d7bae2b634e24577c2c12/crates/ironrdp-acceptor/src/credssp.rs) |
| TLS identity, binding and SPNEGO | **PASS_OFFLINE** for the source review of TLS public-key binding, protected credentials and required SPNEGO MIC handling. **BLOCKED** for direct Linux runtime proof of wrong binding rejection, a missing or invalid required MIC and confidentiality. The saved wrong-certificate-pin regression covers the TLS fixture. [Pinned-path evidence and outstanding regressions](PHASE_19K_FINAL_REPORT.md) |
| Authorization, credential provenance and owner attachment | **PASS_SYNTHETIC** for delegated origin, fixture identity matching and model owner/reconnect policy. **BLOCKED** for end-to-end NLA through the app validator and binder, real SSSD/PAM authorization, stable OS ownership and a retained live session. [Progress and supported handoff](PHASE_20_PROGRESS.md) |

## Operator handoff and rollback

The [acceptance runbook](PHASE_20_ACCEPTANCE.md) contains the consolidated
reference readiness command, administrator inputs, TLS and delegation gates,
the separately authorized TCP 13389 command and the domain acceptance
worksheet. Live mstsc and actual AD authentication are **OPERATOR_REQUIRED**
and have no Phase 20 **PASS_LIVE** evidence. Production uses TCP 3389 only
after qualification and separate authorization.

For source rollback, reverse only the Phase 20 edits to `oe/rdp_qualification.py`,
`tools/rdp-engineering.py`, the engineering tests and Phase 20 reports. Restore
the corresponding SHA-256 manifest entries after reverting the source and verify
both manifests. Preserve preexisting worktree changes. Leave saved Phase 19
runs available as historical evidence. Private Phase 20 readiness output can
be archived or removed by its operator. If a separately authorized lab trial
is interrupted, use its exact session path with the existing `stop`/`inspect`
procedure and verify the lab port and trial resources are released. There is
no Phase 20 deployment to undo. [Lab cleanup procedure](PHASE_19_WINDOWS_ACCEPTANCE.md)
