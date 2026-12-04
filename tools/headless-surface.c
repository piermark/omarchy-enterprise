// SPDX-License-Identifier: MIT
#define _GNU_SOURCE
#include <endian.h>
#include <errno.h>
#include <poll.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>
#include <wayland-client.h>
#include "xdg-shell-client.h"

#include "oe-lab-frame.h"

struct paint_buffer {
    struct wl_buffer *buffer;
    uint32_t *pixels;
    bool busy;
};

struct fixture {
    struct wl_compositor *compositor;
    struct wl_shm *shm;
    struct xdg_wm_base *shell;
    struct wl_surface *surface;
    struct wl_buffer *buffers[3];
    struct lab_size size;
    enum workload workload;
    bool benchmark;
    struct paint_buffer paint[2];
    uint32_t sample;
    unsigned pattern;
    unsigned char acknowledgement;
    struct wl_callback *callback;
    int32_t width, height;
    uint32_t serial, frame_time;
    long long commit_ns, callback_ns;
    bool fullscreen, committed_fullscreen;
    bool submitted;
};

static long long monotonic_ns(void)
{
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now) < 0)
        exit(EXIT_FAILURE);
    return now.tv_sec * 1000000000LL + now.tv_nsec;
}

static void report(const struct fixture *fixture)
{
    FILE *status = fopen("surface-status.tmp", "w");
    if (!status)
        exit(EXIT_FAILURE);
    int written = fprintf(status,
        "{\"configure_size\":[%d,%d],\"buffer_size\":[%u,%u],"
        "\"stride_bytes\":%u,\"shm_format\":\"XRGB8888\","
        "\"configure_serial\":%u,\"configured_fullscreen\":%s,"
        "\"commit_ns\":%lld,\"callback_ns\":%lld,\"callback_time_ms\":%u}\n",
        fixture->width, fixture->height, fixture->size.width, fixture->size.height, fixture->size.stride, fixture->serial,
        fixture->fullscreen ? "true" : "false",
        fixture->commit_ns, fixture->callback_ns, fixture->frame_time);
    if (fclose(status) < 0 || written < 0 || rename("surface-status.tmp", "surface-status.json") < 0)
        exit(EXIT_FAILURE);
}

static void ping(void *data, struct xdg_wm_base *shell, uint32_t serial)
{
    (void)data;
    xdg_wm_base_pong(shell, serial);
}

static const struct xdg_wm_base_listener shell_listener = { .ping = ping };

static void global(void *data, struct wl_registry *registry, uint32_t name,
                   const char *interface, uint32_t version)
{
    (void)version;
    struct fixture *fixture = data;
    if (!strcmp(interface, "wl_compositor"))
        fixture->compositor = wl_registry_bind(registry, name, &wl_compositor_interface, 1);
    else if (!strcmp(interface, "wl_shm"))
        fixture->shm = wl_registry_bind(registry, name, &wl_shm_interface, 1);
    else if (!strcmp(interface, "xdg_wm_base")) {
        fixture->shell = wl_registry_bind(registry, name, &xdg_wm_base_interface, 1);
        xdg_wm_base_add_listener(fixture->shell, &shell_listener, NULL);
    }
}

static void removed(void *data, struct wl_registry *registry, uint32_t name)
{
    (void)data;
    (void)registry;
    (void)name;
}

static const struct wl_registry_listener registry_listener = {
    .global = global, .global_remove = removed,
};

static void frame_done(void *data, struct wl_callback *callback, uint32_t time)
{
    struct fixture *fixture = data;
    wl_callback_destroy(callback);
    fixture->callback = NULL;
    fixture->callback_ns = monotonic_ns();
    fixture->frame_time = time;
    if (!fixture->benchmark || !fixture->acknowledgement)
        report(fixture);
    if (fixture->acknowledgement) {
        ssize_t count;
        do {
            count = send(STDIN_FILENO, &fixture->acknowledgement, 1, MSG_DONTWAIT | MSG_NOSIGNAL);
        } while (count < 0 && errno == EINTR);
        if (count != 1) {
            if (fixture->benchmark) {
                const char *detail = errno == EPIPE ? "BROKEN_PIPE" : errno == ECONNRESET ? "RESET" : "IO";
                lab_frame_failure("FRAME_CHANNEL_IO_ERROR", "fixture_control", "WRITE",
                                  fixture->sample & ~FINAL_SAMPLE, 1, 0, fixture->size.bytes,
                                  monotonic_ns(), LAB_UNKNOWN, detail);
            }
            exit(EXIT_FAILURE);
        }
        fixture->acknowledgement = 0;
    }
}

static const struct wl_callback_listener frame_listener = { .done = frame_done };

static void configure(void *data, struct xdg_surface *xdg_surface, uint32_t serial)
{
    struct fixture *fixture = data;
    xdg_surface_ack_configure(xdg_surface, serial);
    fixture->serial = serial;
    if (fixture->fullscreen &&
        ((fixture->width && fixture->width != (int32_t)fixture->size.width) ||
         (fixture->height && fixture->height != (int32_t)fixture->size.height))) {
        fixture->callback_ns = 0;
        fixture->frame_time = 0;
        report(fixture);
        exit(EXIT_FAILURE);
    }
    // Allow the initial map before fullscreen is confirmed. A state change
    // gets a fresh commit and callback, so an earlier callback cannot qualify it.
    if (!fixture->submitted || fixture->committed_fullscreen != fixture->fullscreen) {
        if (fixture->callback)
            wl_callback_destroy(fixture->callback);
        if (!fixture->submitted) {
            xdg_surface_set_window_geometry(xdg_surface, 0, 0, fixture->size.width, fixture->size.height);
            wl_surface_attach(fixture->surface, fixture->buffers[fixture->pattern], 0, 0);
        }
        fixture->submitted = true;
        fixture->committed_fullscreen = fixture->fullscreen;
        fixture->callback_ns = 0;
        fixture->frame_time = 0;
        wl_surface_damage(fixture->surface, 0, 0, fixture->size.width, fixture->size.height);
        fixture->callback = wl_surface_frame(fixture->surface);
        wl_callback_add_listener(fixture->callback, &frame_listener, fixture);
        fixture->commit_ns = monotonic_ns();
        wl_surface_commit(fixture->surface);
    }
    report(fixture);
}

static const struct xdg_surface_listener surface_listener = { .configure = configure };

static void toplevel_configure(void *data, struct xdg_toplevel *toplevel,
                               int32_t width, int32_t height, struct wl_array *states)
{
    (void)toplevel;
    struct fixture *fixture = data;
    fixture->width = width;
    fixture->height = height;
    fixture->fullscreen = false;
    uint32_t *state;
    wl_array_for_each(state, states)
        if (*state == XDG_TOPLEVEL_STATE_FULLSCREEN)
            fixture->fullscreen = true;
}

static void toplevel_close(void *data, struct xdg_toplevel *toplevel)
{
    (void)data;
    (void)toplevel;
    exit(EXIT_FAILURE);
}

static const struct xdg_toplevel_listener toplevel_listener = {
    .configure = toplevel_configure, .close = toplevel_close,
};

static void released(void *data, struct wl_buffer *buffer)
{
    (void)buffer;
    ((struct paint_buffer *)data)->busy = false;
}

static const struct wl_buffer_listener buffer_listener = { .release = released };

static struct wl_buffer *paint_pattern(struct fixture *fixture, bool challenge, unsigned pattern)
{
    const struct lab_size size = fixture->size;
    const size_t length = size.bytes;
    int fd = memfd_create("oe-lab-frame", MFD_CLOEXEC);
    if (fd < 0 || ftruncate(fd, (off_t)length) < 0)
        exit(EXIT_FAILURE);
    uint32_t *pixels = mmap(NULL, length, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    if (pixels == MAP_FAILED)
        exit(EXIT_FAILURE);
    // wl_shm XRGB8888 is little endian. The high byte is unused.
    const uint32_t colors[][4] = {
        {0xffff0000, 0xff00ff00, 0xff0000ff, 0xffffffff},
        {0xff0000ff, 0xffffffff, 0xff00ff00, 0xffff0000},
    };
    for (unsigned y = 0; y < size.height; ++y) {
        for (unsigned x = 0; x < size.width; ++x) {
            uint32_t color = fixture->benchmark ? lab_pixel(size, fixture->workload, 0, x, y) :
                colors[challenge][(2 * (y >= size.height / 2) + (x >= size.width / 2) + pattern) % 4];
            pixels[y * size.width + x] = htole32(color);
        }
    }
    struct wl_shm_pool *pool = wl_shm_create_pool(fixture->shm, fd, (int)length);
    if (!pool)
        exit(EXIT_FAILURE);
    struct wl_buffer *buffer = wl_shm_pool_create_buffer(
        pool, 0, size.width, size.height, size.stride, WL_SHM_FORMAT_XRGB8888);
    wl_shm_pool_destroy(pool);
    close(fd);
    if (!buffer)
        exit(EXIT_FAILURE);
    if (fixture->benchmark) {
        struct paint_buffer *slot = &fixture->paint[pattern];
        *slot = (struct paint_buffer){ .buffer = buffer, .pixels = pixels };
        wl_buffer_add_listener(buffer, &buffer_listener, slot);
    } else {
        munmap(pixels, length);
    }
    return buffer;
}

static struct wl_buffer *paint(struct wl_shm *shm, bool challenge)
{
    struct fixture fixture = { .shm = shm };
    if (!lab_size(NULL, &fixture.size))
        exit(EXIT_FAILURE);
    return paint_pattern(&fixture, challenge, 0);
}

static bool next_workload(struct fixture *fixture, uint32_t sample)
{
    const uint32_t sequence = sample & ~FINAL_SAMPLE;
    if (sample == fixture->sample)
        return true; // Redamage the same buffer for the armed capture request.
    if (!sequence || sequence != (fixture->sample & ~FINAL_SAMPLE) + 1 ||
        (fixture->sample & FINAL_SAMPLE))
        return false;
    const unsigned index = 1 - fixture->pattern;
    struct paint_buffer *slot = &fixture->paint[index];
    if (slot->busy)
        return false;
    const struct lab_size size = fixture->size;
    if (fixture->workload != STATIC_DESKTOP) {
        for (unsigned y = 0; y < size.height; ++y)
            for (unsigned x = 0; x < size.width; ++x)
                slot->pixels[y * size.width + x] = htole32(lab_pixel(size, fixture->workload, sample, x, y));
    } else {
        slot->pixels[0] = htole32(lab_pixel(size, STATIC_DESKTOP, sample, 0, 0));
        slot->pixels[1] = htole32(lab_pixel(size, STATIC_DESKTOP, sample, 1, 0));
        slot->pixels[size.bytes / 4 - 2] = slot->pixels[0];
        slot->pixels[size.bytes / 4 - 1] = slot->pixels[1];
    }
    fixture->sample = sample;
    fixture->pattern = index;
    slot->busy = true;
    wl_surface_attach(fixture->surface, slot->buffer, 0, 0);
    return true;
}

static void commit_fixture(struct fixture *fixture, unsigned char acknowledgement)
{
    fixture->acknowledgement = acknowledgement;
    wl_surface_damage(fixture->surface, 0, 0, fixture->size.width, fixture->size.height);
    fixture->callback = wl_surface_frame(fixture->surface);
    wl_callback_add_listener(fixture->callback, &frame_listener, fixture);
    fixture->commit_ns = monotonic_ns();
    wl_surface_commit(fixture->surface);
}

static bool fixture_failure(const struct fixture *fixture, const char *code, const char *stage,
                            const char *detail, long long deadline)
{
    const long long now = monotonic_ns();
    if (fixture->benchmark)
        lab_frame_failure(code, stage, "LOCAL", fixture->sample & ~FINAL_SAMPLE,
                          LAB_UNKNOWN, LAB_UNKNOWN, fixture->size.bytes, now,
                          now < deadline ? (uint64_t)(deadline - now) : 0, detail);
    return false;
}

static bool stream_fixture(struct wl_display *display, struct fixture *fixture, unsigned duration)
{
    uint8_t sample_bytes[sizeof(uint32_t)];
    size_t sample_read = 0;
    bool reading_sample = false;
    uint32_t pending_sample = 0;
    // Include fixture mapping, producer/encoder startup and terminal drain.
    const long long deadline = monotonic_ns() + (duration ? duration + 60 : 190) * 1000000000LL;
    while (monotonic_ns() < deadline) {
        if (wl_display_dispatch_pending(display) < 0)
            return fixture_failure(fixture, "FRAME_CAPTURE_FAILED", "fixture_wayland", "IO", deadline);
        if (pending_sample && !fixture->paint[1 - fixture->pattern].busy) {
            if (!next_workload(fixture, pending_sample))
                return false;
            commit_fixture(fixture, 'B');
            pending_sample = 0;
        }
        const int flushed = wl_display_flush(display);
        if (flushed < 0 && errno != EAGAIN)
            return fixture_failure(fixture, "FRAME_CAPTURE_FAILED", "fixture_wayland", "IO", deadline);
        struct pollfd fds[] = {
            { .fd = wl_display_get_fd(display), .events = POLLIN | (flushed < 0 ? POLLOUT : 0) },
            { .fd = pending_sample ? -1 : STDIN_FILENO, .events = POLLIN },
        };
        const long long remaining = deadline - monotonic_ns();
        if (remaining <= 0)
            break;
        const int timeout = remaining < 25000000000LL ? (int)((remaining + 999999) / 1000000) : 25000;
        const int ready = poll(fds, 2, timeout);
        if (ready < 0 && errno == EINTR)
            continue;
        if (ready == 0) {
            if (monotonic_ns() >= deadline)
                break;
            return fixture_failure(fixture, "FRAME_READ_TIMEOUT", "fixture_control", "TIMEOUT", deadline);
        }
        if (ready < 0 || fds[0].revents & (POLLERR | POLLHUP))
            return fixture_failure(fixture, "FRAME_CAPTURE_FAILED", "fixture_wayland", "IO", deadline);
        if (fds[0].revents & POLLIN && wl_display_dispatch(display) < 0)
            return fixture_failure(fixture, "FRAME_CAPTURE_FAILED", "fixture_wayland", "IO", deadline);
        if (!fds[1].revents)
            continue;
        unsigned char command = 'B';
        if (!reading_sample) {
            const ssize_t count = recv(STDIN_FILENO, &command, 1, MSG_DONTWAIT);
            if (count < 0 && (errno == EAGAIN || errno == EINTR))
                continue;
            if (count != 1)
                return fixture_failure(fixture, count == 0 ? "FRAME_CHANNEL_EOF" : "FRAME_CHANNEL_IO_ERROR",
                                       "fixture_control", count == 0 ? "EOF" : "IO", deadline);
            if (command == 'Q')
                return true;
        }
        if (fixture->callback || !fixture->fullscreen)
            return false;
        if (fixture->benchmark) {
            if (command != 'B')
                return false;
            reading_sample = true;
            ssize_t count = recv(STDIN_FILENO, sample_bytes + sample_read,
                                 sizeof sample_bytes - sample_read, MSG_DONTWAIT);
            if (count < 0 && (errno == EAGAIN || errno == EINTR))
                continue;
            if (count <= 0)
                return fixture_failure(fixture, count == 0 ? "FRAME_CHANNEL_EOF" : "FRAME_CHANNEL_IO_ERROR",
                                       "fixture_control", count == 0 ? "EOF" : "IO", deadline);
            sample_read += (size_t)count;
            if (sample_read != sizeof sample_bytes)
                continue;
            reading_sample = false;
            sample_read = 0;
            uint32_t sample;
            memcpy(&sample, sample_bytes, sizeof sample);
            sample = le32toh(sample);
            if (!(sample & ~FINAL_SAMPLE))
                return false;
            if (sample != fixture->sample && fixture->paint[1 - fixture->pattern].busy) {
                pending_sample = sample;
                continue;
            }
            if (!next_workload(fixture, sample))
                return false;
        } else {
            if (command < '1' || command > '3')
                return false;
            unsigned pattern = (unsigned)(command - '1');
            if (pattern != fixture->pattern) {
                wl_surface_attach(fixture->surface, fixture->buffers[pattern], 0, 0);
                fixture->pattern = pattern;
            }
        }
        commit_fixture(fixture, command);
    }
    return fixture_failure(fixture, "FRAME_DEADLINE_EXPIRED", "fixture_control", "LIFECYCLE", deadline);
}

int main(int argc, char **argv)
{
    const bool challenge = argc == 2 && strcmp(argv[1], "--challenge") == 0;
    const bool benchmark = argc == 5 && strcmp(argv[1], "--benchmark") == 0;
    const bool streaming = benchmark || (argc == 2 && strcmp(argv[1], "--stream") == 0);
    if (argc != 1 && !challenge && !streaming)
        return EXIT_FAILURE;
    struct fixture fixture = { .benchmark = benchmark };
    unsigned duration = 0;
    if (!lab_size(benchmark ? argv[2] : NULL, &fixture.size) ||
        (benchmark && (!lab_workload(argv[3], &fixture.workload) ||
                       !lab_number(argv[4], &duration, 120) ||
                       (duration != 10 && duration != 30 && duration != 120))))
        return EXIT_FAILURE;
    struct wl_display *display = wl_display_connect(NULL);
    if (!display)
        return EXIT_FAILURE;
    struct wl_registry *registry = wl_display_get_registry(display);
    wl_registry_add_listener(registry, &registry_listener, &fixture);
    if (wl_display_roundtrip(display) < 0 || !fixture.compositor || !fixture.shm || !fixture.shell)
        return EXIT_FAILURE;

    fixture.buffers[0] = benchmark ? paint_pattern(&fixture, true, 0) :
                                     paint(fixture.shm, challenge || streaming);
    if (benchmark) {
        fixture.buffers[1] = paint_pattern(&fixture, true, 1);
        fixture.paint[0].busy = true;
    } else if (streaming) {
        for (unsigned i = 1; i < 3; ++i)
            fixture.buffers[i] = paint_pattern(&fixture, true, i);
    }
    fixture.surface = wl_compositor_create_surface(fixture.compositor);
    struct xdg_surface *surface = xdg_wm_base_get_xdg_surface(fixture.shell, fixture.surface);
    struct xdg_toplevel *toplevel = xdg_surface_get_toplevel(surface);
    xdg_surface_add_listener(surface, &surface_listener, &fixture);
    xdg_toplevel_add_listener(toplevel, &toplevel_listener, &fixture);
    struct wl_region *opaque = wl_compositor_create_region(fixture.compositor);
    wl_region_add(opaque, 0, 0, fixture.size.width, fixture.size.height);
    wl_surface_set_opaque_region(fixture.surface, opaque);
    wl_region_destroy(opaque);
    xdg_toplevel_set_app_id(toplevel, "oe-lab-fixture");
    xdg_toplevel_set_fullscreen(toplevel, NULL);
    wl_surface_commit(fixture.surface);
    if (streaming) {
        bool complete = stream_fixture(display, &fixture, duration);
        wl_display_disconnect(display);
        return complete ? EXIT_SUCCESS : EXIT_FAILURE;
    }
    while (wl_display_dispatch(display) >= 0)
        ;
    wl_display_disconnect(display);
    return EXIT_FAILURE;
}
