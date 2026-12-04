// SPDX-License-Identifier: MIT
#define main desktop_input_main
#include "input.c"
#undef main

#define CHECK(expression) do { if (!(expression)) { \
    fprintf(stderr, "Input fixture failed at line %d\n", __LINE__); return EXIT_FAILURE; \
} } while (0)

struct receipt {
    unsigned positions, buttons, scrolls, keys;
    int32_t x, y;
    uint32_t last_button, last_key;
    bool down, shift, ctrl, caps;
    int wheel[2];
    xkb_keysym_t last_symbol;
};

static void seen_position(void *data, int32_t x, int32_t y)
{
    struct receipt *out = data;
    ++out->positions;
    out->x = x;
    out->y = y;
}

static void seen_button(void *data, uint32_t code, bool down)
{
    struct receipt *out = data;
    ++out->buttons;
    out->last_button = code;
    out->down = down;
}

static void seen_scroll(void *data, unsigned axis, int steps)
{
    struct receipt *out = data;
    ++out->scrolls;
    out->wheel[axis] += steps;
}

static void seen_key(void *data, uint32_t code, bool down)
{
    struct receipt *out = data;
    ++out->keys;
    out->last_key = code;
    out->down = down;
}

static void seen_modifiers(void *data, struct xkb_state *state)
{
    struct receipt *out = data;
    out->shift = xkb_state_mod_name_is_active(state, XKB_MOD_NAME_SHIFT, XKB_STATE_MODS_DEPRESSED) > 0;
    out->ctrl = xkb_state_mod_name_is_active(state, XKB_MOD_NAME_CTRL, XKB_STATE_MODS_DEPRESSED) > 0;
    out->caps = xkb_state_mod_name_is_active(state, XKB_MOD_NAME_CAPS, XKB_STATE_MODS_LOCKED) > 0;
    out->last_symbol = xkb_state_key_get_one_sym(state, KEY_A + 8);
}

int main(void)
{
    struct receipt out = {0};
    struct xkb_context *context = xkb_context_new(XKB_CONTEXT_NO_ENVIRONMENT_NAMES);
    struct xkb_keymap *keymap = layout_keymap(context, "us");
    struct input input = {
        .endpoint = { &out, seen_position, seen_button, seen_scroll, seen_key, seen_modifiers },
        .xkb = xkb_state_new(keymap),
    };
    CHECK(context && keymap && input.xkb && lab_desktop_size(NULL, &input.size));
    const int32_t width = input.size.width, height = input.size.height;
    CHECK(dispatch_input(&input, 'M', 100, 200) && out.positions == 1 && out.x == 100 && out.y == 200);
    CHECK(dispatch_input(&input, 'R', -101, INT32_MAX) && out.x == 0 && out.y == height - 1);
    CHECK(dispatch_input(&input, 'M', width + 1, -3) && out.x == width - 1 && out.y == 0);
    CHECK(dispatch_input(&input, 'R', INT32_MAX, INT32_MIN) && out.x == width - 1 && out.y == 0);
    CHECK(dispatch_input(&input, 'B', 1, 1) && out.last_button == BTN_RIGHT && out.down);
    CHECK(dispatch_input(&input, 'B', 1, 1) && out.buttons == 1);
    CHECK(dispatch_input(&input, 'B', 1, 0) && !out.down && out.buttons == 2);
    CHECK(!dispatch_input(&input, 'B', BUTTON_COUNT, 1) && !dispatch_input(&input, 'B', 0, 7));
    CHECK(dispatch_input(&input, 'S', 60, 120) && out.scrolls == 1 && out.wheel[0] == -1);
    CHECK(dispatch_input(&input, 'S', 60, -120) && out.scrolls == 3 && out.wheel[0] == 0 && out.wheel[1] == 1);
    CHECK(dispatch_input(&input, 'K', 42, 1) && out.last_key == KEY_LEFTSHIFT && out.shift);
    CHECK(dispatch_input(&input, 'K', 30, 1) && out.last_key == KEY_A && out.last_symbol == XKB_KEY_A && out.down);
    const unsigned held_keys = out.keys;
    CHECK(dispatch_input(&input, 'K', 30, 1) && out.keys == held_keys && out.shift);
    CHECK(dispatch_input(&input, 'K', 30, 0) && !out.down);
    CHECK(dispatch_input(&input, 'K', 42, 0) && !out.shift && out.last_symbol == XKB_KEY_a);
    CHECK(dispatch_input(&input, 'K', 29, 3) && out.last_key == KEY_RIGHTCTRL && out.ctrl);
    CHECK(dispatch_input(&input, 'L', 4, 0) && out.ctrl && out.caps);
    CHECK(dispatch_input(&input, 'K', 30, 1) && out.caps && out.last_symbol == XKB_KEY_A);
    CHECK(dispatch_input(&input, 'L', 0, 0) && !out.caps && out.ctrl);
    CHECK(dispatch_input(&input, 'L', 2, 0) &&
          xkb_state_key_get_one_sym(input.xkb, KEY_KP1 + 8) == XKB_KEY_KP_1);
    CHECK(dispatch_input(&input, 'L', 0, 0) &&
          xkb_state_key_get_one_sym(input.xkb, KEY_KP1 + 8) == XKB_KEY_KP_End);
    CHECK(dispatch_input(&input, 'B', 0, 1));
    CHECK(dispatch_input(&input, 'B', 4, 1));
    release_all(&input);
    CHECK(!out.ctrl && !out.shift && !out.down && input.keys[KEY_RIGHTCTRL] == false);
    CHECK(out.last_button == BTN_EXTRA && !input.pressed[0] && !input.pressed[4]);
    const unsigned keys = out.keys, buttons_released = out.buttons;
    release_all(&input);
    CHECK(out.keys == keys && out.buttons == buttons_released);
    CHECK(!dispatch_input(&input, 'K', -1, 0) && !dispatch_input(&input, 'L', 8, 0));
    CHECK(dispatch_input(&input, 'K', 0xff, 3) && out.keys == keys);
    CHECK(!dispatch_input(&input, '?', 0, 0));
    CHECK(decode((const unsigned char[]){0x80, 0xff, 0xff, 0xff}) == -128);

    struct wayland output = { .size = input.size };
    mode(&output, NULL, WL_OUTPUT_MODE_CURRENT, width, height, 0);
    CHECK(output.mode && !output.invalid);
    mode(&output, NULL, WL_OUTPUT_MODE_CURRENT, 1024, 768, 0);
    CHECK(!output.mode && output.invalid);
    mode(&output, NULL, WL_OUTPUT_MODE_CURRENT, width, height, 0);
    CHECK(output.mode && output.invalid);
    CHECK(lab_desktop_size("1024x768", &input.size));
    CHECK(dispatch_input(&input, 'M', width, height + 100) && out.x == 1023 && out.y == 767);
    CHECK(dispatch_input(&input, 'R', -1023, -767) && out.x == 0 && out.y == 0);
    output = (struct wayland){ .size = input.size };
    mode(&output, NULL, WL_OUTPUT_MODE_CURRENT, 1024, 768, 0);
    CHECK(output.mode && !output.invalid);
    scale(&output, NULL, 2);
    CHECK(output.invalid);
    CHECK(!private_channels(-1, -1) && !private_channels(3, 3));
    xkb_state_unref(input.xkb);
    xkb_keymap_unref(keymap);
    CHECK(!layout_keymap(context, "us,it") && !layout_keymap(context, "../us"));
    keymap = layout_keymap(context, "it");
    input.xkb = keymap ? xkb_state_new(keymap) : NULL;
    CHECK(input.xkb && xkb_state_key_get_one_sym(input.xkb, KEY_LEFTBRACE + 8) == XKB_KEY_egrave);
    CHECK(dispatch_input(&input, 'K', 0x38, 3) && out.last_key == KEY_RIGHTALT &&
          xkb_state_key_get_one_sym(input.xkb, KEY_LEFTBRACE + 8) == XKB_KEY_bracketleft);
    release_all(&input);
    CHECK(xkb_state_key_get_one_sym(input.xkb, KEY_LEFTBRACE + 8) == XKB_KEY_egrave);
    xkb_state_unref(input.xkb);
    xkb_keymap_unref(keymap);
    keymap = layout_keymap(context, "pl");
    input.xkb = keymap ? xkb_state_new(keymap) : NULL;
    CHECK(input.xkb && xkb_state_key_get_one_sym(input.xkb, KEY_A + 8) == XKB_KEY_a);
    CHECK(dispatch_input(&input, 'K', 0x38, 3) && out.last_symbol == XKB_KEY_aogonek);
    CHECK(dispatch_input(&input, 'K', 42, 1) && out.last_symbol == XKB_KEY_Aogonek);
    release_all(&input);
    CHECK(out.last_symbol == XKB_KEY_a && !out.shift);
    xkb_state_unref(input.xkb);
    xkb_keymap_unref(keymap);
    xkb_context_unref(context);
    return EXIT_SUCCESS;
}
