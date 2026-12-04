// SPDX-License-Identifier: MIT
#define main capture_main
#define wl_display_get_fd fixture_display_fd
#define wl_display_dispatch_pending fixture_dispatch_pending
#define wl_display_flush fixture_display_flush
#define poll fixture_poll
#define recv fixture_recv
#include "capture.c"
#undef recv
#undef poll
#undef wl_display_flush
#undef wl_display_dispatch_pending
#undef wl_display_get_fd
#undef main

static bool *fixture_ready;
static unsigned credit_timeouts;
static int credit_value;
static bool credit_cancel;

int fixture_poll(struct pollfd *fds, nfds_t count, int timeout)
{
    if (count != 1 || timeout < 1 || timeout > 1000) {
        errno = EINVAL;
        return -1;
    }
    if (credit_timeouts) {
        --credit_timeouts;
        return 0;
    }
    if (credit_cancel) {
        cancel(SIGTERM);
        errno = EINTR;
        return -1;
    }
    fds[0].revents = credit_value == 0 ? POLLHUP : POLLIN;
    return 1;
}

ssize_t fixture_recv(int fd, void *target, size_t size, int flags)
{
    if (fd != 42 || size != 1 || flags != MSG_DONTWAIT) {
        errno = EINVAL;
        return -1;
    }
    if (credit_value == 0)
        return 0;
    *(unsigned char *)target = (unsigned char)credit_value;
    return 1;
}

static bool desktop_capture_waits_for_credit_or_channel_shutdown(void)
{
    credit_timeouts = 50;
    credit_value = 'R';
    if (wait_desktop_credit(42) != CREDIT_FRAME || credit_timeouts)
        return false;
    credit_timeouts = 6;
    if (wait_desktop_credit(42) != CREDIT_FRAME || credit_timeouts)
        return false;
    credit_timeouts = 2;
    credit_value = 0;
    if (wait_desktop_credit(42) != CREDIT_CLOSED || credit_timeouts)
        return false;
    credit_value = 'X';
    if (wait_desktop_credit(42) != CREDIT_INVALID)
        return false;
    credit_cancel = true;
    const enum desktop_credit stopped = wait_desktop_credit(42);
    cancelled = 0;
    credit_cancel = false;
    return stopped == CREDIT_CANCELLED &&
        strcmp(desktop_channel_exit(EPIPE), "CHANNEL_CLOSED") == 0 &&
        strcmp(desktop_channel_exit(ETIMEDOUT), "CHANNEL_WRITE_TIMEOUT") == 0 &&
        strcmp(desktop_channel_exit(ECONNRESET), "CHANNEL_IO_FAILED") == 0;
}

int fixture_display_fd(struct wl_display *display)
{
    (void)display;
    return -1;
}

int fixture_dispatch_pending(struct wl_display *display)
{
    (void)display;
    if (fixture_ready)
        *fixture_ready = true;
    return 0;
}

int fixture_display_flush(struct wl_display *display)
{
    (void)display;
    return 0;
}

static bool desktop_capture_distinguishes_idle_and_failure(void)
{
    struct capture state = {0};
    if (dispatch_deadline(&state, &state.ready, now_ns()) != DISPATCH_IDLE || state.ready)
        return false;
    fixture_ready = &state.ready;
    const bool ready_frame = dispatch_deadline(&state, &state.ready, now_ns()) == DISPATCH_READY;
    fixture_ready = NULL;
    state.failed = true;
    return ready_frame && dispatch_deadline(&state, &state.ready, now_ns()) == DISPATCH_ERROR;
}

static bool workload_profiles(void)
{
    struct lab_size size;
    static const char *names[] = {"320x240", "640x480", "1280x720", "1920x1080", "2560x1440", "3840x2160"};
    static const unsigned expected[] = {307200, 1228800, 3686400, 8294400, 14745600, 33177600};
    for (size_t i = 0; i < sizeof names / sizeof names[0]; ++i) {
        if (!lab_size(names[i], &size) || size.bytes != expected[i] || size.stride != size.width * 4)
            return false;
    }
    unsigned parsed;
    if (lab_size("3840x2161", &size) || lab_number("429496729600", &parsed, 120)
        || !lab_number("120", &parsed, 120) || parsed != 120 || !lab_size(NULL, &size))
        return false;
    const enum workload workloads[] = {STATIC_DESKTOP, WINDOW_MOVEMENT, TEXT_UI, ANIMATION, HIGH_ENTROPY};
    for (size_t i = 0; i < sizeof workloads / sizeof workloads[0]; ++i) {
        bool changed = false;
        for (unsigned y = 0; y < size.height; y += 3) {
            for (unsigned x = 2; x < size.width - 2; x += 3) {
                uint32_t a = lab_pixel(size, workloads[i], 11, x, y);
                if (a != lab_pixel(size, workloads[i], 11 | FINAL_SAMPLE, x, y))
                    return false;
                changed |= a != lab_pixel(size, workloads[i], 12, x, y);
            }
        }
        if (changed != (workloads[i] != STATIC_DESKTOP))
            return false;
    }
    return true;
}

static bool desktop_profiles(void)
{
    struct capture state = {0};
    if (!lab_desktop_size(NULL, &state.size) || state.size.bytes != 3686400 ||
        !lab_desktop_size("1024x768", &state.size) ||
        state.size.bytes != 3145728 || state.size.stride != 4096 ||
        lab_size("1024x768", &state.size) || lab_desktop_size("1600x900", &state.size))
        return false;
    geometry(&state, NULL, 0, 0, 0, 0, 0, "", "", WL_OUTPUT_TRANSFORM_NORMAL);
    mode(&state, NULL, WL_OUTPUT_MODE_CURRENT, 1024, 768, 60000);
    if (state.failed || !state.current_mode)
        return false;
    geometry(&state, NULL, 1, 0, 0, 0, 0, "", "", WL_OUTPUT_TRANSFORM_NORMAL);
    if (!state.failed)
        return false;
    state.failed = false;
    mode(&state, NULL, WL_OUTPUT_MODE_CURRENT, 1280, 720, 60000);
    return state.failed && !state.current_mode;
}

int main(void)
{
    if (!workload_profiles() || !desktop_profiles() || !desktop_capture_distinguishes_idle_and_failure() ||
        !desktop_capture_waits_for_credit_or_channel_shutdown())
        return EXIT_FAILURE;
    static uint8_t source[PAYLOAD], converted[PAYLOAD];
    source[0] = 9;
    source[1] = 19;
    source[2] = 29;
    source[3] = 255;
    source[PAYLOAD - 4] = 31;
    convert(converted, source, false, PAYLOAD);
    if (memcmp(converted, (uint8_t[]){9, 19, 29, 0}, 4) || converted[PAYLOAD - 4] != 31)
        return EXIT_FAILURE;
    convert(converted, source, true, PAYLOAD);
    if (memcmp(converted, (uint8_t[]){29, 19, 9, 0}, 4) || converted[PAYLOAD - 2] != 31)
        return EXIT_FAILURE;

    struct capture capture = {0};
    transform(&capture, NULL, WL_OUTPUT_TRANSFORM_NORMAL);
    if (capture.failed || !capture.transformed)
        return EXIT_FAILURE;
    transform(&capture, NULL, WL_OUTPUT_TRANSFORM_FLIPPED);
    if (!capture.failed)
        return EXIT_FAILURE;
    capture.failed = false;
    failed(&capture, NULL, EXT_IMAGE_COPY_CAPTURE_FRAME_V1_FAILURE_REASON_STOPPED);
    if (!capture.failed)
        return EXIT_FAILURE;
    cancel(SIGTERM);
    return await_fd(-1, POLLIN, now_ns() + 1000000000) ? EXIT_FAILURE : EXIT_SUCCESS;
}
