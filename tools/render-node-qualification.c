// SPDX-License-Identifier: MIT
#define _GNU_SOURCE
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES2/gl2.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <gbm.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <unistd.h>
#include <xf86drm.h>

#define RENDER_NODE "/dev/dri/renderD128"
#define RENDER_PREFIX "/dev/dri/renderD"
enum { SIZE = 16 };

static bool authorized_device(const struct stat *info, unsigned int render_minor)
{
    return S_ISCHR(info->st_mode) && major(info->st_rdev) == 226 &&
           minor(info->st_rdev) == render_minor;
}

static bool cloexec(int fd)
{
    int flags = fcntl(fd, F_GETFD);
    return flags >= 0 && (flags & FD_CLOEXEC);
}

static int fd_count(void)
{
    DIR *dir = opendir("/proc/self/fd");
    if (!dir)
        return -1;
    int count = 0;
    struct dirent *entry;
    errno = 0;
    while ((entry = readdir(dir)))
        count += entry->d_name[0] != '.';
    int error = errno;
    if (closedir(dir) || error)
        return -1;
    return count - 1; // Exclude the directory descriptor used for enumeration.
}

static bool discovery(int fd, const char *node, unsigned int render_minor, bool required)
{
    errno = 0;
    char *name = drmGetDeviceNameFromFd2(fd);
    printf("drmGetDeviceNameFromFd2=%s errno=%d\n", name ? name : "NULL", errno);
    bool node_matches = name && strcmp(name, node) == 0;
    free(name);
    errno = 0;
    name = drmGetRenderDeviceNameFromFd(fd);
    printf("drmGetRenderDeviceNameFromFd=%s errno=%d\n", name ? name : "NULL", errno);
    bool render_matches = name && strcmp(name, node) == 0;
    free(name);

    drmDevicePtr device = NULL;
    int result = drmGetDevice2(fd, 0, &device);
    printf("drmGetDevice2=%d available_nodes=%#x\n", result,
           result == 0 ? (unsigned int)device->available_nodes : 0);
    bool pci_matches = false;
    if (result == 0) {
        if (device->bustype == DRM_BUS_PCI && device->businfo.pci && device->deviceinfo.pci) {
            drmPciBusInfoPtr bus = device->businfo.pci;
            drmPciDeviceInfoPtr pci = device->deviceinfo.pci;
            printf("drm_pci_slot=%04x:%02x:%02x.%x drm_pci_vendor=%04x drm_pci_device=%04x\n",
                   bus->domain, bus->bus, bus->dev, bus->func, pci->vendor_id, pci->device_id);
            pci_matches = bus->domain == 0 && bus->bus == 0 && bus->dev == 2 && bus->func == 0 &&
                          pci->vendor_id == 0x8086 && pci->device_id == 0x4680 &&
                          device->available_nodes == (1 << DRM_NODE_RENDER) &&
                          device->nodes[DRM_NODE_RENDER] &&
                          strcmp(device->nodes[DRM_NODE_RENDER], node) == 0;
        }
        drmFreeDevice(&device);
    }

    const char *attributes[] = {"drm", "subsystem", "uevent"};
    for (size_t i = 0; i < sizeof(attributes) / sizeof(attributes[0]); ++i) {
        char path[80];
        snprintf(path, sizeof(path), "/sys/dev/char/226:%u/device/%s", render_minor, attributes[i]);
        struct stat info;
        int error = stat(path, &info) == 0 ? 0 : errno;
        printf("discovery_path=%s stat_errno=%d\n", path, error);
    }
    return !required || (node_matches && render_matches && pci_matches);
}

static EGLConfig window_config(EGLDisplay display)
{
    const EGLint attributes[] = {
        EGL_SURFACE_TYPE, EGL_WINDOW_BIT, EGL_RENDERABLE_TYPE, EGL_OPENGL_ES2_BIT,
        EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8, EGL_NONE,
    };
    EGLint count = 0;
    if (!eglChooseConfig(display, attributes, NULL, 0, &count) || count <= 0 || count > 4096)
        return NULL;
    EGLConfig *configs = calloc((size_t)count, sizeof(*configs));
    if (!configs)
        return NULL;
    EGLConfig selected = NULL;
    if (eglChooseConfig(display, attributes, configs, count, &count)) {
        for (EGLint i = 0; i < count; ++i) {
            EGLint visual;
            if (eglGetConfigAttrib(display, configs[i], EGL_NATIVE_VISUAL_ID, &visual) &&
                visual == GBM_FORMAT_XRGB8888) {
                selected = configs[i];
                break;
            }
        }
    }
    free(configs);
    return selected;
}

static const GLubyte colors[4][4] = {
    {255, 0, 0, 255}, {0, 255, 0, 255}, {0, 0, 255, 255}, {255, 255, 255, 255},
};

static void draw_pattern(void)
{
    glDisable(GL_DITHER);
    glEnable(GL_SCISSOR_TEST);
    for (int i = 0; i < 4; ++i) {
        glScissor((i % 2) * SIZE / 2, (i / 2) * SIZE / 2, SIZE / 2, SIZE / 2);
        glClearColor(colors[i][0] / 255.0f, colors[i][1] / 255.0f, colors[i][2] / 255.0f, 1);
        glClear(GL_COLOR_BUFFER_BIT);
    }
}

static bool verify_pixels(void)
{
    GLubyte pixels[SIZE][SIZE][4];
    glReadPixels(0, 0, SIZE, SIZE, GL_RGBA, GL_UNSIGNED_BYTE, pixels);
    if (glGetError() != GL_NO_ERROR)
        return false;
    for (int y = 0; y < SIZE; ++y)
        for (int x = 0; x < SIZE; ++x)
            if (memcmp(pixels[y][x], colors[(y >= SIZE / 2) * 2 + (x >= SIZE / 2)], 4)) {
                printf("pixel_mismatch=%d,%d rgba=%u,%u,%u,%u\n", x, y, pixels[y][x][0],
                       pixels[y][x][1], pixels[y][x][2], pixels[y][x][3]);
                return false;
            }
    return true;
}

// Emit before the call so a timeout or signal identifies the active stage.
#define STAGE(name) do { stage = name; printf("%s=START\n", stage); errno = 0; } while (0)
#define PASS() printf("%s=PASS\n", stage)

int main(int argc, char **argv)
{
    setvbuf(stdout, NULL, _IONBF, 0);
    const char *node = argc == 1 ? RENDER_NODE : NULL;
    unsigned int render_minor = 128;
    bool require_discovery = argc == 3 && strcmp(argv[1], "--gpu-discovery") == 0;
    if (require_discovery && strncmp(argv[2], RENDER_PREFIX, sizeof(RENDER_PREFIX) - 1) == 0) {
        unsigned long candidate = strtoul(argv[2] + sizeof(RENDER_PREFIX) - 1, NULL, 10);
        char canonical[sizeof(RENDER_NODE)];
        if (candidate >= 128 && candidate <= 191) {
            snprintf(canonical, sizeof(canonical), RENDER_PREFIX "%lu", candidate);
            if (strcmp(argv[2], canonical) == 0) {
                node = argv[2];
                render_minor = candidate;
            }
        }
    }
    if (!node) {
        puts("RENDER_NODE_OPEN_STATUS=FAIL invalid_render_node_argument");
        return 2;
    }
    int baseline = fd_count();
    if (baseline < 0) {
        puts("CLEANUP_STATUS=FAIL baseline_fd_count_unavailable");
        return 1;
    }

    int fd = -1, export_fd = -1;
    struct gbm_device *gbm = NULL;
    struct gbm_bo *buffer = NULL;
    struct gbm_surface *window = NULL;
    EGLDisplay display = EGL_NO_DISPLAY;
    EGLContext context = EGL_NO_CONTEXT;
    EGLSurface surface = EGL_NO_SURFACE;
    bool initialized = false, current = false, cleanup = true, prime_ok = true;
    const char *stage;
    int result = 1;
    struct stat info;
    // Reject mismatched device metadata before opening, then check the actual FD.
    STAGE("RENDER_NODE_OPEN_STATUS");
    if (lstat(node, &info) || !authorized_device(&info, render_minor))
        goto done;
    fd = open(node, O_RDWR | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0 || !cloexec(fd))
        goto done;
    PASS();

    STAGE("DRM_IDENTITY_STATUS");
    if (fstat(fd, &info) || !authorized_device(&info, render_minor))
        goto done;
    // The strict profile allows unavailable sysfs classification.
    int node_type = drmGetNodeTypeFromFd(fd);
    printf("drmGetNodeTypeFromFd=%d errno=%d\n", node_type, errno);
    if (node_type != DRM_NODE_RENDER && (require_discovery || node_type >= 0))
        goto done;
    PASS();
    STAGE("DRM_DRIVER_STATUS");
    drmVersionPtr version = drmGetVersion(fd);
    if (!version)
        goto done;
    printf("drm_driver=%.*s\n", version->name_len, version->name);
    bool intel = version->name_len == 4 && memcmp(version->name, "i915", 4) == 0;
    drmFreeVersion(version);
    if (!intel)
        goto done;
    PASS();

    if (require_discovery)
        STAGE("DRM_DISCOVERY_STATUS");
    if (!discovery(fd, node, render_minor, require_discovery))
        goto done;
    if (require_discovery)
        PASS();

    STAGE("GBM_DEVICE_STATUS");
    gbm = gbm_create_device(fd);
    if (!gbm)
        goto done;
    printf("gbm_backend=%s\n", gbm_device_get_backend_name(gbm));
    PASS();
    STAGE("GBM_BUFFER_STATUS");
    buffer = gbm_bo_create(gbm, SIZE, SIZE, GBM_FORMAT_XRGB8888, GBM_BO_USE_RENDERING);
    if (!buffer)
        goto done;
    PASS();

    STAGE("DMABUF_STATUS");
    uint64_t prime = 0;
    int cap_result = drmGetCap(fd, DRM_CAP_PRIME, &prime);
    if (cap_result) {
        printf("DMABUF_STATUS=FAIL drmGetCap=%d errno=%d\n", cap_result, errno);
        prime_ok = false;
    } else if (!(prime & DRM_PRIME_CAP_EXPORT)) {
        puts("DMABUF_STATUS=UNSUPPORTED");
        prime_ok = false;
    } else {
        export_fd = gbm_bo_get_fd(buffer);
        if (export_fd < 0 || !cloexec(export_fd) || fstat(export_fd, &info)) {
            printf("DMABUF_STATUS=FAIL gbm_bo_get_fd_or_validation errno=%d\n", errno);
            prime_ok = false;
        } else {
            PASS();
        }
    }

    STAGE("EGL_INITIALIZATION_STATUS");
    display = eglGetPlatformDisplay(EGL_PLATFORM_GBM_KHR, gbm, NULL);
    if (display == EGL_NO_DISPLAY) {
        puts("failed_api=eglGetPlatformDisplay");
        goto done;
    }
    EGLint major_version, minor_version;
    initialized = eglInitialize(display, &major_version, &minor_version);
    if (!initialized) {
        puts("failed_api=eglInitialize");
        goto done;
    }
    printf("egl_version=%d.%d\n", major_version, minor_version);
    PASS();

    STAGE("GLES_CONTEXT_STATUS");
    EGLConfig config = window_config(display);
    if (!config || !eglBindAPI(EGL_OPENGL_ES_API))
        goto done;
    const EGLint context_attrs[] = {EGL_CONTEXT_CLIENT_VERSION, 2, EGL_NONE};
    context = eglCreateContext(display, config, EGL_NO_CONTEXT, context_attrs);
    if (context == EGL_NO_CONTEXT)
        goto done;
    window = gbm_surface_create(gbm, SIZE, SIZE, GBM_FORMAT_XRGB8888, GBM_BO_USE_RENDERING);
    if (!window)
        goto done;
    surface = eglCreatePlatformWindowSurface(display, config, window, NULL);
    if (surface == EGL_NO_SURFACE)
        goto done;
    current = eglMakeCurrent(display, surface, surface, context);
    if (!current)
        goto done;
    const char *renderer = (const char *)glGetString(GL_RENDERER);
    printf("gl_renderer=%s\n", renderer ? renderer : "NULL");
    if (!renderer || !strcasestr(renderer, "Intel") || strcasestr(renderer, "llvmpipe") ||
        strcasestr(renderer, "softpipe") || strcasestr(renderer, "swrast"))
        goto done;
    PASS();

    STAGE("GLES_RENDER_STATUS");
    draw_pattern();
    glFinish();
    GLenum gl_error = glGetError();
    if (gl_error != GL_NO_ERROR) {
        printf("gl_error=%#x\n", gl_error);
        goto done;
    }
    PASS();
    STAGE("PIXEL_VALIDATION_STATUS");
    if (!verify_pixels())
        goto done;
    printf("pixels_validated=%d\n", SIZE * SIZE);
    PASS();
    result = 0;

done:
    if (result) {
        int saved_errno = errno;
        printf("%s=FAIL errno=%d egl_error=%#x\n", stage, saved_errno, eglGetError());
    }
    STAGE("CLEANUP_STATUS");
    if (current)
        cleanup &= eglMakeCurrent(display, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT);
    if (surface != EGL_NO_SURFACE)
        cleanup &= eglDestroySurface(display, surface);
    if (context != EGL_NO_CONTEXT)
        cleanup &= eglDestroyContext(display, context);
    if (initialized)
        cleanup &= eglTerminate(display);
    cleanup &= eglReleaseThread();
    if (window)
        gbm_surface_destroy(window);
    if (export_fd >= 0)
        cleanup &= close(export_fd) == 0;
    if (buffer)
        gbm_bo_destroy(buffer);
    if (gbm)
        gbm_device_destroy(gbm);
    if (fd >= 0)
        cleanup &= close(fd) == 0;
    int remaining = fd_count();
    printf("fd_count_before=%d fd_count_after=%d\n", baseline, remaining);
    cleanup &= remaining == baseline;
    printf("%s=%s\n", stage, cleanup ? "PASS" : "FAIL");
    return cleanup && prime_ok ? result : 1;
}
