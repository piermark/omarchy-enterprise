# 18C.4 checkpoint 03 · Keyboard and mouse

The desktop RDP binder owns one input channel. Its target is an inherited connected descriptor for the new `/lab/runtime/wayland-oe-lab` socket. The bridge verifies one seat, one named output, the fixed geometry, scale, transform and supported virtual input globals before signaling readiness. The inherited channel cannot be reclaimed by another connection. Synthetic qualification retains its original input sink.

The adapter uses the pinned IronRDP button event's own coordinates before applying a press or release. It supports bounded absolute and relative motion, five buttons, vertical and horizontal wheel steps, and Set 1 scan codes mapped to Linux key codes. XKB tracks Shift, Control, Alt and lock state for a US keymap. Wheel fractions accumulate to one detent. Unknown scan codes and Unicode events have defined ignore behavior. The bridge exits on malformed messages, output loss or geometry changes and attempts to release every pressed key and button before destroying its devices.

The native mock endpoint probe compiled with `-Wall -Wextra -Werror` and passed. It exercised motion, clipping, buttons, both wheel axes, scan-code presses and releases, extended Control, Shift, Caps Lock synchronization, malformed records, sticky geometry invalidation and idempotent release. The Rust adapter test is wired into the pinned example suite. No automated test used a real Wayland input endpoint.

**KEYBOARD_STATUS** and **MOUSE_STATUS** are **PASS_OFFLINE** for the translator and **NOT_TESTED** through mstsc. First acceptance uses the US layout and basic keys; Unicode IME input, other layout negotiation and Windows system key capture remain outside this phase.

[Pinned IronRDP input events](https://github.com/Devolutions/IronRDP/blob/bc64e60220bf0479e91fa24e3d4e1e9521d84182/crates/ironrdp-server/src/handler.rs)
