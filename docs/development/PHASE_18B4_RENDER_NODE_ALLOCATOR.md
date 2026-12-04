# Phase 18B.4 — Headless render-node allocator

| Field | Status |
| --- | --- |
| `RENDER_NODE_OPEN_STATUS` | PENDING_SSH_WORKER. Prior live evidence established node visibility. |
| `DRM_DRIVER_STATUS` | PENDING_SSH_WORKER. The fixture requires `drmGetVersion` to report `i915`. |
| `GBM_DEVICE_STATUS` | PENDING_SSH_WORKER |
| `GBM_BUFFER_STATUS` | PENDING_SSH_WORKER |
| `DMABUF_STATUS` | PENDING_SSH_WORKER. PRIME export is required for the experimental allocator. |
| `EGL_INITIALIZATION_STATUS` | PENDING_SSH_WORKER |
| `GLES_RENDER_STATUS` | PENDING_SSH_WORKER |
| `PIXEL_VALIDATION_STATUS` | PENDING_SSH_WORKER |
| `ALLOCATOR_PATCH_STATUS` | EXPERIMENTAL. Patch applies to retrieved pinned files. Backend and headless translation units passed syntax checks against installed headers. |
| `PRIVATE_BUILD_STATUS` | BLOCKED_SOURCE_CHECKOUT. Git transport could not resolve GitHub in the sandbox. The private build script requires the verified local Git object. |
| `ABI_COMPATIBILITY_STATUS` | SONAME_MATCH_BASELINE. Packaged Hyprland needs `libaquamarine.so.14`, and the installed Aquamarine provides it. Private binary and runtime ABI checks are pending. |
| `CLEANUP_STATUS` | OFFLINE_FAILURE_PATHS_PASS. Worker resource cleanup, process reaping and scratch cleanup are pending live execution. |
| `REGRESSION_TEST_STATUS` | PASS. 191 existing and 4 focused tests. |
| `SOURCE_INTEGRITY_STATUS` | PASS. 174 manifest entries, reviewed export parity and `git diff --check`. |
| `RDP_NEXT_STEP_STATUS` | DEFERRED_PENDING_SYNTHETIC_FRAME |

## Architecture and allocator failure

Waydesk uses an independent Hyprland process per account, creates a virtual output on demand, and verifies the session through a Wayland capture path. Those lifecycle and output-management patterns apply here. Its GPU setup uses `AQ_DRM_DEVICES=/dev/dri/cardX` and `LIBSEAT_BACKEND=noop` on hardware with no display attached. This fixture uses only the authorized render node and incorporates zero Waydesk code. [Waydesk Hyprland](https://github.com/zhoorta/waydesk/blob/main/docs/HYPRLAND.md), [Waydesk Arch](https://github.com/zhoorta/waydesk/blob/main/docs/ARCH.md)

Hyprland 0.56.2 requests mandatory headless, optional DRM and fallback Wayland. Aquamarine 0.15.1 starts headless with a timer FD and returns `-1` for both DRM getters on that implementation. The allocator loop needs a backend DRM FD before it can call `reopenDRMNode` and construct GBM. This makes **no FD candidate** the source-derived explanation for the prior seat and Wayland failures followed by “no allocator available.” The message alone also permits a failed GBM allocation. The patch logs each ordinary candidate and each experimental initialization stage so a subsequent run can locate its failure. The reviewed upstream main follows the same allocator rule. `AQ_NO_KMS_REQUIREMENT` bypasses a KMS capability check after constructing a session device. The DRM attempt still opens a libseat session and selects primary DRM devices. [Hyprland compositor](https://github.com/hyprwm/Hyprland/blob/v0.56.2/src/Compositor.cpp), [Aquamarine backend](https://github.com/hyprwm/aquamarine/blob/v0.15.1/src/backend/Backend.cpp), [headless implementation](https://github.com/hyprwm/aquamarine/blob/v0.15.1/src/backend/Headless.cpp), [headless header](https://github.com/hyprwm/aquamarine/blob/v0.15.1/include/aquamarine/backend/Headless.hpp), [session](https://github.com/hyprwm/aquamarine/blob/v0.15.1/src/backend/Session.cpp), [upstream main](https://github.com/hyprwm/aquamarine/blob/main/src/backend/Backend.cpp)

## Standalone SSH qualification

Run as the development user inside the authorized direct SSH session.

```bash
cd "${OE_LAB_CHECKOUT:?Set the path to the authorized lab checkout}" && bash tools/run-render-node-qualification.sh --authorized-lab
```

The script validates the worktree manifest and diff, prints package versions, and retains the process output in the printed private log. It runs the `render-node` worker only. The worker verifies the existing Bubblewrap namespaces, seccomp network filter and isolated runtime before compiling or opening a device. Its sole DRM mount is `/dev/dri/renderD128`. Sysfs is absent. Compilation checks the GBM, EGL 1.5, GLES2 and libdrm declarations and linkage. The fixture has a 15-second execution deadline and reports `START` before each stage. Stages downstream of a fatal failure remain unexercised.

The fixture validates a non-symlink Linux DRM character device with major 226 and minor 128 before open, then checks the actual CLOEXEC descriptor and queries its driver. It creates a GBM device, allocates a 16×16 XRGB8888 rendering BO and tests PRIME export. EGL uses the explicit GBM platform and an XRGB8888 GBM window surface without scanout. It checks the Intel GL renderer and verifies all 256 RGBA pixels against a four-quadrant pattern. This qualifies standalone BO export and EGL rendering on the same GBM device. Import of that exported BO, compositor swapchain modifiers and capture need their own evidence. Success requires stage results, a balanced descriptor count after resource destruction, worker reaping, and scratch removal.

The installed libdrm 2.4.134 binary shows that `drmGetNodeTypeFromFd` calls `stat64` on `/sys/dev/char/226:128/device/drm` before classifying this FD. The fixture records that classification and treats unavailable discovery as advisory after verifying kernel device metadata. It also logs `drmGetDeviceNameFromFd2`, `drmGetRenderDeviceNameFromFd`, `drmGetDevice2` and the status of the DRM directory, device subsystem and uevent paths. Mesa debug output is scoped to the fixture process. Read the API return codes and first failed stage together before attributing a GBM or EGL failure to filesystem discovery.

## Experimental library and private build

The BSD-licensed patch is under `experiments/headless-render-node/` with the upstream license. With `AQ_EXPERIMENTAL_HEADLESS_RENDER_NODE=1` it requires a sole headless implementation and skips optional DRM and Wayland backends before seat or Wayland initialization. It opens exactly the validated render node as a fresh CLOEXEC file description, avoiding discovery-based reopen, leases, and a shared GEM handle namespace from FD duplication. RAII closes the FD on failure. On success the GBM allocator owns it and headless exposes borrowed FDs. The existing headless format list and swapchain remain in use. The patch guards the allocator's device-name lookup against a null result from libdrm. Public headers, layouts and virtual signatures are untouched. Ordinary DRM and nested selection continues through the existing reopen path. [GBM allocator source](https://github.com/hyprwm/aquamarine/blob/v0.15.1/src/allocator/GBM.cpp)

Fetch and verify the exact upstream Git objects from SSH. The local build only requires the Aquamarine checkout. The Hyprland checkout supports renderer source inspection.

```bash
(
    set -euo pipefail
    umask 077
    retrieval=$(mktemp -d /tmp/oe-render-node-upstream.XXXXXXXX)
    git clone --depth 1 --branch v0.15.1 https://github.com/hyprwm/aquamarine.git "$retrieval/aquamarine"
    test "$(git -C "$retrieval/aquamarine" rev-parse 'refs/tags/v0.15.1^{commit}')" = f31c47a1b9d300847d8fc3108ad959448103dfc1
    git clone --depth 1 --branch v0.56.2 https://github.com/hyprwm/Hyprland.git "$retrieval/Hyprland"
    test "$(git -C "$retrieval/Hyprland" rev-parse 'refs/tags/v0.56.2^{commit}')" = efb50993780079460b0cbed1363e2166a2de1d9f
    git -C "$retrieval/aquamarine" fsck --strict
    git -C "$retrieval/Hyprland" fsck --strict
    bash experiments/headless-render-node/build-private-aquamarine.sh "$retrieval/aquamarine"
)
```

The last step can run separately offline. It checks installed dependencies and release versions, archives the pinned source into a private build directory, checks and applies the patch, and installs to a fresh private prefix. It compares both SONAMEs, the packaged dynamic exports and loader resolution. The full C++ ABI remains subject to runtime testing. The script prints the resolved, regular library file as `PRIVATE_AQUAMARINE`. [Aquamarine revision](https://github.com/hyprwm/aquamarine/commit/f31c47a1b9d300847d8fc3108ad959448103dfc1), [Hyprland revision](https://github.com/hyprwm/Hyprland/commit/efb50993780079460b0cbed1363e2166a2de1d9f)

## Subsequent synthetic Wayland frame

After the operator validates the standalone isolated GBM/EGL result, run from the worktree with `PRIVATE_AQUAMARINE` set to the file printed by the private build.

```bash
sha256sum --check --quiet SOURCE-SHA256SUMS && git diff --check &&
    /usr/bin/python -I tools/headless-qualification.py --authorized-lab patched-frame \
    --private-aquamarine "${PRIVATE_AQUAMARINE:?Set to the verified private build file}"
```

This reruns the render-only prerequisite inside the same worker before any compositor invocation. The worker checks private loader selection, requests eager symbol binding, scopes opt-in and library selection to Hyprland, and checks its mapped library and allocator trace. The frame workload creates only the 320×240 `OE-LAB` output, waits for the synthetic Wayland client frame callback, captures it with `grim`, checks four quadrants, and verifies compositor exit and socket cleanup.

Hyprland 0.56.2 still tries EGL device enumeration and `drmGetDevice` and can fall back to GBM via `openRenderNode`, which uses libdrm's render name and then primary name lookup. If the fixture passes and the patched compositor fails at discovery, preserve the exact renderer error and stop at that boundary. The supplied Aquamarine patch addresses allocator initialization. EGL device selection and the compositor's DMA-BUF path remain separate validation points. [Hyprland OpenGL renderer](https://github.com/hyprwm/Hyprland/blob/v0.56.2/src/render/OpenGL.cpp)
