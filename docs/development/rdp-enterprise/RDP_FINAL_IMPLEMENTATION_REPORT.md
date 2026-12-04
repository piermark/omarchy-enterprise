# Enterprise RDP phases 28–32

Production readiness remains `BLOCKED`. The known-good executable and its saved manifest match the expected digests. The December 2 live observation remains scoped to native Microsoft mstsc on the saved binary, with NTLMv2, TLS, NLA, a 1600×900 Hyprland desktop and working Italian keyboard and mouse. Intel VA-API with DMA-BUF and AVC420 initialized. A sustained frame rate was not measured.

| Area | Result |
| --- | --- |
| Baseline provenance and exact lockfile/attribution inventory | PASS_OFFLINE |
| Pinned native engine with managed headless Enterprise overlay | PASS_BUILD |
| Graphics profiles, TOML export, bounds, clipboard policy, sampled EGFX acknowledgement telemetry | IMPLEMENTED |
| Focused policy, resize and metrics contract verification | PASS_OFFLINE |
| Workstation and multiuser owner/session lifecycle and AD admission policy | PASS_SYNTHETIC |
| Control Center review settings, TLS workflow, disabled Arch templates and package sources | IMPLEMENTED |
| New isolated native mstsc acceptance | OPERATOR_REQUIRED |
| Verified Kerberos NLA, authenticated OS ownership, physical console protection and multiuser routing | BLOCKED |

## Verification

The frozen native release compiled with Rust 1.94.1. Five selected native tests passed, including display bounds, failed-resize rollback, disconnect restoration, cancelled resize ordering, fractional scale formatting and acknowledgement accounting. The Enterprise Arch package built with all 302 packaged tests passing. The native package file layout, included licenses, pinned manifest and source patch reconstruction were verified in isolated staging. The three example policies generated valid TOML and blocked deployment plans through the installed-command entry point. The Italian message catalog compiled and passed the translation regression test. GTK rendering and live desktop acceptance were left to the isolated operator run.

The adapter keeps the original RDP stack and reuses the candidate output creation, resize, capture, input and cleanup paths. The overlay controls validated display bounds and clipboard registration. The Arch recipe names the new artifact separately. Balanced uses the requested 10 Mbps target and accepts a custom override. Conditional build features and exact dependency provenance are recorded in the accompanying inventory.

The workstation and multiuser broker tests use synthetic peers and process fixtures. There is no supported authenticated backend routing contract in the pinned engine for AD or OS session handoff. Selective physical-console protection and private live user sessions need independent qualification. NVIDIA native encoding, hardware AVC444, microphone, printer, smart-card and isolated drive redirection are unavailable. Software AVC444 remains experimental. Unsupported or unmeasured runtime metrics remain unavailable.

Start with the original and saved binaries in a controlled NTLMv2 comparison. Then use the isolated lab guide to run the overlay through certificate verification, managed headless sizing, graphics and channel acceptance. Complete the console, AD and multiuser rows only after the required provider and session isolation interfaces are established. [Operator instructions](RDP_OPERATOR_ACCEPTANCE.md) · [Acceptance matrix](RDP_ACCEPTANCE_MATRIX.json) · [Rollback](RDP_ROLLBACK.md)
