// SPDX-License-Identifier: MIT
#ifndef OE_LAB_FRAME_H
#define OE_LAB_FRAME_H

#include <stdbool.h>
#include <inttypes.h>
#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>

enum { WIDTH = 320, HEIGHT = 240, STRIDE = WIDTH * 4, PAYLOAD = STRIDE * HEIGHT };
enum { MAX_SAMPLE_RATE = 240 };
#define FINAL_SAMPLE UINT32_C(0x80000000)
#define LAB_UNKNOWN UINT64_MAX

static inline void lab_diagnostic_number(char text[21], uint64_t value)
{
    if (value == LAB_UNKNOWN)
        strcpy(text, "-");
    else
        snprintf(text, 21, "%" PRIu64, value);
}

static inline void lab_frame_failure(const char *code, const char *stage, const char *direction,
                                     uint64_t sequence, uint64_t expected, uint64_t transferred,
                                     uint64_t frame_bytes, uint64_t now, uint64_t remaining, const char *detail)
{
    char seq[21], want[21], count[21], left[21];
    lab_diagnostic_number(seq, sequence);
    lab_diagnostic_number(want, expected);
    lab_diagnostic_number(count, transferred);
    lab_diagnostic_number(left, remaining);
    fprintf(stderr, "BENCH_FRAME_FAILURE=%s,%s,%s,-,%s,%s,%s,%" PRIu64 ",%" PRIu64 ",%s,%s\n",
            code, stage, direction, seq, want, count, frame_bytes, now, left, detail);
}

struct lab_size {
    unsigned width, height, stride, bytes;
};

static inline bool lab_size(const char *value, struct lab_size *out)
{
    static const unsigned sizes[][2] = {
        {320, 240}, {640, 480}, {1280, 720}, {1920, 1080}, {2560, 1440}, {3840, 2160},
    };
    for (size_t i = 0; i < sizeof sizes / sizeof sizes[0]; ++i) {
        unsigned w = sizes[i][0], h = sizes[i][1];
        char name[16];
        snprintf(name, sizeof name, "%ux%u", w, h);
        if (!value ? i == 0 : strcmp(value, name) == 0) {
            // Every allowlisted product fits Wayland's signed 32-bit pool and stride.
            *out = (struct lab_size){w, h, w * 4, w * h * 4};
            return true;
        }
    }
    return false;
}

static inline bool lab_desktop_size(const char *value, struct lab_size *out)
{
    if (!value || strcmp(value, "1280x720") == 0)
        return lab_size("1280x720", out);
    if (strcmp(value, "1024x768") == 0) {
        *out = (struct lab_size){1024, 768, 1024 * 4, 1024 * 768 * 4};
        return true;
    }
    return false;
}

enum workload { STATIC_DESKTOP, WINDOW_MOVEMENT, TEXT_UI, ANIMATION, HIGH_ENTROPY };

static inline bool lab_workload(const char *name, enum workload *result)
{
    const char *const names[] = {"static", "movement", "text", "animation", "entropy"};
    for (size_t i = 0; name && i < sizeof names / sizeof names[0]; ++i) {
        if (strcmp(name, names[i]) == 0) {
            *result = (enum workload)i;
            return true;
        }
    }
    return false;
}

static inline bool lab_number(const char *value, unsigned *number, unsigned max)
{
    unsigned result = 0;
    if (!value || !*value)
        return false;
    for (; *value; ++value) {
        unsigned digit = (unsigned)(*value - '0');
        if (digit > 9 || digit > max || result > (max - digit) / 10)
            return false;
        result = result * 10 + digit;
    }
    *number = result;
    return true;
}

static inline uint32_t lab_pixel(struct lab_size size, enum workload workload, uint32_t sample,
                                 unsigned x, unsigned y)
{
    // Two 24-bit pixels carry the same sequence and check bits at opposite corners.
    const size_t index = (size_t)y * size.width + x;
    const size_t count = size.bytes / 4;
    if (index == 0 || index == count - 2)
        return sample & UINT32_C(0xffffff);
    if (index == 1 || index == count - 1)
        return ((sample >> 24) & 255) | ((sample ^ (sample >> 16) ^ 0x6db3u) & 0xffffu) << 8;
    const uint32_t seq = sample & ~FINAL_SAMPLE;
    const bool panel = x >= 24 && y >= 24 && x < size.width - 24 && y < size.height - 24;
    switch (workload) {
    case STATIC_DESKTOP:
        return y < 20 ? 0x405368 : panel ? (y < 46 ? 0xb7c3d0 : 0xe5edf5) : 0x24374a;
    case WINDOW_MOVEMENT: {
        unsigned left = (seq * 7) % (size.width / 2);
        unsigned top = (seq * 3) % (size.height / 2);
        if (x >= left && x < left + size.width / 2 && y >= top && y < top + size.height / 2)
            return y - top < 18 ? 0xc0d4ea : 0x748db0;
        return panel ? 0x344d65 : 0x24374a;
    }
    case TEXT_UI:
        if (x > size.width - 80 && y < 32)
            return (x / 8 + seq) % 7 < 3 ? 0x346488 : 0xf2f6ff;
        if (panel && y % 18 > 4 && y % 18 < 14 && x % 9 < 6 &&
            ((x / 3 + y / 4) ^ (x / 9 + y / 18)) % 7 < 4)
            return 0x16222e;
        return panel ? 0xf2f6ff : 0xc2cedb;
    case ANIMATION:
        return (((x + seq * 4) / 16) & 255) << 16 |
               (((y + seq * 3) / 12) & 255) << 8 |
               (((x + y + seq * 19) / 8) & 255);
    case HIGH_ENTROPY: {
        uint32_t n = (uint32_t)index + seq * UINT32_C(0x9e3779b9);
        n = (n ^ (n >> 16)) * UINT32_C(0x7feb352d);
        n = (n ^ (n >> 15)) * UINT32_C(0x846ca68b);
        return (n ^ (n >> 16)) & UINT32_C(0xffffff);
    }
    }
    return 0;
}

static inline uint32_t lab_rgb(const uint8_t *pixel)
{
    return pixel[0] | (uint32_t)pixel[1] << 8 | (uint32_t)pixel[2] << 16;
}

static inline uint32_t lab_sample(const uint8_t *pixels, struct lab_size size)
{
    uint32_t low = lab_rgb(pixels), high = lab_rgb(pixels + 4);
    uint32_t sample = low | (high & 255) << 24;
    if (high != lab_pixel(size, STATIC_DESKTOP, sample, 1, 0)
        || low != lab_rgb(pixels + size.bytes - 8) || high != lab_rgb(pixels + size.bytes - 4))
        return 0;
    return sample;
}

static inline bool lab_verify_pixels(const uint8_t *pixels, struct lab_size size,
                                     enum workload workload, uint32_t sample)
{
    for (unsigned y = 0; y < size.height; ++y)
        for (unsigned x = 0; x < size.width; ++x, pixels += 4)
            if (lab_rgb(pixels) != lab_pixel(size, workload, sample, x, y))
                return false;
    return true;
}

#endif
