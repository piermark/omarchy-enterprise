# Phase 28B–C managed headless display and graphics

The Enterprise adapter exports TOML for the separately packaged hypr-rdp overlay. Omit a physical output and the existing managed output guard, geometry, capture and input paths handle the desktop. Fixed mode emits `resolution`. Automatic mode emits a bounded idle geometry and accepts single-monitor client sizing at activation and through Display Control. The overlay checks even AVC420 dimensions, configured limits and integral logical dimensions at the configured HiDPI scale. Out-of-policy requests keep the last accepted dimensions. HiDPI uses an administrator-selected scale from 1× to 3× in quarter steps.

The overlay reuses the compositor resize and input-layout transaction. A failed operation attempts to restore the previous geometry under the resize gate. Failed rollback leaves geometry unconfirmed and capture startup refuses that state. Disconnect reuses upstream geometry restoration. Server shutdown reuses the upstream managed output guard. Fixed and automatic modes use the same keyboard and pointer mapping as the pinned capture path. Windowed, fullscreen and scaled input need live exercise.

| Target | Resolution | FPS cap | Mbps |
| --- | --- | --- | --- |
| HD | 1600×900 | 30 | 10 |
| Balanced | 1920×1080 | 30 | 10 |
| Performance | 1920×1080 | 60 | 15 |
| QHD | 2560×1440 | 60 | 25 |
| Ultrawide | 3440×1440 | 60 | 30 |
| 4K | 3840×2160 | 30 | 40 |
| 4K Performance | 3840×2160 | 60 | 60 |

The resolution catalog also includes 1280×720, 1920×1200 and 2560×1600. Older low-bandwidth and high-motion profile names are accepted. Balanced now targets 10 Mbps. An explicit setting of 8,000,000 bits per second preserves the previous bitrate. All FPS and bitrate values in the table are targets.

AVC420 remains the default. Auto uses the pinned VA-API path where supported with OpenH264 fallback. The overlay preserves DMA-BUF, damage tracking and upstream bounded frame flow. Intel was observed on the prior desktop. AMD VA-API is available in upstream code and needs hardware qualification. NVIDIA native encoding and hardware AVC444 are unavailable. Software AVC444 remains experimental and requires client qualification. Host reporting uses read-only PCI vendor and render-node presence data.

With the isolated lab service configuration, the `oe_rdp_graphics` target emits aggregate known-frame acknowledged FPS and server queue-to-ack latency. The rate measures acknowledged EGFX frames during the sampled interval. It does not measure rendered FPS or end-to-end input latency. The graph agent fixture reports capture and encode timings, dropped local frames and supplied process CPU and memory totals. Native capture/encode latency, native drop counts, per-session CPU and memory, GPU usage and network throughput are currently unavailable to Control Center. [Operator profiles](RDP_OPERATOR_ACCEPTANCE.md)

The overlay gates the existing clipboard factory. Text and images share one switch. File clipboard direction is controlled separately and must be off when clipboard is off. Audio playback and file transfers use upstream channels. Microphone, printer, smart-card and isolated drive redirection are unavailable.
