# Phase 18B.1 — Headless Hyprland qualification

2026-11-30 · `development/0.6.0` · baseline `30eb8ae` · release metadata `0.5.0`

The managed workstation refused Bubblewrap's private network setup. The compositor launch point was never reached. Independent headless rendering on the installed pair remains unverified. The source identifies a specific GBM allocator prerequisite for both proposed device configurations.

| Status field | Result | Evidence |
| --- | --- | --- |
| RUNTIME_STATUS | PASS | Observed UID 1001 and `/run/user/1001` owned by UID 1001 with mode 0700. Outer scratch directory creation and mode validation passed. Runtime validation inside a successful sandbox is pending. |
| SYSTEMD_USER_STATUS | BLOCKED | User socket exists. Both read-only user manager queries returned transport EPERM. Degraded state and lingering enabled were supplied in the workstation handoff. Failed unit names could not be independently read. |
| ISOLATION_STATUS | BLOCKED | Bubblewrap failed to create its NETLINK_ROUTE socket. The worker never verified the namespace boundary. |
| HEADLESS_SOFTWARE_STATUS | BLOCKED | Isolation prerequisite failed. |
| HEADLESS_GPU_STATUS | BLOCKED | Isolation prerequisite failed. `renderD128` was also absent from the managed process's `/dev` view. |
| WAYLAND_SOCKET_STATUS | NOT_TESTED | Live Wayland connection pending. |
| VIRTUAL_OUTPUT_STATUS | NOT_TESTED | Live headless output pending. |
| FRAME_RENDER_STATUS | NOT_TESTED | Fixture compiled and synthetic validator cases passed offline. |
| FRAME_CAPTURE_STATUS | NOT_TESTED | Live screencopy pending. |
| CLEANUP_STATUS | NOT_TESTED | Live compositor stop and socket closure pending. Actual preflight scratch removal and offline child cleanup passed. |
| REGRESSION_TEST_STATUS | PASS | 176 existing tests passed. Combined suite passed with 186 tests, including 10 new offline checks. |
| SOURCE_INTEGRITY_STATUS | PASS | Source manifest, reviewed export, Python and shell syntax, strict fixture compile and `git diff --check` verified. |
| RDP_NEXT_STEP_STATUS | BLOCKED | Requires a verified live frame and clean teardown in an isolated variant. |

## Installed target and isolation evidence

The handoff identifies Omarchy 4.5.0 and Intel UHD Graphics 770. `uname -r` observed `7.2.15-4-omarchy`. `pacman -Q hyprland aquamarine mesa freerdp pipewire bubblewrap grim wayland wayland-protocols gcc libseccomp` observed Hyprland `0.56.2-4`, Aquamarine `0.15.1-1`, Mesa `1:26.2.5-1`, FreeRDP `2:3.32.2-1`, PipeWire `1:1.6.9-1`, Bubblewrap `0.13.1-1`, grim `1.5.0-2`, Wayland `1.26.0-1`, wayland-protocols `1.49-1`, GCC `16.2.1+r23+gd564253eb6c8-1` and libseccomp `2.6.0-1`. Mesa EGL libraries, the GLVND Mesa vendor JSON and both swrast DRI libraries are present. `eglinfo` is absent. EGL context creation remains untested.

`XDG_RUNTIME_DIR` was set to `/run/user/1001` in this tool shell. `WAYLAND_DISPLAY` and `XDG_SESSION_TYPE` were unset. DRM device file probes returned ENOENT for both `renderD128` and `card1` in this context. The render node's sysfs driver link identified i915. The handoff's reported render-node access applies to the host development shell. No device was opened.

```sh
stat -c '%n %u %a' /run/user/1001 /dev/dri/renderD128 /dev/dri/card1
test -S /run/user/1001/bus
env XDG_RUNTIME_DIR=/run/user/1001 systemctl --user --no-pager is-system-running
env XDG_RUNTIME_DIR=/run/user/1001 systemctl --user --no-pager --failed
loginctl show-user "$(id -u)" -p Linger
rg 'NoNewPrivs|Seccomp' /proc/self/status
bwrap --unshare-all --die-with-parent --ro-bind /usr /usr --symlink usr/lib /lib -- /usr/bin/true
python -I tools/headless-qualification.py --authorized-lab preflight
```

The process status showed `NoNewPrivs: 1`, `Seccomp: 2` and one filter. The minimal Bubblewrap command and final harness preflight both returned `bwrap: loopback: Failed to create NETLINK_ROUTE socket: Operation not permitted`. The harness emitted `sandbox_exit BLOCKED` with wrapper code 1, emitted `scratch_cleanup PASS`, and returned 2. Neither rendering variant ran. The status inspection and commands addressed the development UID only.

Installed binary strings and the v0.56.2 entry point confirm `--config`, `--verify-config`, `--help`, `--version`, `--version-json`, and paired `--socket`/`--wayland-fd` handover arguments. Runtime must be set before argument handling. No executable Hyprland probe was used on this workstation. The compositor registers mandatory headless, optional DRM and fallback Wayland, with a headless-only TODO. The installed Aquamarine headers expose Headless, DRM, Wayland and Null. Its v0.15.1 headless backend provides virtual outputs and timers and returns `-1` for both DRM descriptors. Backend startup searches implementations for a DRM FD and creates a GBM allocator from it. The Null exception does not apply to Hyprland's list. A render node visible in the sandbox does not itself supply an FD to that allocator. Mesa's software driver presence cannot satisfy that prerequisite on its own. These are pinned source findings. Distribution patch effects and exact live failure stages remain unverified. No wlroots selection flags are used. [Hyprland entry point](https://github.com/hyprwm/Hyprland/blob/v0.56.2/src/main.cpp) · [Compositor](https://github.com/hyprwm/Hyprland/blob/v0.56.2/src/Compositor.cpp) · [Aquamarine allocator path](https://github.com/hyprwm/aquamarine/blob/v0.15.1/src/backend/Backend.cpp) · [Headless backend](https://github.com/hyprwm/aquamarine/blob/v0.15.1/src/backend/Headless.cpp)

## Exact upstream references

| Reference | Implementation and transferable pattern |
| --- | --- |
| [Hannah Montana Linux](https://github.com/timsonner/hannah-montana-linux) | Debian container with xrdp/xorgxrdp and Plasma X11. Startup clears inherited bus state, creates a private-mode runtime and uses `dbus-run-session` when present. The watchdog tracks shell liveness and reconnect hook attempts shell recovery. Transfer explicit readiness and session health checks. Track processes by owned handles. [Startup script](https://github.com/timsonner/hannah-montana-linux/blob/main/startwm.sh) · [Reconnect script](https://github.com/timsonner/hannah-montana-linux/blob/main/reconnectwm.sh) |
| [Azure Linux RDP](https://github.com/timsonner/azurelinux-rdp) | Container overlays Fedora desktop packages, starts xrdp/xorgxrdp and XFCE/X11, and disables XFCE compositing. Entrypoint manages the container system bus and reaps children. Reconnect hook checks XFCE process presence and can restart it. Transfer scoped supervision, reaping and stale-session detection. [Entrypoint](https://github.com/timsonner/azurelinux-rdp/blob/master/docker-entrypoint.sh) · [Reconnect script](https://github.com/timsonner/azurelinux-rdp/blob/master/reconnectwm.sh) |
| [Arch XFCE on wslc](https://gist.github.com/timsonner/1b4a09f92d94e24def5d82fe29b7c5db) | The recipe installs Xorg/xorgxrdp and starts XFCE with a session bus when available. It starts xrdp manually or through an optional container entrypoint. Transfer explicit environment initialization and separate container/session lifetimes. |
| [Arch XFCE on Podman](https://gist.github.com/timsonner/e96506ff5ecf2aba9f02e8253f3f109a) | The start script clears inherited bus and runtime state and launches XFCE/X11 via xrdp, with an optional persistent home mount. Teardown can discard the container. Transfer disposable roots and explicit ownership of persistent state in future reconnect work. |

All four are X11/xrdp recipes. Their ports, account defaults and process-name cleanup are outside this lab design. Reconnect hooks that relaunch a shell demonstrate recovery, with session continuity still to be tested. No referenced scripts or images were executed. The MIT harness and fixture are original. The review incorporates no AGPL or other upstream implementation code.

## Runbook for an authorized disposable VM

Use an Arch/Omarchy guest with the exact package pair above. Provision Python 3, Bubblewrap with `--disable-userns` and `--seccomp`, libseccomp 2, GCC/binutils, Wayland client development headers and library, `wayland-scanner`, xdg-shell XML, grim and the matching Mesa/GLVND userspace. Use an unprivileged synthetic account. Allocate a bounded guest, for example 2 vCPUs and 4 GiB RAM, with a quota or size limit for scratch storage. Supply ordinary packaged `/usr` with no site-specific mounts or secrets. Use a VM with no production account, host home share, session socket, or live directory connectivity. For GPU mode separately authorize an Intel render node exposed in the guest as accessible character device `226:128`. The worker mount list admits that single render node.

```sh
pacman -Q hyprland aquamarine mesa bubblewrap libseccomp gcc wayland wayland-protocols grim
umask 077
python -I tools/headless-qualification.py --authorized-lab preflight > preflight.log 2>&1
preflight_status=$?
cat preflight.log
printf 'preflight exit %s\n' "$preflight_status"
```

Proceed only on exit 0 and an `isolation PASS` record. If the boundary is rejected, stop. In the same VM run the device-free variant. If preflight passed and GPU access was separately authorized, run the render-node variant as its own invocation even if software startup reports an allocator failure.

```sh
python -I tools/headless-qualification.py --authorized-lab software > software.log 2>&1
software_status=$?
cat software.log
printf 'software exit %s\n' "$software_status"

python -I tools/headless-qualification.py --authorized-lab gpu > gpu.log 2>&1
gpu_status=$?
cat gpu.log
printf 'gpu exit %s\n' "$gpu_status"
```

Each invocation independently validates its boundary before touching the compositor. It compares user, mount, PID, network, IPC and UTS namespaces, checks privileges, read-only binary resources, forbidden paths, devices and owned runtime directories. The worker starts with a cleared environment and unusable D-Bus addresses. Its seccomp filter denies IPv4, IPv6 and packet socket creation and io_uring setup. Network checks verify loopback-only and absence of Internet sockets in proc tables. The harness uses a 10-second preflight deadline, 55-second qualification deadline, per-process CPU/address-space/file-size/FD limits, and disables core files and Hyprland crash reporting. Guest limits provide aggregate bounds. Bubblewrap's private PID lifetime contains descendants. The worker reaps the processes it created and the outer launcher removes its private scratch tree.

The harness validates its fixed configuration with Hyprland, passes a private Unix listener by FD, checks private hyprctl IPC, creates `OE-LAB` at 320×240, and samples compositor-only idle CPU and RSS over one second. The synthetic client commits a fullscreen shared-memory surface and waits for a frame callback. Grim captures the named output into PPM. The harness records a SHA-256 digest and checks red, green, blue and white quadrant interiors (per-channel tolerance 8). Driver attribution comes from the compositor's GL renderer string and, for GPU mode, an open render node. It checks compositor exit status and socket closure before reporting overall success. Captures and full compositor logs are transient. The JSON lines retain the digest and stage evidence, with a bounded compositor log tail on failure. Harness exit 1 indicates an attempted qualification failure or deadline, and exit 2 indicates a blocked prerequisite or unverified sandbox.

GPU results apply to the render-node-only profile, which omits sysfs, udev, logind and KMS devices. If allocation fails, record the first backend and allocator errors along with the exact packages. Those errors can distinguish an unsupported bootstrap path under this profile from a later EGL or screencopy failure.

## Integration after rendering passes

| Area | Next concrete checkpoint |
| --- | --- |
| hypr-rdp capture and input | With v0.1.9 and a validated lab compositor, run a local capture/input fixture against the private Wayland socket and compare the known frame and synthetic input receipt before adding transport. |
| Waydesk | Run its pinned per-account lifecycle and reconnect as an independent comparison in an isolated lab. Keep AGPL code outside this MIT tree. |
| Independent per-user sessions | Repeat the rendering fixture under two synthetic UIDs with distinct sockets and homes. Prove that either session can exit without influencing the other. |
| IronRDP | Use the dependency revision pinned by hypr-rdp and exercise frame ingestion and input dispatch with an in-process fixture before a transport test. |
| CredSSP/NLA | Verify the pinned IronRDP/sspi-rs Linux server acceptor contract and test negotiation, TLS binding and required NLA in a future isolated fixture. |
| Active Directory | After acceptor evidence, test canonical principal mapping and deny policy against a synthetic realm with test-only service identity. |
| PAM and SSSD | Verify the remote-interactive account policy and balanced PAM session open/close under synthetic allow/deny and failure cases. |
| Reconnect | Reauthorize the same synthetic principal, resolve the broker-owned session handle and prove compositor continuity across disconnect. |
| RDPDR client drives | Confirm server/client channel coverage in pinned revisions. Then test opt-in drive mapping, path confinement and denial with a synthetic share. |
| Audio and clipboard | Give two lab sessions separate PipeWire and clipboard endpoints, exercise a known signal and payload, and check cross-session denial. |
| GPU acceleration | Repeat the render-only mode and compare idle CPU/RSS with software when both variants pass. Qualify encoding separately from compositing. |

The integration checkpoints use the pins and capability limits already reviewed in [Phase 18A](PHASE_18A_RDP_UPSTREAM_REVIEW.md), its [feasibility matrix](PHASE_18A_RDP_FEASIBILITY_MATRIX.md), and the [CredSSP design](PHASE_18A_CREDSSP_AD_ARCHITECTURE.md). The [Phase 18B baseline](PHASE_18B_HEADLESS_HYPRLAND_REPORT.md), [privacy review](SECURITY_PRIVACY_REVIEW.md) and [prior test report](TEST_REPORT.md) provide the earlier workstation results. No RDP listener or authentication implementation was introduced.

## Regression and changed files

```sh
env -u TMPDIR -u TMP -u TEMP PYTHONDONTWRITEBYTECODE=1 python -m unittest discover -s tests -q
lab_compile=$(mktemp -d /tmp/oe-headless-build.XXXXXXXX)
xml=/usr/share/wayland-protocols/stable/xdg-shell/xdg-shell.xml
wayland-scanner client-header "$xml" "$lab_compile/xdg-shell-client.h"
wayland-scanner private-code "$xml" "$lab_compile/xdg-shell.c"
cc -Wall -Wextra -Werror -I "$lab_compile" -o "$lab_compile/surface" tools/headless-surface.c "$lab_compile/xdg-shell.c" -lwayland-client
rm -r -- "$lab_compile"
git diff --check
sha256sum -c --quiet SOURCE-SHA256SUMS
lab_export=$(mktemp -d /tmp/oe-headless-export.XXXXXXXX)
PYTHONDONTWRITEBYTECODE=1 python tools/export-phase15.py "$lab_export"
(cd "$lab_export/omarchy-enterprise" && sha256sum -c --quiet SOURCE-SHA256SUMS)
rm -r -- "$lab_export"
```

The regression suite used its normal disposable fixtures. The earlier workspace-only TMPDIR mismatch did not require any changes to directory safety checks. The ephemeral export contained 168 allowlisted paths plus the source manifest. Archive paths and bytes matched the verified tree. Python AST parsing covered 82 sources and `bash -n` covered 11 shell sources, including the PKGBUILD. Package build and installation were outside this phase.

- `tools/headless-qualification.py` — opt-in preflight, qualification and lifecycle control.
- `tools/headless-surface.c` — fullscreen Wayland shared-memory fixture.
- `tests/test_headless_qualification.py` — focused offline regression coverage.
- `docs/development/PHASE_18B1_HEADLESS_QUALIFICATION.md` — evidence, runbook and integration gate.
- `packaging/phase15-source.txt` and `SOURCE-SHA256SUMS` — reviewed source list and checksums.

**Next action:** Run the harness preflight in an explicitly authorized disposable VM with Hyprland `0.56.2-4` and Aquamarine `0.15.1-1`.
