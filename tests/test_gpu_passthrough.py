# SPDX-License-Identifier: MIT
"""EXPERIMENTAL GPU passthrough (oe/gpu_passthrough.py + the scripts of omacom/omarchy#3454 in gpu-passthrough/).
Fake sysfs, /proc and lspci only: nothing touches the real hardware or the real /etc."""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from oe import gpu_passthrough as gp, windows_gpu
from test_windows_gpu import _make_pci_dev

GPU_DIR = Path(__file__).resolve().parents[1] / "gpu-passthrough"

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "gpu-passthrough"


def machine(root: Path, *, gpus=2, monitor_on_dgpu=False, busy=False, usb_in_group=False, iommu=True):
    """A fake /sys and /proc: Intel iGPU (boot display, one monitor) and, with gpus=2, an NVIDIA card."""
    sys_root, proc = root / "sys", root / "proc"
    _make_pci_dev(sys_root, "0000:00:02.0", vendor="0x8086", device="0x4680", boot_vga=1, driver="i915",
                  iommu_group="1" if iommu else "")
    _drm(sys_root, "0000:00:02.0", "card0", 128, {"DP-1": "connected"})
    if gpus == 2:
        _make_pci_dev(sys_root, "0000:01:00.0", vendor="0x10de", device="0x2803", driver="nvidia",
                      iommu_group="12" if iommu else "")
        _drm(sys_root, "0000:01:00.0", "card1", 129, {"HDMI-A-1": "connected" if monitor_on_dgpu else "disconnected"})
        if iommu:
            group = sys_root / "kernel/iommu_groups/12/devices"
            group.mkdir(parents=True)
            members = ["0000:01:00.0", "0000:01:00.1"] + (["0000:02:00.0"] if usb_in_group else [])
            for dev in members:
                os.symlink(str(sys_root / "bus/pci/devices" / dev), group / dev)
            if usb_in_group:
                _make_pci_dev(sys_root, "0000:02:00.0", vendor="0x1022", cls="0x0c0330")
    proc.mkdir()
    (proc / "cpuinfo").write_text("vendor_id\t: GenuineIntel\nflags\t\t: fpu vmx sse\n")
    (proc / "cmdline").write_text("root=/dev/sda1 rw quiet\n")
    if busy:
        fd = proc / "4242" / "fd"
        fd.mkdir(parents=True)
        (proc / "4242" / "comm").write_text("blender\n")
        os.symlink("/dev/dri/renderD129", fd / "7")
    (root / "etc/default").mkdir(parents=True)
    (root / "etc/default/limine").write_text('KERNEL_CMDLINE[default]+="root=/dev/sda1 rw quiet"\n')
    return sys_root, proc


def _drm(sys_root, pci, card, render, connectors):
    drm = sys_root / "bus/pci/devices" / pci / "drm"
    (drm / card).mkdir(parents=True)
    (drm / f"renderD{render}").mkdir()
    for name, status in connectors.items():
        (drm / card / f"{card}-{name}").mkdir()
        (drm / card / f"{card}-{name}" / "status").write_text(status + "\n")


def tree(root: Path) -> dict:
    """Content of every file under root, to prove that diagnose changes nothing."""
    out = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            out[str(path)] = "->" + os.readlink(path)
        elif path.is_file():
            out[str(path)] = path.read_bytes()
    return out


class Diagnose(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def report(self):
        return gp.diagnose(root=self.root, sys_root=self.root / "sys", proc_root=self.root / "proc")

    def test_a_single_gpu_is_never_a_candidate_and_diagnose_changes_nothing(self):
        machine(self.root, gpus=1)
        before = tree(self.root)
        report = self.report()
        self.assertEqual(tree(self.root), before)
        self.assertEqual(report["candidates"], [])
        self.assertIn("single GPU", report["verdict"])
        self.assertIn("Nothing will be changed", report["verdict"])
        text = "\n".join(gp.diagnose_lines(report))
        self.assertIn("monitors: DP-1", text)
        self.assertIn("boot display", text)

    def test_two_gpus_the_free_one_is_the_candidate(self):
        machine(self.root)
        before = tree(self.root)
        report = self.report()
        self.assertEqual(tree(self.root), before)
        self.assertEqual(report["candidates"], ["0000:01:00.0"])
        self.assertTrue(report["verdict"].startswith("possible: NVIDIA 0000:01:00.0"))
        self.assertEqual(report["bootloader"], "limine")
        self.assertTrue(report["iommu_enabled"])
        self.assertEqual(report["cpu"], {"vendor": "intel", "virtualization": True})

    def test_iommu_off_is_reported_as_possible_after_setup(self):
        machine(self.root, iommu=False)
        self.assertIn("possible after setup", self.report()["verdict"])

    def test_iommu_turned_off_on_purpose_is_respected(self):
        machine(self.root, iommu=False)
        (self.root / "proc" / "cmdline").write_text("root=/dev/sda1 rw iommu=off\n")
        self.assertTrue(self.report()["verdict"].startswith("not possible: the kernel command line"))

    def test_a_gpu_with_a_monitor_is_not_a_candidate(self):
        machine(self.root, monitor_on_dgpu=True)
        report = self.report()
        self.assertEqual(report["candidates"], [])
        problems = gp.leave_host_problems("0000:01:00.0", sys_root=self.root / "sys", proc_root=self.root / "proc")
        self.assertTrue(any("monitor is connected" in p and "HDMI-A-1" in p for p in problems), problems)

    def test_a_gpu_in_use_stays_on_the_host_and_its_users_are_named(self):
        machine(self.root, busy=True)
        report = self.report()
        self.assertEqual(report["gpus"][1]["processes"], [(4242, "blender")])
        problems = gp.leave_host_problems("0000:01:00.0", sys_root=self.root / "sys", proc_root=self.root / "proc")
        self.assertEqual(len(problems), 1)
        self.assertIn("blender (4242)", problems[0])

    def test_the_boot_display_and_the_only_gpu_never_leave_the_host(self):
        machine(self.root, gpus=1)
        problems = gp.leave_host_problems("0000:00:02.0", sys_root=self.root / "sys", proc_root=self.root / "proc")
        self.assertTrue(any("only GPU" in p for p in problems))
        self.assertTrue(any("boot display" in p for p in problems))
        self.assertTrue(any("DP-1" in p for p in problems))

    def test_other_devices_in_the_iommu_group_are_reported(self):
        machine(self.root, usb_in_group=True)
        self.assertEqual(self.report()["candidates"], [])
        self.assertEqual(gp.group_conflicts("0000:01:00.0", self.root / "sys"), ["0000:02:00.0"])

    def test_the_runtime_binding_of_124_refuses_a_busy_gpu_too(self):
        sys_root, proc = machine(self.root, busy=True)
        conf = self.root / "windows-vm.conf"
        conf.write_text("CONTAINER=windows\n")
        with self.assertRaisesRegex(RuntimeError, "blender"):
            windows_gpu.enable("vfio", "0000:01:00.0", sys_root=sys_root, dev_root=self.root / "dev",
                               conf_path=conf, state_path=self.root / "state.json", proc_root=proc)
        self.assertEqual(os.readlink(sys_root / "bus/pci/devices/0000:01:00.0/driver"),
                         str(sys_root / "bus/pci/drivers/nvidia"))


class BackupAndRollback(unittest.TestCase):
    """Everything the upstream scripts may write is copied before, and put back exactly by --uninstall."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        etc = self.root / "etc"
        (etc / "default").mkdir(parents=True)
        (etc / "default/limine").write_text('KERNEL_CMDLINE[default]+="quiet"\n')
        (etc / "mkinitcpio.conf").write_text("MODULES=(i915)\n")
        (etc / "environment").write_text("LANG=en_US.UTF-8\n")
        os.chmod(etc / "environment", 0o644)
        self.home = self.root / "home/user1"
        (self.home / ".config/uwsm").mkdir(parents=True)
        (self.home / ".config/uwsm/env").write_text("export EDITOR=nvim\n")
        self.groups = {"kvm": False, "video": True}
        self.calls = []

    def tearDown(self):
        self.tmp.cleanup()

    def member(self, user, group):
        return self.groups[group]

    def run_fake(self, argv, **kw):
        self.calls.append(argv)
        if argv[:2] == ["gpasswd", "-d"]:
            self.groups[argv[3]] = False
        return subprocess.CompletedProcess(argv, 0, "", "")

    def upstream_setup(self):
        """What omarchy-gpu-passthrough-setup writes on a Limine PC (simplified)."""
        etc = self.root / "etc"
        with open(etc / "default/limine", "a") as f:
            f.write('KERNEL_CMDLINE[default]+=" intel_iommu=on iommu=pt vfio-pci.ids=10de:2803"\n')
        (etc / "default/limine.backup.uninstall.1767000000").write_text("old")
        (etc / "mkinitcpio.conf").write_text("MODULES=(i915 vfio_pci vfio vfio_iommu_type1)\n")
        (etc / "modprobe.d").mkdir()
        (etc / "modprobe.d/vfio.conf").write_text("options vfio-pci ids=10de:2803\n")
        (etc / "modprobe.d/blacklist-gpu-passthrough.conf").write_text("blacklist nvidia\n")
        (etc / "systemd/system/multi-user.target.wants").mkdir(parents=True)
        (etc / "systemd/system/omarchy-gpu-passthrough.service").write_text("[Unit]\n")
        os.symlink("/etc/systemd/system/omarchy-gpu-passthrough.service",
                   etc / "systemd/system/multi-user.target.wants/omarchy-gpu-passthrough.service")
        with open(etc / "environment", "a") as f:
            f.write("AQ_DRM_DEVICES=/dev/dri/igpu\n")
        (self.home / ".config/uwsm/env").write_text("export EDITOR=nvim\n# BEGIN GPU Passthrough\n")
        (self.home / ".config/uwsm/env-hyprland").write_text("export AQ_DRM_DEVICES=/dev/dri/igpu\n")
        self.groups["kvm"] = True

    def test_restore_puts_every_file_back_and_undoes_the_groups(self):
        before = tree(self.root)
        state = gp.snapshot("user1", root=self.root, home="/home/user1", now=1767000000, member=self.member)
        self.assertEqual(state["groups"], {"kvm": False, "video": True})
        self.assertEqual(oct(os.stat(self.root / "var/lib/omarchy-enterprise/gpu-passthrough").st_mode & 0o777),
                         "0o700")
        self.upstream_setup()
        changed = gp.changed_files(self.root)
        self.assertIn("/etc/default/limine", changed)
        self.assertIn("/home/user1/.config/uwsm/env-hyprland", changed)
        messages = gp.restore(root=self.root, run=self.run_fake, which=lambda name: "/usr/bin/" + name,
                              member=self.member)
        after = {k: v for k, v in tree(self.root).items() if "/var/lib/omarchy-enterprise/" not in k}
        self.assertEqual(after, before)
        self.assertEqual(oct(os.stat(self.root / "etc/environment").st_mode & 0o777), "0o644")
        self.assertIn(["gpasswd", "-d", "user1", "kvm"], self.calls)
        self.assertNotIn(["gpasswd", "-d", "user1", "video"], self.calls)   # already a member before
        self.assertIn(["limine-mkinitcpio"], self.calls)                    # a boot file had changed
        self.assertTrue(any("restart the PC" in m for m in messages))
        self.assertEqual(gp.load_state(self.root), {})

    def test_omarchy_4_setup_is_undone_with_omarchy_boot_rebuild(self):
        """Omarchy 4.x: the new files (kernel parameter group, initramfs drop-in) are removed again and the boot
        images are rebuilt the Omarchy way (Secure Boot signatures included)."""
        before = tree(self.root)
        gp.snapshot("user1", root=self.root, home="/home/user1", now=1767000000, member=self.member)
        group = self.root / "etc/limine-entry-tool.d/gpu-passthrough.conf"
        dropin = self.root / "etc/mkinitcpio.conf.d/zz-omarchy-gpu-passthrough.conf"
        for path, text in ((group, 'KERNEL_CMDLINE[default]+=" intel_iommu=on iommu=pt"\n'),
                           (dropin, "MODULES=(i915 vfio_pci vfio vfio_iommu_type1)\n")):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        self.assertIn("/etc/mkinitcpio.conf.d/zz-omarchy-gpu-passthrough.conf", gp.changed_files(self.root))
        with mock.patch.object(gp, "bootloader", return_value="omarchy-limine"):
            gp.restore(root=self.root, run=self.run_fake, which=lambda name: "/usr/bin/" + name, member=self.member)
        self.assertFalse(group.exists())
        self.assertFalse(dropin.exists())
        self.assertIn(["omarchy-boot-rebuild"], self.calls)
        self.assertNotIn(["limine-mkinitcpio"], self.calls)
        after = {k: v for k, v in tree(self.root).items() if "/var/lib/omarchy-enterprise/" not in k}
        self.assertEqual(after, before)   # every file as before (tree() lists files, not folders)

    def test_omarchy_boot_is_recognised(self):
        which = lambda name: "/usr/bin/" + name
        run = lambda argv, **kw: subprocess.CompletedProcess(argv, 0, "systemd-boot\n", "")
        self.assertEqual(gp.bootloader(Path("/"), which, run), "omarchy-systemd-boot")
        self.assertNotIn("omarchy", gp.bootloader(Path("/"), lambda name: None, run))   # Omarchy 3.x / other Arch

    def test_the_first_snapshot_is_kept(self):
        first = gp.snapshot("user1", root=self.root, home="/home/user1", now=1, member=self.member)
        self.upstream_setup()
        again = gp.snapshot("user1", root=self.root, home="/home/user1", now=2, member=self.member)
        self.assertEqual(again["backup"], first["backup"])
        gp.restore(root=self.root, run=self.run_fake, which=lambda n: None, member=self.member)
        self.assertEqual((self.root / "etc/mkinitcpio.conf").read_text(), "MODULES=(i915)\n")

    def test_a_wizard_that_changed_nothing_leaves_no_state(self):
        gp.snapshot("user1", root=self.root, home="/home/user1", member=self.member)
        self.assertEqual(gp.settle(root=self.root), "nothing was changed")
        self.assertEqual(gp.load_state(self.root), {})

    def test_no_boot_file_changed_no_initramfs_rebuild(self):
        gp.snapshot("user1", root=self.root, home="/home/user1", member=self.member)
        (self.home / ".config/uwsm/env-hyprland").write_text("x\n")
        gp.restore(root=self.root, run=self.run_fake, which=lambda n: "/usr/bin/" + n, member=self.member)
        self.assertFalse((self.home / ".config/uwsm/env-hyprland").exists())
        self.assertNotIn(["limine-mkinitcpio"], self.calls)
        self.assertNotIn(["mkinitcpio", "-P"], self.calls)

    def test_restore_without_a_setup_does_nothing(self):
        self.assertEqual(gp.restore(root=self.root, run=self.run_fake), ["GPU passthrough was not set up: nothing to restore"])
        self.assertEqual(self.calls, [])


class Commands(unittest.TestCase):
    def test_setup_needs_experimental(self):
        from oe.__main__ import parser
        args = parser().parse_args(["gpu", "setup"])
        with mock.patch("sys.stderr"):
            self.assertEqual(gp.main(args), 2)

    def test_setup_on_a_single_gpu_changes_nothing(self):
        report = {"gpus": [{"pci": "0000:00:02.0"}], "cpu": {"vendor": "intel", "virtualization": True},
                  "iommu_enabled": False, "iommu_groups": 0, "iommu_cmdline": [], "bootloader": "limine",
                  "candidates": [], "verdict": "not possible: single GPU", "setup": {}}
        with mock.patch("os.geteuid", return_value=1000), mock.patch.object(gp, "diagnose", return_value=report), \
                mock.patch.object(gp, "diagnose_lines", return_value=[]), \
                mock.patch.object(gp, "_sudo") as sudo, mock.patch("subprocess.call") as call, \
                mock.patch("builtins.print"):
            self.assertEqual(gp.setup(), 1)
            sudo.assert_not_called()
            call.assert_not_called()

    def test_setup_refuses_root(self):
        with mock.patch("os.geteuid", return_value=0), mock.patch("sys.stderr"):
            self.assertEqual(gp.setup(yes=True), 1)

    def test_a_failed_wizard_is_undone(self):
        report = {"gpus": [{}, {}]}
        sudo_calls = []
        with mock.patch("os.geteuid", return_value=1000), mock.patch.object(gp, "diagnose", return_value=report), \
                mock.patch.object(gp, "diagnose_lines", return_value=[]), mock.patch.object(gp, "_user", return_value="user1"), \
                mock.patch.object(gp, "_sudo", side_effect=lambda *a: sudo_calls.append(a) or 0), \
                mock.patch("subprocess.call", return_value=1) as call, mock.patch("builtins.print"):
            self.assertEqual(gp.setup(yes=True), 1)
        self.assertEqual(sudo_calls, [("backup", "--user", "user1"), ("restore",)])
        self.assertTrue(call.call_args.args[0][0].endswith("omarchy-gpu-passthrough-setup"))

    def test_a_completed_wizard_keeps_the_backup(self):
        sudo_calls = []
        with mock.patch("os.geteuid", return_value=1000), mock.patch.object(gp, "diagnose", return_value={"gpus": [{}, {}]}), \
                mock.patch.object(gp, "diagnose_lines", return_value=[]), mock.patch.object(gp, "_user", return_value="user1"), \
                mock.patch.object(gp, "_sudo", side_effect=lambda *a: sudo_calls.append(a) or 0), \
                mock.patch("subprocess.call", return_value=0), mock.patch("builtins.print"):
            self.assertEqual(gp.setup(yes=True), 0)
        self.assertEqual(sudo_calls, [("backup", "--user", "user1"), ("settle",)])

    def test_vm_mode_is_refused_while_a_monitor_or_a_program_uses_the_gpu(self):
        with mock.patch.object(gp, "configured_gpu", return_value="0000:01:00.0"), \
                mock.patch.object(gp, "leave_host_problems", return_value=["a monitor is connected to it (HDMI-A-1)"]), \
                mock.patch("subprocess.call") as call, mock.patch("sys.stderr"):
            self.assertEqual(gp.mode("vm"), 1)
            call.assert_not_called()
        with mock.patch.object(gp, "configured_gpu", return_value="0000:01:00.0"), \
                mock.patch.object(gp, "leave_host_problems", return_value=[]), \
                mock.patch("subprocess.call", return_value=0) as call:
            self.assertEqual(gp.mode("vm"), 0)
            self.assertEqual(call.call_args.args[0][1:], ["mode", "vm"])

    def test_the_configured_gpu_is_read_from_the_upstream_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            conf = Path(tmp, "c")
            conf.write_text('GPU_PCI_ADDR="01:00.0"\n')
            self.assertEqual(gp.configured_gpu(conf), "0000:01:00.0")
            conf.write_text('GPU_PCI_ADDR="$(reboot)"\n')
            self.assertEqual(gp.configured_gpu(conf), "")


class UpstreamScripts(unittest.TestCase):
    NAMES = ("omarchy-gpu-passthrough", "omarchy-gpu-passthrough-bind", "omarchy-gpu-passthrough-info",
             "omarchy-gpu-passthrough-setup", "omarchy-gpu-passthrough-utils", "omarchy-looking-glass-install",
             "omarchy-looking-glass-launch")

    def text(self, name):
        return (SCRIPTS / name).read_text(encoding="utf-8")

    def test_every_script_parses_and_keeps_the_credit(self):
        for name in self.NAMES:
            subprocess.run(["bash", "-n", SCRIPTS / name], check=True)
            head = "\n".join(self.text(name).splitlines()[:8])
            self.assertIn("Sławomir Andreasik", head, name)
            self.assertIn("omacom/omarchy pull request #3454", head, name)
            self.assertIn("SPDX-License-Identifier: MIT", head, name)

    def test_no_passwordless_rule_is_ever_installed(self):
        setup = self.text("omarchy-gpu-passthrough-setup")
        body = setup[setup.index("cmd_setup() {"):]
        self.assertNotRegex(body, r"\n\s*configure_sudoers_gpu_passthrough\s*\n")
        self.assertNotRegex(body, r"\n\s*configure_pci_binding_permissions\s*\n")
        lg = self.text("omarchy-looking-glass-install")
        self.assertNotRegex(lg, r"\ncreate_sudoers_config\s*\n")
        for name in self.NAMES:
            self.assertNotIn("sudo -n", self.text(name) if name.startswith("omarchy-looking") else "")

    def test_programs_are_never_killed_and_nothing_is_installed_without_asking(self):
        for name in self.NAMES:
            text = self.text(name)
            self.assertNotIn("pkill -9 \"$proc\"", text, name)
            self.assertNotIn("fuser -k", text, name)
            self.assertNotIn("--noconfirm \"", text, name)
            self.assertNotRegex(text, r"yay -S --noconfirm", name)
        lg = self.text("omarchy-looking-glass-install")
        self.assertIn('gum confirm "Install them?"', lg)
        self.assertLess(lg.index('gum confirm "Install them?"'), lg.index('omarchy-pkg-add "$HEADERS_PKG"'))

    def test_the_display_check_also_runs_under_sudo(self):
        bind = self.text("omarchy-gpu-passthrough-bind")
        start = bind.index("check_display_safety() {")
        self.assertNotIn('if [[ -n "${WAYLAND_DISPLAY:-}" ]]', bind[start:start + 800])
        self.assertIn("count_connected_monitors_for_pci", bind[start:start + 800])

    def test_omarchy_windows_vm_is_not_used(self):
        self.assertFalse((SCRIPTS / "omarchy-windows-vm").exists())
        for name in self.NAMES:
            self.assertNotRegex(self.text(name), r"(?m)^[^#]*\bomarchy-windows-vm\b", name)
        self.assertIn("Exec=uwsm-app -- omarchy-enterprise gpu looking-glass launch",
                      self.text("omarchy-looking-glass-install"))

    def test_the_scripts_call_each_other_by_file_and_point_users_to_omarchy_enterprise(self):
        main = self.text("omarchy-gpu-passthrough")
        self.assertIn('exec "$SCRIPT_DIR/omarchy-gpu-passthrough-bind" mode', main)
        self.assertIn("omarchy-enterprise gpu mode vm", main)
        self.assertNotRegex(main, r"(?m)^\s+omarchy-gpu-passthrough ")

    def test_kernel_log_checks_survive_pipefail_and_kvm_lines_are_not_a_vm(self):
        # A physical PC: the kvm modules write "kvm" lines; the IOMMU line comes first in a long log, so a
        # `grep -q` would close the pipe early and, under pipefail, read as "not found".
        with tempfile.TemporaryDirectory() as tmp:
            for name, body in (("systemd-detect-virt", "echo none; exit 1"),
                               ("journalctl", "echo 'DMAR: IOMMU enabled'; echo 'kvm_amd: TSC scaling supported'; "
                                              "i=0; while [ $i -lt 20000 ]; do echo \"line $i\"; i=$((i+1)); done")):
                Path(tmp, name).write_text(f"#!/bin/sh\n{body}\n")
                Path(tmp, name).chmod(0o755)
            probe = (f"set -uo pipefail; source {SCRIPTS / 'omarchy-gpu-passthrough-utils'}; "
                     "detect_virtualization && echo bare || echo \"vm $VIRTUALIZATION_TYPE\"; "
                     "check_iommu_support && echo iommu || echo no-iommu")
            out = subprocess.run(["bash", "-c", probe], capture_output=True, text=True,
                                 env=dict(os.environ, PATH=f"{tmp}:{os.environ['PATH']}"))
            if "hypervisor" not in Path("/proc/cpuinfo").read_text():
                self.assertEqual(out.stdout.split()[-2:], ["bare", "iommu"], out.stderr)
            Path(tmp, "journalctl").write_text("#!/bin/sh\necho 'Hypervisor detected: KVM'\n")
            out = subprocess.run(["bash", "-c", probe], capture_output=True, text=True,
                                 env=dict(os.environ, PATH=f"{tmp}:{os.environ['PATH']}"))
            self.assertIn("vm ", out.stdout)

    def test_gpu_detection_with_a_fake_lspci(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp, "lspci")
            fake.write_text("#!/bin/sh\ncat <<'L'\n"
                            "00:02.0 VGA compatible controller [0300]: Intel Corporation Raptor Lake-S GT1 "
                            "[UHD Graphics 770] [8086:4680] (rev 0c)\n"
                            "01:00.0 VGA compatible controller [0300]: NVIDIA Corporation AD106 [GeForce RTX 4060 Ti] "
                            "[10de:2803] (rev a1)\n"
                            "01:00.1 Audio device [0403]: NVIDIA Corporation AD106M High Definition Audio Controller "
                            "[10de:22bd] (rev a1)\nL\n")
            fake.chmod(0o755)
            single = Path(tmp, "single")
            single.mkdir()
            (single / "lspci").write_text("#!/bin/sh\necho '00:02.0 VGA compatible controller [0300]: Intel "
                                          "Corporation Raptor Lake-S GT1 [UHD Graphics 770] [8086:4680] (rev 0c)'\n")
            (single / "lspci").chmod(0o755)
            probe = (f"source {SCRIPTS / 'omarchy-gpu-passthrough-utils'}; get_pci_class(){{ echo 030000; }}; "
                     "get_pci_driver(){ echo drv; }; get_gpu_audio_device(){ :; }; detect_gpus; "
                     'echo "$GPU_COUNT ${GPU_PCI_ADDR[*]} ${GPU_VENDOR_ID[*]} ${GPU_TYPE[*]}"')
            for path, expected in ((tmp, "2 00:02.0 01:00.0 8086 10de integrated dedicated"),
                                   (str(single), "1 00:02.0 8086 integrated")):
                out = subprocess.run(["bash", "-c", probe], capture_output=True, text=True,
                                     env=dict(os.environ, PATH=f"{path}:{os.environ['PATH']}"))
                self.assertEqual(out.stdout.strip().splitlines()[-1], expected, out.stderr)

    def test_packaging_installs_the_scripts_outside_path(self):
        pkgbuild = (REPO / "packaging/PKGBUILD").read_text()
        for name in self.NAMES:
            self.assertIn(name, pkgbuild)
        self.assertIn("/usr/lib/omarchy-enterprise/gpu-passthrough", pkgbuild)
        self.assertNotRegex(pkgbuild, r"usr/bin/omarchy-(gpu|looking|windows-vm)")


if __name__ == "__main__":
    unittest.main()


class ControlCenter(unittest.TestCase):
    def test_every_action_runs_in_a_terminal_through_omarchy_enterprise(self):
        launched = []
        argv = gp.open_terminal("setup", popen=lambda a, **kw: launched.append(a), which=lambda n: "/usr/bin/" + n)
        self.assertEqual(argv, [gp.TERMINAL, "/usr/bin/omarchy-enterprise gpu setup --experimental"])
        self.assertEqual(launched, [argv])
        self.assertEqual(gp.open_terminal("vm", popen=lambda a, **kw: None, which=lambda n: "x")[1],
                         "/usr/bin/omarchy-enterprise gpu mode vm")
        with self.assertRaises(ValueError):
            gp.open_terminal("rm -rf /", popen=lambda a, **kw: None, which=lambda n: "x")
        with self.assertRaisesRegex(RuntimeError, "gpu setup --uninstall"):
            gp.open_terminal("uninstall", popen=lambda a, **kw: None, which=lambda n: None)

    def test_buttons_are_off_with_a_single_gpu(self):
        with mock.patch.object(gp, "configured_gpu", return_value=""):
            one = gp.panel_state({"gpus": [{"vendor_name": "Intel", "pci": "0000:00:02.0"}], "verdict": "single GPU",
                                  "setup": {}})
            self.assertEqual((one["can_setup"], one["can_change"], one["setup_done"]), (False, False, False))
            two = gp.panel_state({"gpus": [{}, {}], "verdict": "possible", "setup": {}})
            self.assertEqual((two["can_setup"], two["can_change"]), (True, False))
            done = gp.panel_state({"gpus": [{}, {}], "verdict": "possible", "setup": {"files": [1]}})
            self.assertEqual((done["can_setup"], done["can_change"], done["setup_done"]), (False, True, True))

    def test_the_page_mounts_the_section(self):
        source = (REPO / "oe/control_center/services_page.py").read_text()
        self.assertIn("_gpu_passthrough_rows(center, box)", source)
        self.assertIn("omacom/omarchy#3454", source)

class Omarchy46Boot(unittest.TestCase):
    """The #3454 scripts were written for Omarchy 3.x (sed on /etc/default/limine and /etc/mkinitcpio.conf).
    On Omarchy 4.x they use omarchy-boot-cmdline, a mkinitcpio drop-in and omarchy-boot-rebuild."""

    FAKE_CMDLINE = """set -e; a=$1 n=$2; shift 2
d=$OMARCHY_BOOT_LIMINE_DROPINS; [ "${FAKE_BACKEND:-limine}" = systemd-boot ] && d=$OMARCHY_BOOT_CMDLINE_DIR
mkdir -p "$d"
case $a in
  set) if [ "$d" = "$OMARCHY_BOOT_LIMINE_DROPINS" ]; then printf 'KERNEL_CMDLINE[default]+=" %s"\\n' "$*" > "$d/$n.conf"; else echo "$*" > "$d/$n.conf"; fi ;;
  unset) rm -f "$OMARCHY_BOOT_LIMINE_DROPINS/$n.conf" "$OMARCHY_BOOT_CMDLINE_DIR/$n.conf" ;;
  get) if [ -f "$d/$n.conf" ]; then sed -e 's/^KERNEL_CMDLINE\\[default\\]+=" *//; s/"$//' "$d/$n.conf"; fi ;;
esac"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        t = self.tmp
        for d in ("bin", "etc/limine-entry-tool.d", "etc/mkinitcpio.conf.d", "scripts"):
            (t / d).mkdir(parents=True)
        for f in GPU_DIR.glob("omarchy-*"):
            shutil.copy(f, t / "scripts" / f.name)
        fakes = {
            "sudo": 'echo "sudo $*" >> "$T/calls"; exec "$@"',
            "omarchy-boot-backend": 'echo "${FAKE_BACKEND:-limine}"',
            "omarchy-boot-rebuild": 'echo rebuild >> "$T/calls"',
            "lspci": 'echo "00:02.0 0300: 8086:4680 (rev 0c)"',
            "omarchy-boot-cmdline": self.FAKE_CMDLINE,   # the interface of Omarchy 4.6's command, files only
        }
        for name, body in fakes.items():
            (t / "bin" / name).write_text("#!/bin/bash\n" + body + "\n")
            (t / "bin" / name).chmod(0o755)
        (t / "etc/mkinitcpio.conf").write_text("MODULES=()\nHOOKS=(base systemd autodetect modconf kms block filesystems)\n")
        (t / "etc/mkinitcpio.conf.d/nvidia.conf").write_text("MODULES+=(nvidia nvidia_modeset nvidia_uvm nvidia_drm)\n")
        (t / "etc/mkinitcpio.conf.d/thunderbolt_module.conf").write_text("MODULES+=(thunderbolt)\n")
        (t / "etc/default-limine").write_text('ESP_PATH="/boot"\nKERNEL_CMDLINE[default]+="root=/dev/mapper/root rw"\n')

    def sh(self, code, backend="limine"):
        t = self.tmp
        script = ('cd "$T/scripts"; sed \'/^case "${1:-}" in/,$d\' omarchy-gpu-passthrough-setup > f; source ./f\n'
                  'LIMINE_DEFAULT="$T/etc/default-limine"; MKINITCPIO_CONF="$T/etc/mkinitcpio.conf"\n'
                  'msg_info(){ echo "INFO: $*"; }; msg_success(){ echo "OK: $*"; }; msg_warning(){ echo "WARN: $*"; }\n'
                  'msg_error(){ echo "ERR: $*"; }; log_info(){ :; }; log_warn(){ :; }; log_error(){ :; }\n'
                  'check_resizable_bar(){ return 1; }\n' + code)
        env = {"T": str(t), "PATH": f"{t}/bin:/usr/bin:/bin", "HOME": str(t), "USER": "user1", "FAKE_BACKEND": backend,
               "OMARCHY_BOOT_LIMINE_DROPINS": f"{t}/etc/limine-entry-tool.d",
               "OMARCHY_BOOT_CMDLINE_DIR": f"{t}/etc/cmdline.d",
               "OE_GPU_MKINITCPIO_DROPIN_DIR": f"{t}/etc/mkinitcpio.conf.d"}
        return subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, timeout=30)

    def modules(self):
        t = self.tmp
        out = subprocess.run(["bash", "-c", f'source {t}/etc/mkinitcpio.conf; for f in {t}/etc/mkinitcpio.conf.d/*.conf; '
                              'do source "$f"; done; echo "${MODULES[*]}"'], capture_output=True, text=True)
        return out.stdout.split()

    def test_limine_parameters_go_to_their_own_group_and_omarchy_files_stay(self):
        before = (self.tmp / "etc/default-limine").read_text()
        out = self.sh("detect_bootloader; GPU_VENDOR_ID=10de; configure_kernel_parameters; echo rc=$?; "
                      "configure_kernel_parameters >/dev/null; rebuild_boot_images")
        self.assertIn("omarchy\n", out.stdout, out.stderr)
        self.assertIn("rc=0", out.stdout)
        group = (self.tmp / "etc/limine-entry-tool.d/gpu-passthrough.conf").read_text()
        self.assertEqual(group, 'KERNEL_CMDLINE[default]+=" intel_iommu=on iommu=pt"\n')   # run twice = once
        self.assertEqual((self.tmp / "etc/default-limine").read_text(), before)
        calls = (self.tmp / "calls").read_text()
        self.assertIn("rebuild", calls)
        self.assertNotIn("limine-mkinitcpio", calls)

    def test_systemd_boot_is_configured_too(self):
        out = self.sh("configure_kernel_parameters; echo rc=$?", backend="systemd-boot")
        self.assertIn("rc=0", out.stdout, out.stderr)
        self.assertEqual((self.tmp / "etc/cmdline.d/gpu-passthrough.conf").read_text().split(),
                         ["intel_iommu=on", "iommu=pt"])

    def test_iommu_off_on_purpose_stops_the_setup(self):
        (self.tmp / "etc/limine-entry-tool.d/local.conf").write_text('KERNEL_CMDLINE[default]+=" iommu=off"\n')
        out = self.sh("configure_kernel_parameters; echo rc=$?")
        self.assertIn("rc=1", out.stdout)
        self.assertFalse((self.tmp / "etc/limine-entry-tool.d/gpu-passthrough.conf").exists())

    def test_initramfs_drop_in_puts_vfio_first_and_drops_nvidia_for_an_nvidia_vm_gpu(self):
        out = self.sh("GPU_VENDOR_ID=10de; IGPU_PCI=0000:00:02.0; configure_vfio_modules_mkinitcpio; echo rc=$?")
        self.assertIn("rc=0", out.stdout, out.stderr)
        self.assertEqual(self.modules(), ["i915", "vfio_pci", "vfio", "vfio_iommu_type1", "thunderbolt"])
        self.assertEqual((self.tmp / "etc/mkinitcpio.conf").read_text().splitlines()[0], "MODULES=()")

    def test_initramfs_keeps_nvidia_when_the_vm_gets_an_amd_gpu(self):
        self.sh("GPU_VENDOR_ID=1002; IGPU_PCI=0000:00:02.0; configure_vfio_modules_mkinitcpio")
        self.assertEqual(self.modules()[:4], ["i915", "vfio_pci", "vfio", "vfio_iommu_type1"])
        self.assertIn("nvidia_drm", self.modules())

    def test_uninstall_removes_the_group_and_the_drop_in(self):
        self.sh("GPU_VENDOR_ID=10de; IGPU_PCI=0000:00:02.0; configure_kernel_parameters; configure_vfio_modules_mkinitcpio")
        out = self.sh("unconfigure_kernel_parameters; echo rc=$?; unconfigure_vfio_modules_mkinitcpio; echo rc=$?")
        self.assertEqual(out.stdout.count("rc=0"), 2, out.stdout + out.stderr)
        self.assertEqual(list((self.tmp / "etc/limine-entry-tool.d").iterdir()), [])
        self.assertEqual(sorted(p.name for p in (self.tmp / "etc/mkinitcpio.conf.d").iterdir()),
                         ["nvidia.conf", "thunderbolt_module.conf"])

    def test_a_lua_hyprland_config_still_gets_the_mux_less_environment(self):
        (self.tmp / ".config/hypr").mkdir(parents=True)
        (self.tmp / ".config/hypr/hyprland.lua").write_text("-- Omarchy 4\n")
        out = self.sh('validate_pci_address(){ return 0; }; configure_uwsm_env_muxless(){ echo "uwsm $1 $2"; }; '
                      'getent(){ echo "user1:x:1:1::$T:/bin/bash"; }; id(){ return 0; }; '
                      'IS_MUXLESS_LAPTOP=true; configure_hyprland_igpu 0000:00:02.0; echo rc=$?')
        self.assertIn(f"uwsm 0000:00:02.0 {self.tmp}", out.stdout, out.stderr)
        self.assertIn("rc=0", out.stdout)
        self.assertFalse((self.tmp / ".config/hypr/hyprland.conf").exists())

    def test_no_path_was_renamed_by_the_command_rename(self):
        for f in GPU_DIR.glob("omarchy-*"):
            for line in f.read_text().splitlines():
                self.assertNotRegex(line, r'["=]/[^"]*omarchy-enterprise gpu', f"{f.name}: {line}")


if __name__ == "__main__":
    unittest.main()
