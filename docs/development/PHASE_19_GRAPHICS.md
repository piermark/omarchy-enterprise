# Phase 19 graphics and performance

The verified Phase 18 reference had Intel UHD 770, i915, Mesa, GBM, DMA-BUF, EGL/OpenGL ES and a private Aquamarine library. Isolated Hyprland, Foot mapping and the local snapshot preceded TCP admission. No first mstsc frame or client-driven input was observed. This campaign leaves the interactive graphics worker and its hard limits intact. [Reference connection evidence](PHASE_18C63_CONNECTION_FIX.md)

| Profile | Packed 32-bit frame | Foot SHM per full-size backing file¹ | 4 MiB interactive cap | Current interactive qualification |
| --- | ---: | ---: | --- | --- |
| 1280×720 | 3,686,400 B | 3,686,400 B | Fits | Phase 18 local snapshot observed. mstsc is NOT_TESTED. |
| 1920×1080 | 8,294,400 B | 8,294,400 B | Exceeds | DESIGN_ONLY. |
| 2560×1440 | 14,745,600 B | 14,745,600 B | Exceeds | DESIGN_ONLY. |
| 3840×2160 | 33,177,600 B | 33,177,600 B | Exceeds | DESIGN_ONLY. |

¹ A four-byte pixel, 256-byte Foot stride alignment and an assumed 4 KiB page. All listed strides and full-size buffers align. A compositor and a client can both hold multiple frame equivalents, so this is a per-file floor. At 30 full frames per second the four sizes consume 105.5, 237.3, 421.9 and 949.2 MiB/s respectively for one uncompressed copy. Neither figure estimates network bandwidth.

The capture path uses bounded SHM and credit. The streaming supervisor retains a bounded latest-frame mailbox and tracks replaced frames, stage timing and sequence continuity. Distinguish frame pacing and idle capture from the transport's queue and client paint rate. The offline damage model returns empty damage for identical frames and caps the tile list. It remains a separate model. The sustained benchmark already samples stage latency, render/capture and RDP process CPU and RSS, frame drops/replacements and optional GPU fdinfo. First frame, clean disconnect and no pending producers or peers are mandatory outcome gates. The synthetic summarizer tests exercise evidence reconciliation and rejection of missing pipeline stages.

Run the default sustained benchmark after the reference build with the same private Aquamarine library and its verified SHA-256. The command keeps its raw diagnostics and CSV/JSON inside the private run directory. The lower-level harness offers additional approved profiles and uses prerequisite reports, ordered size/rate admission and explicit approvals. Its benchmark resource envelope is separate from the interactive worker. Record the workload, duration, refresh, capture target, slow consumer delay, renderer and observed outcomes per run. Use the existing benchmark for static, movement and slow-consumer comparisons on the reference host. [Phase 18 benchmark method](PHASE_18C3_PERFORMANCE.md)

| Candidate encoding path | Review result |
| --- | --- |
| Pinned bitmap, RemoteFX and optional NSCodec | Upstream server encodes these paths. The current native example uses its existing bitmap/display path. |
| Pinned EGFX/AVC | The server exposes an optional graphics factory and the upstream native EGFX crate exposes encoder integration. This build uses only the helper feature. Integration, driver selection, negotiation and fallbacks are DESIGN_ONLY. |
| Intel Media Driver / VA-API | Documented encode interface. Rendering evidence on UHD 770 is separate from codec acceptance. Encode NOT_TESTED. |
| AMD Mesa Gallium / VA-API | Per-GPU driver capability needs hardware qualification. Render and encode NOT_TESTED. |
| NVIDIA NVENC | The documented Linux API requires a supported GPU and driver. Render and encode NOT_TESTED. |

[IronRDP pinned server builder](https://github.com/Devolutions/IronRDP/blob/bc64e60220bf0479e91fa24e3d4e1e9521d84182/crates/ironrdp-server/src/builder.rs) · [Intel Media Driver](https://github.com/intel/media-driver) · [VA-API](https://github.com/intel/libva) · [AMDGPU VCN documentation](https://docs.kernel.org/gpu/amdgpu/driver-core.html) · [NVIDIA Video Codec SDK](https://developer.nvidia.com/video-codec-sdk)
