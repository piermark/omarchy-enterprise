# Phase 18B final report

The authorized Phase 18B.9 live qualification passed. Hyprland 0.56.2 rendered the deterministic RGBW fixture in Mesa hardware rendering on Intel UHD Graphics 770. It used Aquamarine 0.15.1 with the experimental render-node allocator patch and a previously verified, compact private library.

| Live measurement | Result |
| --- | --- |
| Overall exit / patched frame exit | 0 / 0 |
| Compositor startup | 0.104 s |
| Virtual output | 320 × 240 |
| Idle RSS | 147,064 KiB |
| Idle CPU over one second | 0.0 CPU seconds |
| Wayland frame capture | 7.497 ms |
| Harness sample | 68,096 pixels, zero mismatches |
| Full-frame comparison | All 76,800 pixels matched the expected RGB values exactly |
| Hardware renderer | PASS |
| Network isolation | PASS |
| Compositor cleanup | PASS |
| Scratch cleanup | PASS |
| Source integrity | PASS |

Frame SHA-256 was `de1bd975a52a2a48490b037bbb2d6e94e22ad11cb44269beaa2cacc7d32a5f07`. All 215 regression tests passed before the live run.

## Architecture and fixes

- The generated OE-LAB output and synthetic fullscreen Wayland client ran on an independent compositor socket in a private Bubblewrap runtime. The profile exposed only the qualified GPU render node and a minimal read-only DRM discovery view. Physical DRM cards were inaccessible. The original no-network profile retains its private network namespace and Internet socket filter.
- The headless Aquamarine backend has no DRM FD for GBM allocator selection. The optional seat and nested backend paths could not supply an allocator FD under this isolation profile. The experimental allocator opened the qualified render node explicitly. Providing the minimal discovery view enabled libdrm to find the render node and GBM to use it. [Allocator investigation](PHASE_18B4_RENDER_NODE_ALLOCATOR.md) · [GPU discovery](PHASE_18B5_GPU_DISCOVERY_FIX.md)
- The initial private library exceeded the harness file size limit when staged. Stripping debug sections produced a compact library with an unchanged dynamic symbol table. ELF SONAME and loader selection checks, exported symbols and dynamic relocations under the qualified profile establish preliminary ABI compatibility with this Hyprland build. [Frame qualification](PHASE_18B8_FRAME_QUALIFICATION.md)
- The fixture synchronized the fullscreen commit and verified window geometry before a single screencopy. Startup warnings and the software cursor obscured earlier captures. The generated Lua profile removed the legacy warning trigger, disabled the watchdog warning overlay for the fixture and hid its cursor. The final capture matched every pixel. [Overlay resolution](PHASE_18B9_OVERLAY_RESOLUTION.md)

## Acceptance and scope

The qualification required the verified private library, hardware Mesa rendering through the render node, the expected virtual output and fullscreen geometry, a bounded screencopy with zero mismatches, and passing isolation, process reaping, scratch cleanup and source integrity checks. The harness compares the interior with a small per-channel tolerance. A separate exact comparison covered the entire retained synthetic frame.

This qualifies a synthetic hardware-rendered frame and the preliminary ABI of the pinned private library on the tested stack. Production workloads, other GPU vendors, prolonged sessions, multi-client use, performance under load and broader ABI compatibility remain untested. RDP transport, authentication, session brokering and remote input were outside Phase 18B. The validated harness and private Aquamarine build remain as qualified.
