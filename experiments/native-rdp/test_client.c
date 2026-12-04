// SPDX-License-Identifier: MIT
#define main freerdp_acceptance_main
#define send record_ack
#include "client.c"
#undef send
#undef main

static unsigned char acknowledgement;

ssize_t record_ack(int fd, const void *data, size_t length, int flags)
{
    if (fd != 5 || length != 1 || flags != (MSG_DONTWAIT | MSG_NOSIGNAL))
        return -1;
    acknowledgement = *(const unsigned char *)data;
    return 1;
}

static void fill(BYTE *pixels, unsigned offset)
{
    const BYTE colors[] = {1, 7, 2, 4}; // B, white, G, R
    for (unsigned y = 0; y < HEIGHT; ++y) {
        for (unsigned x = 0; x < WIDTH; ++x) {
            const unsigned quadrant = 2 * (y >= HEIGHT / 2) + (x >= WIDTH / 2);
            const BYTE color = colors[(quadrant + offset) % 4];
            BYTE *pixel = pixels + (y * WIDTH + x) * 4;
            for (unsigned channel = 0; channel < 3; ++channel)
                pixel[channel] = color & (1U << channel) ? 255 : 0;
        }
    }
}

static void fill_workload(BYTE *pixels, struct lab_size size, enum workload workload, uint32_t sample)
{
    for (unsigned y = 0; y < size.height; ++y) {
        for (unsigned x = 0; x < size.width; ++x, pixels += 4) {
            uint32_t color = lab_pixel(size, workload, sample, x, y);
            pixels[0] = (BYTE)color;
            pixels[1] = (BYTE)(color >> 8);
            pixels[2] = (BYTE)(color >> 16);
            pixels[3] = 0xff; // GDI may set the ignored alpha channel.
        }
    }
}

static bool fullscreen_benchmark_pixels(void)
{
    LabClient lab = { .stream_fd = -1, .duration = 10, .workload = HIGH_ENTROPY };
    if (!lab_size("1920x1080", &lab.size))
        return false;
    BYTE *pixels = malloc(lab.size.bytes);
    if (!pixels)
        return false;
    rdpGdi gdi = { .width = 1920, .height = 1080, .stride = lab.size.stride, .primary_buffer = pixels };
    lab.base.gdi = &gdi;
    fill_workload(pixels, lab.size, lab.workload, 5);
    bool valid = end_paint(&lab.base) && lab.last_sample == 5 && !lab.frame_verified;
    // Duplicate paint notifications and partial rectangles cannot complete verification.
    valid = valid && end_paint(&lab.base) && lab.last_sample == 5;
    fill_workload(pixels, lab.size, lab.workload, 9 | FINAL_SAMPLE);
    pixels[lab.size.bytes / 2] ^= 1;
    valid = valid && end_paint(&lab.base) && lab.last_sample == 5;
    pixels[lab.size.bytes / 2] ^= 1;
    --gdi.stride;
    valid = valid && !end_paint(&lab.base);
    ++gdi.stride;
    valid = valid && end_paint(&lab.base) && lab.last_sample == (9 | FINAL_SAMPLE) && lab.frame_verified;
    free(pixels);
    return valid;
}

static BOOL draw_bitmap_rows(rdpContext *context, const BITMAP_UPDATE *bitmap)
{
    const BITMAP_DATA *region = bitmap->rectangles;
    for (unsigned y = 0; y < region->height; ++y) {
        memcpy(context->gdi->primary_buffer + (y + region->destTop) * context->gdi->stride,
               region->bitmapDataStream + (region->height - 1 - y) * region->width * 4,
               region->width * 4);
    }
    return TRUE;
}

static bool paint_bitmap_rows(LabClient *lab, BYTE *pixels, uint32_t sample, unsigned top, unsigned rows)
{
    const unsigned width = lab->size.width;
    BYTE *dest = pixels;
    for (unsigned y = top + rows; y > top; --y) {
        for (unsigned x = 0; x < width; ++x, dest += 4) {
            const uint32_t color = lab_pixel(lab->size, lab->workload, sample, x, y - 1);
            dest[0] = (BYTE)color;
            dest[1] = (BYTE)(color >> 8);
            dest[2] = (BYTE)(color >> 16);
            dest[3] = 0xff;
        }
    }
    BITMAP_DATA rectangle = {
        .destTop = top, .destRight = width - 1, .destBottom = top + rows - 1,
        .width = width, .height = rows, .bitsPerPixel = 32,
        .bitmapLength = width * rows * 4, .bitmapDataStream = pixels,
    };
    const BITMAP_UPDATE update = { .number = 1, .rectangles = &rectangle };
    return measure_bitmap_update(&lab->base, &update);
}

static bool fragmented_benchmark_updates(void)
{
    static BYTE pixels[WIDTH * HEIGHT * 4], canvas[WIDTH * HEIGHT * 4];
    rdpGdi gdi = { .width = WIDTH, .height = HEIGHT, .stride = WIDTH * 4, .primary_buffer = canvas };
    LabClient lab = { .duration = 10, .workload = HIGH_ENTROPY, .original_bitmap_update = draw_bitmap_rows };
    if (!lab_size(NULL, &lab.size))
        return false;
    lab.base.gdi = &gdi;
    const unsigned half = HEIGHT / 2;
    const uint32_t terminal = 4 | FINAL_SAMPLE;
    // FreeRDP calls BitmapUpdate after Fast-Path reassembly. Distinct bitmap
    // updates can still paint different regions of the same benchmark sample.
    return paint_bitmap_rows(&lab, pixels, 1, 0, half) && end_paint(&lab.base) &&
           lab.last_sample == 0 && lab.incomplete_observations == 1 &&
           paint_bitmap_rows(&lab, pixels, 1, half, half) && end_paint(&lab.base) &&
           lab.last_sample == 1 && end_paint(&lab.base) && lab.repeated_observations == 1 &&
           paint_bitmap_rows(&lab, pixels, terminal, 0, half) && end_paint(&lab.base) &&
           !lab.frame_verified && lab.incomplete_observations == 2 &&
           paint_bitmap_rows(&lab, pixels, terminal, half, half) && end_paint(&lab.base) &&
           lab.frame_verified && lab.last_sample == terminal &&
           end_paint(&lab.base) && lab.repeated_observations == 2 &&
           paint_bitmap_rows(&lab, pixels, terminal, 0, half) && end_paint(&lab.base) &&
           lab.repeated_observations == 3 && lab.last_sample == terminal &&
           paint_bitmap_rows(&lab, pixels, 1, 0, HEIGHT) && !end_paint(&lab.base) &&
           lab.sequence_regressions == 1 && lab.last_sample == terminal &&
           lab.paint_callbacks == 8 && lab.graphics_updates == 6;
}

static bool original_error_source(void)
{
    FILE *out = tmpfile();
    if (!out)
        return false;
    bool ok = configure_library_diagnostics();
    wLog *log = WLog_Get("com.freerdp.core.fastpath");
    const char *path = "/private/build/fastpath.c";
    const char *message = "private value";
    receive_errors.active = false;
    ok = ok && WLog_PrintTextMessage(log, WLOG_ERROR, 10, path, "fixture", "%s", message);
    receive_errors.active = true;
    ok = ok && WLog_PrintTextMessage(log, WLOG_ERROR, 13, "/private/unknown.c", "fixture", "%s", message);
    for (unsigned i = 1; i <= 10; ++i)
        ok = ok && WLog_PrintTextMessage(log, WLOG_ERROR, i, path, "fixture", "%s", message);
    receive_errors.active = false;
    report_library_errors(out);
    rewind(out);
    char record[256] = {0};
    ok = ok && fgets(record, sizeof(record), out) &&
         strcmp(record, "BENCH_FREERDP_SOURCE=fastpath:1,fastpath:2,fastpath:3,fastpath:4,"
                        "fastpath:5,fastpath:6,fastpath:7,fastpath:8\n") == 0 &&
         fgetc(out) == EOF;
    fclose(out);
    return ok;
}

int main(void)
{
    static BYTE pixels[WIDTH * HEIGHT * 4];
    rdpGdi framebuffer = { .width = WIDTH, .height = HEIGHT, .stride = WIDTH * 4,
                           .primary_buffer = pixels };
    LabClient lab = { .stream_fd = 5 };
    if (!lab_size(NULL, &lab.size))
        return EXIT_FAILURE;
    lab.base.gdi = &framebuffer;
    for (unsigned pattern = 0; pattern < 3; ++pattern) {
        fill(pixels, (pattern + 1) % 3);
        if (!end_paint(&lab.base) || lab.stream_verified != pattern)
            return EXIT_FAILURE;
        fill(pixels, pattern);
        pixels[sizeof(pixels) - 4] ^= 1;
        if (!end_paint(&lab.base) || lab.stream_verified != pattern)
            return EXIT_FAILURE;
        pixels[sizeof(pixels) - 4] ^= 1;
        if (!end_paint(&lab.base) || acknowledgement != '1' + pattern ||
            lab.frame_verified != (pattern == 2))
            return EXIT_FAILURE;
    }
    return fullscreen_benchmark_pixels() && fragmented_benchmark_updates() &&
           original_error_source() ? EXIT_SUCCESS : EXIT_FAILURE;
}
