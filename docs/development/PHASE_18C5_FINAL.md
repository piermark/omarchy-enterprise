# Phase 18C.5 final engineering report

The operator verified the pinned IronRDP release build on the reference host. The independent Hyprland desktop is ready for its first supervised Windows mstsc trial. Windows activation, rendering, input, idle behavior and cleanup are **NOT_TESTED**. The first target is a 1280×720 US-layout fullscreen Foot terminal with one attachment and up to 10 snapshots per second. A disconnect ends the session and a new connection starts a fresh desktop.

## Implementation and evidence

| Work | Result |
| --- | --- |
| Integrated build and staging | **PASS_OFFLINE** on the operator host after Cycle 2. Rust/Cargo 1.94.1 and IronRDP `bc64e60220bf0479e91fa24e3d4e1e9521d84182`, with 14 passing Rust tests and three private staged executables. The Cycle 3 sandbox rebuild is **BLOCKED** at the network-namespace preflight. Cycle 3 leaves the native runtime and dependency pins intact. |
| Independent graphics and bitmap display | **PASS_OFFLINE** for fixed geometry, capture and frame validation, startup readiness and cleanup logic. The interactive worker path is **BLOCKED** in the sandbox. The separate historical 320×240 synthetic hardware-rendered stream delivered and independently verified three changing frames, **PASS_LIVE**. |
| Interactive profile | **PASS_OFFLINE** for the terminal and opt-in workspace configuration with the installed Hyprland and Quickshell. Workspace includes the default Hyprland wallpaper, a clock and two app launchers, tiled Foot windows and nano. It uses a session-owned home, XDG data and runtime. Workspace mapping, launching, focusing and closing applications are **NOT_TESTED** in mstsc. Separate Waybar, Hyprpaper, swaybg, Walker and Hyprlauncher executables were absent. |
| Input | **PASS_OFFLINE** for US, Italian and Polish XKB translation with session-owned synthetic endpoints, including press/release, repeated events, modifiers, coordinate bounds, buttons and both scroll axes. Windows scancode delivery, layout characters, wheel feedback and disconnect release are **NOT_TESTED** in mstsc. |
| Sessions and policy | **PASS_OFFLINE** for owner and attachment checks, state transitions, failed-cleanup retry and capacity accounting, bounded optional reconnect, synthetic SID mapping and NLA/Kerberos evidence, administrative roles, audit and channel-policy decisions. The live launcher uses one-shot ownership. Retained reconnect, enterprise authentication and redirection are **NOT_TESTED** and require separate adapters and qualification. |
| Windows workflow | **NOT_TESTED**. The SSH relay accepts one Windows loopback client after capture, input and RDP setup. The procedure requires the operator to match the certificate, use the temporary lab credential, verify the displayed session and confirm teardown on both endpoints. |
| Control Center | **PASS_OFFLINE** for the read-only broker overview projection using mock sessions. The released UI remains a capability view, and Rollback Preview retains its existing workflow. A GTK smoke test with an isolated display and live broker integration remain **NOT_TESTED** this cycle. |
| Verification and export | **PASS_OFFLINE** for 232 general Python cases in both the checkout and exported tree, 106 experimental Python cases, three native probes, three standalone Rust tests, C fixture compilation, source manifests, reproducible Phase 15 export and static checks. Nine experimental socketpair cases were **BLOCKED** here. The prior host run passed all 115 experimental cases. |

See the Cycle 1 and Cycle 2 checkpoints for graphical-profile, readiness, geometry and transport changes. Cycle 3 fixed explicit input release during direct termination in the offline session model and repaired the disposable `lab-provision` CLI dispatch. It added broker fixture tests without activating any host integration. [Cycle 1](PHASE_18C5_CYCLE_1.md) · [Cycle 2](PHASE_18C5_CYCLE_2.md) · [Cycle 3](PHASE_18C5_CYCLE_3.md)

## Limits and performance

| Resolution | Current evidence |
| --- | --- |
| 1024×768 | Opt-in fixed interactive profile. **PASS_OFFLINE** for geometry and framing. **NOT_TESTED** in mstsc. |
| 1280×720 | Fixed interactive default. **PASS_OFFLINE** for geometry and framing. **NOT_TESTED** in mstsc. |
| 1600×900 | Requires a 5,760,000-byte BGRX buffer. Outside the 4 MiB interactive capture file limit and the accepted profiles. |
| 1920×1080 | Outside the interactive limit. The earlier synthetic 10 FPS run was **PASS_LIVE**. Two 20 FPS runs stopped after 179 independently verified frames and remain **FAIL**. |
| 2560×1440 and 3840×2160 | Outside the interactive limit. **PASS_OFFLINE** for synthetic framing. **NOT_TESTED** for live delivery in this phase. |

Each fixed connection validates its own geometry. Dynamic resize requires coordinated capture, display and input buffer transitions with a full refresh. Multi-monitor desktop, Unicode/IME, automatic layout negotiation, audio, microphone, printer and device redirection are outside the first trial.

Recent historical 1280×720/30 movement measured 29.8 verified FPS. Median capture, pixel conversion, server encoding plus transport write, and independent full-frame verification were 8.016, 0.335, 1.020 and 2.254 ms respectively. The historical verified maxima were 59.6 FPS at 320×240, 59.5 at 640×480, 59.4 at 1280×720 and 10 at 1920×1080. All are synthetic loopback measurements. No interactive throughput, CPU, memory, latency or hardware video encode measurement was made in this cycle. [Cycle 2 performance figures](PHASE_18C5_CYCLE_2.md#performance-and-full-hd-failure)

The persistent desktop capture uses bounded SHM, one in-flight snapshot, idle replies for a pending capture, and an inherited handoff with independent sequence and digest checks. The bitmap transport remains the first acceptance path. Future damage tracking needs measured benefit with correct refresh and ownership semantics. DMA-BUF import and zero-copy need device and buffer compatibility and synchronization evidence. VA-API and Intel Quick Sync need an authorized encode/decode probe. AVC420 and AVC444 also require negotiated EGFX surfaces and recovery. Hardware encoding is **NOT_TESTED**. [Performance checkpoint](OVERNIGHT_05_PERFORMANCE.md)

In the latest Full HD/20 failure the client reported `EVENT_PROCESSING` with public FreeRDP errors `0,0` before the server reset and relay credit failure. Sequence 180 was validated upstream. The saved log predates the bounded WinPR source-site output, so the initiating defect remains open. The diagnostic records up to eight allowlisted call sites and preserves the acceptance gates and full-frame verification. [Diagnostic checkpoint](OVERNIGHT_01_RELIABILITY.md) · [Full HD report and retest](PHASE_18C3_FRAME_TRANSPORT_FIX.md#full-hd-20-fps)

## Operator handoff

1. Follow [Steps 1–2 of the first connection procedure](RDP_FIRST_CONNECTION.md) on the reference host. Run the current suites with stdin closed, verify both source manifests and the private Aquamarine checksum, and build into a fresh private directory. Require `DESKTOP_BUILD_STATUS=PASS`. Use the default terminal, US and 1280×720 settings for the first attempt.
2. With the Windows operator present, follow Steps 3–5. Start the reviewed relay, verify the TLS fingerprint, confirm the visible desktop and input, observe a 60-second idle dwell and subsequent response, then disconnect and verify the exit, secret removal and empty listener checks. Record separate acceptance statuses using the runbook table. If policy or a required stage blocks the attempt, save only the fixed diagnostic stages and sanitized Windows error.
3. If the baseline succeeds, use fresh preparations for the optional workspace, Italian, Polish and 1024×768 checks in Steps 6–7. Keep each result tied to the profile, keyboard layout and Windows version exercised.
4. After the interactive test, rerun the five current-source synthetic prerequisites and the 1920×1080/20 movement target. Collect only the bounded source-site, error and frame-failure records from a failed run. Correct the initiating defect when the new evidence isolates it. [Full HD operator procedure](PHASE_18C3_FRAME_TRANSPORT_FIX.md#full-hd-20-fps)
