# Phase 18C.6.1 graphics startup fix

The first native direct RDP attempt reached the verified graphics boundary. The compiler then failed to find `render-node.c`, before Hyprland startup and RDP admission. The launcher recorded `FAILED` and removed the temporary credentials. The filename correction passed offline verification, including a real compiler run from the staged graphics directory. Live startup and the Windows connection remain pending on the reference host.

## Root cause and correction

The Phase 18B wrapper calls `tools/headless-qualification.py` in `render-node` mode. Its supervisor creates an owned mode-0700 scratch directory under `/tmp` and copies `tools/render-node-qualification.c` into it as `render-node.c`. The graphics sandbox mounts that scratch directory at `/lab` and sets `--chdir /lab`. The worker inherits that working directory and runs `cc -std=c11 -Wall -Wextra -Werror -o render-node render-node.c` with the flags from `pkg-config`. It then launches the compiled `/lab/render-node`.

The direct launcher follows `direct.start` → `desktop.supervise_run` → `desktop.stage_graphics` → `/lab/desktop.py --graphics-worker` → `qualify_render_node`. It uses the same mount and working directory. Desktop staging copied the source into scratch under its repository name, so `/lab/render-node-qualification.c` existed while the compiler opened `render-node.c` relative to `/lab`. This explains the missing input even with a verified checkout and a working GPU discovery view.

Both supervisors now call `stage_render_node_source`, which copies the original fixture bytes to `scratch/render-node.c` before launch. The production umask gives the source mode 0600. The private directory and file belong to the launcher UID, which the worker checks against its own UID. On a graphics startup failure, the desktop supervisor reaps the graphics process before removing scratch, including any partial fixture output. The direct launcher then removes the credentials and records `FAILED`. The existing namespace, mount, GPU discovery, resource and network controls still govern the same startup sequence.

## Graphics startup review

The first check used the `terminal` profile at `1280x720` with `us` layout. The workspace profile additionally stages `workspace.qml` and `workspace-app.sh` and checks for Quickshell and Nano. The review found no other confirmed file-staging defects.

| Prerequisite | Staging and availability |
| --- | --- |
| Render-node source and executable | The worker sees `/lab/render-node.c` and compiles `/lab/render-node` in the same directory. Real compiler output was verified offline. Device execution requires the reference host. |
| Private Aquamarine | The staged copy is `/lab/private/libaquamarine.so.14`, mode 0400. The trusted checksum and SONAME verified. The dynamic loader resolved Hyprland's dependency to the staged copy in the offline check. |
| Hyprland configuration | The supervisor writes `/lab/hyprland.lua`. Hyprland 0.56.2 accepted the staged default configuration with `--verify-config`. Live startup verifies one `OE-LAB` headless output and the Intel renderer. |
| Runtime and terminal | `/lab/runtime` starts empty and owned at mode 0700. It holds the private Wayland socket, Hyprland control socket and compositor logs. Foot reads `/dev/null` explicitly for its configuration and starts Bash with `/lab/terminal.rc` in `/lab/home`. Foot's configuration check and the startup file's Bash syntax check passed. The staged font configuration points to Noto under `/usr/share` and a cache under `/lab/cache`. |
| Capture and input workers | `/lab/capture` and `/lab/input` are copied from owned mode-0500 build artifacts. Both use a connected private Wayland descriptor and a separate inherited session channel. Capture signals readiness after its first completed snapshot. Input signals readiness after binding its virtual keyboard and pointer and sending the XKB keymap. |
| Protocol files | `build-capture.sh` generates bindings for the image capture and foreign toplevel protocols from the installed Wayland protocol XML. `build-input.sh` uses the two checked-in virtual keyboard and pointer XML files. The generated code is linked into the executables. Runtime startup needs the corresponding Wayland globals and the XKB data under `/usr`; the XML and scanner are build inputs. |
| Session temporary files | Graphics metadata, configuration, logs and socket paths are scoped to scratch. Capture SHM and the input keymap use anonymous memory-backed descriptors. Direct-session `token`, `server.pem` and `server.key.pem` live in the private preparation directory and are supplied to the protocol namespace. Graphics readiness requires both worker markers before protocol setup can start. |

## Changed files

| File | Change |
| --- | --- |
| `tools/headless-qualification.py` | Extracted the Phase 18B source copy into `stage_render_node_source` and reused it in headless supervision. |
| `experiments/native-rdp/desktop.py` | Stages the fixture through the shared helper before launching the graphics worker. |
| `experiments/native-rdp/test_direct.py` | Added a regression through direct startup with actual graphics staging and the staged worker's compiler invocation. |
| `SOURCE-SHA256SUMS`, `experiments/native-rdp/SOURCE-SHA256SUMS` | Updated entries covering the changed sources and test. |
| `docs/development/RDP_NATIVE_FIRST_CONNECTION.md`, `docs/development/PHASE_18C61_GRAPHICS_FIX.md` | Updated the supervised procedure and recorded the diagnosis and verification. |

## Verification

The new direct regression failed on the original code with `Missing render-node.c in the graphics worker cwd`. With the fix, it checks that the Bubblewrap mount and working directory agree, that the staged worker asks for `render-node.c` and writes `render-node`, and that the input matches the trusted source bytes. It injects a compiler failure after creating a partial output and verifies that the worker context unwinds before scratch removal, the protocol path stays uncalled, the credentials are removed and the state is `FAILED`.

| Check | Result |
| --- | --- |
| General Python | **PASS_OFFLINE** · 232 passed in the checkout and 232 in the release export. The focused render-node suite passed all 11 tests. |
| Native RDP Python | **PASS_OFFLINE** · 123 passed, including the new staging regression. **BLOCKED** · Nine cases require real UNIX socketpair I/O, which returned `EPERM`. Unittest reports the eight-case setup skip and one test skip as `Ran 124 tests` and `skipped=2`. |
| Real staged compile and default profile | **PASS_OFFLINE** · Staged the actual C source through `desktop.stage_graphics`, compiled and linked it with the real `pkg-config` and `cc` from the directory backing `/lab`, and verified an executable ELF output. Verified the staged library, compositor and Foot configurations, runtime permissions, worker executable copies and scratch cleanup. The check substituted the sandbox launch and render-device execution. |
| Other native checks | **PASS_OFFLINE** · Capture, input and FreeRDP C compile/link and offline probes passed. The standalone Rust frame module passed three tests with Rust 1.94.1. |
| Static and syntax | **PASS_OFFLINE** · In-memory compilation and static indentation checks covered 94 Python files. Bash syntax and source whitespace checks passed. |
| Integrity and release export | **PASS_OFFLINE** · Both source manifests verified, covering 195 root and 29 native RDP entries. The reference private library checksum and SONAME verified. Two release exports were byte-identical with file and mode parity for 195 allowlisted files plus the generated manifest. |
| Sandbox and live runtime | **BLOCKED** · The workspace exposes no render device. The previously recorded integrated-build sandbox preflight rejected private network namespace creation. **NOT_TESTED** · A fresh integrated build, live GPU execution, private compositor startup, Wayland globals, host listener, Windows negotiation and interactive session. |

The sandbox also rejected two initial verification commands that included recursive shell cleanup. Those commands were stopped. Independent native and syntax checks completed with scoped temporary directories or in-memory compilation.

## Next supervised attempt

A fresh integrated build is required only if the verified Phase 18C.6 integrated build is unavailable. The published `server`, `capture` and `input` binaries have the same sources. Direct startup loads the current Python and recompiles the render-node fixture on each launch. Use the existing verified Aquamarine library. A fresh direct session directory, certificate and token are required for every attempt.

Follow Steps 1 and 2 of the runbook on the approved reference host to verify the checkout and library, select the build and set the approved `oe_direct` arguments. With that shell environment, the Linux preparation and start commands are below. Complete the certificate checks and coordinate with the Windows operator before `start`, as described in Steps 3 and 4. [First supervised native RDP connection](RDP_NATIVE_FIRST_CONNECTION.md)

```bash
cd "$oe_checkout"
oe_session=$(mktemp -d /tmp/oe-native-session.XXXXXXXX)
printf 'DIRECT_SESSION_DIRECTORY=%s\n' "$oe_session"
python3 -IB experiments/native-rdp/direct.py prepare "$oe_session" "${oe_direct[@]}"
python3 -IB experiments/native-rdp/direct.py inspect "$oe_session"
```

```bash
python3 -IB experiments/native-rdp/direct.py start "$oe_session" --authorize-direct-rdp
```

Expect `DESKTOP_STAGE=GRAPHICS_STARTUP`, passing JSON `gpu_discovery_view` and `isolation` records, `DESKTOP_GRAPHICS=BOUNDARY_VERIFIED`, and a passing JSON `render_node_build` record. Next expect `DRM_DISCOVERY_STATUS=PASS`, `PIXEL_VALIDATION_STATUS=PASS`, `CLEANUP_STATUS=PASS`, and passing JSON `private_aquamarine_resolution` and `renderer` records. The terminal startup proceeds through `DESKTOP_STAGE=TERMINAL_MAP`, `DESKTOP_STAGE=GRAPHICS_ENDPOINTS` and `DESKTOP_STAGE=CAPTURE_AND_INPUT_READY`. The private protocol worker then reports `DESKTOP_STAGE=RDP_SETUP` and `DESKTOP_SESSION=READY`. Connect after `DIRECT_PROTOCOL=TLS_AND_CREDSSP_READY` and `DIRECT_LISTENER=OPEN` appear.

After the foreground process exits, run the cleanup commands below and complete the passive listener and scratch comparisons in Step 7 of the runbook.

```bash
python3 -IB experiments/native-rdp/direct.py stop "$oe_session"
python3 -IB experiments/native-rdp/direct.py inspect "$oe_session"
for oe_file in token server.pem server.key.pem; do
  test ! -e "$oe_session/$oe_file"
done
```
