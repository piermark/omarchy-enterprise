# 18C.4 checkpoint 01 · Graphical reliability

The latest operator run completed five profiles and stopped at 1920×1080 at 20 FPS. The successful cases measured 10.0, 19.9 and 29.9 FPS at 320×240, 29.7 FPS at 640×480 and 29.8 FPS at 1280×720. The failed case recorded 179 verified frames. Capture and supervisor validated sequence 180. FreeRDP reported the first recorded failure 9.004352 seconds into the window. The server recorded a reset 130.268 microseconds later, and the relay subsequently lost its credit channel. Both peers exited 1. The run reported passing process and socket cleanup. Original logs and phase reports remain in their original locations.

The installed FreeRDP and the local library source both identify as 3.32.2. In that source, `freerdp_check_event_handles` can return false from the transport/RDP event check, channels check, channel-error event or session-lock handling. Several branches emit WinPR errors even when the LastError and error-info accessors yield zero. The earlier runner discarded those messages with `WLOG_LEVEL=OFF`. The client now installs a callback for the benchmark and records up to eight allowlisted C source call sites during the synchronous event-check call. It emits one bounded record on failure. The collector accepts only a complete, unique client record and retains existing numeric diagnostics, paint verification and acceptance gates. It discards message text and absolute paths.

The linked native client probe passed with `WLOG_LEVEL=OFF`, exercising actual WinPR dispatch, the allowlist, the event scope and the eight-site bound. Five focused Python cases passed including the new collector regression. Result is **PASS_OFFLINE** for diagnostics. The Full HD failure is **FAIL** on the supplied historical run. The initiating defect is undetermined. The source log will distinguish event-check branches if they log synchronously. An empty record leaves silent branches and asynchronous logging unresolved.

After the first interactive acceptance, rerun only the five current-source prerequisites and the 1920×1080/20 target from the [Full HD procedure](PHASE_18C3_FRAME_TRANSPORT_FIX.md). Extract the following fixed records from the failed target's private log and map the first source site to the installed library build. Keep the private file in the operator run directory.

```bash
awk '/^BENCH_(FREERDP_ERROR|FREERDP_SOURCE|FRAME_FAILURE)=/' "$run_dir/fhd20/private.log"
```

[FreeRDP 3.32.2 event handling](https://github.com/FreeRDP/FreeRDP/blob/3.32.2/libfreerdp/core/freerdp.c)
