// SPDX-License-Identifier: MIT
#define _GNU_SOURCE
#include <errno.h>
#include <limits.h>
#include <linux/input-event-codes.h>
#include <poll.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>
#include <wayland-client.h>
#include <xkbcommon/xkbcommon.h>
#include <xkbcommon/xkbcommon-names.h>

#include "virtual-keyboard-unstable-v1.h"
#include "wlr-virtual-pointer-unstable-v1.h"
#include "../../tools/oe-lab-frame.h"

enum { RECORD_SIZE = 9, WHEEL_UNIT = 120 };
static const uint32_t buttons[] = { BTN_LEFT, BTN_RIGHT, BTN_MIDDLE, BTN_SIDE, BTN_EXTRA };
enum { BUTTON_COUNT = sizeof(buttons) / sizeof(*buttons) };

struct endpoint {
    void *data;
    void (*position)(void *, int32_t, int32_t);
    void (*button)(void *, uint32_t, bool);
    void (*scroll)(void *, unsigned, int);
    void (*key)(void *, uint32_t, bool);
    void (*modifiers)(void *, struct xkb_state *);
};

struct input {
    struct endpoint endpoint;
    struct xkb_state *xkb;
    struct lab_size size;
    int32_t x, y;
    int wheel[2];
    bool keys[KEY_MAX + 1], pressed[BUTTON_COUNT];
};

static uint32_t scancode(int32_t code, bool extended)
{
    if (!extended)
        return (code > 0 && code <= 83) || (code >= 86 && code <= 88) ? (uint32_t)code : 0;
    switch (code) {
        case 0x1c: return KEY_KPENTER;
        case 0x1d: return KEY_RIGHTCTRL;
        case 0x35: return KEY_KPSLASH;
        case 0x37: return KEY_SYSRQ;
        case 0x38: return KEY_RIGHTALT;
        case 0x47: return KEY_HOME;
        case 0x48: return KEY_UP;
        case 0x49: return KEY_PAGEUP;
        case 0x4b: return KEY_LEFT;
        case 0x4d: return KEY_RIGHT;
        case 0x4f: return KEY_END;
        case 0x50: return KEY_DOWN;
        case 0x51: return KEY_PAGEDOWN;
        case 0x52: return KEY_INSERT;
        case 0x53: return KEY_DELETE;
        case 0x5b: return KEY_LEFTMETA;
        case 0x5c: return KEY_RIGHTMETA;
        case 0x5d: return KEY_COMPOSE;
        default: return 0;
    }
}

static void key_state(struct input *input, uint32_t evdev, bool pressed)
{
    if (!evdev || input->keys[evdev] == pressed)
        return;
    input->keys[evdev] = pressed;
    xkb_state_update_key(input->xkb, evdev + 8, pressed ? XKB_KEY_DOWN : XKB_KEY_UP);
    input->endpoint.key(input->endpoint.data, evdev, pressed);
    input->endpoint.modifiers(input->endpoint.data, input->xkb);
}

static void button_state(struct input *input, unsigned button, bool pressed)
{
    if (input->pressed[button] == pressed)
        return;
    input->pressed[button] = pressed;
    input->endpoint.button(input->endpoint.data, buttons[button], pressed);
}

static void release_all(struct input *input)
{
    for (uint32_t key = 1; key <= KEY_MAX; ++key)
        if (input->keys[key])
            key_state(input, key, false);
    for (unsigned button = 0; button < BUTTON_COUNT; ++button)
        if (input->pressed[button])
            button_state(input, button, false);
}

static int32_t clamp(int64_t value, int32_t low, int32_t high)
{
    return value < low ? low : (value > high ? high : (int32_t)value);
}

static void scroll_steps(struct input *input, unsigned axis, int32_t delta)
{
    input->wheel[axis] += clamp(delta, -10 * WHEEL_UNIT, 10 * WHEEL_UNIT);
    const int steps = input->wheel[axis] / WHEEL_UNIT;
    input->wheel[axis] %= WHEEL_UNIT;
    if (steps)
        input->endpoint.scroll(input->endpoint.data, axis, steps);
}

static void locks(struct input *input, int32_t flags)
{
    static const char *names[] = { "ScrollLock", XKB_MOD_NAME_NUM, XKB_MOD_NAME_CAPS };
    xkb_mod_mask_t locked = 0;
    for (unsigned i = 0; i < sizeof(names) / sizeof(*names); ++i) {
        const xkb_mod_index_t index = xkb_keymap_mod_get_index(xkb_state_get_keymap(input->xkb), names[i]);
        if ((flags & (1 << i)) && index < sizeof(locked) * CHAR_BIT)
            locked |= (xkb_mod_mask_t)1 << index;
    }
    xkb_state_update_mask(input->xkb, xkb_state_serialize_mods(input->xkb, XKB_STATE_MODS_DEPRESSED),
                         xkb_state_serialize_mods(input->xkb, XKB_STATE_MODS_LATCHED), locked, 0, 0, 0);
    input->endpoint.modifiers(input->endpoint.data, input->xkb);
}

static bool dispatch_input(struct input *input, unsigned char kind, int32_t a, int32_t b)
{
    switch (kind) {
        case 'M':
        case 'R':
            input->x = clamp((int64_t)a + (kind == 'R' ? input->x : 0), 0, input->size.width - 1);
            input->y = clamp((int64_t)b + (kind == 'R' ? input->y : 0), 0, input->size.height - 1);
            input->endpoint.position(input->endpoint.data, input->x, input->y);
            return true;
        case 'B':
            if (a < 0 || a >= BUTTON_COUNT || b < 0 || b > 1)
                return false;
            button_state(input, a, b != 0);
            return true;
        case 'S':
            scroll_steps(input, WL_POINTER_AXIS_HORIZONTAL_SCROLL, a);
            scroll_steps(input, WL_POINTER_AXIS_VERTICAL_SCROLL, -clamp(b, -1200, 1200));
            return true;
        case 'K':
            if (a < 0 || a > UINT8_MAX || b < 0 || b > 3)
                return false;
            key_state(input, scancode(a, b & 2), b & 1);
            return true;
        case 'L':
            if (a < 0 || a > 7 || b != 0)
                return false;
            locks(input, a);
            return true;
        default:
            return false;
    }
}

static int32_t decode(const unsigned char *bytes)
{
    const uint32_t encoded = (uint32_t)bytes[0] | (uint32_t)bytes[1] << 8 |
                             (uint32_t)bytes[2] << 16 | (uint32_t)bytes[3] << 24;
    return (int32_t)encoded;
}

struct wayland {
    struct wl_display *display;
    struct wl_registry *registry;
    struct wl_seat *seat;
    struct wl_output *output;
    struct zwlr_virtual_pointer_manager_v1 *pointer_manager;
    struct zwp_virtual_keyboard_manager_v1 *keyboard_manager;
    struct zwlr_virtual_pointer_v1 *pointer;
    struct zwp_virtual_keyboard_v1 *keyboard;
    struct lab_size size;
    uint32_t globals[4];
    bool named, mode, invalid;
};

static void geometry(void *data, struct wl_output *output, int32_t x, int32_t y,
                     int32_t width, int32_t height, int32_t subpixel, const char *make,
                     const char *model, int32_t transform)
{
    (void)output; (void)width; (void)height; (void)subpixel; (void)make; (void)model;
    ((struct wayland *)data)->invalid |= x || y || transform != WL_OUTPUT_TRANSFORM_NORMAL;
}

static void mode(void *data, struct wl_output *output, uint32_t flags, int32_t w, int32_t h, int32_t rate)
{
    (void)output; (void)rate;
    struct wayland *wayland = data;
    if (flags & WL_OUTPUT_MODE_CURRENT) {
        wayland->mode = w == (int32_t)wayland->size.width && h == (int32_t)wayland->size.height;
        wayland->invalid |= !wayland->mode;
    }
}

static void done(void *data, struct wl_output *output)
{
    (void)data; (void)output;
}

static void scale(void *data, struct wl_output *output, int32_t factor)
{
    (void)output;
    ((struct wayland *)data)->invalid |= factor != 1;
}

static void name(void *data, struct wl_output *output, const char *value)
{
    (void)output;
    struct wayland *wayland = data;
    wayland->named = !strcmp(value, "OE-LAB");
    wayland->invalid |= !wayland->named;
}

static void description(void *data, struct wl_output *output, const char *value)
{
    (void)data; (void)output; (void)value;
}

static const struct wl_output_listener output_events = {
    .geometry = geometry, .mode = mode, .done = done, .scale = scale,
    .name = name, .description = description,
};

static void seat_capabilities(void *data, struct wl_seat *seat, uint32_t capabilities)
{
    (void)data; (void)seat; (void)capabilities;
}

static const struct wl_seat_listener seat_events = { .capabilities = seat_capabilities };

static void global(void *data, struct wl_registry *registry, uint32_t id, const char *type, uint32_t version)
{
    struct wayland *wayland = data;
    if (!strcmp(type, wl_seat_interface.name)) {
        if (wayland->globals[0]) { wayland->invalid = true; return; }
        wayland->globals[0] = id;
        wayland->seat = wl_registry_bind(registry, id, &wl_seat_interface, 1);
        if (wayland->seat)
            wl_seat_add_listener(wayland->seat, &seat_events, wayland);
    } else if (!strcmp(type, wl_output_interface.name)) {
        if (wayland->globals[1] || version < 4) { wayland->invalid = true; return; }
        wayland->globals[1] = id;
        wayland->output = wl_registry_bind(registry, id, &wl_output_interface, 4);
        if (wayland->output)
            wl_output_add_listener(wayland->output, &output_events, wayland);
    } else if (!strcmp(type, zwlr_virtual_pointer_manager_v1_interface.name) && version >= 2) {
        if (wayland->globals[2]) { wayland->invalid = true; return; }
        wayland->globals[2] = id;
        wayland->pointer_manager = wl_registry_bind(registry, id, &zwlr_virtual_pointer_manager_v1_interface, 2);
    } else if (!strcmp(type, zwp_virtual_keyboard_manager_v1_interface.name)) {
        if (wayland->globals[3]) { wayland->invalid = true; return; }
        wayland->globals[3] = id;
        wayland->keyboard_manager = wl_registry_bind(registry, id, &zwp_virtual_keyboard_manager_v1_interface, 1);
    }
}

static void removed(void *data, struct wl_registry *registry, uint32_t id)
{
    (void)registry;
    struct wayland *wayland = data;
    for (unsigned i = 0; i < sizeof(wayland->globals) / sizeof(*wayland->globals); ++i)
        wayland->invalid |= wayland->globals[i] == id;
}

static const struct wl_registry_listener registry_events = { .global = global, .global_remove = removed };

static uint32_t milliseconds(void)
{
    struct timespec time;
    if (clock_gettime(CLOCK_MONOTONIC, &time) != 0)
        return 0;
    return (uint32_t)((uint64_t)time.tv_sec * 1000 + (uint64_t)time.tv_nsec / 1000000);
}

static void position(void *data, int32_t x, int32_t y)
{
    struct wayland *wayland = data;
    zwlr_virtual_pointer_v1_motion_absolute(wayland->pointer, milliseconds(), x, y,
                                          wayland->size.width, wayland->size.height);
    zwlr_virtual_pointer_v1_frame(wayland->pointer);
}

static void button(void *data, uint32_t code, bool pressed)
{
    struct wayland *wayland = data;
    zwlr_virtual_pointer_v1_button(wayland->pointer, milliseconds(), code,
        pressed ? WL_POINTER_BUTTON_STATE_PRESSED : WL_POINTER_BUTTON_STATE_RELEASED);
    zwlr_virtual_pointer_v1_frame(wayland->pointer);
}

static void scroll(void *data, unsigned axis, int steps)
{
    struct wayland *wayland = data;
    zwlr_virtual_pointer_v1_axis_source(wayland->pointer, WL_POINTER_AXIS_SOURCE_WHEEL);
    zwlr_virtual_pointer_v1_axis_discrete(wayland->pointer, milliseconds(), axis, wl_fixed_from_int(15 * steps), steps);
    zwlr_virtual_pointer_v1_frame(wayland->pointer);
}

static void key(void *data, uint32_t code, bool pressed)
{
    struct wayland *wayland = data;
    zwp_virtual_keyboard_v1_key(wayland->keyboard, milliseconds(), code,
        pressed ? WL_KEYBOARD_KEY_STATE_PRESSED : WL_KEYBOARD_KEY_STATE_RELEASED);
}

static void modifiers(void *data, struct xkb_state *state)
{
    struct wayland *wayland = data;
    zwp_virtual_keyboard_v1_modifiers(wayland->keyboard,
        xkb_state_serialize_mods(state, XKB_STATE_MODS_DEPRESSED),
        xkb_state_serialize_mods(state, XKB_STATE_MODS_LATCHED),
        xkb_state_serialize_mods(state, XKB_STATE_MODS_LOCKED),
        xkb_state_serialize_layout(state, XKB_STATE_LAYOUT_EFFECTIVE));
}

static bool bind_devices(struct wayland *wayland, struct xkb_keymap *keymap)
{
    wayland->registry = wl_display_get_registry(wayland->display);
    if (!wayland->registry)
        return false;
    wl_registry_add_listener(wayland->registry, &registry_events, wayland);
    if (wl_display_roundtrip(wayland->display) < 0 || wl_display_roundtrip(wayland->display) < 0 ||
        wayland->invalid || !wayland->mode || !wayland->named || !wayland->seat ||
        !wayland->pointer_manager || !wayland->keyboard_manager)
        return false;
    wayland->pointer = zwlr_virtual_pointer_manager_v1_create_virtual_pointer_with_output(
        wayland->pointer_manager, wayland->seat, wayland->output);
    wayland->keyboard = zwp_virtual_keyboard_manager_v1_create_virtual_keyboard(
        wayland->keyboard_manager, wayland->seat);

    char *map = xkb_keymap_get_as_string(keymap, XKB_KEYMAP_FORMAT_TEXT_V1);
    int fd = memfd_create("oe-lab-keymap", MFD_CLOEXEC);
    bool ok = false;
    if (wayland->pointer && wayland->keyboard && map && fd >= 0) {
        const size_t size = strlen(map) + 1;
        if (size <= UINT32_MAX && write(fd, map, size) == (ssize_t)size) {
            zwp_virtual_keyboard_v1_keymap(wayland->keyboard, WL_KEYBOARD_KEYMAP_FORMAT_XKB_V1, fd, size);
            ok = wl_display_roundtrip(wayland->display) >= 0 && !wayland->invalid;
        }
    }
    if (fd >= 0)
        close(fd);
    free(map);
    return ok;
}

static bool serve_input(struct wayland *wayland, struct input *input, int fd)
{
    unsigned char record[RECORD_SIZE];
    size_t used = 0;
    while (!wayland->invalid) {
        const int sent = wl_display_flush(wayland->display);
        if (sent < 0 && errno != EAGAIN)
            return false;
        struct pollfd pending[] = {
            { .fd = wl_display_get_fd(wayland->display), .events = POLLIN | (sent < 0 ? POLLOUT : 0) },
            { .fd = fd, .events = sent < 0 ? 0 : POLLIN },
        };
        if (poll(pending, 2, 1000) < 0) {
            if (errno == EINTR)
                continue;
            return false;
        }
        if (pending[0].revents & (POLLERR | POLLHUP | POLLNVAL))
            return false;
        if ((pending[0].revents & POLLIN) && wl_display_dispatch(wayland->display) < 0)
            return false;
        if (wayland->invalid || (pending[1].revents & (POLLERR | POLLNVAL)))
            return false;
        if (pending[1].revents & (POLLIN | POLLHUP)) {
            const ssize_t count = recv(fd, record + used, sizeof(record) - used, MSG_DONTWAIT);
            if (count == 0)
                return used == 0;
            if (count < 0) {
                if (errno == EAGAIN || errno == EINTR)
                    continue;
                return false;
            }
            used += (size_t)count;
            if (used == sizeof(record)) {
                if (!dispatch_input(input, record[0], decode(record + 1), decode(record + 5)))
                    return false;
                used = 0;
            }
        }
    }
    return false;
}

static int descriptor(const char *text)
{
    char *end;
    const long number = strtol(text, &end, 10);
    return *text && !*end && number >= 3 && number < 256 ? (int)number : -1;
}

static bool private_channels(int input, int wayland)
{
    struct sockaddr_un peer = {0};
    socklen_t length = sizeof(peer);
    if (input == wayland || input < 0 || wayland < 0 ||
        getpeername(input, (struct sockaddr *)&peer, &length) != 0 ||
        peer.sun_family != AF_UNIX || length != offsetof(struct sockaddr_un, sun_path))
        return false;
    memset(&peer, 0, sizeof(peer));
    length = sizeof(peer);
    return getpeername(wayland, (struct sockaddr *)&peer, &length) == 0 &&
           peer.sun_family == AF_UNIX && length < sizeof(peer) &&
           !strcmp(peer.sun_path, "/lab/runtime/wayland-oe-lab");
}

static struct xkb_keymap *layout_keymap(struct xkb_context *context, const char *layout)
{
    if (!context || (strcmp(layout, "us") && strcmp(layout, "it") && strcmp(layout, "pl")))
        return NULL;
    const struct xkb_rule_names rules = { .rules = "evdev", .model = "pc105", .layout = layout };
    return xkb_keymap_new_from_names(context, &rules, 0);
}

int main(int argc, char **argv)
{
    if (argc < 3 || argc > 5)
        return EXIT_FAILURE;
    const int fd = descriptor(argv[1]);
    const int wayland_fd = descriptor(argv[2]);
    const char *layout = argc >= 4 ? argv[3] : "us";
    struct lab_size size;
    if (!lab_desktop_size(argc == 5 ? argv[4] : NULL, &size) || !private_channels(fd, wayland_fd))
        return EXIT_FAILURE;

    struct wayland wayland = { .display = wl_display_connect_to_fd(wayland_fd), .size = size };
    struct xkb_context *context = xkb_context_new(XKB_CONTEXT_NO_ENVIRONMENT_NAMES);
    struct xkb_keymap *keymap = layout_keymap(context, layout);
    struct input input = {
        .endpoint = { &wayland, position, button, scroll, key, modifiers },
        .xkb = keymap ? xkb_state_new(keymap) : NULL,
        .size = size, .x = size.width / 2, .y = size.height / 2,
    };
    bool done_cleanly = false;
    if (wayland.display && input.xkb && bind_devices(&wayland, keymap) &&
        send(fd, "P", 1, MSG_NOSIGNAL | MSG_DONTWAIT) == 1) {
        done_cleanly = serve_input(&wayland, &input, fd);
        if (!wl_display_get_error(wayland.display)) {
            release_all(&input);
            done_cleanly = wl_display_roundtrip(wayland.display) >= 0 && done_cleanly;
        }
    }
    if (wayland.keyboard)
        zwp_virtual_keyboard_v1_destroy(wayland.keyboard);
    if (wayland.pointer)
        zwlr_virtual_pointer_v1_destroy(wayland.pointer);
    if (wayland.keyboard_manager)
        zwp_virtual_keyboard_manager_v1_destroy(wayland.keyboard_manager);
    if (wayland.pointer_manager)
        zwlr_virtual_pointer_manager_v1_destroy(wayland.pointer_manager);
    if (wayland.seat)
        wl_seat_destroy(wayland.seat);
    if (wayland.output)
        wl_output_release(wayland.output);
    if (wayland.registry)
        wl_registry_destroy(wayland.registry);
    if (wayland.display)
        wl_display_disconnect(wayland.display);
    xkb_state_unref(input.xkb);
    xkb_keymap_unref(keymap);
    xkb_context_unref(context);
    close(fd);
    fputs(done_cleanly ? "DESKTOP_INPUT=RELEASED\n" : "DESKTOP_INPUT=FAILED\n", stderr);
    return done_cleanly ? EXIT_SUCCESS : EXIT_FAILURE;
}
