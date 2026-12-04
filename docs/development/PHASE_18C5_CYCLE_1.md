# Phase 18C.5 · Cycle 1

The fullscreen Foot profile remains the first supervised mstsc target. It uses one private 1280×720 Hyprland output, a US keymap and at most 10 snapshots per second. It accepts one attachment and disposes of the session on disconnect or failure. Cycle 1 adds an opt-in workspace profile and improves build publication, RDP readiness and input coverage. The updated integrated build is **BLOCKED** in the sandbox. The Windows result is **NOT_TESTED**.

## Integrated build and confirmed defects

- The operator’s 30 November baseline reported `HOST_CHECK_STATUS=PASS`. Its complete integrated release build compiled the pinned IronRDP example with Rust and Cargo 1.94.1. All 13 example tests, 216 general tests and 104 experimental Python tests passed on that host. Its three private staged binaries were present with mode 0500. There were 25 `unused_crate_dependencies` warnings on the build and the same 25 on the test compilation. The example now scopes a lint allowance to that one warning from sharing the upstream server crate’s dependency list. The pin, manifests, `helper` feature, locked build and frozen tests keep their existing checks.
- Build publication previously wrote final filenames one at a time and could leave a partial output after an installation error. It now stages all three executables before publishing, refuses to overwrite an existing destination and rolls back its own published files on failure. Two preparations could also race through the old fresh-directory check and touch the same TLS files. Preparation now claims an exclusive directory marker before creating secrets and removes the marker when done.
- The Linux relay previously published readiness immediately after spawning the Rust process, before that process validated its inherited descriptors or loaded its TLS identity. The Rust peer now sends a one-byte setup acknowledgment on a separate inherited socketpair after initializing TLS and its accepted TCP stream. The relay has five seconds to receive it before forwarding readiness to Windows. Setup failure reaps the peer and closes both graphics channels.
- The Wayland teardown check now requires an absent or refused socket. Permission errors and timeouts provide insufficient cleanup evidence. The Windows relay reports fixed failure stages, disables SSH agent and X11 forwarding, waits for server readiness before accepting one Windows loopback client, and explicitly half-closes the TCP send direction after the server’s output drains. Windows relay execution remains pending.

## Desktop and input

The optional `workspace` profile uses Hyprland’s installed default wallpaper and dwindle tiling, a Quickshell top bar with a clock and two app launchers, and separate Foot windows for a shell and the nano editor. The first terminal and the bar must map on the private output before readiness. Closing the initial terminal in workspace mode leaves the compositor and bar available. The runtime, shell configuration, editor files, XDG data and Wayland endpoint are session-owned.

The reference executable inventory here included Hyprland 0.56.2, Quickshell 0.3.2 distributed by Omarchy, Foot, less and nano. Separate Waybar, Hyprpaper, swaybg, Walker and Hyprlauncher executables were absent. This profile uses a private Quickshell configuration and two fixed application entries. The full Omarchy plugin shell, desktop application catalog, XWayland applications and host D-Bus services are outside the profile.

The launcher sets one selected layout in Hyprland and in the native bridge. Mock events exercised US Shift and right Control, Caps Lock and Num Lock, duplicate held-key presses, malformed records, releases, pointer clipping and relative overflow, button state, both wheel axes and fractional wheel accumulation. The installed Italian XKB map produced `è` and AltGr+`è` produced `[`. The installed Polish map produced `ą` and Shift+AltGr+A produced `Ą`. These results cover native translation into mock endpoints. Application repeat behavior, Windows scancode and layout delivery, Unicode/IME, and visible pointer and scroll behavior require supervised testing.

## Verification

| Check | Result |
| --- | --- |
| General Python regression | **PASS_OFFLINE** · 216 passed. |
| Experimental Python regression | **PASS_OFFLINE** · 102 passed. **BLOCKED** · 9 of 111 discovered cases require UNIX socketpair I/O and received EPERM. Unittest reports two skips, one of which represents an eight-test class. |
| Native C | **PASS_OFFLINE** · Capture, FreeRDP client and input bridge compiled and linked. Three native probes passed with `-Wall -Wextra -Werror` and the existing FreeRDP deprecation exception. Linked FreeRDP and WinPR were both 3.32.2. |
| Pinned Rust integration | Baseline **PASS_OFFLINE** on the operator host, 13 example tests. Updated build **BLOCKED** here. Running the integrated entry point reached Bubblewrap’s network-namespace preflight and received EPERM while opening `NETLINK_ROUTE`. No dependency retrieval or Cargo build followed that failure. |
| Standalone Rust | **PASS_OFFLINE** · Two existing frame geometry and allocation tests passed with Rust 1.94.1. This covers the frame module. |
| Staging and configuration | **PASS_OFFLINE** · Published byte-identical copies of the three baseline binaries with mode 0500 in a separate private directory. Hyprland’s config validator passed all six profile/layout combinations. QML lint passed against the installed imports with the tool’s `PanelWindow` creatability diagnostic suppressed for Quickshell’s platform-selected type. Python compilation and undefined-global scan, Bash syntax, and whitespace checks passed. |
| Source integrity and export | **PASS_OFFLINE** · 27 experimental and 193 root checksums verified. All 194 release tree and archive entries matched the existing allowlist and manifest. Native RDP experiment sources, Cycle 1 documentation, binaries, private configuration and credentials stayed outside the Phase 15 export. Checked 95 pre-existing worktree files against their starting hashes. |
| Private Aquamarine | **PASS_OFFLINE** · Existing library matched the trusted digest and `readelf` reported `libaquamarine.so.14`. Phase 18B records matching exported symbols, loader selection, relocation and hardware-rendering evidence on the reference stack. Portability to other compositor, driver and Aquamarine builds remains unqualified. [Phase 18B report](PHASE_18B_FINAL_REPORT.md) |
| Interactive graphics and mstsc | **BLOCKED** for a local live attempt by the namespace restriction and absent render node. **NOT_TESTED** on Windows. The sandbox had no Windows PowerShell runtime. There were no automated events on a physical desktop. |

The saved Full HD/20 movement run remains **FAIL** after 179 independently verified frames. Its first recorded failure is FreeRDP event processing with public error values `0,0`. The server subsequently reported reset and the relay lost credit for sequence 180. That report predates the bounded WinPR source-site output. Cycle 1 exercised the existing native probe and diagnostic regressions, and the initiating cause remains open. Geometry, full-frame verification and benchmark profiles keep their current gates. No new CPU, memory, throughput, latency, FPS or codec qualification was measured. [Full HD procedure](PHASE_18C3_FRAME_TRANSPORT_FIX.md) · [WinPR diagnostic checkpoint](OVERNIGHT_01_RELIABILITY.md)

Retained reconnect, a broker, additional interactive resolutions and dynamic resize are deferred. The enterprise identity, NLA/CredSSP, clipboard and redirection designs and Rollback Preview retain their previous scope. For future packaging, keep the opt-in lab workers, protocol sources and workspace assets together. Keep the reference-build Aquamarine artifact, operator checksums, TLS material and session directories private. Bundle or support a different library only after its compositor ABI and isolation checks qualify on that target.

## Files changed

| Area | Paths relative to the checkout |
| --- | --- |
| Build and runtime | `experiments/native-rdp/run.sh`, `desktop.py`, `oe-lab.rs`, `input.c` |
| Optional workspace | `experiments/native-rdp/workspace.qml`, `workspace-app.sh` |
| Windows relay and acceptance | `experiments/native-rdp/windows-relay.ps1`, `docs/development/RDP_FIRST_CONNECTION.md` |
| Coverage and source integrity | `experiments/native-rdp/test_desktop.py`, `test_input.c`, `SOURCE-SHA256SUMS` |
| Checkpoint | `docs/development/PHASE_18C5_CYCLE_1.md` |

## Next operator actions

1. On the approved reference host, use the existing toolchain in the cycle checkout. Repeat the two Python suites with stdin closed so all real socketpair cases can run.

   ```bash
   cd "${OE_CHECKOUT:?}"
   export PATH="${OE_RUST_BIN:?}:$PATH"
   timeout -k 5s 90s python3 -B -m unittest discover -s tests -q </dev/null
   timeout -k 5s 180s python3 -B -m unittest discover -s experiments/native-rdp -v </dev/null
   ```

2. Follow the [supervised first connection procedure](RDP_FIRST_CONNECTION.md) from Step 1. Use a fresh private build directory and require `DESKTOP_BUILD_STATUS=PASS`. Carry out the fullscreen US test with the operator, including the displayed frame, keyboard and mouse, 60-second idle dwell and complete teardown. Retain the last fixed stage on a failure and use a fresh preparation for any approved retry.
3. If the fullscreen US baseline passes, run the workspace test and the separate Italian and Polish layout attempts in Step 6. Only mark an item **PASS_LIVE** with the corresponding observed evidence.
4. After the interactive test, rerun the five current-source prerequisites and the Full HD/20 case. Collect only `BENCH_FREERDP_ERROR`, `BENCH_FREERDP_SOURCE` and `BENCH_FRAME_FAILURE` records for diagnosis. [Full HD procedure](PHASE_18C3_FRAME_TRANSPORT_FIX.md)
