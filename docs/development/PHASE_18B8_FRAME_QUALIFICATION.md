# Phase 18B.8 — Headless frame qualification

| Field | Status |
| --- | --- |
| `HEADLESS_STARTUP_STATUS` | `PASS_LIVE` — Hyprland 0.56.2 started in 0.057 s |
| `VIRTUAL_OUTPUT_STATUS` | `PASS_LIVE` — OE-LAB at 320×240 on `wayland-oe-lab` |
| `PRIVATE_ALLOCATOR_STATUS` | `READY_LIVE` — private Aquamarine 0.15.1 resolved and initialized the headless GBM allocator |
| `FRAME_CAPTURE_STATUS` | `PASS_LIVE` — grim wrote a complete 320×240 PPM in the previous run |
| `FRAME_CONTENT_STATUS` | `FAIL_LIVE` — first reported difference in quadrant 1 at (4, 10). Instrumented rerun pending |
| `FRAME_ROOT_CAUSE_STATUS` | `UNDETERMINED` — observed RGB and spatial distribution are needed |
| `FRAME_DIAGNOSTICS_STATUS` | `PASS_OFFLINE` — image, geometry, timing, retention and cleanup checks exercised. Live run pending |
| `REGRESSION_TEST_STATUS` | `PASS` — 202 existing and 8 focused tests |
| `SOURCE_INTEGRITY_STATUS` | `PASS` — manifest, allowlisted export, and diff checks |
| `NEXT_OPERATOR_COMMAND` | Run the direct SSH command below with the already verified compact library |

The authorized Intel UHD 770 run passed GPU discovery, Bubblewrap isolation, DRM render-node identity, GBM allocation, DMA-BUF export, EGL 1.5, hardware GLES and all 256 standalone fixture pixels. ELF ABI preflight, private library resolution and dynamic relocations passed, with 142 dependency objects checked and zero missing symbol references. The compact library is 1,820,312 bytes, down from 30,358,640 bytes after stripping debug sections. It fits the existing 4 MiB `RLIMIT_FSIZE`, and the dynamic symbol table was unchanged. The operator’s `PRIVATE_LIBRARY.sha256` identifies the verified library.

Idle use was 0.02 CPU seconds over one second with 150,060 KiB RSS. The compositor exited with code 0, and scratch cleanup and source integrity passed. The captured frame SHA-256 was `30a672160a73bfca46eac693b4dba36fe4693bfd0f2a427b15216adac60a0c63` and `PATCHED_FRAME_EXIT_CODE=1`. The prior validator reached pixel comparison, which establishes that the capture satisfied the expected dimensions and byte length. The failure location alone gives no observed RGB or evidence of a channel-order or allocator defect.

## Pipeline review

- The client’s initial bufferless commit and configure acknowledgement were present. The client ignored the fullscreen state in `xdg_toplevel.configure` and submitted just once. It now observes the state, supports an initial map before fullscreen confirmation, and requests a callback on the commit corresponding to fullscreen. It declares the buffer-sized window geometry and opaque region. A nonzero fullscreen size must match the fixture, and Hyprland IPC independently verifies the mapped, visible client’s position, size, monitor and fullscreen state before grim runs.
- The SHM fixture uses 320×240 pixels and a stride of 1,280 bytes. Wayland XRGB8888 specifies little-endian B, G, R, X bytes with an unused X byte. The original packing was correct on the Intel host. The client now expresses the byte order explicitly, and an offline native test checks every pixel and the buffer format and stride.
- The fixed profile explicitly sets a normal output transform, scale 1, zero gaps and borders, zero rounding and unit opacity. It disables shadows, blur, animations, compositor color management and startup news and donation overlays. The harness verifies output dimensions, origin, scale and transform and reports its color preset and pixel format. The earlier run does not establish that any of these settings caused the mismatch.
- A Wayland frame callback is a scheduling notification. It does not timestamp display presentation. The harness starts one grim screencopy after the fullscreen commit callback and IPC geometry check. It records client-monotonic commit and callback times, the callback’s compositor timestamp, and the capture start and completion times. Grim selects OE-LAB explicitly at scale 1, with its default cursor exclusion.
- Grim emits binary P6 PPM with three bytes per pixel in RGB order, so this path does not use PNG decoding or alpha. The harness checks the 8-bit header, exact dimensions and payload length. It still checks 68,096 interior pixels with the original four-pixel margin and per-channel tolerance of 8. It reports the first mismatch overall and in each quadrant, the total and per-quadrant mismatch counts, center and interior samples, and a bounded list of dominant colors with exact counts and an aggregate for the remainder.

## Operator rerun

Set `OE_LAB_SSH` to the authorized SSH target, `OE_LAB_CHECKOUT` to the remote checkout, and `OE_LAB_LIBRARY_CHECKSUM` and `OE_LAB_PRIVATE_LIBRARY` to the remote checksum reference and the already verified compact library. Run from Bash on the SSH client.

```bash
ssh "$OE_LAB_SSH" "bash -s -- $(printf '%q ' "$OE_LAB_CHECKOUT" "$OE_LAB_LIBRARY_CHECKSUM" "$OE_LAB_PRIVATE_LIBRARY")" <<'REMOTE'
set -eu
cd -- "$1"
sha256sum -c --quiet SOURCE-SHA256SUMS
git diff --check
sha256sum -c --quiet "$2"
result_dir=$(mktemp -d)
status=0
/usr/bin/python -I tools/headless-qualification.py --authorized-lab patched-frame \
    --gpu-discovery --private-aquamarine "$3" \
    --retain-synthetic-capture "$result_dir/OE-LAB.ppm" || status=$?
printf 'PATCHED_FRAME_EXIT_CODE=%s\nSYNTHETIC_CAPTURE_DESTINATION=%s\n' \
    "$status" "$result_dir/OE-LAB.ppm"
exit "$status"
REMOTE
```

The opt-in retains one complete 320×240 synthetic PPM, including a frame that fails pixel comparison. The destination must be a new file in an operator-owned mode-0700 directory with no symlink components. The harness bounds the read and rejects unexpected dimensions, oversized captures, existing destinations and links. It creates the file with mode 0600. An unqualified capture is reported as unavailable for retention. Scratch files and compositor logs are cleaned up. The capture and raw logs stay local. To run without retaining an image, omit the retention option.

Compare `surface_commit`, `surface_geometry`, `frame_timing`, `frame_capture` and `frame_diagnostics` before attributing the earlier mismatch. The revised profile and capture path still require live qualification on the authorized host.
