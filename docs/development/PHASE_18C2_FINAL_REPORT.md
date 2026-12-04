# Phase 18C.2 hardware-rendered Wayland-to-RDP final report

**`PHASE_18C2_FINAL_STATUS=PASS_LIVE`** on 30 November 2026. The qualification delivered one hardware-rendered capture of the generated `OE-LAB` output to an authenticated FreeRDP client. The operator supplied the private live evidence, which was checked for the results below.

| Check | Verified result |
| --- | --- |
| Capture and provenance | The Wayland capture provider and provenance checks passed. The isolated Hyprland 0.56.2 compositor rendered the 320 × 240 challenge on the Intel UHD Graphics 770 with the verified private Aquamarine 0.15.1 render-node library. |
| Conversion and handoff | The complete capture passed pixel and SHA-256 verification. Conversion to BGRX8888 and the read-only handoff to the separate RDP namespace passed. |
| Network and authentication | Private RDP loopback passed. The wrong certificate pin and wrong laboratory identity were each rejected before activation. The positive connection selected TLS, accepted the pin and laboratory identity, and activated both peers. |
| Decoded frame | FreeRDP 3.32.2 verified every decoded challenge pixel. IronRDP Server 0.13.0 reported the completed write. The pinned IronRDP revision was `bc64e60220bf0479e91fa24e3d4e1e9521d84182`. |
| Disconnect and cleanup | The client requested protocol disconnect and the server completed it with no reported server error. Both peers and the qualification command exited 0. Process cleanup, socket cleanup and namespace teardown all passed. |
| Tests and integrity | The phase recorded 215 regression tests, 25 experimental Python tests and seven Rust tests. The operator run confirmed the 25 experimental tests, all seven Rust tests, and source integrity. |

The one-shot chain used a single compositor capture and a single RDP bitmap update. Qualification for multiple updates on one connection is tracked in [Phase 18C.3.1 streaming](PHASE_18C3_STREAMING.md). Input, session brokering, resize and continuous interactive desktop operation remain outside this result. [Phase 18C.2 implementation](PHASE_18C2_WAYLAND_RDP.md)
