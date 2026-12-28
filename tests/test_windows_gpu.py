# SPDX-License-Identifier: MIT
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from oe import winapp_doctor, windows, windows_apps, windows_gpu

DIGEST = "dockurr/windows@" + "sha256:" + "a" * 64


def _make_pci_dev(root: Path, pci: str, *, vendor: str, device: str = "0x1234", cls: str = "0x030000",
                  boot_vga: int = 0, driver: str = "", iommu_group: str = "",
                  sriov_totalvfs: int = 0, sriov_numvfs: int | None = None, physfn: str = ""):
    dev = root / "bus" / "pci" / "devices" / pci
    dev.mkdir(parents=True, exist_ok=True)
    (dev / "vendor").write_text(vendor + "\n")
    (dev / "device").write_text(device + "\n")
    (dev / "class").write_text(cls + "\n")
    (dev / "boot_vga").write_text(f"{boot_vga}\n")
    (dev / "driver_override").write_text("")
    if sriov_totalvfs > 0:
        (dev / "sriov_totalvfs").write_text(f"{sriov_totalvfs}\n")
    if sriov_numvfs is not None:
        (dev / "sriov_numvfs").write_text(f"{sriov_numvfs}\n")
    if driver:
        drv_dir = root / "bus" / "pci" / "drivers" / driver
        drv_dir.mkdir(parents=True, exist_ok=True)
        (drv_dir / "unbind").write_text("")
        (drv_dir / "bind").write_text("")
        os.symlink(str(drv_dir), dev / "driver")
    if iommu_group:
        grp_dir = root / "kernel" / "iommu_groups" / iommu_group
        grp_dir.mkdir(parents=True, exist_ok=True)
        os.symlink(str(grp_dir), dev / "iommu_group")
    if physfn:
        os.symlink(str(root / "bus" / "pci" / "devices" / physfn), dev / "physfn")
    # Ensure vfio-pci driver dir and drivers_probe exist
    vfio_dir = root / "bus" / "pci" / "drivers" / "vfio-pci"
    vfio_dir.mkdir(parents=True, exist_ok=True)
    (vfio_dir / "bind").write_text("")
    (vfio_dir / "unbind").write_text("")
    (root / "bus" / "pci" / "drivers_probe").write_text("")
    return dev


class WindowsGpuDetectionTests(unittest.TestCase):
    def test_intel_sriov_capable_with_iommu_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            sys_root = Path(tmp)
            _make_pci_dev(sys_root, "0000:00:02.0", vendor="0x8086", device="0x4680",
                          boot_vga=1, driver="i915", sriov_totalvfs=7)
            info = windows_gpu.detect(sys_root)
            self.assertFalse(info["iommu_enabled"])
            self.assertEqual(info["iommu_groups"], 0)
            self.assertEqual(len(info["gpus"]), 1)
            self.assertEqual(info["verdict"], "Intel SR-IOV capable (experimental, out-of-tree driver) (IOMMU off)")
            line = windows_gpu.summary_line(info)
            self.assertIn("IOMMU off", line)
            self.assertIn("sriov_totalvfs=7", line)

    def test_single_gpu_no_sriov_not_available(self):
        with tempfile.TemporaryDirectory() as tmp:
            sys_root = Path(tmp)
            _make_pci_dev(sys_root, "0000:00:02.0", vendor="0x1002", boot_vga=1, driver="amdgpu", iommu_group="5")
            info = windows_gpu.detect(sys_root)
            self.assertTrue(info["iommu_enabled"])
            self.assertEqual(info["iommu_groups"], 1)
            self.assertEqual(info["verdict"], "not available")

    def test_two_gpus_reports_possible_with_second_gpu(self):
        with tempfile.TemporaryDirectory() as tmp:
            sys_root = Path(tmp)
            _make_pci_dev(sys_root, "0000:00:02.0", vendor="0x8086", boot_vga=1, driver="i915", iommu_group="1")
            _make_pci_dev(sys_root, "0000:01:00.0", vendor="0x10de", boot_vga=0, driver="nouveau", iommu_group="12")
            info = windows_gpu.detect(sys_root)
            self.assertEqual(info["verdict"], "possible with second GPU")
            self.assertEqual([g["pci"] for g in info["second_gpu_candidates"]], ["0000:01:00.0"])


class WindowsGpuPassthroughGuardsTests(unittest.TestCase):
    def test_refuses_when_iommu_is_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            sys_root = Path(tmp, "sys")
            dev_root = Path(tmp, "dev")
            conf = Path(tmp, "windows-vm.conf")
            conf.write_text("CONTAINER=windows\n")
            _make_pci_dev(sys_root, "0000:00:02.0", vendor="0x8086", boot_vga=1, driver="i915")
            _make_pci_dev(sys_root, "0000:01:00.0", vendor="0x10de", boot_vga=0, driver="nouveau")
            with self.assertRaisesRegex(RuntimeError, "intel_iommu=on"):
                windows_gpu.enable("vfio", sys_root=sys_root, dev_root=dev_root, conf_path=conf,
                                   state_path=Path(tmp, "state.json"))
            self.assertEqual(conf.read_text(), "CONTAINER=windows\n")

    def test_refuses_host_display_or_only_gpu(self):
        with tempfile.TemporaryDirectory() as tmp:
            sys_root = Path(tmp, "sys")
            dev_root = Path(tmp, "dev")
            conf = Path(tmp, "windows-vm.conf")
            _make_pci_dev(sys_root, "0000:00:02.0", vendor="0x8086", boot_vga=1, driver="i915", iommu_group="1")
            with self.assertRaisesRegex(RuntimeError, "only GPU"):
                windows_gpu.enable("vfio", sys_root=sys_root, dev_root=dev_root, conf_path=conf,
                                   state_path=Path(tmp, "state.json"))
            _make_pci_dev(sys_root, "0000:01:00.0", vendor="0x10de", boot_vga=0, driver="nouveau", iommu_group="2")
            with self.assertRaisesRegex(RuntimeError, "boot_vga=1"):
                windows_gpu.enable("vfio", "0000:00:02.0", sys_root=sys_root, dev_root=dev_root, conf_path=conf,
                                   state_path=Path(tmp, "state.json"))

    def test_vfio_enable_disable_and_rollback_on_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            sys_root = Path(tmp, "sys")
            dev_root = Path(tmp, "dev")
            (dev_root / "vfio").mkdir(parents=True)
            conf = Path(tmp, "windows-vm.conf")
            conf.write_text("CONTAINER=windows\nSUSPEND_AFTER_MINUTES=15\n")
            state = Path(tmp, "state.json")
            _make_pci_dev(sys_root, "0000:00:02.0", vendor="0x8086", boot_vga=1, driver="i915", iommu_group="1")
            _make_pci_dev(sys_root, "0000:01:00.0", vendor="0x10de", boot_vga=0, driver="nouveau", iommu_group="12")
            ok_run = lambda args, **kw: subprocess.CompletedProcess(args, 0, stdout="", stderr="")
            proc = Path(tmp, "proc")   # no program has the GPU open (1.3.0: checked before it leaves the host)
            proc.mkdir()

            # Missing /dev/vfio/12 -> must fail and roll back without modifying conf!
            with self.assertRaisesRegex(RuntimeError, "did not appear"):
                windows_gpu.enable("vfio", "0000:01:00.0", sys_root=sys_root, dev_root=dev_root,
                                   conf_path=conf, state_path=state, run=ok_run, proc_root=proc)
            self.assertEqual((sys_root / "bus/pci/devices/0000:01:00.0/driver_override").read_text(), "")
            self.assertEqual((sys_root / "bus/pci/drivers/nouveau/bind").read_text(), "0000:01:00.0")
            self.assertNotIn("GPU_PASSTHROUGH=vfio", conf.read_text())

            # Now create /dev/vfio/12 -> enable succeeds, then disable restores nouveau & resets conf
            (dev_root / "vfio" / "12").write_text("")
            res = windows_gpu.enable("vfio", "0000:01:00.0", sys_root=sys_root, dev_root=dev_root,
                                     conf_path=conf, state_path=state, run=ok_run, proc_root=proc)
            self.assertEqual(res["mode"], "vfio")
            self.assertEqual(res["pci"], "0000:01:00.0")
            self.assertIn("GPU_PASSTHROUGH=vfio", conf.read_text())
            self.assertIn("GPU_PCI=0000:01:00.0", conf.read_text())
            self.assertEqual((sys_root / "bus/pci/drivers/vfio-pci/bind").read_text(), "0000:01:00.0")

            dis = windows_gpu.disable(sys_root=sys_root, conf_path=conf, state_path=state)
            self.assertEqual(dis["mode"], "off")
            self.assertEqual(dis["restored_pci"], "0000:01:00.0")
            self.assertIn("GPU_PASSTHROUGH=off", conf.read_text())
            self.assertFalse(state.exists())

    def test_sriov_refuses_missing_numvfs_and_accepts_existing_vf(self):
        with tempfile.TemporaryDirectory() as tmp:
            sys_root = Path(tmp, "sys")
            dev_root = Path(tmp, "dev")
            (dev_root / "vfio").mkdir(parents=True)
            conf = Path(tmp, "windows-vm.conf")
            conf.write_text("CONTAINER=windows\n")
            state = Path(tmp, "state.json")
            _make_pci_dev(sys_root, "0000:00:02.0", vendor="0x8086", boot_vga=1, driver="i915",
                          iommu_group="1", sriov_totalvfs=7)
            with self.assertRaisesRegex(RuntimeError, "i915-sriov-dkms"):
                windows_gpu.enable("sriov", sys_root=sys_root, dev_root=dev_root, conf_path=conf, state_path=state)

            # Add an existing SR-IOV VF and /dev/vfio/15 -> auto-picks VF
            _make_pci_dev(sys_root, "0000:00:02.1", vendor="0x8086", boot_vga=0, driver="",
                          iommu_group="15", physfn="0000:00:02.0")
            (dev_root / "vfio" / "15").write_text("")
            ok_run = lambda args, **kw: subprocess.CompletedProcess(args, 0, stdout="", stderr="")
            res = windows_gpu.enable("sriov", sys_root=sys_root, dev_root=dev_root,
                                     conf_path=conf, state_path=state, run=ok_run)
            self.assertEqual(res["pci"], "0000:00:02.1")
            self.assertIn("GPU_PASSTHROUGH=sriov", conf.read_text())


class WindowsComposeRegressionTests(unittest.TestCase):
    def test_compose_when_gpu_off_is_byte_for_byte_identical_to_1_2_3(self):
        with tempfile.TemporaryDirectory() as tmp:
            got = windows.compose(DIGEST, 4, 8, 128, base_dir=tmp)
            expected = {
                "services": {"windows": {
                    "image": DIGEST,
                    "environment": {
                        "VERSION": "11", "CPU_CORES": "4", "RAM_SIZE": "8G", "DISK_SIZE": "128G",
                        "AUTOLOGIN": "N", "WEB": "N", "DISPLAY": "none", "SAMBA": "N",
                    },
                    "devices": ["/dev/kvm", "/dev/net/tun"],
                    "cap_add": ["NET_ADMIN"],
                    "volumes": ["./windows:/storage"],
                    "restart": "no",
                    "stop_grace_period": "2m",
                }},
            }
            self.assertEqual(json.dumps(got, sort_keys=True), json.dumps(expected, sort_keys=True))

    def test_compose_with_gpu_pci_adds_vfio_devices_arguments_and_memlock(self):
        with tempfile.TemporaryDirectory() as tmp:
            sys_root = Path(tmp, "sys")
            _make_pci_dev(sys_root, "0000:01:00.0", vendor="0x10de", iommu_group="12")
            got = windows.compose(DIGEST, 4, 8, 128, base_dir=tmp, gpu_pci="0000:01:00.0", sys_root=sys_root)
            svc = got["services"]["windows"]
            self.assertIn("/dev/vfio/vfio", svc["devices"])
            self.assertIn("/dev/vfio/12", svc["devices"])
            self.assertIn("-device vfio-pci,host=0000:01:00.0", svc["environment"]["ARGUMENTS"])
            self.assertEqual(svc["ulimits"], {"memlock": {"soft": -1, "hard": -1}})


class DoctorGpuInfoOnlyTests(unittest.TestCase):
    def test_doctor_gpu_check_is_always_info_and_legacy_conf_works(self):
        with tempfile.TemporaryDirectory() as tmp:
            sys_root = Path(tmp, "sys")
            _make_pci_dev(sys_root, "0000:00:02.0", vendor="0x1002", boot_vga=1)
            legacy_conf = Path(tmp, "windows-vm.conf")
            legacy_conf.write_text("CONTAINER=windows\nHOST=127.0.0.1\nPORT=3389\n")
            conf = winapp_doctor.read_conf(legacy_conf)
            self.assertEqual(conf["WEB_PORT"], "8006")
            self.assertEqual(conf["GPU_PASSTHROUGH"], "off")
            run = lambda args, **kw: subprocess.CompletedProcess(args, 3, stdout="inactive\n")
            with mock.patch.object(windows_apps, "tools", return_value={"vm": True, "freerdp": True}), \
                    mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(Path(tmp, "k"))}):
                checks = winapp_doctor.diagnose(
                    run=run, env={"XDG_RUNTIME_DIR": tmp, "USER": "u", "HOME": tmp, "DISPLAY": ":0"},
                    conf=conf, port_open=lambda *a: False, which=lambda n: "/usr/bin/" + n,
                    idle_state=None, sys_root=sys_root,
                )
            gpu_checks = [(lvl, name, detail) for lvl, name, detail in checks if name == "GPU"]
            self.assertEqual(len(gpu_checks), 1)
            self.assertEqual(gpu_checks[0][0], "INFO")
            self.assertIn("not available", gpu_checks[0][2])



class SuspendSettingsAndControlCenterUiTests(unittest.TestCase):
    def test_set_suspend_minutes_updates_conf_and_enables_timer(self):
        with tempfile.TemporaryDirectory() as tmp:
            conf = Path(tmp, "windows-vm.conf")
            conf.write_text("CONTAINER=windows\nHOST=127.0.0.1\n")
            calls = []

            def fake_run(args, **kw):
                calls.append(args)
                return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

            self.assertEqual(winapp_doctor.set_suspend_minutes(10, conf_path=conf, run=fake_run), 10)
            self.assertIn("SUSPEND_AFTER_MINUTES=10", conf.read_text())
            self.assertIn("CONTAINER=windows", conf.read_text())
            self.assertEqual(calls, [["systemctl", "enable", "--now", winapp_doctor.IDLE_TIMER]])

            # Turning off (0) updates conf and does not need to re-enable timer
            calls.clear()
            self.assertEqual(winapp_doctor.set_suspend_minutes(0, conf_path=conf, run=fake_run), 0)
            self.assertIn("SUSPEND_AFTER_MINUTES=0", conf.read_text())
            self.assertEqual(calls, [])

            with self.assertRaises(ValueError):
                winapp_doctor.set_suspend_minutes(-1, conf_path=conf, run=fake_run)
            with self.assertRaises(ValueError):
                winapp_doctor.set_suspend_minutes(2000, conf_path=conf, run=fake_run)

    def test_gpu_ui_state_iommu_off_single_gpu_and_dual_gpu(self):
        # Case 1: IOMMU off on Intel SR-IOV iGPU -> both modes unavailable with kernel params hint
        with tempfile.TemporaryDirectory() as tmp:
            sys_root = Path(tmp)
            _make_pci_dev(sys_root, "0000:00:02.0", vendor="0x8086", device="0x4680",
                          boot_vga=1, driver="i915", sriov_totalvfs=7)
            st = windows_gpu.ui_state(windows_gpu.detect(sys_root), dict(winapp_doctor.DEFAULTS))
            self.assertFalse(st["vfio_available"])
            self.assertFalse(st["sriov_available"])
            self.assertFalse(st["can_disable"])
            self.assertIn("intel_iommu=on", st["vfio_reason"])
            self.assertIn("intel_iommu=on", st["sriov_reason"])

        # Case 2: IOMMU on, dual GPU -> only non-boot secondary GPU is eligible for VFIO
        with tempfile.TemporaryDirectory() as tmp:
            sys_root = Path(tmp)
            _make_pci_dev(sys_root, "0000:00:02.0", vendor="0x8086", boot_vga=1, driver="i915", iommu_group="1")
            _make_pci_dev(sys_root, "0000:01:00.0", vendor="0x10de", boot_vga=0, driver="nouveau", iommu_group="12")
            st = windows_gpu.ui_state(windows_gpu.detect(sys_root),
                                      dict(winapp_doctor.DEFAULTS, GPU_PASSTHROUGH="vfio", GPU_PCI="0000:01:00.0"))
            self.assertTrue(st["vfio_available"])
            self.assertEqual([d["pci"] for d in st["vfio_devices"]], ["0000:01:00.0"])
            self.assertTrue(st["can_disable"])

    def test_control_center_mounts_gpu_section_and_has_italian_translations(self):
        import ast
        root = Path(__file__).resolve().parents[1]
        app_src = (root / "oe/control_center/app.py").read_text(encoding="utf-8")
        self.assertIn("services_page.windows_gpu_section(self)", app_src)
        po_text = (root / "locale/it/LC_MESSAGES/omarchy-enterprise.po").read_text(encoding="utf-8")
        msgids = set()
        cur, in_id = None, False
        for line in po_text.splitlines():
            if line.startswith("msgid "):
                if cur is not None:
                    msgids.add(cur)
                cur, in_id = ast.literal_eval(line[6:].strip()), True
            elif line.startswith("msgstr "):
                if cur is not None:
                    msgids.add(cur)
                cur, in_id = None, False
            elif in_id and line.startswith('"'):
                cur += ast.literal_eval(line.strip())
        svc_src = (root / "oe/control_center/services_page.py").read_text(encoding="utf-8")
        strings = {node.args[0].value for node in ast.walk(ast.parse(svc_src))
                   if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_"
                   and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)}
        missing = strings - msgids
        self.assertEqual(missing, set(), f"Missing Italian translations: {sorted(missing)}")


if __name__ == "__main__":
    unittest.main()
