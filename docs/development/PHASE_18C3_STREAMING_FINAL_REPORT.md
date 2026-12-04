# Phase 18C.3.1 persistent Wayland stream qualification

`PHASE_18C3_STREAMING_FINAL_STATUS=PASS_LIVE`

The 2026-11-30 reference-host retry completed with `WAYLAND_STREAM_EXIT_CODE=0` and `EXIT_CODE=0`. The two private logs agree. The complete stream log is embedded in the outer live log, and both saved exit-code files contain zero. The reference system used Hyprland 0.56.2, the private Aquamarine 0.15.1 render-node patch, Intel UHD Graphics 770, IronRDP Server 0.13.0 at revision `bc64e60220bf0479e91fa24e3d4e1e9521d84182`, FreeRDP 3.32.2, and Rust 1.94.1.

## Evidence

- The isolated Hyprland instance exposed one 320×240, scale-1, untransformed `OE-LAB` output at origin (0, 0). Its single visible fixture was fullscreen and matched the output geometry. The Intel i915 render-node probe passed DRM discovery, GBM and EGL operations, and independent GLES pixel checks. Hyprland mapped the checked private library and reported Mesa Intel UHD Graphics 770.
- The capture provider selected Wayland `ext_image_copy_capture_v1` with SHM and kept one capture session. Three changing fixture frames crossed the inherited UNIX channel with sequence and digest validation. FreeRDP independently verified the decoded pixels in order 1, 2, 3. The next fixture frame was gated on client verification. Counts were 3 produced, 3 handed to and written by IronRDP, 3 verified, 0 pending replacements, and a peak pending depth of 1.
- The positive case negotiated TLS, verified the pinned certificate, accepted the laboratory identity, and activated both peers. The wrong pin was rejected on the client and the wrong identity was rejected by the server before activation. The positive client requested the protocol disconnect. The server observed its local TLS write shutdown and both peers exited zero.
- The capture worker verified namespace and descriptor isolation, opened only the authorized render node, and ended with zero internet sockets. The RDP worker verified its separate private IPv4 loopback, without host routes or a host listener. The Bubblewrap inherited-descriptor probe passed.
- The capture provider and fixture were reaped with exit code zero. The compositor exited zero and its Wayland socket stopped accepting connections. RDP peer, socket, certificate and temporary artifact cleanup passed, and the namespace and scratch teardown checks passed.
- The retry recorded 39 experimental Python tests passing, including the live socketpair cases, both C probes completing, and all eight Rust tests passing. The 215 general regression tests had passed in the Codex sandbox. The retry deferred repeating those tests directly on the host after the original host run was terminated while blocked in the standalone installer regression.
- The experiment source manifest passed before and after the retry. The private library matched its checksum reference. The streamer reported source integrity, capture, channel, sequence, IronRDP, multi-frame FreeRDP, TLS, isolation and cleanup success.

## Local loopback measurements

| Sequence | Capture duration | Pixel conversion | Capture ready to publication | Capture ready to client verification |
| --- | ---: | ---: | ---: | ---: |
| 1 | 19.678 ms | 0.240 ms | 449.963 ms | 451.509 ms |
| 2 | 18.105 ms | 0.174 ms | 31.746 ms | 32.791 ms |
| 3 | 17.453 ms | 0.151 ms | 33.868 ms | 34.836 ms |

The first sample included activation waiting. The short, acknowledgement-gated run verified persistent streaming functionality. It supplies no sustained desktop FPS, steady-state latency distribution, or remote network latency.

| Process | Sampled CPU seconds | Sampled RSS |
| --- | ---: | ---: |
| Hyprland | 0.00 | 147,408 KiB |
| Wayland capture provider | 0.00 | 6,344 KiB |
| IronRDP | 0.01 | 10,220 KiB |
| FreeRDP | 0.01 | 46,404 KiB |

The CPU values reflect the short sampling interval and kernel accounting granularity. Hyprland RSS was sampled at capture completion. The other RSS entries are sampled peaks, and each process can include shared pages.
