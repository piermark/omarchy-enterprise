# Phase 18C.2 hardware-rendered Wayland over RDP

| Field | Status |
| --- | --- |
| `PHASE_18C1_FINAL_STATUS` | `PASS_LIVE` for the synthetic RDP fixture. See [the final Phase 18C.1.1 report](PHASE_18C1_FINAL_REPORT.md). |
| `WAYLAND_CAPTURE_PROVIDER_STATUS` | Implemented and tested offline. Live challenge capture is pending on the authorized lab host. The previous Phase 18B run qualified RGBW on isolated Hyprland 0.56.2 using Intel UHD Graphics 770. |
| `FRAME_PROVENANCE_STATUS` | Offline validation passed for the isolated output and socket, hardware renderer evidence, capture SHA256, format, size, sequence, and teardown evidence. The current live chain is pending. |
| `FRAME_CONVERSION_STATUS` | Offline tests passed for all RGB pixels, channel order, zero X bytes, fixed stride and byte-preserving handoff. |
| `CHALLENGE_FRAME_STATUS` | The Wayland fixture paints blue and white across the top, green and red across the bottom. The native SHM fixture passed offline checks. A FreeRDP framebuffer callback probe accepted the expected pixels in both modes and rejected the other pattern and a one-pixel change. Live decoded RDP verification is pending. |
| `RDP_TRANSPORT_STATUS` | The FreeRDP client compiled against FreeRDP and WinPR 3.32.2. The historical synthetic live pass is confirmed. The revised adapter and captured challenge require a live run. |
| `CONTINUOUS_STREAMING_STATUS` | Designed. The implementation delivers one captured frame per qualification run. |
| `TLS_STATUS` | Pinning, both negative cases, activation and local shutdown checks remain mandatory. The positive and negative cases passed live in Phase 18C.1.1. Phase 18C.2 is pending. |
| `NETWORK_ISOLATION_STATUS` | The capture stage retains Phase 18B's no-network sandbox. The RDP stage requires a separate loopback-only namespace. The sandbox blocked Bubblewrap's route socket setup and exposes no render node. |
| `CLEANUP_STATUS` | Offline checks passed for failure paths and artifact removal. Phase 18C.2 live process, socket and namespace cleanup are pending. |
| `REGRESSION_TEST_STATUS` | All 215 regression tests and all 25 experimental Python tests passed, including the existing 18. The six existing Rust tests remain with one new frame-decoding test. Private Rust and Cargo 1.94.1 were verified. GitHub DNS resolution failed and the pinned checkout was unavailable for the revised Rust build and tests. |
| `SOURCE_INTEGRITY_STATUS` | Both source manifests were updated and verified. The existing private Aquamarine file matched its checksum reference. The release source export includes the reports and allowlisted Phase 18B sources. |
| `NEXT_OPERATOR_COMMAND` | Use the direct SSH command below. |

## One-shot capture and acceptance

`--experimental-wayland-rdp` runs the Phase 18B patched-frame harness with the challenge fixture. The harness checks the supplied SHA256 on the staged copy of the existing private Aquamarine library. It creates its own compositor socket and exactly one virtual output, `OE-LAB`. The native Wayland client commits a fullscreen SHM surface. After the compositor frame callback and verified surface geometry, one `grim` invocation captures that output. The harness checks hardware rendering, the authorized render-node FD, network isolation, process exit, compositor socket closure and scratch cleanup.

The RDP launcher requires valid evidence from that same invocation and reads the PPM from a new mode-0700 directory. It rejects unsafe files, a missing capture, and mismatches in source, output, socket, fixture, format, dimensions, stride, sequence, byte count or SHA256. The P6 file contains 320 × 240 RGB888 pixels with 960 bytes per row. Conversion takes those bytes as input and emits BGRX8888 with 1,280 bytes per row and a zero X byte. Every captured pixel must match the selected challenge. This is stricter than the Phase 18B default qualification, which retains its RGBW pattern and original tolerances.

A single read-only bind transfers the converted frame into the separate RDP namespace. The worker checks the whole frame envelope and payload SHA256, then the Rust server reads the fixed Wayland artifact and requires exact dimensions, stride, payload length and sequence 1. FreeRDP independently checks all decoded RGB pixels at the expected positions and requests a protocol disconnect. Acceptance also requires TLS pin verification, the two negative cases before activation, local TLS shutdown, both positive exit codes, and verified cleanup. A failed capture or handoff ends the Wayland qualification. The synthetic RGBW regression runs separately via `--experimental-rdp`.

## Continuous provider design

- Run a persistent Wayland client in the capture sandbox. Connect using a supervisor-owned descriptor for the isolated compositor. Bind the expected `OE-LAB` output on that connection and verify the advertised protocol versions. Hyprland 0.56.2 registers both `ext_image_copy_capture_v1` and `zwlr_screencopy_v1` v3. Prefer an output source with the image-copy protocol and qualify the wlr path with `copy_with_damage` when needed. [Hyprland 0.56.2 protocol registration](https://github.com/hyprwm/Hyprland/blob/v0.56.2/src/managers/ProtocolManager.cpp#L1352-L1359), [wlr screencopy protocol](https://github.com/swaywm/wlr-protocols/blob/master/unstable/wlr-screencopy-unstable-v1.xml)
- Start with bounded SHM buffers. Validate constraints and checked size arithmetic before allocation. Keep one capture in flight. The Wayland event loop owns capture objects and mappings until frame `ready` or failure, handles the negotiated transform or wlr Y inversion, and publishes immutable BGRX data. On the image-copy path, track accumulated damage per reusable buffer. A new buffer starts with full damage. [Image Copy Capture protocol](https://gitlab.freedesktop.org/wayland/wayland-protocols/-/blob/main/staging/ext-image-copy-capture/ext-image-copy-capture-v1.xml)
- Keep the capture event loop inside its no-network sandbox. Deliver frames over a supervisor-created private local descriptor channel to the RDP-side display provider in the loopback sandbox. Use one pending frame and one encoder lease, with explicit ownership until IronRDP completes its writes. Replace stale pending frames under backpressure. Keep full-frame snapshots initially, or accumulate damage since the last delivered frame and force a full refresh when that base is uncertain. Carry a monotonic sequence and a size generation.
- Evaluate DMA-BUF after SHM qualification. Require compatible advertised formats and modifiers on the authorized render device, verify synchronization before sampling, and retain each buffer until its consumer releases it. Require render-node-only access and measured benefit for the chosen encoder. Keep SHM available when the DMA-BUF constraints cannot be met.
- On resize or changed buffer constraints, invalidate pending frames from the old generation, retire its buffers when their leases end and send a full refresh after the RDP size change is acknowledged. End the session if output identity changes or resize cannot be negotiated. Begin with an invisible cursor, then qualify separate cursor image, hotspot and position updates when the capture protocol and RDP client support them.
- Cap width, height, stride, total bytes, buffer count, capture rate and encoder work before enabling streaming. Give capture, transport and teardown their own deadlines. On stop, close publication, cancel capture, destroy protocol objects, drain or revoke bounded leases, and close the Wayland connection and private descriptors. Keep RDP disconnect and local TLS shutdown in the existing session lifecycle.

## Direct SSH qualification

Set `OE_LAB_SSH` to the authorized lab SSH target and `OE_LAB_CHECKOUT` to the remote checkout containing this revision. Set `OE_LAB_RUST_ROOT`, `OE_LAB_AQUAMARINE` and `OE_LAB_AQUAMARINE_SUMS` to the absolute remote paths of the existing Rust toolchain root, private library and single-file checksum reference. The command uses the existing installations and the pinned IronRDP build.

```bash
ssh "${OE_LAB_SSH:?Set the authorized lab SSH target}" \
    "bash -s -- $(printf '%q ' "${OE_LAB_CHECKOUT:?Set the remote checkout}" \
        "${OE_LAB_RUST_ROOT:?Set the remote Rust toolchain root}" \
        "${OE_LAB_AQUAMARINE:?Set the remote private library path}" \
        "${OE_LAB_AQUAMARINE_SUMS:?Set the remote checksum reference}")" <<'REMOTE'
set -euo pipefail
cd -- "$1"
toolchain_bins=("$2"/rustup/toolchains/1.94.1-*/bin)
test "${#toolchain_bins[@]}" -eq 1
test -x "${toolchain_bins[0]}/rustc"
test -x "${toolchain_bins[0]}/cargo"
export PATH="${toolchain_bins[0]}:$PATH"
sha256sum --check --quiet SOURCE-SHA256SUMS
sha256sum --check --status "$4"
read -r library_sha256 _ < "$4"
bash experiments/native-rdp/run.sh --experimental-wayland-rdp "$3" "$library_sha256"
REMOTE
```

Require the Wayland provider, provenance, conversion and read-only handoff markers, both RDP negative case passes, `CHALLENGE_VERIFIED,SERVER_WRITTEN`, a clean positive disconnect with both peers at 0, and the cleanup, namespace teardown and source integrity passes. A successful run ends with `CHALLENGE_FRAME_STATUS=PASS_LIVE`, source integrity PASS and command exit 0.
