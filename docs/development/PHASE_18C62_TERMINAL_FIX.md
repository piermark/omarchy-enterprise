# Phase 18C.6.2 terminal startup and runtime reliability

The reference operator verified the graphics boundary, render-node access, the Intel renderer and 256 rendered pixels. Foot then exited with `SIGXFSZ` (`-25`) during `TERMINAL_MAP`. Hyprland was reaped with exit code `0`, the direct listener never opened, and the launcher removed the credentials and recorded `FAILED`.

## Diagnosis and correction

Foot 1.28.0 creates a scrollable buffer chain for the terminal grid. On this x86-64 build the default chain sizes a `foot-wayland-shm-buffer-pool` memfd to 512 MiB using `ftruncate` before mapping it. The installed binary contains that allocation path and the 512 MiB default. The graphics worker applies a hard and soft `RLIMIT_FSIZE` of 4 MiB, or the smaller inherited hard limit. An isolated subprocess reproduced `SIGXFSZ` for the default 536,870,912-byte memfd request with the same limits and default signal disposition. The source and reproduction explain the observed failure. A syscall trace from the original operator run is unavailable, so its exact failing descriptor remains inferred. [Foot 1.28.0 terminal initialization](https://sources.debian.org/src/foot/1.28.0-1/terminal.c#L5094) · [Foot 1.28.0 SHM allocator](https://sources.debian.org/src/foot/1.28.0-1/shm.c#L368) · [Foot configuration manual](https://man.archlinux.org/man/foot.ini.5.en)

The launcher stages `/lab/foot.ini` and checks it with the installed `foot --check-config` before launch. The fixed profile uses `tweak.max-shm-pool-size-mb=0`, which disables Foot's SHM scrolling optimization while keeping normal scrollback and rendering. `tweak.surface-bit-depth=8-bit` fixes the grid buffer at four bytes per pixel, and `tweak.min-stride-alignment=256` makes the configured row alignment explicit. Both workspace Foot entry points use the same staged profile. Fullscreen, the shell startup file, the terminal application ID and the default resolution are preserved. [Foot configuration manual](https://man.archlinux.org/man/foot.ini.5.en)

The resource precheck accounts for Foot's padded stride and page-rounded backing file. Capture uses a separate packed 32-bit file of the same size for these two geometries. `RLIMIT_FSIZE` applies to each file. The 4 MiB limit, 4 GiB address-space cap, 20-second CPU budget, zero core limit and 256-descriptor cap are unchanged. The worker emits `DESKTOP_SHM_REQUIRED_BYTES` before it applies the limits. A smaller inherited file cap that cannot fit the buffer blocks startup.

| Approved output at scale 1 | Foot stride | Foot grid backing file at 4 KiB pages | Capture backing file |
| --- | ---: | ---: | ---: |
| `1280x720` | 5,120 bytes | 3,686,400 bytes | 3,686,400 bytes |
| `1024x768` | 4,096 bytes | 3,145,728 bytes | 3,145,728 bytes |

The private Fontconfig file exposes only the Noto directory and uses `/lab/cache/fontconfig`. With that configuration, `fc-match monospace` selected proportional Noto Sans. The Foot profile selects `Noto Sans Mono` explicitly. The installed Fontconfig resolved it correctly under the same 4 MiB cap. The largest regular file produced by the isolated font-cache probe was 1,150,768 bytes. Foot's installed Linux SHM path uses `memfd_create`, and the ordinary `/tmp` backing file path in the Foot source belongs to a different build path. The earlier `/dev/null` configuration selected the default scrolling pool. The shell still uses its private Bash rc file and private home. [Foot 1.28.0 SHM allocator](https://sources.debian.org/src/foot/1.28.0-1/shm.c#L368)

## Startup and cleanup review

| Check | Evidence or gate |
| --- | --- |
| Compositor and private Wayland socket | The worker binds the socket inside the verified mode-0700 runtime, checks socket type, owner and mode, and passes the listening FD to Hyprland. The worker then closes its listener reference. Control socket ownership and the single-instance check precede headless output creation. |
| Output and window | The worker requires exactly one `OE-LAB` monitor with the configured dimensions, position `(0,0)`, scale `1` and transform `0`. It waits for the configured Foot application ID to map at the exact fullscreen dimensions. The fixture rejects unrelated, unmapped and wrongly sized windows before accepting the expected one. |
| Capture and input | Capture receives `channel-fd --desktop wayland-fd resolution`. Input receives `channel-fd wayland-fd layout resolution`. Each gets a separate connected Wayland FD and only its own session FD. The worker closes the handoff copies. Capture signals readiness after a first snapshot. Input signals readiness after the virtual devices and XKB keymap complete a Wayland roundtrip. |
| Deadlines and readiness | Graphics has the existing 35-second supervisor readiness gate, with up to 8 seconds for each compositor or application wait inside it. The supervisor requires both endpoint markers before starting the private protocol namespace. Protocol setup keeps its 5-second gate, direct admission its 30-second gate, and an attachment its 110-second gate. TLS/CredSSP configuration readiness precedes the host listener. A negotiated TLS session has its own `TLS_HANDSHAKE_STATUS=SERVER_ESTABLISHED` record. |
| Termination | The direct relay closes first. Protocol cleanup signals EOF to capture and input, allowing input to release held keys. The graphics stack reaps endpoints, applications and compositor in that order, checks Wayland shutdown, and removes scratch. The direct launcher then removes the one-time credentials and records its final state. A fixture verifies that a protocol readiness failure cannot reach ingress. |

Fixed startup records cover the compositor, terminal configuration and mapping, both graphics endpoints, protocol setup, TLS readiness and termination. Worker exit JSON includes `exit_code`, `signal` and cleanup status. The terminal and optional workspace bar keep up to 16 KiB each of stderr in an owned mode-0600 file within graphics scratch, subject to the inherited file cap. Excess output is drained. The operator record reports only the application name, saved byte count and `COLLECTED`, `LIMIT_REACHED` or `WRITE_FAILED`. Scratch cleanup removes the private prefix. The pre-existing compositor log budget still applies.

## Changed files

| File | Change |
| --- | --- |
| `experiments/native-rdp/desktop.py` | Stages and validates Foot settings, accounts for Wayland SHM, verifies socket ownership and reports bounded startup, diagnostic and cleanup records. |
| `experiments/native-rdp/direct.py` | Reports protocol launch, protocol worker exit and session termination. |
| `experiments/native-rdp/workspace-app.sh` | Uses the same private Foot configuration for terminal and editor launches. |
| `tools/headless-qualification.py` | Adds signal names to owned-process cleanup records. |
| `experiments/native-rdp/test_desktop.py`, `experiments/native-rdp/test_direct.py`, `tests/test_headless_qualification.py` | Cover resource behavior, configuration staging, mapping, FD handoff, diagnostic privacy, readiness gates and signalled exits. |
| `SOURCE-SHA256SUMS`, `experiments/native-rdp/SOURCE-SHA256SUMS` | Refresh changed entries in their existing source sets. |
| `docs/development/RDP_NATIVE_FIRST_CONNECTION.md`, `docs/development/PHASE_18C62_TERMINAL_FIX.md` | Record the operator procedure and phase evidence. |

## Verification

| Check | Result |
| --- | --- |
| General Python | **PASS_OFFLINE** · 233 passed in the checkout and in the release export. |
| Native RDP Python | **PASS_OFFLINE** · 127 passed. **BLOCKED** · Nine real UNIX socketpair cases received `EPERM`. Unittest reports `Ran 128 tests` with two skip entries, one for the eight-case setup and one for an individual test. |
| Resource accounting | **PASS_OFFLINE** · The 512 MiB `ftruncate` fixture died with `SIGXFSZ` and both supported grid backing files fit at the exact sizes shown above. The general suite covers rejection of an inherited file limit below the required size. |
| Configuration and artifacts | **PASS_OFFLINE** · Installed Foot 1.28.0 accepted the profile under the same file cap, Fontconfig selected Noto Sans Mono, all 12 Hyprland profile, resolution and layout combinations passed `--verify-config`, and direct configuration validation passed with synthetic endpoints. The trusted private Aquamarine checksum, staged SONAME and Hyprland loader resolution verified. |
| Native build and probes | **PASS_OFFLINE** · The staged render-node C source compiled and linked. Capture, input and FreeRDP C builds and offline probes passed. The standalone Rust frame module passed three tests. |
| Static and source integrity | **PASS_OFFLINE** · Python syntax and indentation checks covered 95 files. Bash syntax and whitespace checks passed. Both source manifests verified, covering 195 release source entries and 29 native RDP entries. Two deterministic release exports matched byte-for-byte, with allowlist, file and mode parity for 195 sources plus the generated manifest. The existing release export excludes native RDP experiments and their Phase 18C.6 notes. |
| Live prerequisites | **BLOCKED** in this workspace · No render node is exposed, and the private Sway fixture could not open its Wayland socket. The previous integrated-build sandbox preflight rejected private network namespace creation. **NOT_TESTED** · Foot mapping in the corrected isolated Hyprland session, capture/input against that compositor, direct admission, mstsc negotiation, desktop interaction and disconnect. |

## Next supervised attempt

Reuse `/tmp/oe-desktop-build.2PKqTZdN` and the verified `/tmp/oe-aquamarine-compact.SII6CUWH/libaquamarine.so.0.15.1`. This change is loaded at startup, so the verified integrated build can be reused without rebuilding the private library. Rebuild the integrated binaries only if the verified build is unavailable. Follow Steps 1 and 2 of the runbook to verify the checkout and populate `oe_checkout` and `oe_direct` for the approved host and Windows client. [First supervised native RDP connection](RDP_NATIVE_FIRST_CONNECTION.md)

Prepare a fresh session. The previous preparation is consumed.

```bash
cd "$oe_checkout"
umask 077
oe_session=$(mktemp -d /tmp/oe-native-session.XXXXXXXX)
printf 'DIRECT_SESSION_DIRECTORY=%s\n' "$oe_session"
python3 -IB experiments/native-rdp/direct.py prepare "$oe_session" "${oe_direct[@]}"
python3 -IB experiments/native-rdp/direct.py inspect "$oe_session"
```

Complete the certificate checks and agree on the endpoint with the Windows operator as described in Steps 3 and 4 of the runbook. Start in the supervised foreground terminal.

```bash
python3 -IB experiments/native-rdp/direct.py start "$oe_session" --authorize-direct-rdp
```

For `terminal` at `1280x720`, look for `DESKTOP_SHM_REQUIRED_BYTES=3686400`, `DESKTOP_STAGE=COMPOSITOR_READY`, `DESKTOP_STAGE=TERMINAL_CONFIG`, `DESKTOP_STAGE=TERMINAL_MAP` and `DESKTOP_STAGE=TERMINAL_MAPPED`. Next require `DESKTOP_ENDPOINT=CAPTURE_READY`, `DESKTOP_ENDPOINT=INPUT_READY` and `DESKTOP_STAGE=CAPTURE_AND_INPUT_READY`. Connect with mstsc after `DESKTOP_STAGE=PROTOCOL_STARTUP`, `DESKTOP_SESSION=READY`, `DIRECT_PROTOCOL=TLS_AND_CREDSSP_READY` and `DIRECT_LISTENER=OPEN`. Require the actual TLS handshake record, accepted lab identity, server activation, first frame, keyboard and mouse response, idle dwell, and clean disconnect. If startup fails, record the last fixed stage, worker exit code and signal, and `DESKTOP_APP_DIAGNOSTIC` record. The raw prefix stays private.

After the foreground process exits, run the cleanup commands and complete the passive listener and scratch comparisons in Step 7 of the runbook.

```bash
python3 -IB experiments/native-rdp/direct.py stop "$oe_session"
python3 -IB experiments/native-rdp/direct.py inspect "$oe_session"
test -z "$(ss -H -ltn 'sport = :13389')"
for oe_file in token server.pem server.key.pem; do
  test ! -e "$oe_session/$oe_file"
done
```

Successful termination records `DISCONNECT_STATUS=SERVER_COMPLETE`, `DESKTOP_INPUT=RELEASED`, `DESKTOP_GRAPHICS=STOPPED`, `DIRECT_WORKERS=REAPED`, `DESKTOP_SESSION=TERMINATING`, `DIRECT_SECRETS=REMOVED` and `DIRECT_STATE=COMPLETE`. Live acceptance is pending the supervised result.
