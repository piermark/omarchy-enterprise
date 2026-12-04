# Phase 18C.3.1 persistent Wayland RDP streaming

The experimental streaming mode runs the same isolated Hyprland instance for three distinct 320 × 240 compositor captures and sends full BGRX bitmap updates over one positively authenticated IronRDP connection. The C builds and offline checks passed. The integrated live pass is pending on the authorized lab host.

| Field | Status |
| --- | --- |
| `PHASE_18C2_FINAL_STATUS` | `PASS_LIVE` for one-shot capture and delivery. [Phase 18C.2 final report](PHASE_18C2_FINAL_REPORT.md) |
| `CAPTURE_PROTOCOL_SELECTION` | `ext_image_copy_capture_v1` with the version 1 output capture source. Both this protocol and wlr screencopy v3 are registered in Hyprland 0.56.2. The installed staging XML provides the image-copy and source interfaces. |
| `PERSISTENT_CAPTURE_STATUS` | Implemented with one dedicated Wayland connection, a single output capture session and one reusable SHM buffer. Hardware execution is pending. |
| `CAPTURE_CLIENT_BUILD_STATUS` | `PASS`. The capture client, Wayland fixture and FreeRDP 3.32.2 client compiled with warnings treated as errors. Both focused native C probes passed. |
| `FRAME_CHANNEL_STATUS` | The validated binary channel and its offline tests are implemented. The actual Bubblewrap descriptor probe and socket I/O are blocked in this sandbox. |
| `FRAME_SEQUENCE_STATUS` | Offline checks cover monotonic sequence and timestamps, generation, truncation and integrity. Live acceptance requires captured and written sequences 1, 2 and 3 and three ordered client verifications. |
| `BACKPRESSURE_STATUS` | Offline mailbox and relay checks passed. In the slow-consumer test the latest of three pending frames remained, two were replaced and peak pending depth was one. The gated live fixture expects zero replacements. |
| `IRONRDP_STREAMING_STATUS` | Implemented against the pinned display API. The revised Rust build and tests await the pinned checkout and its locked dependencies. |
| `MULTI_FRAME_CLIENT_STATUS` | The native callback probe verified all three expected patterns and withheld acknowledgement for a different pattern or a one-pixel change. Live decoded RDP verification is pending. |
| `PERFORMANCE_MEASUREMENT_STATUS` | Instrumented. Initial live capture, publication, verification and process measurements are pending. |
| `TLS_STATUS` | Both negative cases and the positive activation, local TLS shutdown and peer-exit checks are required. Phase 18C.2 passed these live. The streaming run is pending. |
| `NETWORK_ISOLATION_STATUS` | Uses the existing capture-side network seccomp filter and separate loopback-only RDP namespace. This sandbox blocked Bubblewrap before the worker started. |
| `CLEANUP_STATUS` | Offline checks exercised producer failure, consumer disconnect and descriptor and process ownership. Live compositor socket, worker process, RDP socket and namespace teardown checks are pending. |
| `REGRESSION_TEST_STATUS` | All 215 regression tests, all 25 existing experimental Python tests and six new offline Python tests passed. The eight additional UNIX socket tests are skipped together when local socket I/O returns EPERM. Seven existing Rust tests are retained and one was added. |
| `SOURCE_INTEGRITY_STATUS` | The checkout and native experiment manifests, existing Aquamarine checksum, and release source export verified. |
| `NEXT_OPERATOR_COMMAND` | Run the direct SSH command below. |

## Capture and ownership

The Phase 18B harness creates a compositor with an empty output list, adds the sole headless `OE-LAB` output, verifies its mode and the only mapped fullscreen surface, and checks the private Aquamarine mapping, Intel renderer and open render-node FD. Its Wayland socket stays in the only runtime directory created for that compositor. The native provider receives a dedicated connection to that socket. It separately verifies the only Wayland output by its advertised name, mode, scale and transform, and stops on loss of that output or changed capture constraints. [Hyprland 0.56.2 protocol registration](https://github.com/hyprwm/Hyprland/blob/efb50993780079460b0cbed1363e2166a2de1d9f/src/managers/ProtocolManager.cpp#L210-L214), [Wayland output implementation](https://github.com/hyprwm/Hyprland/blob/efb50993780079460b0cbed1363e2166a2de1d9f/src/protocols/core/Output.cpp)

The client selects an advertised 32-bit SHM format, validates the fixed dimensions before allocating, then reuses a 307,200-byte mapping across captures. The session allows one frame object in flight. The provider reads the mapping only after `ready`, destroys the completed frame object and converts the top-down pixels to BGRX with zero X bytes. Image-copy uses buffer transforms and upper-left coordinates. It has no separate Y-inversion flag. The fixed lab profile requires a normal transform and rejects transformed or flipped frames. The FreeRDP check covers the orientation at every pixel. [Image-copy protocol](https://gitlab.freedesktop.org/wayland/wayland-protocols/-/blob/main/staging/ext-image-copy-capture/ext-image-copy-capture-v1.xml)

After the first image the protocol may wait for source damage. The fixture commits the pattern and waits for a Wayland frame callback. The capture client arms the request, synchronizes the connection and asks the fixture to damage the same surface again. The exact Hyprland release advertises full frame damage and does full SHM readback. This phase uses full-frame damage accordingly. Capture requests are capped at ten per second. [Hyprland image-copy implementation](https://github.com/hyprwm/Hyprland/blob/efb50993780079460b0cbed1363e2166a2de1d9f/src/protocols/ImageCopyCapture.cpp), [Hyprland SHM copy](https://github.com/hyprwm/Hyprland/blob/efb50993780079460b0cbed1363e2166a2de1d9f/src/managers/screenshare/ScreenshareFrame.cpp#L383-L430)

## Descriptor transport and RDP acceptance

The supervisor creates two unnamed UNIX stream socketpairs and passes one child endpoint per namespace. Explicit `pass_fds` lists and close-on-exec prevent propagation to unrelated subprocesses. The Bubblewrap 0.13.1 source shows the PID-namespace init closing its extra copies while the exec child inherits the selected descriptors. The runner tests a two-way exchange, closure of a deliberately unrelated FD and EOF through the actual executable before retrieving dependencies. The runtime workers each validate their inherited socket. The capture seccomp filter still rejects Internet socket creation, and the RDP worker checks that its namespace has loopback as its sole interface. [Bubblewrap 0.13.1 child exec](https://github.com/containers/bubblewrap/blob/v0.13.1/bubblewrap.c#L3240-L3321)

The `OES1` wire uses a fixed 96-byte header followed by payload. The first 64 bytes are little-endian metadata containing the four-byte magic, width, height, pixel format, stride and payload length as five 32-bit fields, then sequence, size generation, monotonic capture-ready time, request time and conversion duration as five 64-bit fields. The last 32 header bytes hold SHA-256 over the metadata and payload. The supervisor and Rust provider each check the fixed geometry, length arithmetic, format, generation, sequence, timestamps and digest. Deadlines cover partial messages and stalled peers. An early EOF or invalid frame fails qualification.

A receiver drains and validates the producer independently of the encoder. Its mailbox holds one complete pending frame and replaces it with newer work. IronRDP requests one frame at a time and issues the next credit only after writing the previous bitmap update. The deterministic fixture waits for the client's verification of each complete image before advancing. FreeRDP compares every decoded RGB pixel in the three challenge patterns, sends each acknowledgement over the inherited local control channel, and requests protocol disconnect at the end. The supervisor sends an explicit stop to the capture client after the final acknowledgement. IronRDP uses the existing accepted TCP socket, credential validator and TLS shutdown observation. The negative cases run without a display source. [Pinned IronRDP display dispatch](https://github.com/Devolutions/IronRDP/blob/bc64e60220bf0479e91fa24e3d4e1e9521d84182/crates/ironrdp-server/src/server.rs#L4501-L4532)

The runner reports capture duration, conversion duration, capture-to-publication time, client verification timestamps, frame counts, replacements, peak pending depth, and compositor, capture, IronRDP and FreeRDP process CPU and RSS samples. Publication ends at the supervisor's descriptor write. Its reported time can include the first frame waiting for activation. The monotonic readings share a host clock and characterize local execution only. Later targets are 1280 × 720, 1920 × 1080 at 30 FPS, dynamic resizing, damage-based optimization, DMA-BUF, and H.264 with hardware encoding.

## Verification limits and direct SSH command

The existing Rust and Cargo 1.94.1 executables are available. Git access to the pinned IronRDP repository failed with `Could not resolve host: github.com`. The sandbox has no `/dev/dri` and Bubblewrap reports `loopback: Failed to create NETLINK_ROUTE socket: Operation not permitted`. Even direct AF_UNIX socketpair send and shutdown calls return `EPERM` in this sandbox, so those transport checks are pending on the lab host. Both reports are in the release source allowlist. Experimental runtime artifacts, private paths, logs, captures and credentials stay in the lab.

Set `OE_LAB_SSH` to the authorized lab target. Set `OE_LAB_CHECKOUT`, `OE_LAB_RUST_ROOT`, `OE_LAB_AQUAMARINE` and `OE_LAB_AQUAMARINE_SUMS` to the absolute paths on that host for the updated development checkout, existing Rust toolchain root, existing patched library and its existing single-file checksum reference.

```bash
ssh "${OE_LAB_SSH:?Set the authorized lab SSH target}" \
    "bash -s -- $(printf '%q ' "${OE_LAB_CHECKOUT:?Set the remote checkout}" \
        "${OE_LAB_RUST_ROOT:?Set the existing Rust toolchain root}" \
        "${OE_LAB_AQUAMARINE:?Set the existing private library}" \
        "${OE_LAB_AQUAMARINE_SUMS:?Set the existing library checksum reference}")" <<'REMOTE'
set -euo pipefail
cd -- "$1"
toolchain_bins=("$2"/rustup/toolchains/1.94.1-*/bin)
test "${#toolchain_bins[@]}" -eq 1
test -x "${toolchain_bins[0]}/rustc"
test -x "${toolchain_bins[0]}/cargo"
export PATH="${toolchain_bins[0]}:$PATH"
sha256sum --check --quiet SOURCE-SHA256SUMS
(cd experiments/native-rdp && sha256sum --check --quiet SOURCE-SHA256SUMS)
sha256sum --check --status "$4"
read -r library_sha256 _ < "$4"
env -u TMPDIR -u TMP -u TEMP PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -q
python3 -B -m unittest discover -s experiments/native-rdp -v
bash experiments/native-rdp/run.sh --experimental-wayland-stream "$3" "$library_sha256"
REMOTE
```

Require `BUBBLEWRAP_DESCRIPTOR_PROBE=PASS`, both negative case passes, three ordered client verification records, a positive case with both peer exits at 0, capture and RDP namespace teardown, `WAYLAND_STREAM_QUALIFICATION_STATUS=PASS_LIVE`, and `SOURCE_INTEGRITY_STATUS=PASS`. The script must exit 0.
