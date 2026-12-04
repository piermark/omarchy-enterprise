# Phase 18C.5 · Cycle 2

The first supervised mstsc target remains one 1280×720 Hyprland desktop with a fullscreen Foot terminal and US input. The Linux launcher admits one connection with one-time credentials and tears down the desktop after disconnect. Cycle 2 adds an opt-in fixed 1024×768 mode and extends the offline session lifecycle model. The current integrated build is **BLOCKED** in the sandbox. Windows acceptance is **NOT_TESTED**.

## Session lifecycle

- The single-writer model now records `CREATED → STARTING → READY → CONNECTED → DISCONNECTED → TERMINATING → TERMINATED` and records `FAILED` after startup, input-release or teardown failure. A reservation consumes capacity, each synthetic principal owns at most one session, and session IDs increase across replacements. An instance keeps the latest 256 audit records.
- The default disconnect revokes the attachment generation before releasing input and stopping the backend. A mock broker can opt into a monotonic reconnect window of up to 300 seconds. Only the same principal and session ID can reattach, before expiry and after input release. Reconnect issues a new generation and rejects stale input. An expired session stops on a reconnect attempt or an explicit expiry sweep. A failed teardown keeps its quota slot and rejects attachments until an explicit termination retry succeeds. One failed cleanup does not prevent the model from sweeping other expired sessions.
- The launcher had no lower bound on preparation age, so a future-dated marker could extend admission. It now rejects ages outside the 15-minute window. Secret removal previously stopped on the first unlink error. The launcher now tries every secret, reports `DESKTOP_SECRETS=FAILED` if any removal fails, and only emits `TERMINATED` after successful session and secret cleanup.
- The live launcher continues to use one transport and one pair of graphics endpoints. A future retained-session adapter needs to reauthorize the reconnecting principal, create new capture and input endpoints and deliver a complete initial frame before allowing input. Administrative authorization, AD, CredSSP/NLA, redirection, clipboard policy, the persistent broker and Control Center integration remain design work. [Enterprise integration checkpoint](OVERNIGHT_06_ENTERPRISE.md)

## Fixed geometry

| Resolution | BGRX stride | Bytes/frame | Interactive status |
| --- | ---: | ---: | --- |
| 1024×768 | 4,096 | 3,145,728 | Opt-in. **PASS_OFFLINE** for configuration, capture constraints, pointer bounds and frame envelope. **NOT_TESTED** live. |
| 1280×720 | 5,120 | 3,686,400 | Default. **PASS_OFFLINE** for the same checks. **NOT_TESTED** in mstsc. |
| 1600×900 | 6,400 | 5,760,000 | Exceeds the interactive 4 MiB file limit for a capture memfd. |
| 1920×1080 | 7,680 | 8,294,400 | Exceeds the interactive limit. Synthetic 10 FPS **PASS_LIVE** historically. Synthetic 20 FPS **FAIL** historically. |
| 2560×1440 | 10,240 | 14,745,600 | Exceeds the interactive limit. Synthetic framing **PASS_OFFLINE**. |
| 3840×2160 | 15,360 | 33,177,600 | Exceeds the interactive limit. Synthetic framing **PASS_OFFLINE**. |

The chosen size flows from the launcher to Hyprland, capture, input and the pinned Rust server. Each endpoint validates the geometry it uses. Native capture now rejects a nonzero Wayland output origin, matching the compositor and input checks. The graphics worker checks that the inherited file-size ceiling can hold one frame before starting Hyprland. The 4 MiB cap, memory cap, namespace and descriptor checks still apply. The synthetic benchmark retains its own size allowlist and capture-specific file budgets.

IronRDP exposes Display Control capability and monitor-layout callbacks. Dynamic resize would require coordinated replacement of Wayland capture buffers, the input coordinate extent and the server display stream, followed by a full refresh. Tests verify that a size switch within either fixed connection is rejected. [Pinned IronRDP server](https://raw.githubusercontent.com/Devolutions/IronRDP/bc64e60220bf0479e91fa24e3d4e1e9521d84182/crates/ironrdp-server/src/server.rs) · [MS-RDPEDISP](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-rdpedisp/)

## Performance and Full HD failure

- The desktop SSH relay now advances a view into each pending buffer on a partial write. Short writes no longer copy the remaining bytes. The mock transport test verifies shared backing storage, exact binary output and orderly half-close. The relay holds at most one 64 KiB chunk in each direction. Native capture reuses the SHM and conversion buffers, and IronRDP issues the next credit after writing the previous bitmap. Idle control replies leave the Wayland capture pending for a new frame. The 60-second mstsc idle dwell still needs live verification.
- The saved 1280×720/30 movement benchmark measured 29.8 verified FPS. Median capture, pixel conversion, encoding plus transport write, and independent pixel verification were 8.016, 0.335, 1.020 and 2.254 ms respectively. Raw capture throughput was 110.2 MB/s and encrypted TCP payload throughput was 18.7 MB/s. Sampled capture/server CPU use was 7.426%/8.953%, and sampled peak RSS was 12,940/17,608 KiB. The one-second idle sample measured 0.0 compositor CPU seconds at the available granularity. These figures are historical synthetic loopback results. This cycle measured no new live CPU, memory, latency, throughput or FPS.
- Both saved Full HD/20 movement runs stop after frame 179. In the latest, the client returned `EVENT_PROCESSING` about 9.004 s after the window opened, with about 13 s remaining on its receive deadline and public error values `0,0`. The server subsequently recorded reset with sequence 180 accepted, then the relay lost its next credit. That order and the full-frame verification records leave the initiating defect open. The saved logs predate the WinPR source-site output. The linked native probe and Python collector exercised the existing eight-site bound and allowed record format. The benchmark gates and independent pixel verification remain required. [Full HD failure and retest procedure](PHASE_18C3_FRAME_TRANSPORT_FIX.md) · [WinPR diagnostic checkpoint](OVERNIGHT_01_RELIABILITY.md)
- The pinned Hyprland capture computes full-frame damage on this path and has distinct SHM and DMA-BUF copy paths. Additional damage filtering would need evidence of savings beyond the pinned encoder's bitmap differencing and correct invalidation after dropped frames or a new attachment. DMA-BUF import requires compatible devices, modifiers, plane layouts and synchronization. It can still involve GPU copies. Intel documents an AVC encode path for the reference GPU family through VA-API, but the installed driver’s entry points and actual encode behavior still need measurement. AVC420 and AVC444 also require negotiated EGFX surfaces, codec framing, acknowledgments and bounded recovery. Hardware encoding and zero-copy are **NOT_TESTED**. [Hyprland capture source](https://raw.githubusercontent.com/hyprwm/Hyprland/v0.56.2/src/managers/screenshare/ScreenshareFrame.cpp) · [Pinned IronRDP encoder](https://raw.githubusercontent.com/Devolutions/IronRDP/bc64e60220bf0479e91fa24e3d4e1e9521d84182/crates/ironrdp-server/src/encoder/mod.rs) · [Intel Media Driver](https://github.com/intel/media-driver#decodingencoding-features) · [MS-RDPEGFX](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-rdpegfx/)

## Verification

| Check | Result |
| --- | --- |
| Cycle 1 reference-host verification | **PASS_OFFLINE** · 216 general tests, 111 experimental Python tests and 13 integrated Rust example tests passed. The pinned release build completed without warnings and staged all three executables with mode 0500. |
| Cycle 2 general Python suite | **PASS_OFFLINE** · 223 passed. |
| Cycle 2 experimental Python suite | **PASS_OFFLINE** · 106 passed. **BLOCKED** · 9 of 115 discovered tests require UNIX socketpair I/O and received EPERM. Unittest groups eight of them under one skipped class. |
| Native C | **PASS_OFFLINE** · Compiled capture, input, FreeRDP client and the shared Wayland fixture with warnings as errors and the existing FreeRDP deprecation exception. All three native probes passed. Linked FreeRDP and WinPR were both 3.32.2. |
| Standalone Rust | **PASS_OFFLINE** · Three frame module tests passed with Rust 1.94.1 and warnings denied. |
| Cycle 2 pinned build and staging | **BLOCKED** · The normal `--build-desktop` entry point stopped on Bubblewrap's `NETLINK_ROUTE` preflight with EPERM before dependency retrieval, Cargo compilation or staging. The cycle 1 binaries are provenance for cycle 1 only. |
| Config and static checks | **PASS_OFFLINE** · Hyprland parsed all 12 resolution/profile/layout combinations. Python compilation, undefined-global scan, Bash syntax and whitespace checks passed. |
| Private Aquamarine library | **PASS_OFFLINE** · Trusted checksum matched and the ELF SONAME was `libaquamarine.so.14`. Phase 18B verified exported symbols, loader selection, relocations and Intel rendering on the reference stack. Portability to other compositor, driver and Aquamarine builds remains unqualified. [Phase 18B final report](PHASE_18B_FINAL_REPORT.md) |
| Source integrity and Phase 15 export | **PASS_OFFLINE** · Verified 193 root checksums, 27 experiment checksums and all 194 entries in the staged tree and archive. The export keeps the experiment, temporary build artifacts, private library, credentials and cycle reports outside the existing allowlist. |
| Live graphics and Windows | **BLOCKED** for a local live attempt by the private-namespace restriction and absent render node. **NOT_TESTED** on Windows. The native input probes use synthetic events and mock endpoints. |

## Changed files

| Area | Paths relative to checkout |
| --- | --- |
| Session state and tests | `oe/remote_session_model.py`, `tests/test_community_cycle.py` |
| Allocation limits and geometry | `tools/headless-qualification.py`, `tools/oe-lab-frame.h`, `tests/test_headless_qualification.py`, `experiments/native-rdp/capture.c`, `input.c`, `oe-lab.rs`, `oe_lab_frame/mod.rs` |
| Desktop relay, lifecycle and regression coverage | `experiments/native-rdp/desktop.py`, `test_capture.c`, `test_desktop.py`, `test_input.c` |
| Manifests and operator documentation | `SOURCE-SHA256SUMS`, `experiments/native-rdp/SOURCE-SHA256SUMS`, `docs/development/RDP_FIRST_CONNECTION.md`, `docs/development/PHASE_18C5_CYCLE_2.md` |

The future opt-in package boundary is the native server, capture and input workers, the relay and workspace assets and their protocol sources. The verified Aquamarine binary, operator checkout and artifacts remain private. Any package needs a qualified compositor ABI and isolation profile on its target.

## Next operator actions

1. On the approved reference host, use the cycle checkout and existing Rust 1.94.1 toolchain. Rerun both suites with stdin closed. Expect 223 general and 115 experimental tests if all socketpair cases can run.

   ```bash
   cd "${OE_CHECKOUT:?}"
   export PATH="${OE_RUST_BIN:?}:$PATH"
   timeout -k 5s 90s python3 -B -m unittest discover -s tests -q </dev/null
   timeout -k 5s 180s python3 -B -m unittest discover -s experiments/native-rdp -v </dev/null
   export OE_DESKTOP_PROFILE=terminal OE_KEYBOARD_LAYOUT=us OE_DESKTOP_RESOLUTION=1280x720
   ```

2. Follow [Steps 1–5 of the supervised procedure](RDP_FIRST_CONNECTION.md) with a fresh private build. Require `DESKTOP_BUILD_STATUS=PASS` before preparation. Verify the TLS certificate, the visible terminal and geometry, keyboard, mouse, the 60-second idle dwell and complete teardown. Preserve fixed statuses on any failure.
3. If the baseline passes, run the workspace, Italian and Polish attempts in Step 6 and the separate 1024×768 attempt in Step 7 with fresh credentials for each. Record each visible result independently.
4. After the interactive test, rerun the five current-source prerequisites and the 1920×1080/20 movement target. Collect `BENCH_FREERDP_ERROR`, `BENCH_FREERDP_SOURCE` and `BENCH_FRAME_FAILURE` from the private failed-run log if it fails. Map any site to FreeRDP/WinPR 3.32.2 before changing the benchmark path. [Full HD procedure](PHASE_18C3_FRAME_TRANSPORT_FIX.md#full-hd-20-fps)
