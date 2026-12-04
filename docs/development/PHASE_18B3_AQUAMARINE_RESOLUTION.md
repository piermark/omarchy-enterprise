# Phase 18B.3 — Aquamarine backend failure resolution

`development/0.6.0` · release metadata `0.5.0`

| Status field | Result | Evidence |
| --- | --- | --- |
| LIVE_EVIDENCE_STATUS | PRIOR_DIRECT_SSH_RUN_REPORTED | Preflight, software and GPU exit codes were 0, 1 and 1. Isolation passed in all three modes. Source integrity, Git diff and scratch cleanup passed. The enhanced run is pending operator execution. |
| AQUAMARINE_FAILURE_STATUS | STARTUP_ABORT_OBSERVED | Both variants validated their config and then reported SIGABRT, child exit `-6`, with `CBackend::create() failed!`. The first internal fatal error remains unconfirmed. |
| GBM_ALLOCATOR_STATUS | SOURCE_PREREQUISITE_VERIFIED_LIVE_FAILURE_UNCONFIRMED | The pinned implementation needs a backend DRM FD. The prior live result did not establish whether GBM initialization was reached. |
| ENHANCED_LOGGING_STATUS | IMPLEMENTED_OFFLINE_VERIFIED | Both Hyprland sinks and process-scoped Aquamarine tracing are configured. Collection, bounds and ownership checks passed offline. Live log contents remain pending. |
| NESTED_BACKEND_STATUS | BLOCKED_BY_DRM_DISCOVERY_BOUNDARY | Aquamarine's Wayland backend needs Linux DRM sysfs discovery, which the existing isolation profile excludes. No nested mode or live parent startup was attempted. |
| PARENT_PROTOCOL_STATUS | PINNED_REQUIREMENTS_VERIFIED | Upstream Sway 1.12 caps xdg-shell at v5. KWin and Weston are absent and their live registries are unverified. |
| PATCH_FEASIBILITY_STATUS | DESIGN_ONLY | An opt-in render-node FD path is a candidate if the first fatal error supports it. GBM and EGL compatibility still needs proof. |
| REGRESSION_TEST_STATUS | PASS | 191 tests passed, including all 186 baseline tests and five new diagnostics tests. The unchanged synthetic client compiled with `-Wall -Wextra -Werror`. |
| SOURCE_INTEGRITY_STATUS | PASS | All 170 reviewed manifest entries, the reviewed export and `git diff --check` passed. |
| SSH_RUNNER_STATUS | READY_FOR_OPERATOR | Bash syntax checked. Direct SSH execution remains pending. |
| RDP_NEXT_STEP_STATUS | BLOCKED_ON_SYNTHETIC_FRAME | The prior run rendered and captured zero frames. Require a validated Hyprland frame and clean teardown before capture/input integration. |

## Diagnostic run

Hyprland `0.56.2-4`, Aquamarine `0.15.1-1`, Mesa `1:26.2.5-1` and libdrm `2.4.134-1` are the workstation targets. The installed Hyprland binary registers the legacy keys `debug:disable_logs` and `debug:enable_stdout_logs`, and its packaged Lua stubs list the same settings. The harness uses the legacy syntax below in its private `.conf`. Each live workload verifies the complete config using the installed executable inside Bubblewrap before launching. Aquamarine's pinned logger lowers the connection's log level when trace is enabled. The harness supplies `AQ_TRACE=1` only to the compositor launch environment. [Hyprland entry point](https://github.com/hyprwm/Hyprland/blob/v0.56.2/src/main.cpp) · [Hyprland debug options](https://wiki.hypr.land/Configuring/Basics/Variables/#debug) · [Aquamarine logger](https://github.com/hyprwm/aquamarine/blob/v0.15.1/src/backend/Logger.cpp) · [Aquamarine environment](https://github.com/hyprwm/aquamarine/blob/main/docs/env.md)

```ini
debug {
    disable_logs = false
    enable_stdout_logs = true
}
```

The launcher collects the compositor's merged stdout and stderr and its private instance log after the worker exits or reaches its deadline, before scratch removal. Collection requires verified isolation, an owned mode-0700 runtime and owned private regular files. It rejects symlinks and multiply linked files. Each log scan is capped at 4 MiB and exports up to four distinct lines of 320 characters per diagnostic category and the first fatal line per source. The summary strips ANSI and control characters and redacts private paths. Raw logs remain in scratch. Empty categories mean the collector saw no matching evidence in its scan. The headless start method emits no success line in this version. The harness labels the backend candidate list as a source expectation. Startup failure records include the child exit when reaped, and the launcher records scratch cleanup separately.

Read the `diagnostic_log` records for each profile. Check the first fatal line and preceding DRM, Wayland, render-node and FD evidence before attributing the failure to GBM or EGL. An allocator-unavailable line can mean that no backend provided an FD or that allocator construction failed. The reopen failure has its own fatal message. An earlier optional backend error can be recoverable.

## Pinned backend behavior

Hyprland v0.56.2 requests mandatory headless, optional DRM and fallback Wayland. It emits the same exception when Aquamarine creation returns null or backend startup returns false. Aquamarine v0.15.1 starts candidate implementations and then tries the first surviving implementation with a nonnegative `drmFD()`. It reopens that device and passes the resulting FD to the GBM allocator. Headless supplies virtual outputs and timers and returns `-1` from both DRM FD methods. Hyprland does not request the Null backend that can bypass the allocator requirement. These are upstream source results. The prior SSH exception does not identify the internal path taken by the installed build. [Hyprland compositor](https://github.com/hyprwm/Hyprland/blob/v0.56.2/src/Compositor.cpp#L280) · [Aquamarine startup](https://github.com/hyprwm/aquamarine/blob/v0.15.1/src/backend/Backend.cpp#L112) · [Headless backend](https://github.com/hyprwm/aquamarine/blob/v0.15.1/src/backend/Headless.cpp#L105)

The pinned backend options expose no caller-supplied render-node FD for headless. `AQ_DRM_DEVICES` configures DRM backend device selection and supplies no headless allocator override. A visible render node alone is therefore insufficient with this configuration. Issue #7917 records historical seat/DRM-master failures and was closed during the issues migration. It does not establish the cause of this run. The WSL2 guide independently reports the generic allocator symptom and missing dma-buf globals on its WSLg parent. Its device and seat workarounds remain unqualified for this profile. [Backend API](https://github.com/hyprwm/aquamarine/blob/v0.15.1/include/aquamarine/backend/Backend.hpp) · [Issue #7917](https://github.com/hyprwm/Hyprland/issues/7917) · [WSL2 Wayland notes](https://github.com/clarenceb/omarchy-wsl2/blob/main/docs/12-wayland-on-wsl2.md)

## Private nested parent

Aquamarine v0.15.1 binds fixed versions of `wl_seat` **9**, `xdg_wm_base` **6**, `wl_compositor` **6**, `wl_shm` **1** and `zwp_linux_dmabuf_v1` **4**. A parent must advertise each at or above its bind version. A logical Wayland seat is required even when no physical input or seat is available. The dma-buf v4 default feedback carries a device ID. Aquamarine uses `drmGetDeviceFromDevId` to resolve it, then opens the render node when available. The Linux libdrm discovery code uses `/sys/dev/char`, and those path templates are present in the installed libdrm. The existing boundary forbids `/sys`, omits all DRM nodes in software mode and exposes only `renderD128` in GPU mode. Even a parent advertising the full registry cannot supply a usable renderer through this pinned discovery path within that boundary. [Aquamarine Wayland registry and feedback](https://github.com/hyprwm/aquamarine/blob/v0.15.1/src/backend/Wayland.cpp#L110) · [libdrm Linux discovery](https://cgit.freedesktop.org/drm/libdrm/tree/xf86drm.c)

| Candidate | Read-only evaluation |
| --- | --- |
| Sway headless | Installed Sway `1:1.12-4` with wlroots `0.20.2-1`. Upstream 1.12 uses `wl_compositor` v6 and `xdg_wm_base` v5. It advertises dma-buf v5 only with a DRM-backed renderer that exposes dma-buf formats. The xdg-shell cap disqualifies upstream 1.12 regardless of renderer choice. [Sway 1.12 server](https://github.com/swaywm/sway/blob/1.12/sway/server.c#L75) |
| KWin virtual | `kwin_wayland` and package `kwin` are absent. The virtual backend is a plausible candidate in a separate test environment where DRM discovery is available. The agent-workspace recipe reports KWin 6.6 with Hyprland 0.53 and a private nested bootstrap. Its version pair and isolation differ. [KWin backend](https://github.com/KDE/kwin/blob/master/src/backends/virtual/virtual_backend.cpp) · [Agent workspace guide](https://safaia.net/agent-sh/agent-workspace-linux/blob/main/docs/hyprland.md) |
| Weston headless | `weston` is absent. Weston supports a headless backend and selectable renderers. Verify the exact build and renderer through the registry and feedback. Nightdrive reports protocol limits for Weston 15 and Sway 1.11 with its older Aquamarine pair. The Nightdrive page was available through its indexed excerpt only. [Weston manual](https://wayland.pages.freedesktop.org/weston/toc/running-weston.html) · [Nightdrive sandbox](https://nightdrive.sh/docs/sandbox/) |

The earlier Tim Sonner review supplies bounded readiness, private runtime and process ownership patterns from its isolated X11 sessions. Those patterns remain applicable to parent/child supervision. No third-party implementation was copied into the MIT tree. [Phase 18B.1 reference review](PHASE_18B1_HEADLESS_QUALIFICATION.md#exact-upstream-references)

The runner requires Bash, Python, Git, coreutils, Bubblewrap, libseccomp, Hyprland/hyprctl, Mesa/libdrm, GCC/binutils, Wayland/xdg-shell protocol tools and grim. tmux is available for the SSH session. For a future approved parent experiment, `wayland-utils` is installed. KWin and Weston are optional dependencies with no reason to install them for the current profile. These optional commands inventory the candidates and describe a registry probe to use **inside a verified isolated worker** after provisioning its own parent socket in a suitable test environment.

```sh
pacman -Q kwin weston sway wlroots0.20 wayland-utils
command -v kwin_wayland weston sway wayland-info
env -i PATH=/usr/bin LANG=C XDG_RUNTIME_DIR=/lab/runtime WAYLAND_DISPLAY=wayland-oe-parent \
    timeout 5s wayland-info
```

Any future nested implementation must use an explicit virtual/headless backend, a lab-only home and Unix socket, a logical seat, and no host D-Bus, physical input, KMS or network listener. It must gate the child on registry versions and compatible dma-buf feedback. Keep the parent alive through the child's teardown, reap both under deadlines and verify socket closure after either failure. Aquamarine creates a nested output on start, so the existing zero-output precondition needs a nested-specific readiness path. Qualify by creating `OE-LAB` on Hyprland and running the existing fullscreen synthetic client and grim against the **child** socket. A parent frame or successful registry probe does not meet that gate.

## Patch feasibility

If the live failure confirms a missing DRM FD and an upstream-supported path cannot satisfy isolation, discuss an explicit, opt-in render-node FD on the headless backend. The smallest coherent Aquamarine change would configure FD ownership in `CHeadlessBackend` in `Headless.hpp` and `Headless.cpp`, expose it through both DRM FD accessors, and let `CBackend::start` use it when no ordinary implementation supplies an FD. A caller interface would be needed for Hyprland to select it. Preserve the existing DRM and nested preference and use a separate CLOEXEC FD for the GBM allocator. Validate character device identity and render-node type. Avoid implicit device scanning, primary-node fallback or DRM master acquisition. [Headless API](https://github.com/hyprwm/aquamarine/blob/v0.15.1/include/aquamarine/backend/Headless.hpp) · [Backend FD selection](https://github.com/hyprwm/aquamarine/blob/v0.15.1/src/backend/Backend.cpp#L148)

Prove that PRIME export, GBM device creation, buffer allocation and EGL import work on the authorized Intel render node with the same filesystem restrictions. Audit libdrm name lookup during reopen and GBM construction, including missing names. Use RAII to close the backend FD and separately define allocator ownership on success and on early PRIME/GBM failure. Destroy buffers, imports and EGL/GBM state before closing their device FDs. Check invalid or unauthorized devices, repeated failures, FD leak counts, the synthetic frame and clean teardown, concurrent sessions under two authorized synthetic UIDs, and unchanged normal DRM and nested startup. Respect existing per-user GPU permissions and account for shared GPU contention. A render-node path would address the GPU profile. Device-free rendering would still need an allocator and rendering path with different capabilities. [GBM allocator and teardown](https://github.com/hyprwm/aquamarine/blob/v0.15.1/src/allocator/GBM.cpp#L281)

## Operator handoff

From this worktree in a direct SSH login, run the verified source through the dedicated tmux session.

```sh
tmux -L oe-phase18b3 -f /dev/null new-session -s qualification 'bash tools/run-headless-qualification.sh --authorized-lab'
```

The runner prints its private result directory and a `tail -f` command. It verifies source and diff integrity, stops on failed isolation or unverifiable scratch cleanup, and runs GPU after an isolated software startup failure. The independent exit codes and cleanup records are retained in `run.log` and per-mode logs. `NESTED_EXIT_CODE=SKIPPED` records the DRM discovery blocker. Use those summaries to establish the first fatal error in each workload before selecting a follow-up.
