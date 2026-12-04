# SPDX-License-Identifier: MIT
"""Offline checks of the render-only entry points and native failure paths."""

from contextlib import nullcontext, redirect_stdout
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_headless_qualification import lab


ROOT = Path(lab.__file__).resolve().parents[1]
NATIVE_STUBS = r"""
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <gbm.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <xf86drm.h>

static int opened = -1;
int __real_open(const char *name, int flags, ...);
int __real_fstat(int fd, struct stat *info);

int __wrap_lstat(const char *name, struct stat *info)
{
    if (strcmp(name, "/dev/dri/renderD128"))
        abort();
    const char *test = getenv("FIXTURE_TEST");
    info->st_mode = S_IFCHR;
    info->st_rdev = strcmp(test, "invalid") == 0 ? makedev(1, 3) :
                   makedev(226, strcmp(test, "primary") == 0 ? 1 : 128);
    return 0;
}

int __wrap_open(const char *name, int flags, ...)
{
    if (strcmp(name, "/dev/dri/renderD128") ||
        flags != (O_RDWR | O_CLOEXEC | O_NOFOLLOW))
        abort();
    const char *test = getenv("FIXTURE_TEST");
    if (strcmp(test, "primary") == 0 || strcmp(test, "invalid") == 0)
        abort();
    return opened = __real_open("/dev/null", flags);
}

int __wrap_fstat(int fd, struct stat *info)
{
    if (__real_fstat(fd, info) != 0)
        return -1;
    if (fd == opened)
        info->st_rdev = makedev(226, 128);
    return 0;
}

int __wrap_drmGetNodeTypeFromFd(int fd)
{
    if (fd != opened)
        abort();
    const char *test = getenv("FIXTURE_TEST");
    if (strcmp(test, "wrong_identity") == 0)
        return DRM_NODE_PRIMARY;
    if (strcmp(test, "gbm_failure") == 0 || strcmp(test, "no_classification") == 0) {
        errno = EINVAL; // libdrm cannot classify with sysfs absent.
        return -1;
    }
    return DRM_NODE_RENDER;
}

drmVersionPtr __wrap_drmGetVersion(int fd)
{
    if (fd != opened)
        abort();
    if (strcmp(getenv("FIXTURE_TEST"), "invalid_driver") == 0) {
        errno = ENOTTY;
        return NULL;
    }
    static drmVersion version = {.name_len = 4, .name = "i915"};
    return &version;
}

void __wrap_drmFreeVersion(drmVersionPtr version)
{
    if (!version)
        abort();
}

char *__wrap_drmGetDeviceNameFromFd2(int fd)
{
    if (fd != opened)
        abort();
    return strdup("/dev/dri/renderD128");
}

char *__wrap_drmGetRenderDeviceNameFromFd(int fd)
{
    return __wrap_drmGetDeviceNameFromFd2(fd);
}

int __wrap_drmGetDevice2(int fd, uint32_t flags, drmDevicePtr *device)
{
    if (fd != opened || flags != 0)
        abort();
    const char *test = getenv("FIXTURE_TEST");
    if (strcmp(test, "missing_discovery") == 0)
        return -ENOENT;
    static char *nodes[] = {NULL, NULL, "/dev/dri/renderD128"};
    static drmPciBusInfo bus = {.dev = 2};
    static drmPciDeviceInfo pci = {.vendor_id = 0x8086, .device_id = 0x4680};
    static drmDevice found = {.nodes = nodes, .available_nodes = 1 << DRM_NODE_RENDER,
                              .bustype = DRM_BUS_PCI, .businfo.pci = &bus, .deviceinfo.pci = &pci};
    if (strcmp(test, "other_gpu") == 0)
        pci.device_id = 0x4690;
    if (strcmp(test, "primary_visible") == 0)
        found.available_nodes |= 1 << DRM_NODE_PRIMARY;
    *device = &found;
    return 0;
}

void __wrap_drmFreeDevice(drmDevicePtr *device)
{
    if (!*device)
        abort();
}

struct gbm_device *__wrap_gbm_create_device(int fd)
{
    if (fd != opened || fcntl(fd, F_GETFD) != FD_CLOEXEC)
        abort();
    errno = ENODEV;
    return NULL;
}
"""


class RenderNodeQualificationTests(unittest.TestCase):
    def test_native_rejection_and_failure_close_the_owned_descriptor(self):
        if not shutil.which("cc") or not shutil.which("pkg-config"):
            self.skipTest("C compiler and pkg-config required")
        flags = subprocess.run(["pkg-config", "--cflags", "--libs", "gbm", "egl >= 1.5",
                                "glesv2", "libdrm"], capture_output=True, text=True, timeout=5)
        if flags.returncode:
            self.skipTest("GBM, EGL, GLES and DRM development libraries required")
        with tempfile.TemporaryDirectory() as name:
            stubs = Path(name) / "stubs.c"
            binary = Path(name) / "fixture"
            stubs.write_text(NATIVE_STUBS)
            wrappers = ("lstat", "open", "fstat", "drmGetNodeTypeFromFd", "drmGetVersion",
                        "drmFreeVersion", "gbm_create_device", "drmGetDeviceNameFromFd2",
                        "drmGetRenderDeviceNameFromFd", "drmGetDevice2", "drmFreeDevice")
            subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror",
                            str(ROOT / "tools/render-node-qualification.c"), str(stubs),
                            *(f"-Wl,--wrap={symbol}" for symbol in wrappers),
                            *shlex.split(flags.stdout), "-o", str(binary)], check=True, timeout=12)
            for case, stage in (("invalid", "RENDER_NODE_OPEN_STATUS"),
                                ("primary", "RENDER_NODE_OPEN_STATUS"),
                                ("wrong_identity", "DRM_IDENTITY_STATUS"),
                                ("invalid_driver", "DRM_DRIVER_STATUS"),
                                ("gbm_failure", "GBM_DEVICE_STATUS")):
                with self.subTest(case=case):
                    result = subprocess.run([binary], env={"FIXTURE_TEST": case},
                                            capture_output=True, text=True, timeout=5)
                    self.assertEqual(result.returncode, 1, result.stderr + result.stdout)
                    self.assertIn(f"{stage}=FAIL", result.stdout)
                    self.assertIn("fd_count_before=3 fd_count_after=3", result.stdout)
                    self.assertIn("CLEANUP_STATUS=PASS", result.stdout)
                    self.assertNotIn("EGL_INITIALIZATION_STATUS=START", result.stdout)
            for case, stage in (("no_classification", "DRM_IDENTITY_STATUS"),
                                ("missing_discovery", "DRM_DISCOVERY_STATUS"),
                                ("other_gpu", "DRM_DISCOVERY_STATUS"),
                                ("primary_visible", "DRM_DISCOVERY_STATUS"),
                                ("authorized", "GBM_DEVICE_STATUS")):
                with self.subTest(case=case):
                    result = subprocess.run([binary, "--gpu-discovery", "/dev/dri/renderD128"],
                                            env={"FIXTURE_TEST": case}, capture_output=True,
                                            text=True, timeout=5)
                    self.assertEqual(result.returncode, 1, result.stderr + result.stdout)
                    self.assertIn(f"{stage}=FAIL", result.stdout)
                    self.assertIn("CLEANUP_STATUS=PASS", result.stdout)
                    self.assertIn("fd_count_before=3 fd_count_after=3", result.stdout)
                    self.assertEqual("DRM_DISCOVERY_STATUS=PASS" in result.stdout,
                                     case == "authorized")
                    self.assertEqual("GBM_DEVICE_STATUS=START" in result.stdout, case == "authorized")
            rejected = subprocess.run([binary, "--gpu-discovery", "/dev/dri/card1"],
                                      capture_output=True, text=True, timeout=5)
            self.assertEqual(rejected.returncode, 2)

    def test_worker_isolates_first_and_gates_patched_launch_on_fixture(self):
        for mode, fixture_error, launch in (("render-node", None, False),
                                             ("patched-frame", None, True),
                                             ("patched-frame", lab.QualificationError("fixture failed"), False)):
            metadata = {"mode": mode}
            with self.subTest(mode=mode, fixture_error=fixture_error), (
                patch.object(Path, "read_text", return_value=json.dumps(metadata))
            ), patch.object(lab, "validate_boundary") as isolation, (
                patch.object(lab, "qualify_render_node", side_effect=fixture_error)
            ) as fixture, patch.object(lab, "qualify") as frame, redirect_stdout(io.StringIO()):
                fixture.side_effect = fixture_error or (lambda: isolation.assert_called_once_with(metadata))
                self.assertEqual(lab.worker(), int(fixture_error is not None))
                fixture.assert_called_once_with()
                self.assertEqual(frame.called, launch)

    def test_render_supervision_reuses_filter_and_binds_only_render_node(self):
        with tempfile.TemporaryDirectory() as name, redirect_stdout(io.StringIO()):
            scratch = Path(name)
            with patch.object(lab, "network_filter", return_value=nullcontext(99)), (
                patch.object(lab.subprocess, "run", return_value=subprocess.CompletedProcess([], 0))
            ) as invoke:
                self.assertEqual(lab.supervise(scratch, "render-node"), 2)
            args, kwargs = invoke.call_args
            command = args[0]
            self.assertEqual(command[command.index("--dev-bind") + 1:][:2], [str(lab.RENDER)] * 2)
            self.assertEqual(command[command.index("--seccomp") + 1], "99")
            self.assertEqual(kwargs["pass_fds"], (99,))
            self.assertNotIn("/sys", command)
            self.assertTrue((scratch / "render-node.c").is_file())
            self.assertFalse((scratch / "surface.c").exists())

    def test_runner_requires_explicit_opt_in(self):
        runner = ROOT / "tools/run-render-node-qualification.sh"
        for arguments in ([], ["--wrong"], ["--gpu-discovery"], ["--authorized-lab", "extra"],
                          ["--authorized-lab", ""]):
            result = subprocess.run(["bash", runner, *arguments], capture_output=True,
                                    text=True, timeout=5)
            self.assertEqual(result.returncode, 2)
            self.assertIn("Usage", result.stderr)


class GPUDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        pci = Path("sys/devices/pci0000:00/0000:00:02.0")
        render = pci / "drm/renderD131"
        self.attributes = {
            pci / "vendor": "0x8086\n", pci / "device": "0x4680\n",
            pci / "uevent": "DRIVER=i915\nPCI_SLOT_NAME=0000:00:02.0\nPCI_ID=8086:4680\n",
            pci / "subsystem_vendor": "0x103c\n", pci / "subsystem_device": "0x8c5a\n",
            pci / "revision": "0x0c\n", render / "dev": "226:131\n",
            render / "uevent": "MAJOR=226\nMINOR=131\nDEVNAME=dri/renderD131\nDEVTYPE=drm_minor\n",
        }
        for path, value in self.attributes.items():
            path = self.base / path
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(value)
        for path, target in {
            "sys/dev/char/226:131": render, "sys/class/drm/renderD131": render,
            "sys/bus/pci/devices/0000:00:02.0": pci, render / "device": pci,
            render / "subsystem": "sys/class/drm", pci / "subsystem": "sys/bus/pci",
            pci / "driver": "sys/bus/pci/drivers/i915",
        }.items():
            path, target = self.base / path, self.base / target
            target.mkdir(parents=True, exist_ok=True)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.symlink_to(os.path.relpath(target, path.parent))
        self.node = self.base / "dev/dri/renderD131"
        self.node.parent.mkdir(parents=True)
        self.node.touch()
        lstat = Path.lstat
        self.node_info = SimpleNamespace(st_mode=stat.S_IFCHR, st_rdev=os.makedev(226, 131))
        self.enterContext(patch.object(Path, "lstat", lambda path: self.node_info
                                       if path == self.node else lstat(path)))
        self.mountinfo = ["1 0 0:1 / /sys ro - tmpfs tmpfs rw"] + [
            f"{i} 1 0:2 /{path.relative_to('sys')} /{path} ro - sysfs sysfs rw"
            for i, path in enumerate(self.attributes, start=2)
        ]

    def test_resolves_authorized_gpu_with_dynamic_minor(self):
        (self.base / "sys/devices/pci0000:00/0000:00:02.0/drm/card1").mkdir()
        self.assertEqual(lab.resolve_gpu_discovery(self.base), 131)
        lab.validate_resources(self.base, True, 131)
        command = lab.sandbox(self.base, True, 131)
        self.assertEqual(command[command.index("--dev-bind") + 1:][:2], ["/dev/dri/renderD131"] * 2)
        binds = {tuple(command[i + 1:i + 3]) for i, part in enumerate(command) if part == "--ro-bind"}
        self.assertEqual(binds, {("/usr", "/usr")} | {(f"/{path}", f"/{path}") for path in self.attributes})
        links = {command[i + 2]: command[i + 1] for i, part in enumerate(command)
                 if part == "--symlink" and command[i + 2].startswith("/sys/")}
        expected_links = {f"/{path.relative_to(self.base)}": os.readlink(path)
                          for path in (self.base / "sys").rglob("*") if path.is_symlink()}
        self.assertEqual(links, expected_links)
        self.assertEqual(command[command.index("--remount-ro") + 1], "/sys")
        self.assertNotIn("/dev/dri/card1", command)

    def test_mount_validation_rejects_writes_extra_mounts_and_substituted_sources(self):
        lab.validate_discovery_view(self.base, 131, "\n".join(self.mountinfo))
        for mounts in (self.mountinfo + ["99 1 0:3 / /sys/kernel ro - sysfs sysfs rw"],
                       self.mountinfo + [self.mountinfo[0]],
                       self.mountinfo[:-1] + [self.mountinfo[-1].replace(" ro ", " rw ")],
                       [self.mountinfo[0].replace(" ro ", " rw ")] + self.mountinfo[1:],
                       self.mountinfo[:-1] + [self.mountinfo[-1].replace("/devices/", "/foreign/", 1)]):
            with self.subTest(mounts=mounts), self.assertRaises(lab.QualificationError):
                lab.validate_discovery_view(self.base, 131, "\n".join(mounts))
        (self.base / "sys/kernel").mkdir()
        with self.assertRaisesRegex(lab.QualificationError, "Unexpected entry"):
            lab.validate_discovery_view(self.base, 131, "\n".join(self.mountinfo))

    def test_rejects_unrelated_pci_identity_and_primary_devices(self):
        vendor = self.base / "sys/devices/pci0000:00/0000:00:02.0/vendor"
        vendor.write_text("0x1234\n")
        with self.assertRaisesRegex(lab.QualificationError, "PCI identity"):
            lab.resolve_gpu_discovery(self.base)
        vendor.write_text("0x8086\n")
        for name in ("card1", "renderD132"):
            extra = self.node.with_name(name)
            extra.touch()
            with self.subTest(name=name), self.assertRaises(lab.QualificationError):
                lab.validate_resources(self.base, True, 131)
            extra.unlink()
        self.node_info.st_rdev = os.makedev(226, 1)
        with self.assertRaisesRegex(lab.QualificationError, "render character device"):
            lab.resolve_gpu_discovery(self.base)

    def test_rejects_wrong_link_targets_and_metadata_file_links(self):
        link = self.base / "sys/dev/char/226:131"
        link.unlink()
        link.symlink_to("../../bus/pci/drivers/i915")
        with self.assertRaisesRegex(lab.QualificationError, "discovery link"):
            lab.resolve_gpu_discovery(self.base)
        link.unlink()
        link.symlink_to("../../devices/pci0000:00/0000:00:02.0/drm/renderD131")
        vendor = self.base / "sys/devices/pci0000:00/0000:00:02.0/vendor"
        vendor.rename(vendor.with_suffix(".copy"))
        vendor.symlink_to("vendor.copy")
        with self.assertRaisesRegex(lab.QualificationError, "discovery attribute"):
            lab.resolve_gpu_discovery(self.base)

    def test_strict_profiles_reject_sysfs_and_discovery_flag(self):
        for gpu in (False, True):
            with self.subTest(gpu=gpu), self.assertRaisesRegex(lab.QualificationError, "Forbidden resource"):
                lab.validate_resources(self.base, gpu)
        for mode in ("preflight", "software", "gpu"):
            with self.subTest(mode=mode), patch.object(
                sys, "argv", ["lab", "--authorized-lab", mode, "--gpu-discovery"]
            ), patch.object(sys, "stderr", io.StringIO()), self.assertRaises(SystemExit) as error:
                lab.main()
            self.assertEqual(error.exception.code, 2)

    def test_failed_discovery_cleans_scratch_before_any_sandbox_launch(self):
        with patch.object(sys, "argv", ["lab", "--authorized-lab", "render-node", "--gpu-discovery"]), (
            patch.object(lab, "apply_limits")
        ), patch.object(lab.os, "getuid", return_value=os.getuid() or 1000), (
            patch.object(lab, "private_directory")
        ), patch.object(lab, "resolve_gpu_discovery", side_effect=OSError("GPU disappeared")), (
            patch.object(lab, "supervise", wraps=lab.supervise)
        ) as supervise, patch.object(lab.subprocess, "run") as invoke, redirect_stdout(io.StringIO()) as out:
            self.assertEqual(lab.main(), 2)
        invoke.assert_not_called()
        self.assertFalse(supervise.call_args.args[0].exists())
        self.assertIn('{"stage": "scratch_cleanup", "status": "PASS"}', out.getvalue())

    def test_patched_worker_uses_discovered_minor_and_stops_on_fixture_failure(self):
        metadata = {"mode": "patched-frame", "discovery_minor": 131}
        with patch.object(Path, "read_text", return_value=json.dumps(metadata)), (
            patch.object(lab, "validate_boundary")
        ), patch.object(lab, "qualify_render_node", side_effect=lab.QualificationError("fixture failed")) as fixture, (
            patch.object(lab, "qualify")
        ) as frame, redirect_stdout(io.StringIO()):
            self.assertEqual(lab.worker(), 1)
        fixture.assert_called_once_with(131)
        frame.assert_not_called()
        path_key = "AQ_EXPERIMENTAL_HEADLESS_RENDER_NODE_PATH"
        self.assertEqual(lab.compositor_environment(True, 131)[path_key], "/dev/dri/renderD131")
        self.assertNotIn(path_key, lab.compositor_environment(True))
