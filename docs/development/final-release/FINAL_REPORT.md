# Omarchy Enterprise 0.6.0 · final engineering report

The 0.6.0 application development candidate passed its Arch build and offline acceptance. It supports credential-free admission and desktop lifecycle tests, RDP policy review, TLS material lifecycle, and private installation staging. Production readiness remains `BLOCKED`.

## Implementation

- **Active Directory.** Connected verified peer authorization to synthetic broker admission and reconnect. Added identifiable account failures, a current-authority status contract, and an exact SID-to-UID broker binding check. The application preserves the existing NSS/SSSD configuration. [Phase 40](PHASE_40_AD.md)
- **Workstation.** Added a configurable same-owner reconnect window or immediate authenticated local recovery. Added explicit processing of confirmed desktop retirement. The existing seat contract preserves applications and requires independent physical display and input protection. [Phase 41](PHASE_41_WORKSTATION.md)
- **Multiuser.** Serialized admission, quota reservations, session transitions and cleanup. Exercised two concurrent owners and refusal of a third over the configured budget. Two, four and eight remain selectable capacity limits. [Phase 42](PHASE_42_MULTIUSER.md)
- **Control Center and installer.** Added translated readiness reasons and TLS certificate status and expiry. The readiness CLI fails closed. Service examples, a read-only migration command, staged upgrade retention, component removal and journal rollback ship in the application package. [Phase 43](PHASE_43_PACKAGING.md)

## Artifacts and source revisions

| Artifact | Result | SHA-256 |
| --- | --- | --- |
| `.build/final-release/omarchy-enterprise-0.6.0-1-any.pkg.tar.zst` | `PASS_BUILD`, `PASS_OFFLINE`. Unsigned application development archive. | `546e626735c0bda60b9ec37d74dacb759d8f091c5dcb1439c43f796737e3cd7e` |
| Local Phase 39 `release/hypr-rdp` | Prior `PASS_BUILD` with Rust 1.94.1. The source declares a local override and the binary contains build paths. Withheld from export. | `5fe8dc842a40a4bbfe0da7927e3cb11b493d5b6815dde6ddfd9bf39d25542598` |

The release workspace started from `f50e811265c5ce2e269d028b3d75699a9eb017e5`. The workspace policy exposes `.git` as read-only, so the Phase 40–43 edits remain in the working tree and have no new commit hashes. The native candidate is `9a994e8e4d84cf15f6ceb99ffe2cb9ca91e5833a`, preceded by `1c9d5ad2f4e6b4da60baf3e894a1eaf4801f812a`. The IronRDP owner baseline under review is `50fcdce6`. The native dependency lock and licenses are listed in the [dependency inventory](DEPENDENCY_INVENTORY.json).

## Verification

| Command | Result |
| --- | --- |
| `python -m unittest discover -s tests -p 'test_rdp_*.py'` | 56 passed |
| `python -m unittest discover -s tests -p 'test_hypr_rdp.py'` | 9 passed |
| `python -m unittest discover -s tests -p 'test_remote_*model.py'` | 12 passed |
| `python -m unittest discover -s tests -p 'test_image_provision.py'` | 10 passed |
| `python -m unittest discover -s tests -p 'test_phase15.py'` | 9 passed |
| `msgfmt --check`, `bash -n`, `git diff --check` | Passed. The compiled Italian catalog covers all strings in the RDP editor, status view and readiness blocker set. |
| `python tools/export-release.py "$SOURCE_DIR"` followed by `SOURCE_DATE_EPOCH=1796138401 bash tools/build-beta-package.sh --nocheck "$SOURCE_ARCHIVE" .build/final-release` | Passed. The five focused suites above were run separately. |
| `pacman -Qp`, `bsdtar` archive extraction and extracted CLI smoke test | Passed. Inspected 114 files, matched the declared dependencies, loaded Italian strings, checked the three policy templates and observed readiness exit 1. Exercised a clean dry run, staged install, schema migration, upgrade retention, component removal and rollback in a private temporary directory. |
| `systemd-analyze verify` | `NOT_TESTED`. The sandbox rejected the compound command because its temporary cleanup included a recursive removal. The command was not retried. |

No package-manager installation or live desktop test occurred. The archive contains service examples outside the systemd unit search paths. The smoke test ran the production gate directly against the default and each configured template.

## Remaining acceptance

Production requires a supported connection-bound Kerberos principal, SID and TLS-binding handoff to admit or reject before attachment, a fresh SID-to-UID account authority, and authenticated routing to the authorized desktop. Workstation activation also requires qualified physical console protection and local recovery. Optional multiuser activation requires a private session supervisor, per-user OS quotas and observed isolation.

The operator must authorize a disposable Omarchy and Windows environment, approve and verify the package and Phase 39 engine, establish trusted TLS and approved lab endpoints, and exercise the unmodified mstsc NTLMv2 regression. Once runtime gates are resolved, verify positive and negative AD cases, mandatory TLS and NLA, TCP 3389, verified ownership, same-owner reconnect, console protection and two-user isolation. Exercise real package install, upgrade, uninstall and rollback separately from private staging. [Operator runbook](OPERATOR_RUNBOOK.md) · [Acceptance matrix](ACCEPTANCE_MATRIX.json) · [Release blockers](RELEASE_BLOCKERS.md)
