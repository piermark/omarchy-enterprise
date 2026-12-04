# Phase 22 — hypr-rdp integration

**AD_RDP_AUTHENTICATION=BLOCKED.** The Enterprise adapter supports offline policy review and synthetic session management. Live activation remains blocked on both TCP 3389 and the laboratory port TCP 13389.

| Result | Scope | Evidence |
|---|---|---|
| BLOCKED | Upstream release build | Rust 1.94.1, hypr-rdp v0.1.9 at `952870d42bd33d8da4b4a0497a36f18bb1e06f6b`. `cargo build --release --locked --offline` exited 101 before compilation because the cache lacks IronRDP at `bc64e60220bf0479e91fa24e3d4e1e9521d84182`. |
| BLOCKED | Upstream offline tests | The locked test command hit the same dependency blocker before running any test. The command excludes TCP listener tests. The ignored FUSE mount test remained out of scope. |
| PASS_OFFLINE | Enterprise regression | 250 general Python tests passed, including nine Phase 22 tests. Enterprise native Python recorded 148 passes and two skip events. The skips cover one benchmark test and the stream test class where Unix socketpair I/O was denied. Static, source integrity and export checks passed. |
| PASS_BUILD | Enterprise native checks | Existing engineering automation built the capture, input, FreeRDP client, render-node fixture and standalone Rust frame tests. |
| PASS_OFFLINE | Enterprise native self-tests | Capture, input and client self-tests passed. All three standalone Rust frame tests passed. |
| PASS_SYNTHETIC | Session Broker | Mock processes exercised independent ownership, total and per-owner admission, sampled resource caps, idle expiration, input release, reconnect leases, process exit, graceful-stop requests and retryable cleanup. |
| NOT_TESTED | Live experience | Microsoft Remote Desktop, hardware rendering and encoding, audio, input and resize over RDP, real session ownership and reconnect. |
| OPERATOR_REQUIRED | Qualification | Supply approved, locked build inputs and resolve the live isolation, authentication and channel gates below before preparing a supervised reference procedure. |

The upstream reference and Enterprise baseline (`f50e811265c5ce2e269d028b3d75699a9eb017e5`) were clean. The original `Cargo.lock` SHA-256 remained `9dcc0df5b0a025eacbaceb4b435bbd6b76076077a2f622692ceebad2125c2dbf`. The available development libraries were libva 1.24.0, PipeWire 1.6.9, xkbcommon 1.13.2, Wayland client 1.26.0 and GBM 26.2.5. C/C++, CMake and PAM headers were present. Bindgen's shared `libclang` was unavailable through the host's standard library discovery. The locked registry dependencies still need verification once the pinned Git dependency is available. Upstream requires Hyprland 0.54+ and a suitable VA-API driver for hardware encoding.

## What Enterprise now supports offline

- The existing Remote Desktop policy accepts `backend: "hypr-rdp"` and a validated `hypr_rdp` section. Control Center reviews an explicit policy file or a reviewed saved policy and shows executable discovery, service observation, planned port, graphics settings, session limits and channel policy. The deployment plan applies no changes.
- The adapter maps to upstream AVC420, `wlr` or `ext` capture, fixed display dimensions and optional client-selected sizing, `auto` VA-API with OpenH264 fallback, explicit software or VA-API selection, client or compositor keyboard layout, and bounded FPS and EGFX frame budgets. Upstream implements virtual keyboard and mouse for its managed output. The Enterprise plan omits physical output selection.
- PipeWire playback maps to upstream `off`, `redirect` or `mirror`. Enterprise defaults to audio, clipboard and file transfer off. Upstream can turn clipboard **file** transfer off and supports explicit directions. Its text/image clipboard is always registered, so the off policy is a live deployment blocker. Drive redirection, microphone, printer, smart-card, other devices and multi-monitor sessions remain unsupported by the adapter.
- The synthetic broker reuses the established authorization and lease model. Defaults are fixed 1920×1080 with the balanced 30 FPS profile, four total sessions, one per owner, 900 seconds idle, and reconnect retention off. Mock per-session limits default to 1 GiB memory, 3,600 cumulative CPU seconds and 2 GiB disk.

## Remaining live blockers

- Upstream configured NLA validates a preconfigured credential with an optional NTLM domain label. It provides no AD-backed admission or OS session mapping. Its PAM mode uses TLS without NLA. Enterprise needs authenticated AD identity, group authorization, mandatory NLA and verified TLS before desktop or input attachment. Upstream currently selects a running compositor and sets up display and virtual input before listener admission.
- Qualify an OS-managed per-user compositor with private Wayland and Hyprland endpoints, existing GPU permissions limited to the approved render node, and enforced CPU, memory and disk quotas. Confirm teardown, input release and transport reattachment. Upstream disconnect hooks and SIGTERM shutdown support process lifecycle. The synthetic reconnect lease does not establish protocol reconnect support. The client-selected initial headless size lacks an Enterprise bound.
- Require a supported text/image clipboard disable control before enabling the default Enterprise policy. After qualification, verify the existing trusted certificate and client policy, approved listener scope and Microsoft Remote Desktop on TCP 13389. No listener was activated during this phase.

## Operator commands

Run policy review from the implementation checkout. Keep private policies in an operator-owned directory. A minimal laboratory draft is `{"version":2,"mode":"strict","backend":"hypr-rdp","port":13389}`.

```bash
python3 -B -m oe remote-desktop --policy "$phase22_policy"
python3 -B -m oe remote-desktop --policy "$phase22_policy" --deployment-plan
python3 -B -m unittest discover -s tests -p test_hypr_rdp.py
bash tools/rdp-engineering.sh --preflight
bash tools/rdp-engineering.sh --test
```

Once an approved Cargo cache contains the locked sources and the build prerequisites are available, use Rust 1.94.1 and run from the exact upstream reference revision. Use the existing Cargo cache or set `CARGO_HOME` to an approved populated cache location.

```bash
cd ~/Projects/hypr-rdp-reference
git rev-parse HEAD
rustc --version
sha256sum Cargo.lock
export CARGO_TARGET_DIR="$(mktemp -d /tmp/oe-phase22-target.XXXXXX)"
cargo build --release --locked --offline
cargo test --locked --offline -- \
  --skip server::auth::configured_connection_tests \
  --skip server::session_hook_connection_tests \
  --skip server::tests::replacement_policy_controls_candidate_acceptance \
  --skip server::tests::server_lifecycle
sha256sum Cargo.lock
```
