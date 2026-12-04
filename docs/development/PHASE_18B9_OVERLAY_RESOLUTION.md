# Phase 18B.9 — Deterministic Lua headless profile

| Field | Status |
| --- | --- |
| `OVERLAY_ROOT_CAUSE_STATUS` | `CONFIRMED_PREVIOUS_FRAME` — The synthetic image showed both startup warnings and a software cursor over otherwise correctly rendered RGBW quadrants. The run reported 13,483 mismatches across 68,096 checked pixels. |
| `LUA_PROFILE_STATUS` | `PASS_OFFLINE` — The harness writes the fixed `hyprland.lua` profile in its scratch directory. Verification and direct launch pass the same file to Hyprland. |
| `WATCHDOG_WARNING_STATUS` | `FIX_SOURCE_VERIFIED` — `misc.disable_watchdog_warning = true` skips the missing-watchdog overlay in the fixture. The direct-launch diagnostic warning remains in the compositor log. |
| `SYNTHETIC_CURSOR_STATUS` | `FIX_SOURCE_VERIFIED` — `cursor.invisible = true` hides the compositor cursor in the synthetic pixel fixture. Interactive RDP can use normal cursor behavior. |
| `CONFIG_VALIDATION_STATUS` | `PASS_OFFLINE` — Installed Hyprland 0.56.2 loaded the generated Lua file and its `--verify-config` check exited successfully. |
| `REGRESSION_TEST_STATUS` | `PASS` — 210 existing tests and 5 focused tests. |
| `SOURCE_INTEGRITY_STATUS` | `PASS` — The checkout and allowlisted source export passed checksum verification. The compact Aquamarine library passed its existing checksum check. |
| `LIVE_FRAME_STATUS` | `PENDING_OPERATOR_RUN` — The previous run passed startup, private allocator and hardware renderer checks, virtual output, fullscreen geometry, capture, network isolation and cleanup. The revised profile still needs a live frame with zero mismatches. |
| `NEXT_OPERATOR_COMMAND` | Run the direct SSH command below on the authorized lab host. |

Hyprland 0.56.2 displays the legacy-config warning when the active configuration manager is legacy. It also displays a warning if no watchdog file descriptor is present and the dedicated warning setting is off. Both overlays last 15 seconds. Loading the Lua profile removes the legacy trigger. The dedicated watchdog setting affects the overlay only, and the harness still launches Hyprland directly with its existing Wayland socket handoff. [Startup overlay checks](https://github.com/hyprwm/Hyprland/blob/v0.56.2/src/Compositor.cpp#L806-L830), [warning text](https://github.com/hyprwm/Hyprland/blob/v0.56.2/src/i18n/Engine.cpp), [direct-launch logging](https://github.com/hyprwm/Hyprland/blob/v0.56.2/src/main.cpp#L264-L265).

The fixed Lua profile preserves OE-LAB at 320×240@60, origin 0,0, scale 1 and transform 0. It preserves the prior Xwayland, gap, border, opacity, decoration, animation, color-management and startup display settings, along with both log sinks. The existing isolation, capture and diagnostics paths still apply. Other compositor warnings and errors can still appear and fail pixel validation if they change checked pixels. [Hyprland option definitions](https://github.com/hyprwm/Hyprland/blob/v0.56.2/src/config/values/ConfigValues.cpp), [cursor rendering](https://github.com/hyprwm/Hyprland/blob/v0.56.2/src/render/Renderer.cpp#L2643-L2681).

The validator reads the original capture and requires zero mismatches across 68,096 pixels. The four-pixel margin and per-channel tolerance of 8 still apply. The expected quadrants are red and green above blue and white.

## Operator rerun

Set `OE_LAB_SSH` and `OE_LAB_CHECKOUT` locally to the authorized SSH target and its checkout. Set `OE_LAB_LIBRARY_CHECKSUM` to the remote Phase 18B.7 `PRIVATE_LIBRARY.sha256` and `OE_LAB_PRIVATE_LIBRARY` to the remote compact `libaquamarine.so.0.15.1` named by that checksum. Run this command from Bash. The retained synthetic capture and run output are for local inspection.

```bash
ssh "${OE_LAB_SSH:?}" "bash -s -- $(printf '%q ' "${OE_LAB_CHECKOUT:?}" "${OE_LAB_LIBRARY_CHECKSUM:?}" "${OE_LAB_PRIVATE_LIBRARY:?}")" <<'REMOTE'
set -eu
umask 077
cd -- "$1"
sha256sum -c --quiet SOURCE-SHA256SUMS
git diff --check
sha256sum -c --quiet "$2"
result_dir=$(mktemp -d)
status=0
/usr/bin/python -I tools/headless-qualification.py --authorized-lab patched-frame \
    --gpu-discovery --private-aquamarine "$3" \
    --retain-synthetic-capture "$result_dir/OE-LAB.ppm" || status=$?
printf 'PATCHED_FRAME_EXIT_CODE=%s\nSYNTHETIC_CAPTURE_DESTINATION=%s\n' \
    "$status" "$result_dir/OE-LAB.ppm"
exit "$status"
REMOTE
```

A passing rerun reports `frame_diagnostics` with `samples_checked=68096` and `mismatch_count=0`, a passing renderer and network check, successful compositor and scratch cleanup, and exit code 0.
