# Phase 18C.6 · Independent Hyprland desktop

The first target is one fullscreen Foot terminal at 1280×720, US layout, in the existing private Hyprland worker. The workspace profile, 1024×768 mode, and Italian and Polish layouts are available for separate runs. Capture stays on the bounded SHM bitmap path with one outstanding snapshot and the existing file and memory limits. The private home, runtime, configuration, virtual output and Wayland socket are allocated for the session.

| Sequence | Evidence to collect |
| --- | --- |
| 1–3. Configuration, allocation and graphics worker | `DIRECT_CONFIG=VALIDATED`, `DIRECT_STATE=STARTING`, `DESKTOP_STAGE=GRAPHICS_STARTUP` and `DESKTOP_GRAPHICS=BOUNDARY_VERIFIED` |
| 4–6. Hyprland, capture and input readiness | Terminal mapping and optional workspace bar mapping precede `DESKTOP_STAGE=CAPTURE_AND_INPUT_READY`. Both native readiness markers are required. |
| 7–8. RDP and TLS setup, then admission | `DIRECT_PROTOCOL=TLS_AND_CREDSSP_READY`, `DIRECT_LISTENER=OPEN`, then `DIRECT_LISTENER=CLOSED` and `DIRECT_ADMISSION=SOURCE_APPROVED` for the one attachment |
| 9–11. Authentication, activation and the first frame | `TLS_HANDSHAKE_STATUS=SERVER_ESTABLISHED`, `LAB_IDENTITY_STATUS=ACCEPTED`, `RDP_ACTIVATION_STATUS=SERVER_ACTIVE` and `DESKTOP_FIRST_FRAME=SERVER_WRITTEN` |
| 12. Interactive operation | The Windows operator confirms the displayed terminal, input and response after a 60-second idle dwell. |
| 13–14. Disconnect and cleanup | `DISCONNECT_STATUS=SERVER_COMPLETE`, `DESKTOP_INPUT=RELEASED`, `DESKTOP_GRAPHICS=STOPPED`, `DIRECT_WORKERS=REAPED`, `DIRECT_SECRETS=REMOVED` and `DIRECT_STATE=COMPLETE` |

Hyprland's config validator passed all 12 combinations of profile, size and layout. The C capture fixture and standalone Rust frame tests passed. Historical independent GPU-rendered synthetic capture passed on the reference host. This workspace has no `/dev/dri` render node and Bubblewrap network-namespace preflight is blocked. A running direct desktop is **BLOCKED** here and Windows display acceptance is **NOT_TESTED**. The first-frame marker records server output. The operator must independently verify the decoded desktop. [Historical frame qualification](PHASE_18B_FINAL_REPORT.md) · [Windows observations](RDP_NATIVE_FIRST_CONNECTION.md)
