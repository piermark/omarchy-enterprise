# Phase 18B.5 — GPU discovery fix

| Field | Status |
| --- | --- |
| `HOST_GPU_STATUS` | `PASS_REPORTED` |
| `GPU_DISCOVERY_PROFILE_STATUS` | `PASS_OFFLINE` |
| `ISOLATED_GBM_STATUS` | `PENDING_OPERATOR_SSH` |
| `ISOLATED_EGL_STATUS` | `PENDING_OPERATOR_SSH` |
| `ISOLATED_PIXEL_STATUS` | `PENDING_OPERATOR_SSH` |
| `PRIVATE_BUILD_READINESS` | `PREPARED_PENDING_ISOLATED_PASS` |
| `REGRESSION_TEST_STATUS` | `PASS` — 195 baseline and 7 focused tests |
| `SOURCE_INTEGRITY_STATUS` | `PASS` — 175 manifest entries, source export parity and diff check |
| `NEXT_OPERATOR_COMMAND` | Run the SSH command below |

The reported SSH host run identified Intel UHD Graphics 770 (PCI `8086:4680`, `i915`) and passed GBM allocation, DMA-BUF export, EGL 1.5, hardware GLES and all 256 pixels with balanced descriptors. The earlier isolated run failed libdrm discovery and GBM allocation. Missing discovery remains the leading hypothesis. The new profile still needs live isolated qualification.

`--gpu-discovery` is available for `render-node` and `patched-frame`. It resolves the render minor from PCI function `0000:00:02.0` and validates its PCI IDs, driver, character-device metadata and canonical sysfs links. The private read-only `/sys` tree contains the render node’s `uevent` and `dev`, the PCI `uevent`, vendor, device, subsystem IDs and revision, and synthetic directory and symlink entries for those lookups. The worker verifies the exact tree and read-only mounts before the fixture starts. The sole DRM device is the selected render node. Strict mode still omits sysfs, and the profiles retain their existing namespaces, seccomp and private runtime.

Run from Bash on a machine that can reach the authorized lab host over SSH. Set `OE_LAB_SSH` to the authorized target and `OE_LAB_CHECKOUT` to the remote checkout.

```bash
ssh "$OE_LAB_SSH" "bash -s -- $(printf '%q' "$OE_LAB_CHECKOUT")" <<'REMOTE'
cd -- "$1" && bash tools/run-render-node-qualification.sh --authorized-lab --gpu-discovery
REMOTE
```

The runner prints the private log location and returns the qualification exit code. Check `gpu_discovery_view`, render-node open and identity, the i915 driver and `DRM_DISCOVERY_STATUS`. Then check `GBM_DEVICE_STATUS`, `GBM_BUFFER_STATUS`, `DMABUF_STATUS`, `EGL_INITIALIZATION_STATUS`, `GLES_CONTEXT_STATUS`, `GLES_RENDER_STATUS`, `PIXEL_VALIDATION_STATUS` with `pixels_validated=256`, and descriptor, process and scratch cleanup. A failed prerequisite can leave later stages unexercised. The isolated libdrm result should list only the render node (`available_nodes=0x4`).

After isolated qualification passes, the private build still requires Aquamarine v0.15.1 pinned to `f31c47a1b9d300847d8fc3108ad959448103dfc1`. It uses a private prefix and checks the SONAME, exported symbols and loader selection. Future `patched-frame --gpu-discovery --private-aquamarine <file>` runs the fixture before handing the validated render path to the private allocator. The experimental patch and build script remain in the worktree under the exporter's existing experiment exclusion. The private build and compositor run are pending.
