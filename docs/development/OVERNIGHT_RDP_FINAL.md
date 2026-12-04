# Omarchy Enterprise · Phase 18C.4 overnight RDP report

## Executive summary

Implemented a separate experimental desktop path for one supervised Windows Remote Desktop connection. It starts an independent 1280×720 Hyprland desktop with a fullscreen Foot terminal and connects IronRDP to validated Wayland snapshots and a session-owned keyboard and mouse channel. One attachment consumes the session claim. The terminal, compositor, virtual devices and credentials are scoped to that launch.

The next acceptance gate is a visible desktop in mstsc, ordinary keyboard and mouse operation, 60 seconds of idle stability and clean disconnect. The sandbox blocked the private network namespace and full pinned Rust build. No live desktop or Windows compatibility result is claimed.

## Implemented and corrected

- Added an opt-in private desktop build and launcher. The Linux endpoint exists only on loopback inside a verified network namespace. An independently isolated graphics worker has the checked render-node library and uses a private Wayland socket. The staged Windows relay uses an already approved SSH route, consumes the readiness marker and opens its Windows loopback port for one client.
- Reused the ext-image-copy-capture SHM provider and IronRDP display interface. The direct descriptor handoff validates frame geometry, sequence and SHA-256. A bounded idle reply keeps a pending Wayland capture alive until the next real output commit. This addresses the idle capture behavior identified in pinned Hyprland source.
- Added fixed-geometry pointer, buttons, both wheel axes and US scan-code input with XKB modifiers. The input bridge accepts one inherited endpoint and releases held keys and buttons when it stops. An isolated endpoint failure now ends the session if its peer stays active beyond the cleanup window.
- Added one-session preparation, ownership, readiness, activation, disconnect and cleanup. The claim is atomic and consumed on failure. The launcher tears down both namespaces and removes temporary TLS credentials. Fresh connections use fresh sessions.
- Corrected the FreeRDP diagnostic gap. Public error values can both be zero on event processing failure. The benchmark now preserves an allowlisted, bounded sequence of synchronous WinPR error call sites. It still requires independent framebuffer and lifecycle verification. The supplied Full HD failure's initiating cause remains undetermined.

The work package checkpoints contain the design and evidence for [reliability](OVERNIGHT_01_RELIABILITY.md), [desktop](OVERNIGHT_02_REMOTE_DESKTOP.md), [input](OVERNIGHT_03_INPUT.md), [lifecycle](OVERNIGHT_04_SESSION_LIFECYCLE.md), [performance](OVERNIGHT_05_PERFORMANCE.md), [enterprise integration](OVERNIGHT_06_ENTERPRISE.md) and [quality](OVERNIGHT_07_QUALITY.md).

## Tests and source integrity

| Tests executed | Result |
| --- | --- |
| General Python suite | **PASS_OFFLINE** · 216 passed. |
| Native RDP Python suite | **PASS_OFFLINE** · 95 passed. **BLOCKED** · 9 of 104 discovered cases required UNIX socketpair I/O. |
| Native C probes and linked builds | **PASS_OFFLINE** · 3 probes passed and capture, input and FreeRDP binaries compiled with warnings as errors. |
| Rust 1.94.1 | **PASS_OFFLINE** · 2 standalone frame tests and 1 input wire-format test against a fixture of the exact pinned public event declarations. **BLOCKED** · full pinned example and its integration tests. |
| Configuration and static checks | **PASS_OFFLINE** · Python syntax and undefined-global scan, Bash syntax, Hyprland config and Foot config-only checks. |
| Source and release export | **PASS_OFFLINE** · 193 public checksum entries, 25 experiment entries, 194 export tree/archive entries and 77 pre-existing worktree hashes checked. The public allowlist, Rollback Preview and historical evidence were preserved. |

The run used the installed tools without installation or upgrades. The bwrap namespace preflight failed on `NETLINK_ROUTE` with EPERM. UNIX socketpair sends also returned EPERM, the render node was absent and GitHub DNS blocked pinned dependency retrieval. The Windows relay could not be exercised here. Automatic review rejected one command containing forced deletion of scratch files. The command did not run.

## Historical and current results

| Profile | Historical live result | Latest operator evidence |
| --- | --- | --- |
| Independent Hyprland, GPU/GBM/EGL, TLS, persistent capture and decoded full-frame evidence | **PASS_LIVE** | Current interactive path **BLOCKED** here. |
| 320×240 | 59.6 FPS historical maximum | 10.0, 19.9 and 29.9 at three targets. |
| 640×480 | 59.5 FPS historical maximum | 29.7 at target 30. |
| 1280×720 | 59.4 FPS historical maximum | 29.8 at target 30. |
| 1920×1080 | **PASS_LIVE** at 10.0 FPS | **FAIL** at target 20. 179 verified and sequence 180 received upstream. FreeRDP reported `EVENT_PROCESSING` and `0,0` before the recorded server reset and relay EOF. |
| QHD and UHD | **PASS_OFFLINE** for bounded frame framing | **NOT_TESTED** live for this phase. |

No new throughput number was measured. Validate the first remote desktop before repeating Full HD with the new source diagnostics. Hardware rendering is historical evidence. Hardware encoding needs its own driver, codec and mstsc qualification.

## Files changed

| Area | Files |
| --- | --- |
| Native transport and diagnostics | `experiments/native-rdp/capture.c`, `client.c`, `oe-lab.rs`, `qualify.py`, `run.sh` and `SOURCE-SHA256SUMS` |
| Interactive runtime and input | `experiments/native-rdp/desktop.py`, `input.c`, `build-input.sh`, `windows-relay.ps1`, `oe_desktop_input/mod.rs` and the two licensed virtual-input XML files under `protocols/` |
| Regression coverage | `experiments/native-rdp/test_capture.c`, `test_client.c`, `test_desktop.py`, `test_input.c` and `test_qualify.py`. The two Rust sources also contain test coverage. |
| Development reports | Seven `docs/development/OVERNIGHT_0*.md` checkpoints, `RDP_FIRST_CONNECTION.md` and this report. |

## Next operator commands

Follow [RDP_FIRST_CONNECTION.md](RDP_FIRST_CONNECTION.md) for all approvals, checksum variables, staging, certificate checks, exact Windows commands, graphical acceptance and cleanup. After setting the required variables on the approved reference host, the first build and preparation commands are:

```bash
cd "${OE_CHECKOUT:?}"
export PATH="${OE_RUST_BIN:?}:$PATH"
umask 077
lab=$(mktemp -d /tmp/oe-desktop-build.XXXXXXXX)
timeout -k 5s 1100s bash experiments/native-rdp/run.sh --build-desktop "$lab"
python3 -IB experiments/native-rdp/desktop.py prepare "$lab"
```

Continue at the `connect.sh` creation step in the procedure. On the approved Windows client, start the relay and launch the staged `.rdp` file after the relay reports readiness.

```powershell
.\windows-relay.ps1 -SshTarget $SshTarget -RemoteLauncher $RemoteLauncher
mstsc.exe (Join-Path (Get-Location) 'oe-first-connection.rdp') /public
```

Run the Windows commands in separate terminals. Verify the isolated banner and geometry, type the fixture text, check modifiers and mouse actions, wait 60 seconds idle, verify responsiveness and disconnect. Review both endpoints for cleanup before removing the private artifacts.

## Remaining roadmap

1. Build the full pinned example and qualify the 1280×720 desktop, keyboard, mouse and shutdown with Windows mstsc.
2. Repeat the bounded Full HD 20 FPS target after its current-source prerequisites. Capture the FreeRDP source-call-site record and correct a specific cause if it is confirmed.
3. Qualify sustained sessions and HD/Full HD before gated QHD, UHD and hardware encoder experiments. Add broker-owned attachment generations before testing retained reconnection.
4. Implement and qualify enterprise TLS and CredSSP/NLA, AD identity, session authorization, redirection policy and administrative controls in an approved isolated environment. Keep the existing Rollback Preview workflow.

## Final statuses

| Status | Result |
| --- | --- |
| `REMOTE_DESKTOP_IMPLEMENTATION_STATUS` | **BLOCKED** for full integrated build and live qualification. The experimental implementation and standalone/offline checks are in place. |
| `WINDOWS_MSTSC_ACCEPTANCE_STATUS` | **NOT_TESTED**. |
| `HEADLESS_SESSION_STATUS` | **BLOCKED** for the current desktop path. Earlier isolated rendering **PASS_LIVE**. |
| `KEYBOARD_STATUS` | **PASS_OFFLINE** for mock translation and release. Windows acceptance **NOT_TESTED**. |
| `MOUSE_STATUS` | **PASS_OFFLINE** for mock translation and release. Windows acceptance **NOT_TESTED**. |
| `RECONNECTION_STATUS` | **NOT_TESTED** live. Fresh-session policy exercised offline. |
| `FULL_HD_STATUS` | **FAIL** in the supplied 20 FPS run. Historical 10 FPS **PASS_LIVE**. Current live retest **NOT_TESTED**. |
| `QHD_STATUS` | **NOT_TESTED** live. **PASS_OFFLINE** for framing. |
| `UHD_4K_STATUS` | **NOT_TESTED** live. **PASS_OFFLINE** for framing. |
| `HARDWARE_ENCODING_STATUS` | **NOT_TESTED**. |
| `ENTERPRISE_IDENTITY_STATUS` | **NOT_TESTED** against a live directory. Design and existing fixtures only. |
| `REGRESSION_TEST_STATUS` | **PASS_OFFLINE** for all executable cases. Nine real-socket cases and full pinned Rust integration **BLOCKED**. |
| `SOURCE_INTEGRITY_STATUS` | **PASS_OFFLINE**. |
| `NEXT_OPERATOR_COMMAND` | `timeout -k 5s 1100s bash experiments/native-rdp/run.sh --build-desktop "$lab"` after Step 2 preconditions. |
