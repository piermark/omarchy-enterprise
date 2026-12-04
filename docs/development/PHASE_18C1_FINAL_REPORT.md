# Phase 18C.1.1 final RDP qualification

`PHASE_18C1_FINAL_STATUS=PASS_LIVE`

The operator run completed with `EXIT_CODE=0`. The live wrapper log and its RDP subrun log agree on the build, test result and all three RDP cases. This qualification exercised IronRDP and FreeRDP with a synthetic 320 × 240 RGBW transport fixture. Hardware-rendered OE-LAB capture was qualified separately in Phase 18B.

| Check | Verified evidence |
| --- | --- |
| IronRDP server build | The development build completed. The experiment pins revision `bc64e60220bf0479e91fa24e3d4e1e9521d84182` and checks the lockfile. The wrapper selected the existing Rust and Cargo 1.94.1 toolchain. |
| Updated Rust tests | All six passed, including framed EOF classification, write and shutdown gating, transport failure propagation and the disconnect deadline. |
| Wrong certificate pin | `PIN_REJECTED` and `RDP_CASE_WRONG_PIN=PASS`. Activation and frame delivery were absent. The rejection checker exited 0 and the server exited 1. |
| Wrong laboratory identity | TLS pin verification and server TLS establishment preceded `LAB_IDENTITY_STATUS=REJECTED` and `RDP_CASE_WRONG_IDENTITY=PASS`. Activation and frame delivery were absent. The rejection checker exited 0 and the server exited 1. |
| Positive TLS and activation | `TLS_SELECTED`, `PIN_VERIFIED,SERVER_ESTABLISHED`, `ACCEPTED` and `CLIENT_ACTIVE,SERVER_ACTIVE`. |
| Exact frame reception | `FRAME_SENT_STATUS=RGBW_VERIFIED,SERVER_WRITTEN`. The client checked all 76,800 decoded pixels against the four RGBW quadrants. |
| Protocol disconnect and exits | `DISCONNECT_STATUS=CLIENT_REQUESTED,SERVER_COMPLETE` and `SERVER_ERROR_CATEGORY=NONE`. Both peers and the RDP qualification command exited 0. |
| Local TLS shutdown | The server's `SERVER_COMPLETE` path requires a completed frame write and successful underlying write-half shutdown after the TLS shutdown path flushes its local close notification. This establishes the server's local shutdown. The logs contain no separate peer close-notification evidence. |
| Process, socket and artifact cleanup | The per-case process and socket checks passed in all three cases. `RDP_PROCESSES_SOCKETS_ARTIFACTS_CLEANUP=PASS` and `RDP_NAMESPACE_TEARDOWN=PASS` followed the final case. |
| Source integrity | The live wrapper reported `SOURCE_INTEGRITY=PASS` before and after the run. The final experimental manifest check listed all five source files as valid. |

The live wrapper also recorded all 18 experimental Python tests passing. Its closing RDP milestone was `RDP_PROTOCOL_TEST_STATUS=PASS_LIVE`.
