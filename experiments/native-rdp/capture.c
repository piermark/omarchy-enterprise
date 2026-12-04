// SPDX-License-Identifier: MIT
#define _GNU_SOURCE
#include <endian.h>
#include <errno.h>
#include <limits.h>
#include <poll.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#include <openssl/evp.h>
#include <wayland-client.h>
#include "ext-image-capture-source.h"
#include "ext-image-copy-capture.h"

#include "../../tools/oe-lab-frame.h"

enum { METADATA = 64, HEADER = METADATA + 32 };
static volatile sig_atomic_t cancelled;

struct capture {
    struct wl_display *display;
    struct wl_registry *registry;
    struct wl_output *output;
    struct wl_shm *shm;
    struct ext_output_image_capture_source_manager_v1 *source_manager;
    struct ext_image_copy_capture_manager_v1 *manager;
    struct ext_image_capture_source_v1 *source;
    struct ext_image_copy_capture_session_v1 *session;
    struct ext_image_copy_capture_frame_v1 *frame;
    struct wl_buffer *buffer;
    uint8_t *pixels;
    struct lab_size size;
    EVP_MD_CTX *digest;
    unsigned fps, duration;
    unsigned generated_count, captured_count, published_count, capture_failures, invalid_frames;
    int32_t refresh_millihz;
    uint32_t output_id, width, height, formats, format;
    uint64_t presentation, completed_ns, started_ns;
    const char *desktop_exit;
    unsigned outputs;
    bool named, normal, current_mode, scale_one, output_done, constraints, transformed, ready, failed;
};

static void cancel(int signo)
{
    (void)signo;
    cancelled = 1;
}

static uint64_t now_ns(void)
{
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now) < 0)
        exit(EXIT_FAILURE);
    return (uint64_t)now.tv_sec * 1000000000 + (uint64_t)now.tv_nsec;
}

static bool await_fd(int fd, short events, uint64_t deadline)
{
    while (!cancelled) {
        uint64_t now = now_ns();
        if (now >= deadline) {
            errno = ETIMEDOUT;
            return false;
        }
        struct pollfd item = { .fd = fd, .events = events };
        int ready = poll(&item, 1, (int)((deadline - now + 999999) / 1000000));
        if (ready < 0 && errno == EINTR)
            continue;
        if (ready <= 0) {
            if (ready == 0)
                errno = ETIMEDOUT;
            return false;
        }
        // A hung-up stream can still have buffered bytes, or return EOF.
        if (item.revents & (events | POLLERR | POLLHUP))
            return true;
        errno = EBADF;
        return false;
    }
    errno = ECANCELED;
    return false;
}

static bool transfer_until(int fd, void *data, size_t size, bool sending, uint64_t deadline,
                           size_t *transferred)
{
    uint8_t *bytes = data;
    *transferred = 0;
    while (size && await_fd(fd, sending ? POLLOUT : POLLIN, deadline)) {
        ssize_t count = sending ? send(fd, bytes, size, MSG_DONTWAIT | MSG_NOSIGNAL)
                                : recv(fd, bytes, size, MSG_DONTWAIT);
        if (count < 0 && (errno == EINTR || errno == EAGAIN))
            continue;
        if (count <= 0) {
            if (count == 0)
                errno = 0;
            return false;
        }
        bytes += count;
        size -= (size_t)count;
        *transferred += (size_t)count;
    }
    return size == 0;
}

static bool transfer(int fd, void *data, size_t size, bool sending, unsigned seconds)
{
    size_t transferred;
    return transfer_until(fd, data, size, sending, now_ns() + (uint64_t)seconds * 1000000000,
                          &transferred);
}

static bool capture_failure(const struct capture *c, uint64_t sequence, const char *stage,
                            const char *detail)
{
    lab_frame_failure(cancelled ? "FRAME_CHANNEL_CANCELLED" : "FRAME_CAPTURE_FAILED", stage, "LOCAL",
                      sequence, LAB_UNKNOWN, LAB_UNKNOWN, c->size.bytes, now_ns(), LAB_UNKNOWN,
                      cancelled ? "CANCELLED" : detail);
    return false;
}

static bool step_fixture(int fd, unsigned char command)
{
    unsigned char reply = 0;
    return transfer(fd, &command, 1, true, 2) &&
           (command == 'Q' || (transfer(fd, &reply, 1, false, 2) && reply == command));
}

static void geometry(void *data, struct wl_output *output, int32_t x, int32_t y,
                     int32_t width, int32_t height, int32_t subpixel,
                     const char *make, const char *model, int32_t transform)
{
    (void)output; (void)width; (void)height;
    (void)subpixel; (void)make; (void)model;
    struct capture *c = data;
    c->normal = transform == WL_OUTPUT_TRANSFORM_NORMAL;
    c->failed |= !c->normal || x != 0 || y != 0;
}

static void mode(void *data, struct wl_output *output, uint32_t flags,
                 int32_t width, int32_t height, int32_t refresh)
{
    (void)output;
    struct capture *c = data;
    if (flags & WL_OUTPUT_MODE_CURRENT) {
        c->current_mode = width == (int32_t)c->size.width && height == (int32_t)c->size.height;
        if (c->duration && (refresh < 0 || refresh > 1000000))
            c->failed = true;
        c->refresh_millihz = refresh;
        c->failed |= !c->current_mode;
    }
}

static void output_done(void *data, struct wl_output *output)
{
    (void)output;
    ((struct capture *)data)->output_done = true;
}

static void scale(void *data, struct wl_output *output, int32_t factor)
{
    (void)output;
    struct capture *c = data;
    c->scale_one = factor == 1;
    c->failed |= !c->scale_one;
}

static void name(void *data, struct wl_output *output, const char *value)
{
    (void)output;
    struct capture *c = data;
    c->named = strcmp(value, "OE-LAB") == 0;
    c->failed |= !c->named;
}

static void description(void *data, struct wl_output *output, const char *value)
{
    (void)data; (void)output; (void)value;
}

static const struct wl_output_listener output_listener = {
    .geometry = geometry, .mode = mode, .done = output_done, .scale = scale,
    .name = name, .description = description,
};

static void global(void *data, struct wl_registry *registry, uint32_t id,
                   const char *interface, uint32_t version)
{
    struct capture *c = data;
    if (!strcmp(interface, wl_output_interface.name)) {
        if (++c->outputs != 1 || version < 4) {
            c->failed = true;
            return;
        }
        c->output_id = id;
        c->output = wl_registry_bind(registry, id, &wl_output_interface, 4);
        wl_output_add_listener(c->output, &output_listener, c);
    } else if (!strcmp(interface, wl_shm_interface.name)) {
        c->shm = wl_registry_bind(registry, id, &wl_shm_interface, 1);
    } else if (!strcmp(interface, ext_output_image_capture_source_manager_v1_interface.name)) {
        c->source_manager = wl_registry_bind(registry, id,
            &ext_output_image_capture_source_manager_v1_interface, 1);
    } else if (!strcmp(interface, ext_image_copy_capture_manager_v1_interface.name)) {
        c->manager = wl_registry_bind(registry, id, &ext_image_copy_capture_manager_v1_interface, 1);
    }
}

static void removed(void *data, struct wl_registry *registry, uint32_t id)
{
    (void)registry;
    struct capture *c = data;
    c->failed |= id == c->output_id;
}

static const struct wl_registry_listener registry_listener = {
    .global = global, .global_remove = removed,
};

static void buffer_size(void *data, struct ext_image_copy_capture_session_v1 *session,
                        uint32_t width, uint32_t height)
{
    (void)session;
    struct capture *c = data;
    c->width = width;
    c->height = height;
    c->failed |= c->constraints;
}

static void shm_format(void *data, struct ext_image_copy_capture_session_v1 *session, uint32_t format)
{
    (void)session;
    struct capture *c = data;
    if (format == WL_SHM_FORMAT_XRGB8888)
        c->formats |= 1;
    if (format == WL_SHM_FORMAT_ARGB8888)
        c->formats |= 2;
    if (format == WL_SHM_FORMAT_XBGR8888)
        c->formats |= 4;
    if (format == WL_SHM_FORMAT_ABGR8888)
        c->formats |= 8;
}

static void dma_device(void *data, struct ext_image_copy_capture_session_v1 *session,
                       struct wl_array *device)
{
    (void)data; (void)session; (void)device;
}

static void dma_format(void *data, struct ext_image_copy_capture_session_v1 *session,
                       uint32_t format, struct wl_array *modifiers)
{
    (void)data; (void)session; (void)format; (void)modifiers;
}

static void constraints_done(void *data, struct ext_image_copy_capture_session_v1 *session)
{
    (void)session;
    struct capture *c = data;
    c->failed |= c->constraints || c->width != c->size.width || c->height != c->size.height || !c->formats;
    c->constraints = true;
}

static void stopped(void *data, struct ext_image_copy_capture_session_v1 *session)
{
    (void)session;
    ((struct capture *)data)->failed = true;
}

static const struct ext_image_copy_capture_session_v1_listener session_listener = {
    .buffer_size = buffer_size, .shm_format = shm_format, .dmabuf_device = dma_device,
    .dmabuf_format = dma_format, .done = constraints_done, .stopped = stopped,
};

static void transform(void *data, struct ext_image_copy_capture_frame_v1 *frame, uint32_t value)
{
    (void)frame;
    struct capture *c = data;
    c->transformed = true;
    c->failed |= value != WL_OUTPUT_TRANSFORM_NORMAL;
}

static void damage(void *data, struct ext_image_copy_capture_frame_v1 *frame,
                   int32_t x, int32_t y, int32_t width, int32_t height)
{
    (void)frame;
    struct capture *c = data;
    c->failed |= x < 0 || y < 0 || width <= 0 || height <= 0 ||
                 (int64_t)x + width > c->size.width || (int64_t)y + height > c->size.height;
}

static void presentation_time(void *data, struct ext_image_copy_capture_frame_v1 *frame,
                              uint32_t hi, uint32_t lo, uint32_t ns)
{
    (void)frame;
    struct capture *c = data;
    const uint64_t sec = ((uint64_t)hi << 32) | lo;
    if (ns >= 1000000000 || sec > (UINT64_MAX - ns) / 1000000000)
        c->failed = true;
    else
        c->presentation = sec * 1000000000 + ns;
}

static void ready(void *data, struct ext_image_copy_capture_frame_v1 *frame)
{
    (void)frame;
    struct capture *c = data;
    c->completed_ns = now_ns();
    c->ready = true;
}

static void failed(void *data, struct ext_image_copy_capture_frame_v1 *frame, uint32_t reason)
{
    (void)frame; (void)reason;
    ((struct capture *)data)->failed = true;
}

static const struct ext_image_copy_capture_frame_v1_listener frame_listener = {
    .transform = transform, .damage = damage, .presentation_time = presentation_time,
    .ready = ready, .failed = failed,
};

enum dispatch_result { DISPATCH_READY, DISPATCH_IDLE, DISPATCH_ERROR };

static enum dispatch_result dispatch_deadline(struct capture *c, const bool *done, uint64_t deadline)
{
    int fd = wl_display_get_fd(c->display);
    while (!cancelled && !c->failed && !*done) {
        if (wl_display_dispatch_pending(c->display) < 0)
            return DISPATCH_ERROR;
        if (*done || c->failed)
            break;
        int sent = wl_display_flush(c->display);
        if (sent < 0) {
            if (errno != EAGAIN)
                return DISPATCH_ERROR;
            if (!await_fd(fd, POLLOUT, deadline))
                return errno == ETIMEDOUT ? DISPATCH_IDLE : DISPATCH_ERROR;
            continue;
        }
        if (!await_fd(fd, POLLIN, deadline))
            return errno == ETIMEDOUT ? DISPATCH_IDLE : DISPATCH_ERROR;
        if (wl_display_dispatch(c->display) < 0)
            return DISPATCH_ERROR;
    }
    return !cancelled && !c->failed && *done ? DISPATCH_READY : DISPATCH_ERROR;
}

static bool dispatch_until(struct capture *c, const bool *done)
{
    return dispatch_deadline(c, done, now_ns() + 3000000000) == DISPATCH_READY;
}

static void synced(void *data, struct wl_callback *callback, uint32_t serial)
{
    (void)serial;
    wl_callback_destroy(callback);
    *(bool *)data = true;
}

static bool synchronize(struct capture *c)
{
    static const struct wl_callback_listener listener = { .done = synced };
    bool done = false;
    struct wl_callback *callback = wl_display_sync(c->display);
    if (!callback)
        return false;
    wl_callback_add_listener(callback, &listener, &done);
    bool complete = dispatch_until(c, &done);
    if (!done)
        wl_callback_destroy(callback);
    return complete;
}

static bool allocate(struct capture *c)
{
    // Fixed constraints checked at session.done, before allocation or casting.
    static const uint32_t formats[] = {
        WL_SHM_FORMAT_XRGB8888, WL_SHM_FORMAT_ARGB8888,
        WL_SHM_FORMAT_XBGR8888, WL_SHM_FORMAT_ABGR8888,
    };
    c->format = formats[__builtin_ctz(c->formats)];
    int fd = memfd_create("oe-lab-capture", MFD_CLOEXEC);
    if (fd < 0)
        return false;
    if (ftruncate(fd, c->size.bytes) == 0) {
        c->pixels = mmap(NULL, c->size.bytes, PROT_READ, MAP_SHARED, fd, 0);
        if (c->pixels != MAP_FAILED) {
            struct wl_shm_pool *pool = wl_shm_create_pool(c->shm, fd, c->size.bytes);
            if (pool) {
                c->buffer = wl_shm_pool_create_buffer(pool, 0, c->size.width, c->size.height,
                                                        c->size.stride, c->format);
                wl_shm_pool_destroy(pool);
            }
        }
    }
    close(fd);
    return c->buffer != NULL;
}

static void put32(uint8_t *dst, uint32_t value)
{
    value = htole32(value);
    memcpy(dst, &value, sizeof(value));
}

static void put64(uint8_t *dst, uint64_t value)
{
    value = htole64(value);
    memcpy(dst, &value, sizeof(value));
}

static void convert(uint8_t *restrict dst, const uint8_t *restrict src, bool swap, size_t length)
{
    // Fixed-size memcpy keeps the word operations valid for unaligned pixel storage.
    if (!swap) {
        for (size_t i = 0; i < length; i += 4) {
            uint32_t pixel;
            memcpy(&pixel, src + i, sizeof pixel);
            pixel &= htole32(UINT32_C(0x00ffffff));
            memcpy(dst + i, &pixel, sizeof pixel);
        }
        return;
    }
    for (size_t i = 0; i < length; i += 4) {
        uint32_t pixel;
        memcpy(&pixel, src + i, sizeof pixel);
        pixel = le32toh(pixel);
        pixel = htole32((pixel & 0x0000ff00u) | (pixel & 0xffu) << 16 | (pixel >> 16 & 0xffu));
        memcpy(dst + i, &pixel, sizeof pixel);
    }
}

static bool swapped_format(const struct capture *c)
{
    return c->format == WL_SHM_FORMAT_XBGR8888 || c->format == WL_SHM_FORMAT_ABGR8888;
}

static bool capture_matches(const struct capture *c, uint32_t sample)
{
    const bool swapped = swapped_format(c);
    uint8_t marker[16];
    const struct lab_size marker_size = {4, 1, 16, 16};
    convert(marker, c->pixels, swapped, 8);
    convert(marker + 8, c->pixels + c->size.bytes - 8, swapped, 8);
    return lab_sample(marker, marker_size) == sample;
}

static bool publish(struct capture *c, int channel, uint8_t *wire, uint32_t sample,
                    uint64_t start, uint64_t generated)
{
    const uint64_t captured = c->completed_ns;
    uint64_t convert_start = now_ns();
    convert(wire + HEADER, c->pixels, swapped_format(c), c->size.bytes);
    uint64_t conversion = now_ns() - convert_start;
    if (c->duration && lab_sample(wire + HEADER, c->size) != sample) {
        ++c->invalid_frames;
        fputs("BENCH_CAPTURE_MARKER=FAIL\n", stderr);
        return capture_failure(c, sample & ~FINAL_SAMPLE, "capture_convert", "PIXEL_MARKER");
    }
    ++c->captured_count;
    const uint32_t sequence = sample & ~FINAL_SAMPLE;
    memcpy(wire, c->duration ? "OES2" : "OES1", 4);
    put32(wire + 4, c->size.width);
    put32(wire + 8, c->size.height);
    put32(wire + 12, 1); // BGRX8888
    put32(wire + 16, c->size.stride);
    put32(wire + 20, c->size.bytes);
    put64(wire + 24, sequence);
    put64(wire + 32, sample & FINAL_SAMPLE ? 2 : 1);
    put64(wire + 40, captured);
    put64(wire + 48, start);
    put64(wire + 56, conversion);
    const uint64_t hash_start = now_ns();
    bool valid = EVP_DigestInit_ex(c->digest, EVP_sha256(), NULL) == 1 &&
        EVP_DigestUpdate(c->digest, wire, METADATA) == 1 &&
        EVP_DigestUpdate(c->digest, wire + HEADER, c->size.bytes) == 1 &&
        EVP_DigestFinal_ex(c->digest, wire + METADATA, NULL) == 1;
    const uint64_t send_start = now_ns();
    if (!valid) {
        errno = EIO;
        return c->duration ? capture_failure(c, sequence, "capture_convert", "SHA256") : false;
    }
    size_t transferred;
    const uint64_t deadline = send_start + 2000000000;
    if (!transfer_until(channel, wire, HEADER + c->size.bytes, true, deadline, &transferred)) {
        if (c->duration) {
            const int error = errno;
            const uint64_t now = now_ns();
            const char *code = "FRAME_CHANNEL_IO_ERROR", *detail = "IO";
            if (cancelled) {
                code = "FRAME_CHANNEL_CANCELLED";
                detail = "CANCELLED";
            } else if (error == ETIMEDOUT) {
                code = "FRAME_WRITE_TIMEOUT";
                detail = "TIMEOUT";
            } else if (error == EPIPE || error == ECONNRESET) {
                detail = error == EPIPE ? "BROKEN_PIPE" : "RESET";
            }
            lab_frame_failure(code, "capture_write", "WRITE", sequence, HEADER + c->size.bytes,
                              transferred, c->size.bytes, now, now < deadline ? deadline - now : 0, detail);
        }
        return false;
    }
    ++c->published_count;
    if (c->duration)
        printf("BENCH_CAPTURE=%u,%llu,%llu,%llu,%llu,%llu,%llu,%llu,%u\n", sequence,
               (unsigned long long)generated, (unsigned long long)captured,
               (unsigned long long)(captured - start), (unsigned long long)conversion,
               (unsigned long long)(send_start - hash_start), (unsigned long long)now_ns(),
               (unsigned long long)c->presentation, (unsigned)!!(sample & FINAL_SAMPLE));
    return true;
}

static bool pace(uint64_t deadline)
{
    struct timespec next = {
        .tv_sec = (time_t)(deadline / 1000000000),
        .tv_nsec = (long)(deadline % 1000000000),
    };
    int result;
    do {
        result = clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &next, NULL);
    } while (result == EINTR && !cancelled);
    return result == 0 && !cancelled;
}

static bool step_workload(int fd, uint32_t sample)
{
    uint8_t command[5] = {'B'};
    put32(command + 1, sample);
    unsigned char reply = 0;
    return transfer(fd, command, sizeof command, true, 2) &&
           transfer(fd, &reply, 1, false, 2) && reply == 'B';
}

enum capture_result { CAPTURE_OK, CAPTURE_WAYLAND_FAILED, CAPTURE_FIXTURE_FAILED };

static bool arm_frame(struct capture *c)
{
    c->ready = c->transformed = false;
    c->presentation = 0;
    c->frame = ext_image_copy_capture_session_v1_create_frame(c->session);
    if (!c->frame)
        return false;
    ext_image_copy_capture_frame_v1_add_listener(c->frame, &frame_listener, c);
    ext_image_copy_capture_frame_v1_attach_buffer(c->frame, c->buffer);
    // Hyprland 0.56.2 advertises full damage. Use complete snapshots.
    ext_image_copy_capture_frame_v1_damage_buffer(c->frame, 0, 0, c->size.width, c->size.height);
    ext_image_copy_capture_frame_v1_capture(c->frame);
    return true;
}

static bool finish_frame(struct capture *c)
{
    const bool ready_frame = dispatch_until(c, &c->ready) && c->transformed && c->presentation;
    ext_image_copy_capture_frame_v1_destroy(c->frame);
    c->frame = NULL;
    return ready_frame;
}

static enum capture_result capture_frame(struct capture *c, int fixture, uint32_t sample, uint64_t *generated)
{
    // Ensure a commit occurs after the request is armed even on an idle output.
    if (!arm_frame(c) || !synchronize(c))
        return CAPTURE_WAYLAND_FAILED;
    if (!(c->duration ? step_workload(fixture, sample) : step_fixture(fixture, (unsigned char)sample)))
        return CAPTURE_FIXTURE_FAILED;
    if (generated)
        *generated = now_ns();
    return finish_frame(c) ? CAPTURE_OK : CAPTURE_WAYLAND_FAILED;
}

static bool benchmark(struct capture *c, int channel, int fixture, uint8_t *wire)
{
    unsigned char ready_byte = 'P', start_byte = 0;
    if (!transfer(channel, &ready_byte, 1, true, 2))
        return capture_failure(c, LAB_UNKNOWN, "capture_ready", "CONTROL");
    if (!transfer(channel, &start_byte, 1, false, 25) || start_byte != 'S')
        return capture_failure(c, LAB_UNKNOWN, "capture_start", "CONTROL");
    const uint64_t begin = now_ns(), end = begin + (uint64_t)c->duration * 1000000000;
    const uint64_t period = c->fps ? 1000000000 / c->fps : 0;
    uint64_t next = begin;
    printf("BENCH_WINDOW=%llu,%llu,%d\n", (unsigned long long)begin,
           (unsigned long long)end, c->refresh_millihz);
    for (uint32_t sequence = 1; sequence <= c->duration * MAX_SAMPLE_RATE + 1; ++sequence) {
        if (period && !pace(next))
            return capture_failure(c, sequence, "capture_wayland", "WAYLAND_FRAME");
        uint64_t request = now_ns();
        const bool finished = request >= end;
        next = request + period;
        const uint32_t sample = sequence | (finished ? FINAL_SAMPLE : 0);
        // The first capture can itself schedule a compositor frame. Establish its
        // content first. On subsequent frames the armed request and one fixture
        // commit usually suffice. Retry once only for a complete previous marker.
        uint64_t generated = 0;
        if (sequence == 1) {
            if (!step_workload(fixture, sample))
                return capture_failure(c, sequence, "capture_fixture", "FIXTURE_STEP");
            generated = now_ns();
        }
        enum capture_result captured = capture_frame(c, fixture, sample, generated ? NULL : &generated);
        if (generated)
            ++c->generated_count;
        if (captured != CAPTURE_OK) {
            ++c->capture_failures;
            return captured == CAPTURE_FIXTURE_FAILED
                ? capture_failure(c, sequence, "capture_fixture", "FIXTURE_STEP")
                : capture_failure(c, sequence, "capture_wayland", "WAYLAND_FRAME");
        }
        if (sequence > 1 && !capture_matches(c, sample) && capture_matches(c, sequence - 1)) {
            printf("BENCH_STALE_READBACK=%u\n", sequence);
            captured = capture_frame(c, fixture, sample, NULL);
            if (captured != CAPTURE_OK) {
                ++c->capture_failures;
                return captured == CAPTURE_FIXTURE_FAILED
                    ? capture_failure(c, sequence, "capture_fixture", "FIXTURE_STEP")
                    : capture_failure(c, sequence, "capture_wayland", "STALE_RETRY");
            }
        }
        if (!publish(c, channel, wire, sample, request, generated))
            return false;
        if (finished)
            return step_fixture(fixture, 'Q') ||
                   capture_failure(c, sequence, "capture_fixture", "FIXTURE_STEP");
    }
    lab_frame_failure("FRAME_SAMPLE_LIMIT", "capture_wayland", "LOCAL", LAB_UNKNOWN,
                      LAB_UNKNOWN, LAB_UNKNOWN, c->size.bytes, now_ns(), LAB_UNKNOWN, "SAMPLE_LIMIT");
    return false;
}

enum desktop_credit { CREDIT_FRAME, CREDIT_CLOSED, CREDIT_INVALID, CREDIT_IO, CREDIT_CANCELLED };

static enum desktop_credit wait_desktop_credit(int channel)
{
    // The supervisor owns the session deadline. No credit is expected before
    // activation or while the encoder is backpressured. Polling also bounds
    // the wakeup delay if SIGTERM lands just before poll().
    while (!cancelled) {
        if (!await_fd(channel, POLLIN, now_ns() + 1000000000)) {
            if (errno == ETIMEDOUT)
                continue;
            return cancelled ? CREDIT_CANCELLED : CREDIT_IO;
        }
        unsigned char credit;
        const ssize_t count = recv(channel, &credit, 1, MSG_DONTWAIT);
        if (count == 0)
            return CREDIT_CLOSED;
        if (count == 1)
            return credit == 'R' ? CREDIT_FRAME : CREDIT_INVALID;
        if (errno != EAGAIN && errno != EINTR)
            return CREDIT_IO;
    }
    return CREDIT_CANCELLED;
}

static const char *desktop_channel_exit(int error)
{
    switch (error) {
    case EPIPE: return "CHANNEL_CLOSED";
    case ETIMEDOUT: return "CHANNEL_WRITE_TIMEOUT";
    default: return "CHANNEL_IO_FAILED";
    }
}

static const char *desktop_frames(struct capture *c, int channel, uint8_t *wire)
{
    uint64_t start = now_ns();
    if (!arm_frame(c) || !finish_frame(c))
        return "SNAPSHOT_FAILED";
    fprintf(stderr, "DESKTOP_CAPTURE=FIRST_SNAPSHOT,%llu\n",
            (unsigned long long)((now_ns() - c->started_ns) / 1000000));
    if (!transfer(channel, "P", 1, true, 2))
        return "READINESS_WRITE_FAILED";
    // Keep the first completed snapshot for the first encoder credit.
    uint32_t seq = 1;
    while (true) {
        switch (wait_desktop_credit(channel)) {
        case CREDIT_FRAME: break;
        case CREDIT_CLOSED: return "CHANNEL_CLOSED";
        case CREDIT_INVALID: return "INVALID_CREDIT";
        case CREDIT_IO: return "CHANNEL_IO_FAILED";
        case CREDIT_CANCELLED: return "CANCELLED";
        }
        if (seq == 1)
            fprintf(stderr, "DESKTOP_CAPTURE=FIRST_CREDIT,%llu\n",
                    (unsigned long long)((now_ns() - c->started_ns) / 1000000));
        const uint64_t tick = now_ns() + 100000000;
        if (seq > 1) {
            if (!c->frame) {
                start = now_ns();
                if (!arm_frame(c))
                    return "SNAPSHOT_FAILED";
            }
            const enum dispatch_result result = dispatch_deadline(c, &c->ready, tick);
            if (result == DISPATCH_ERROR)
                return "SNAPSHOT_FAILED";
            if (result == DISPATCH_IDLE) {
                // Hyprland can leave a capture pending until the next output commit.
                if (!transfer(channel, "I", 1, true, 2))
                    return desktop_channel_exit(errno);
                continue;
            }
            if (!finish_frame(c))
                return "SNAPSHOT_FAILED";
        }
        if (!publish(c, channel, wire, seq++, start, 0))
            return desktop_channel_exit(errno);
        if (!pace(tick))
            return "PACING_FAILED";
    }
}

static bool run(struct capture *c, int channel, int fixture, uint8_t *wire, bool desktop)
{
    c->registry = wl_display_get_registry(c->display);
    if (!c->registry)
        return false;
    wl_registry_add_listener(c->registry, &registry_listener, c);
    if (!synchronize(c) || !synchronize(c) || !c->output_done || !c->named || !c->normal ||
        !c->current_mode || !c->scale_one || !c->shm || !c->source_manager || !c->manager) {
        if (!desktop)
            fputs("Capture output identity or protocol check failed.\n", stderr);
        return false;
    }
    c->source = ext_output_image_capture_source_manager_v1_create_source(c->source_manager, c->output);
    if (!c->source)
        return false;
    c->session = ext_image_copy_capture_manager_v1_create_session(c->manager, c->source,
        desktop ? EXT_IMAGE_COPY_CAPTURE_MANAGER_V1_OPTIONS_PAINT_CURSORS : 0);
    if (!c->session)
        return false;
    ext_image_copy_capture_session_v1_add_listener(c->session, &session_listener, c);
    if (!dispatch_until(c, &c->constraints) || !allocate(c)) {
        if (!desktop)
            fputs("Capture SHM constraints or allocation failed.\n", stderr);
        return false;
    }
    if (desktop) {
        fprintf(stderr, "DESKTOP_CAPTURE=INITIALIZED,%llu\n",
                (unsigned long long)((now_ns() - c->started_ns) / 1000000));
        c->desktop_exit = desktop_frames(c, channel, wire);
        return strcmp(c->desktop_exit, "CHANNEL_CLOSED") == 0;
    }
    if (c->duration)
        return benchmark(c, channel, fixture, wire);
    uint64_t next_request = 0;
    for (uint32_t seq = 1; seq < FINAL_SAMPLE; ++seq) {
        unsigned char command = '1' + (seq - 1) % 3, ack = 0;
        // Establish this pattern before capture, then damage it again when armed.
        if (!step_fixture(fixture, command) || (next_request && !pace(next_request))) {
            fputs("Streaming fixture did not commit its challenge.\n", stderr);
            return false;
        }
        uint64_t start = now_ns();
        next_request = start + 100000000; // At most ten requests per second.
        if (capture_frame(c, fixture, command, NULL) != CAPTURE_OK) {
            fputs("Wayland frame failed before ready.\n", stderr);
            return false;
        }
        if (!publish(c, channel, wire, seq, start, 0) ||
            !transfer(channel, &ack, 1, false, 30) || (ack != command && ack != 'Q')) {
            fputs("Streaming publication or client acknowledgement failed.\n", stderr);
            return false;
        }
        if (ack == 'Q')
            return step_fixture(fixture, 'Q');
    }
    return false;
}

static int descriptor(const char *value)
{
    char *end;
    long fd = strtol(value, &end, 10);
    return *value && !*end && fd >= 3 && fd < 256 ? (int)fd : -1;
}

int main(int argc, char **argv)
{
    struct sigaction action = { .sa_handler = cancel };
    sigemptyset(&action.sa_mask);
    if (sigaction(SIGTERM, &action, NULL) != 0 || (argc != 4 && argc != 5 && argc != 7))
        return EXIT_FAILURE;
    const bool desktop = (argc == 4 || argc == 5) && strcmp(argv[2], "--desktop") == 0;
    if (argc == 5 && !desktop)
        return EXIT_FAILURE;
    int channel = descriptor(argv[1]), fixture = desktop ? -1 : descriptor(argv[2]), wayland = descriptor(argv[3]);
    if (channel < 0 || (!desktop && fixture < 0) || wayland < 0 ||
        channel == fixture || wayland == fixture || wayland == channel)
        return EXIT_FAILURE;
    struct capture c = { .pixels = MAP_FAILED, .started_ns = now_ns(), .desktop_exit = "INITIALIZATION_FAILED" };
    const bool sized = desktop ? lab_desktop_size(argc == 5 ? argv[4] : NULL, &c.size)
                              : lab_size(argc == 7 ? argv[4] : NULL, &c.size);
    if (!sized ||
        (argc == 7 && (!lab_number(argv[5], &c.fps, 60) ||
                       (c.fps != 0 && c.fps != 10 && c.fps != 20 && c.fps != 30 && c.fps != 45 && c.fps != 60) ||
                       !lab_number(argv[6], &c.duration, 120) ||
                       (c.duration != 10 && c.duration != 30 && c.duration != 120))))
        return EXIT_FAILURE;
    if (c.duration && setvbuf(stdout, NULL, _IOLBF, 0) != 0)
        return EXIT_FAILURE;
    c.display = wl_display_connect_to_fd(wayland);
    c.digest = EVP_MD_CTX_new();
    uint8_t *wire = malloc(HEADER + c.size.bytes);
    bool complete = c.display && c.digest && wire && run(&c, channel, fixture, wire, desktop);
    if (c.duration) {
        printf("BENCH_PRODUCER_COUNTS=%u,%u,%u,%u,%u\n", c.generated_count, c.captured_count,
               c.published_count, c.capture_failures, c.invalid_frames);
        if (fflush(stdout) != 0)
            complete = false;
    }
    if (c.frame)
        ext_image_copy_capture_frame_v1_destroy(c.frame);
    if (c.session)
        ext_image_copy_capture_session_v1_destroy(c.session);
    if (c.source)
        ext_image_capture_source_v1_destroy(c.source);
    if (c.buffer)
        wl_buffer_destroy(c.buffer);
    if (c.manager)
        ext_image_copy_capture_manager_v1_destroy(c.manager);
    if (c.source_manager)
        ext_output_image_capture_source_manager_v1_destroy(c.source_manager);
    if (c.output)
        wl_output_release(c.output);
    if (c.shm)
        wl_shm_destroy(c.shm);
    if (c.registry)
        wl_registry_destroy(c.registry);
    if (c.display) {
        wl_display_flush(c.display);
        wl_display_disconnect(c.display);
    }
    if (c.pixels != MAP_FAILED)
        munmap(c.pixels, c.size.bytes);
    EVP_MD_CTX_free(c.digest);
    free(wire);
    // Namespace parents also inherit this descriptor. Signal the end of the
    // producer stream after the terminal write and diagnostics are complete.
    if (desktop) {
        if (cancelled && !complete)
            c.desktop_exit = "CANCELLED";
        fprintf(stderr, "DESKTOP_CAPTURE_EXIT=%s,%llu\n", c.desktop_exit,
                (unsigned long long)((now_ns() - c.started_ns) / 1000000));
    }
    if (desktop || c.duration)
        shutdown(channel, SHUT_WR);
    close(channel);
    if (fixture >= 0)
        close(fixture);
    if (!desktop && !complete)
        fputs("Persistent OE-LAB capture stopped before completion.\n", stderr);
    return complete ? EXIT_SUCCESS : EXIT_FAILURE;
}
