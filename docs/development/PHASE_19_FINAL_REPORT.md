# Phase 19 final engineering report

**Offline engineering passed. Secure Microsoft mstsc interoperability and
production deployment remain blocked.** The current IronRDP pin is
`bc64e60220bf0479e91fa24e3d4e1e9521d84182`. The candidate
`a6ed971711d392f3446d7bae2b634e24577c2c12` adds Linux wrapped NTLM and upstream
tests, but the official build stopped at Bubblewrap's network namespace
preflight. A candidate migration requires a separately qualified locked build
and synthetic provider acceptance. The Phase 18 Windows events leave the
initiating cause unresolved. [Dependency decision](PHASE_19_COMPATIBILITY.md)

## Delivered

- `tools/rdp-engineering.sh` runs offline validation by default and exposes
  separate reference-host and supervised modes. It records source, revision,
  toolchain, test results, exits, timing and approved build artifact hashes in an
  atomic checkpoint in the private run directory. The supervised command checks
  the build, stages trusted TLS material, prints the expected fingerprint and
  requires typed operator approval before starting the listener.
- The synthetic broker now covers independent ownership, per-owner quota,
  idle expiry, retention, reconnect generations, and memory, CPU and disk
  sample accounting. Local fixture evidence joins the existing SID-based
  directory policy. Bounded clipboard and read-only drive fixtures use active
  leases. Production identity, channel and desktop adapters remain gated.
- The read-only Control Center and optional installer review describe the
  planned listener, policy and readiness. Production service and restricted
  firewall configuration have a dry-run plan and dormant template. The
  protected gateway, installed service lifecycle and multiuser acceptance are pending.
- The existing public allowlist and release version were preserved. Experimental
  tooling, service templates and Phase 19 reports stay in development source.
  Public administrator, installation, remote desktop and troubleshooting
  guides describe the shipped review functionality.

## Verification

| Check | Result |
| --- | --- |
| General Python | PASS_OFFLINE · 241 passed. |
| Native RDP Python | PASS_OFFLINE · 138 passed. BLOCKED · One individual socketpair test and a whole-class setup skipped with EPERM. The class contains eight cases. Unittest counted 139 run cases and two skip entries. |
| Focused synthetic checks | PASS_SYNTHETIC · 51 qualification/direct cases passed with the same socketpair restriction. All 43 benchmark report cases passed. |
| Native C | PASS_OFFLINE · Capture, private input and FreeRDP client compilation and self-tests passed. Render-node C compiled and linked. No Phase 19 GPU live result. |
| Rust | PASS_OFFLINE · Three standalone frame tests with Rust 1.94.1. BLOCKED · No current-source integrated server or candidate build. |
| Syntax and configuration | PASS_OFFLINE · Python and Bash syntax, tracked whitespace, Italian catalog, example RDP policy and restricted port-plan checks passed. Static unit guards passed. BLOCKED · systemd unit verification could not configure its validation sockets. |
| Source integrity | PASS_OFFLINE · Both SHA-256 manifests verified. The reviewed 196-file export matched its allowlist and source manifest, including all exported bytes. The general suite passed again from the export. Git-index comparison still reflects the pre-existing untracked allowlist additions in this development worktree. |
| Operator acceptance | OPERATOR_REQUIRED · No new live listener, Windows trial, actual AD or production activation during this campaign. |

## Trust boundaries

The unprivileged host supervisor admits one approved IPv4 source on the lab
port. The protocol worker receives the connection through a bounded private
transport. CredSSP, peer binding and the application validator precede display
and input binding. The graphics worker uses its private Wayland connection and
the existing namespace, render-device and descriptor boundaries. Capture and
input authority are retired before worker cleanup. Lab credentials and copied
TLS key material are removed at the end of the session. Dedicated trials record
only bounded state markers instead of protocol payloads.

The production design still needs proof of cross-UID isolation, file and socket
ownership, operating-system resource controls, operator authorization and
retention cleanup. Package and dependency license approval remain tied to the
specific qualified build. The release plan preserves private operational data
outside the source export and requires approval before any activation or
migration.

## Ordered operator handoff

1. On the approved reference host, select the existing Rust and Cargo 1.94.1
   binaries and run `tools/rdp-engineering.sh --mode reference --full`.
   Require `build PASS_BUILD` and retain the printed private run directory.
2. Confirm that existing Windows policy permits peer verification before
   credentials. Provide the short-lived already trusted lab certificate,
   its matching key and CA bundle, the approved endpoint/source and the
   checksum-verified private Aquamarine library. If the Windows client requires
   SPNEGO, qualify the exact upstream candidate separately before any change of pin.
3. Use the single supervised trial command in the Windows runbook with the
   reference build's run directory. Type `START` only when both operators are
   ready. Record the gates and cleanup individually. Stop if endpoint trust or
   the required authentication mechanism cannot be established.
4. After the baseline, run the existing sustained benchmark on the authorized
   reference host. Treat production provider, session isolation, device channels,
   service deployment and package acceptance as separately scoped live gates.

[Operator commands and worksheet](PHASE_19_WINDOWS_ACCEPTANCE.md) ·
[Resumable milestone checkpoint](PHASE_19_CHECKPOINT.json) ·
[Progress](PHASE_19_PROGRESS.md) ·
[Deployment design](PHASE_19_DEPLOYMENT.md)

## Phase 19 feature-by-feature acceptance

PASS_OFFLINE denotes a source, configuration or offline regression check. PASS_BUILD denotes the official guarded build. PASS_SYNTHETIC denotes a controlled application fixture. PASS_LIVE denotes an observed reference-platform result and identifies its phase. FAIL denotes an exercised criterion that failed. BLOCKED denotes an unmet prerequisite or unavailable capability. NOT_TESTED denotes an unexercised criterion. DESIGN_ONLY denotes a design or policy without a qualified runtime. OPERATOR_REQUIRED denotes a supervised or administrator gate.

| Feature | Status | Evidence and remaining gate |
| --- | --- | --- |
| Exact IronRDP pin, license and lock | PASS_OFFLINE | Preserved `bc64e60220bf0479e91fa24e3d4e1e9521d84182`. Candidate reviewed independently. |
| Candidate Linux SPNEGO/NTLMv2 | BLOCKED | Upstream source and test coverage confirmed. Exact integrated build, locked Linux dependency/license closure, MIC, binding, v5+, provenance and negative credential criteria remain open. |
| Official integrated current-pin build | BLOCKED | Bubblewrap returned NETLINK_ROUTE operation not permitted before any retrieval or compile. Phase 18C.6.3 build results apply to that older bundle. |
| Native TCP admission at 13389 | PASS_LIVE (Phase 18) / NOT_TESTED (Phase 19) | One approved source was admitted in Phase 18C.6.3. Current-source live trial is supervised. |
| Production TCP 3389 and source restriction | PASS_OFFLINE / DESIGN_ONLY | Default port, restricted plan and conflict check are implemented. Production listeners and firewall application are pending. |
| Direct IP and DNS | PASS_SYNTHETIC / NOT_TESTED | CA fixture verifies both forms using SAN. DNS routing and the exact peer in mstsc require supervision. |
| Native Microsoft client without extra transport software | NOT_TESTED | Earlier TCP admission reached the installed client and ended before application authentication. A full desktop connection remains outstanding. |
| Server certificate issuance and trust | PASS_SYNTHETIC / OPERATOR_REQUIRED | Imported chain, key and explicit CA verified locally. Windows must verify the live leaf under existing policy before credential submission. |
| TLS peer validation and TLS 1.2/1.3 | PASS_SYNTHETIC / NOT_TESTED | Existing memory BIO fixtures cover peer rejection and TLS 1.2. The CA import path passed local TLS verification. The current native Windows TLS handshake is unverified. |
| Mandatory NLA and delegated provenance | BLOCKED | Source and existing synthetic validation remain. Official current-source IronRDP tests and live client negotiation are pending. |
| One-time synthetic account | PASS_SYNTHETIC / NOT_TESTED | Fresh bounded credential lifecycle, negative fixtures and local cleanup verified. Positive mstsc NLA has not been reached. |
| Local Linux sign-in | PASS_SYNTHETIC / DESIGN_ONLY | Synthetic distinct local UID, enabled state, TLS/NLA evidence, account check and group policy. OS-backed NLA and PAM session adapter pending. |
| Active Directory and qualified identities | PASS_SYNTHETIC / BLOCKED | Synthetic Kerberos evidence, qualified-name policy and stable SID mapping. Real server provider, account checks and AD trial pending separate approval. |
| Login, inspection and termination roles | PASS_SYNTHETIC | Independent roles and account rejection tested. Real admin authorization and durable audit need acceptance. |
| Independent Hyprland and Foot | PASS_LIVE (Phase 18) / NOT_TESTED (Phase 19) | Private compositor and mapped application previously observed before TCP. Current-source authenticated allocation remains unverified. |
| Session ownership and binding | PASS_SYNTHETIC / NOT_TESTED | Synthetic ownership and stale attachment rejection tested. Current mstsc application binding pending. |
| RDP activation and first server frame | NOT_TESTED | Neither reached in the supervised mstsc baseline. Current operator trial records them separately. |
| First frame visible in mstsc | NOT_TESTED | Requires operator observation of the isolated session. A local Wayland snapshot already exists from Phase 18. |
| Disconnect cleanup | PASS_LIVE (Phase 18) / NOT_TESTED (Phase 19) | Earlier incomplete connection released capture/input, reaped workers and removed credentials. Normal authenticated shutdown still needs evidence. |
| Session retention, reconnect and expiry | PASS_SYNTHETIC / DESIGN_ONLY | Independent generations and owners verified. The one-shot lab ends its desktop. Real retained-session transport remains pending. |
| Session quotas | PASS_SYNTHETIC / DESIGN_ONLY | Overall/per-owner limits, inactivity, retention and memory/CPU/disk sample handling tested. Kernel/process/filesystem limits for production pending. |
| Intel UHD 770 rendering | PASS_LIVE (Phase 18) / NOT_TESTED (Phase 19) | i915, DMA-BUF, GBM, EGL/GLES, pixel validation and private Aquamarine observed. No current-source performance or video encode result. |
| AMD, NVIDIA and hardware video encode | NOT_TESTED / DESIGN_ONLY | Vendor-supported interfaces reviewed. No real device or encode-in-RDP evidence. |
| 1280×720 | PASS_LIVE (Phase 18 local) / NOT_TESTED (mstsc) | Existing approval and local capture fit the 4 MiB worker. Interactive client and sustained Phase 19 evidence pending. |
| 1920×1080, 2560×1440, 3840×2160 | DESIGN_ONLY | Interactive backing file exceeds 4 MiB for each. Existing separate benchmark profiles require their own gates. |
| Frame pacing, damage, backpressure and telemetry | PASS_SYNTHETIC / NOT_TESTED | Existing bounded pipeline, damage model and 43 benchmark summary fixtures. Phase 19 measured target remains open. |
| Keyboard US, Italian and Polish | PASS_OFFLINE / NOT_TESTED | Existing virtual input/keymap self-test. Real mstsc layout, focus, response and key-up pending. |
| Pointer, buttons and vertical wheel | PASS_OFFLINE / NOT_TESTED | Synthetic input bridge covers each. Real client delivery and idle interaction remain open. |
| Horizontal wheel | BLOCKED | Bridge supports its axis. Current pin omits the Windows-facing capability flag. |
| Clipboard text and policy | PASS_SYNTHETIC / DESIGN_ONLY | Fixture enforces direction, UTF-8 bytes and attachment. No native clipboard factory registered or authorized live evidence. |
| Drive redirection | PASS_SYNTHETIC / DESIGN_ONLY | Owner-scoped local fixture, traversal/symlink and stale lease rejection. No native RDPDR adapter or live transfer. |
| Audio output and input | DESIGN_ONLY | Output factory exists upstream. Session-scoped opt-in, capture capability and live tests remain open. |
| Service validation, start/stop/restart and removal | PASS_OFFLINE / DESIGN_ONLY / BLOCKED | Dry-run policy and dormant unit guards checked. systemd verification blocked at socket setup. Production lifecycle binary and authorized host acceptance pending. |
| Firewalls and port conflicts | PASS_OFFLINE / DESIGN_ONLY | Scoped UFW, Firewalld and generic plans plus passive check. No applied rules or deployment test. |
| Control Center status and policies | PASS_OFFLINE / NOT_TESTED | Existing read-only model, unit observation and Italian messages tested. Full graphical check and deployment actions pending. |
| Guided installation | PASS_OFFLINE | Existing guided flow displays optional review and leaves activation disabled. A clean install can skip it. Live deployment stays gated. |
| Public source and packaging | PASS_OFFLINE / DESIGN_ONLY | Manifest parity and clean source export tests. Native lab, Phase 19 metadata and unit remain outside the public allowlist. Production package integration and upgrade/removal test pending. |
| Production release | BLOCKED | Secure Windows acceptance, qualified Linux/AD providers, isolated production broker/service, required live controls and authorized deployment remain open. |
