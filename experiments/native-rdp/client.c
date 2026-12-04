// SPDX-License-Identifier: MIT
/* A display-free FreeRDP client that checks its decoded framebuffer. */
#include <inttypes.h>
#include <stdbool.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/vfs.h>
#include <time.h>
#include <unistd.h>

#include <freerdp/freerdp.h>
#include <freerdp/error.h>
#include <freerdp/gdi/gdi.h>
#include <freerdp/settings.h>
#include <openssl/pem.h>
#include <openssl/x509v3.h>
#include <winpr/synch.h>
#include <winpr/sysinfo.h>
#include <winpr/wlog.h>

#include "../../tools/oe-lab-frame.h"

enum { PORT = 13389, TOKEN_SIZE = 48, RDP_TLS = 1 };
static const char endpoint[] = "127.0.0.1";

/* Retain only fixed source identifiers from synchronous library errors. */
enum { MAX_ERROR_SITES = 8 };
struct error_site { const char *name; size_t line; };
static _Thread_local struct {
    bool active;
    unsigned count;
    struct error_site sites[MAX_ERROR_SITES];
} receive_errors;

static BOOL record_library_error(const wLogMessage *msg)
{
    static const char *const files[] = {
        "freerdp", "fastpath", "update", "transport", "rdp", "gdi",
        "bitmap", "surface", "channels", "bulk", "orders", "gcc", "mcs",
    };
    if (!receive_errors.active || receive_errors.count == MAX_ERROR_SITES ||
        !msg->FileName || !msg->LineNumber || msg->LineNumber > 99999)
        return TRUE;
    const char *slash = strrchr(msg->FileName, '/');
    const char *file = slash ? slash + 1 : msg->FileName;
    for (size_t i = 0; i < sizeof(files) / sizeof(*files); ++i) {
        const size_t length = strlen(files[i]);
        if (strncmp(file, files[i], length) == 0 && strcmp(file + length, ".c") == 0) {
            receive_errors.sites[receive_errors.count++] =
                (struct error_site){ files[i], msg->LineNumber };
            break;
        }
    }
    return TRUE;
}

static bool configure_library_diagnostics(void)
{
    wLog *root = WLog_GetRoot();
    wLogCallbacks callbacks = { .message = record_library_error };
    return root && WLog_SetLogAppenderType(root, WLOG_APPENDER_CALLBACK) &&
           WLog_ConfigureAppender(WLog_GetLogAppender(root), "callbacks", &callbacks) &&
           WLog_SetLogLevel(root, WLOG_ERROR);
}

static void report_library_errors(FILE *out)
{
    if (!receive_errors.count)
        return;
    fputs("BENCH_FREERDP_SOURCE=", out);
    for (unsigned i = 0; i < receive_errors.count; ++i)
        fprintf(out, "%s%s:%zu", i ? "," : "", receive_errors.sites[i].name,
                receive_errors.sites[i].line);
    fputc('\n', out);
}

typedef struct {
    rdpContext base;
    X509 *pin;
    bool tls_verified;
    bool tls_rejected;
    bool activated;
    bool challenge;
    bool frame_verified;
    unsigned stream_verified;
    int stream_fd;
    struct lab_size size;
    enum workload workload;
    unsigned duration;
    uint32_t last_sample;
    unsigned long long paint_callbacks;
    unsigned long long graphics_updates;
    unsigned long long repeated_observations;
    unsigned long long incomplete_observations;
    unsigned sequence_regressions;
    unsigned invalid_observations;
    bool failure_reported;
    long long connecting_ns;
    pEndPaint original_end_paint;
    pBitmapUpdate original_bitmap_update;
    pSurfaceBits original_surface_bits;
    long long draw_ns;
} LabClient;

static int verify_certificate(freerdp *instance, const BYTE *data, size_t length,
                              const char *host, UINT16 port, DWORD flags)
{
    LabClient *lab = (LabClient *)instance->context;
    bool verified = false;
    if (data && host && strcmp(host, endpoint) == 0 && port == PORT &&
        !(flags & (VERIFY_CERT_FLAG_GATEWAY | VERIFY_CERT_FLAG_REDIRECT |
                   VERIFY_CERT_FLAG_LEGACY)) && length > 0 && length <= 8192) {
        BIO *bio = BIO_new_mem_buf(data, (int)length);
        X509 *cert = bio ? PEM_read_bio_X509(bio, NULL, NULL, NULL) : NULL;
        verified = cert && X509_cmp(cert, lab->pin) == 0 &&
                   X509_check_ip_asc(cert, endpoint, 0) == 1 &&
                   X509_cmp_current_time(X509_get0_notBefore(cert)) < 0 &&
                   X509_cmp_current_time(X509_get0_notAfter(cert)) > 0;
        X509_free(cert);
        BIO_free(bio);
    }
    lab->tls_verified = verified;
    lab->tls_rejected = !verified;
    if (freerdp_settings_get_uint32(lab->base.settings, FreeRDP_SelectedProtocol) == RDP_TLS) {
        fputs("RDP_NEGOTIATION_STATUS=TLS_SELECTED\n", stderr);
    }
    fputs(verified ? "TLS_HANDSHAKE_STATUS=PIN_VERIFIED\n" :
                     "TLS_HANDSHAKE_STATUS=PIN_REJECTED\n", stderr);
    /* ExternalCertificateManagement requires a negative status to reject. */
    return verified ? 2 : -1;
}

static long long monotonic_ns(void)
{
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now) != 0)
        return -1;
    return (long long)now.tv_sec * 1000000000LL + now.tv_nsec;
}

static void client_failure(LabClient *lab, const char *code, const char *detail, uint64_t remaining)
{
    if (!lab->duration || lab->failure_reported)
        return;
    lab->failure_reported = true;
    const uint32_t last = lab->last_sample & ~FINAL_SAMPLE;
    const long long now = monotonic_ns();
    if (now >= 0)
        lab_frame_failure(code, "client_receive", "LOCAL", last ? last : LAB_UNKNOWN,
                          LAB_UNKNOWN, LAB_UNKNOWN, lab->size.bytes, (uint64_t)now, remaining, detail);
}

static BOOL measure_bitmap_update(rdpContext *context, const BITMAP_UPDATE *bitmap)
{
    LabClient *lab = (LabClient *)context;
    ++lab->graphics_updates;
    const long long start = monotonic_ns();
    BOOL drawn = lab->original_bitmap_update(context, bitmap);
    const long long end = monotonic_ns();
    if (!drawn || start < 0 || end < start) {
        client_failure(lab, "FRAME_CLIENT_RECEIVE_FAILED", "DRAW", LAB_UNKNOWN);
        return FALSE;
    }
    lab->draw_ns += end - start;
    return drawn;
}

static BOOL measure_surface_bits(rdpContext *context, const SURFACE_BITS_COMMAND *surface)
{
    LabClient *lab = (LabClient *)context;
    ++lab->graphics_updates;
    const long long start = monotonic_ns();
    BOOL drawn = lab->original_surface_bits(context, surface);
    const long long end = monotonic_ns();
    if (!drawn || start < 0 || end < start) {
        client_failure(lab, "FRAME_CLIENT_RECEIVE_FAILED", "DRAW", LAB_UNKNOWN);
        return FALSE;
    }
    lab->draw_ns += end - start;
    return drawn;
}

static BOOL verify_benchmark(LabClient *lab, const BYTE *pixels)
{
    const uint32_t sample = lab_sample(pixels, lab->size);
    const uint32_t sequence = sample & ~FINAL_SAMPLE;
    const long long start = sequence && sample != lab->last_sample ? monotonic_ns() : 0;
    if (!sequence || !lab_verify_pixels(pixels, lab->size, lab->workload, sample)) {
        ++lab->incomplete_observations;
        return TRUE; // The framebuffer can still contain pieces of different samples.
    }
    if (sample == lab->last_sample) {
        ++lab->repeated_observations;
        return TRUE;
    }
    const long long verified = monotonic_ns();
    if (sequence < (lab->last_sample & ~FINAL_SAMPLE)) {
        ++lab->sequence_regressions;
        client_failure(lab, "FRAME_SEQUENCE_INVALID", "SEQUENCE", LAB_UNKNOWN);
        return FALSE;
    }
    if (sequence == (lab->last_sample & ~FINAL_SAMPLE) ||
        sequence > lab->duration * MAX_SAMPLE_RATE + 1 || lab->frame_verified ||
        start < 0 || verified < start) {
        ++lab->invalid_observations;
        client_failure(lab, "FRAME_CLIENT_RECEIVE_FAILED", "VERIFICATION", LAB_UNKNOWN);
        return FALSE;
    }
    lab->last_sample = sample;
    fprintf(stderr, "BENCH_VERIFIED=%u,%lld,%lld,%u,%lld\n",
            sequence, verified, verified - start, !!(sample & FINAL_SAMPLE), lab->draw_ns);
    lab->draw_ns = 0;
    lab->frame_verified = (sample & FINAL_SAMPLE) != 0;
    return TRUE;
}

static BOOL end_paint(rdpContext *context)
{
    LabClient *lab = (LabClient *)context;
    if (lab->duration)
        ++lab->paint_callbacks;
    if (lab->original_end_paint && !lab->original_end_paint(context)) {
        if (lab->duration)
            ++lab->invalid_observations;
        client_failure(lab, "FRAME_CLIENT_RECEIVE_FAILED", "PAINT", LAB_UNKNOWN);
        return FALSE;
    }
    rdpGdi *gdi = context->gdi;
    if (!gdi || !gdi->primary_buffer || gdi->width != (INT32)lab->size.width || gdi->height != (INT32)lab->size.height ||
        gdi->stride != lab->size.stride) {
        if (lab->duration)
            ++lab->invalid_observations;
        client_failure(lab, "FRAME_GEOMETRY_INVALID", "DIMENSIONS", LAB_UNKNOWN);
        return FALSE;
    }
    static const BYTE rgbw[][3] = {{0, 0, 255}, {0, 255, 0}, {255, 0, 0}, {255, 255, 255}};
    static const BYTE challenge[][3] = {{255, 0, 0}, {255, 255, 255}, {0, 255, 0}, {0, 0, 255}};
    if (lab->duration)
        return verify_benchmark(lab, gdi->primary_buffer);
    if (lab->frame_verified)
        return TRUE;
    const BYTE (*colors)[3] = lab->challenge || lab->stream_fd >= 0 ? challenge : rgbw;
    for (unsigned y = 0; y < lab->size.height; ++y) {
        for (unsigned x = 0; x < lab->size.width; ++x) {
            const BYTE *pixel = gdi->primary_buffer + y * gdi->stride + x * 4;
            const unsigned quadrant = 2 * (y >= lab->size.height / 2) + (x >= lab->size.width / 2);
            if (memcmp(pixel, colors[(quadrant + lab->stream_verified) % 4], sizeof(colors[quadrant])) != 0) {
                return TRUE; /* The full image may require multiple bitmap rectangles. */
            }
        }
    }
    if (lab->stream_fd >= 0) {
        struct timespec now;
        if (clock_gettime(CLOCK_MONOTONIC, &now) != 0)
            return FALSE;
        const unsigned char ack = '1' + lab->stream_verified;
        if (send(lab->stream_fd, &ack, 1, MSG_DONTWAIT | MSG_NOSIGNAL) != 1)
            return FALSE;
        ++lab->stream_verified;
        fprintf(stderr, "STREAM_VERIFIED=%u,%lld\n", lab->stream_verified,
                (long long)now.tv_sec * 1000000000LL + now.tv_nsec);
        lab->frame_verified = lab->stream_verified == 3;
    } else {
        lab->frame_verified = true;
    }
    return TRUE;
}

static BOOL activated(freerdp *instance)
{
    LabClient *lab = (LabClient *)instance->context;
    lab->activated = true;
    rdpSettings *settings = lab->base.settings;
    if (!lab->tls_verified ||
        freerdp_settings_get_uint32(settings, FreeRDP_SelectedProtocol) != RDP_TLS ||
        freerdp_settings_get_uint32(settings, FreeRDP_DesktopWidth) != lab->size.width ||
        freerdp_settings_get_uint32(settings, FreeRDP_DesktopHeight) != lab->size.height ||
        !gdi_init(instance, PIXEL_FORMAT_BGRA32)) {
        return FALSE;
    }
    lab->original_end_paint = lab->base.update->EndPaint;
    lab->base.update->EndPaint = end_paint;
    fputs("RDP_ACTIVATION_STATUS=CLIENT_ACTIVE\n", stderr);
    if (lab->duration) {
        lab->original_bitmap_update = lab->base.update->BitmapUpdate;
        if (lab->original_bitmap_update)
            lab->base.update->BitmapUpdate = measure_bitmap_update;
        lab->original_surface_bits = lab->base.update->SurfaceBits;
        if (lab->original_surface_bits)
            lab->base.update->SurfaceBits = measure_surface_bits;
        const long long now = monotonic_ns();
        if (lab->connecting_ns < 0 || now < lab->connecting_ns)
            return FALSE;
        fprintf(stderr, "BENCH_CLIENT_ACTIVE=%lld,%lld\n", lab->connecting_ns, now);
    }
    return TRUE;
}

static BOOL configure(rdpSettings *settings, const char *username, const char *token, struct lab_size size)
{
    return freerdp_settings_set_string(settings, FreeRDP_ServerHostname, endpoint) &&
           freerdp_settings_set_uint32(settings, FreeRDP_ServerPort, PORT) &&
           freerdp_settings_set_string(settings, FreeRDP_Username, username) &&
           freerdp_settings_set_string(settings, FreeRDP_Domain, "") &&
           freerdp_settings_set_string(settings, FreeRDP_Password, token) &&
           freerdp_settings_set_uint32(settings, FreeRDP_DesktopWidth, size.width) &&
           freerdp_settings_set_uint32(settings, FreeRDP_DesktopHeight, size.height) &&
           freerdp_settings_set_uint32(settings, FreeRDP_ColorDepth, 32) &&
           freerdp_settings_set_bool(settings, FreeRDP_AutoLogonEnabled, TRUE) &&
           freerdp_settings_set_bool(settings, FreeRDP_ExternalCertificateManagement, TRUE) &&
           freerdp_settings_set_bool(settings, FreeRDP_NegotiateSecurityLayer, TRUE) &&
           freerdp_settings_set_bool(settings, FreeRDP_TlsSecurity, TRUE) &&
           freerdp_settings_set_bool(settings, FreeRDP_RdpSecurity, FALSE) &&
           freerdp_settings_set_bool(settings, FreeRDP_NlaSecurity, FALSE) &&
           freerdp_settings_set_bool(settings, FreeRDP_RdstlsSecurity, FALSE) &&
           freerdp_settings_set_bool(settings, FreeRDP_AadSecurity, FALSE) &&
           freerdp_settings_set_bool(settings, FreeRDP_ExtSecurity, FALSE) &&
           freerdp_settings_set_bool(settings, FreeRDP_SupportGraphicsPipeline, FALSE) &&
           freerdp_settings_set_bool(settings, FreeRDP_RemoteFxCodec, FALSE) &&
           freerdp_settings_set_bool(settings, FreeRDP_NSCodec, FALSE) &&
           freerdp_settings_set_bool(settings, FreeRDP_RedirectClipboard, FALSE) &&
           freerdp_settings_set_bool(settings, FreeRDP_DeviceRedirection, FALSE) &&
           freerdp_settings_set_bool(settings, FreeRDP_SupportDynamicChannels, FALSE) &&
           freerdp_settings_set_bool(settings, FreeRDP_AutoReconnectionEnabled, FALSE);
}

static bool receive_frame(LabClient *lab)
{
    const UINT64 deadline = GetTickCount64() + (lab->duration ? (lab->duration + 12) * 1000 : 5000);
    UINT64 now;
    while (!lab->frame_verified && (now = GetTickCount64()) < deadline) {
        HANDLE events[32];
        const DWORD count = freerdp_get_event_handles(&lab->base, events, 32);
        const UINT64 remaining = deadline - now;
        const char *detail = NULL;
        if (count == 0 || count > 32)
            detail = "EVENT_HANDLES";
        else if (WaitForMultipleObjects(count, events, FALSE, remaining < 200 ? (DWORD)remaining : 200) == WAIT_FAILED)
            detail = "EVENT_WAIT";
        else {
            receive_errors.count = 0;
            receive_errors.active = lab->duration != 0;
            const BOOL handled = freerdp_check_event_handles(&lab->base);
            receive_errors.active = false;
            if (!handled) {
                const UINT32 last_error = freerdp_get_last_error(&lab->base);
                const UINT32 error_info = freerdp_error_info(lab->base.instance);
                fprintf(stderr, "BENCH_FREERDP_ERROR=%" PRIu32 ",%" PRIu32 "\n", last_error, error_info);
                report_library_errors(stderr);
                detail = last_error == FREERDP_ERROR_CONNECT_TRANSPORT_FAILED
                    ? "CLIENT_TRANSPORT" : "EVENT_PROCESSING";
            }
        }
        if (detail) {
            now = GetTickCount64();
            client_failure(lab, "FRAME_CLIENT_RECEIVE_FAILED", detail,
                           now < deadline ? (deadline - now) * 1000000 : 0);
            return false;
        }
    }
    if (!lab->frame_verified)
        client_failure(lab, "FRAME_DEADLINE_EXPIRED", "LIFECYCLE", 0);
    return lab->activated && lab->frame_verified;
}

int main(int argc, char **argv)
{
    char directory[16];
    struct statfs fs;
    const bool challenge = argc == 3 && strcmp(argv[2], "--challenge") == 0;
    const bool benchmark = argc == 6 && strcmp(argv[2], "--benchmark") == 0;
    const bool streaming = argc == 3 && strcmp(argv[2], "--stream") == 0;
    struct lab_size size;
    enum workload workload = STATIC_DESKTOP;
    unsigned duration = 0;
    if (!lab_size(argc >= 4 ? argv[3] : NULL, &size) ||
        (benchmark && (!lab_workload(argv[4], &workload) || !lab_number(argv[5], &duration, 120) ||
                       (duration != 10 && duration != 30 && duration != 120))))
        return 1;
    if ((argc != 2 && !(argc == 4 && strcmp(argv[2], "--geometry") == 0) && !challenge && !streaming && !benchmark) || !getcwd(directory, sizeof(directory)) ||
        strcmp(directory, "/lab") != 0 || statfs("/lab", &fs) != 0 ||
        fs.f_type != 0x01021994 /* TMPFS_MAGIC */) {
        return 1;
    }
    const bool wrong_pin = strcmp(argv[1], "wrong-pin") == 0;
    const bool wrong_identity = strcmp(argv[1], "wrong-identity") == 0;
    if (!wrong_pin && !wrong_identity && strcmp(argv[1], "positive") != 0) {
        return 1;
    }

    if (benchmark && (wrong_pin || wrong_identity))
        return 1;
    long stream_fd = -1;
    if (streaming) {
        const char *descriptor = getenv("OE_STREAM_FD");
        char *end;
        if (!descriptor)
            return 1;
        stream_fd = strtol(descriptor, &end, 10);
        if (*end || stream_fd < 3 || stream_fd >= 128 || wrong_pin || wrong_identity)
            return 1;
    }

    char token[TOKEN_SIZE + 1] = { 0 };
    FILE *file = fopen("token", "rb");
    if (!file) {
        return 1;
    }
    const bool valid_token = fread(token, 1, sizeof(token), file) == TOKEN_SIZE &&
                             feof(file) && strspn(token, "0123456789abcdef") == TOKEN_SIZE;
    fclose(file);
    if (!valid_token) {
        return 1;
    }

    file = fopen(wrong_pin ? "wrong-pin.pem" : "server.pem", "rb");
    if (!file) {
        return 1;
    }
    X509 *pin = PEM_read_X509(file, NULL, NULL, NULL);
    fclose(file);
    if (!pin) {
        return 1;
    }

    if (benchmark)
        (void)configure_library_diagnostics();
    freerdp *instance = freerdp_new();
    bool success = false;
    if (instance) {
        instance->ContextSize = sizeof(LabClient);
        instance->PostConnect = activated;
        instance->VerifyX509Certificate = verify_certificate;
        if (freerdp_context_new(instance)) {
            LabClient *lab = (LabClient *)instance->context;
            lab->pin = pin;
            lab->challenge = challenge;
            lab->stream_fd = (int)stream_fd;
            lab->size = size;
            lab->duration = duration;
            lab->workload = workload;
            if (configure(lab->base.settings, wrong_identity ? "other-lab" : "oe-lab", token, size)) {
                if (benchmark)
                    lab->connecting_ns = monotonic_ns();
                const BOOL connected = freerdp_connect(instance);
                if (wrong_pin) {
                    success = !connected && lab->tls_rejected && !lab->activated;
                } else if (wrong_identity) {
                    success = !connected && lab->tls_verified && !lab->activated;
                } else if (connected) {
                    success = receive_frame(lab);
                    if (success) {
                        fputs(benchmark || streaming ? "FRAME_SENT_STATUS=STREAM_VERIFIED\n" :
                              challenge ? "FRAME_SENT_STATUS=CHALLENGE_VERIFIED\n" :
                                          "FRAME_SENT_STATUS=RGBW_VERIFIED\n", stderr);
                        /* FreeRDP 3.32.2 sends a UserRequested MCS ultimatum from
                         * freerdp_disconnect only for CONNECT_CANCELLED. Request
                         * it here, after the active client has verified the frame.
                         * The peer must independently complete its RDP shutdown. */
                        success = freerdp_get_last_error(&lab->base) == FREERDP_ERROR_SUCCESS &&
                                  freerdp_abort_connect_context(&lab->base) &&
                                  freerdp_get_last_error(&lab->base) ==
                                      FREERDP_ERROR_CONNECT_CANCELLED;
                    }
                } else if (benchmark) {
                    const UINT32 error = freerdp_get_last_error(&lab->base);
                    client_failure(lab, "FRAME_RDP_CONNECTION_FAILED",
                                   error == FREERDP_ERROR_CONNECT_ACTIVATION_TIMEOUT ? "CLIENT_ACTIVATION_TIMEOUT" :
                                   error == FREERDP_ERROR_TLS_CONNECT_FAILED ? "CLIENT_TLS_FAILED" : "CLIENT_CONNECT",
                                   LAB_UNKNOWN);
                }
                if (connected && !freerdp_disconnect(instance)) {
                    client_failure(lab, "FRAME_RDP_CONNECTION_FAILED", "DISCONNECT", LAB_UNKNOWN);
                    success = false;
                }
                if (connected && success) {
                    fputs("DISCONNECT_STATUS=CLIENT_REQUESTED\n", stderr);
                }
            }
            if (benchmark)
                fprintf(stderr, "BENCH_PAINT_COUNTS=%llu,%llu,%llu,%llu,%u,%u,%u\n",
                        lab->paint_callbacks, lab->graphics_updates, lab->repeated_observations,
                        lab->incomplete_observations, lab->sequence_regressions,
                        lab->invalid_observations, (unsigned)lab->frame_verified);
            if (lab->base.gdi) {
                gdi_free(instance);
            }
            freerdp_context_free(instance);
        }
        freerdp_free(instance);
    }
    X509_free(pin);
    if (stream_fd >= 0)
        close((int)stream_fd);
    return success ? 0 : 1;
}
