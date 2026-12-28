# SPDX-License-Identifier: MIT
"""The "Use the GPU in the VM" button: compose file added to the VM, the Windows disk never changed, undo."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from oe import gpu_vm


def fake_sys(root, gpu="0000:03:00.0", audio=True, driver="vfio-pci"):
    devs = Path(root, "bus/pci/devices")
    for pci, cls, group in ((gpu, "0x030000", "14"), (gpu[:-1] + "1", "0x040300", "14")):
        if pci.endswith(".1") and not audio:
            continue
        d = devs / pci
        d.mkdir(parents=True)
        (d / "class").write_text(cls + "\n")
        g = Path(root, "kernel/iommu_groups", group)
        g.mkdir(parents=True, exist_ok=True)
        os.symlink(g, d / "iommu_group")
        drv = Path(root, "bus/pci/drivers", driver)
        drv.mkdir(parents=True, exist_ok=True)
        os.symlink(drv, d / "driver")
    return Path(root)


class FakeDocker:
    """A container made by docker compose with the Windows disk in /srv/win (bind)."""

    def __init__(self, compose_file, storage="/srv/win", config_storage=None, running=False, labels=True):
        self.compose_file = str(compose_file)
        self.storage, self.config_storage = storage, config_storage or storage
        self.running, self.labels, self.extra = running, labels, []
        self.recreated = []

    def inspect(self, name):
        labels = {"com.docker.compose.project": "win", "com.docker.compose.service": "windows",
                  "com.docker.compose.project.working_dir": "/srv",
                  "com.docker.compose.project.config_files": ",".join([self.compose_file, *self.extra])} if self.labels else {}
        mounts = [{"Type": "bind", "Source": self.storage, "Destination": "/storage"},
                  {"Type": "volume", "Name": "a" * 64, "Destination": "/var/cache"}]
        if self.extra:
            mounts.append({"Type": "bind", "Source": "/var/run/omarchy-windows", "Destination": "/tmp/spice"})
        return {"Config": {"Labels": labels}, "State": {"Running": self.running}, "Mounts": mounts}

    def config(self, origin, extra):
        volumes = [{"type": "bind", "source": self.config_storage, "target": "/storage"}]
        if extra:
            volumes.append({"type": "bind", "source": "/var/run/omarchy-windows", "target": "/tmp/spice"})
        return {"environment": {"ARGUMENTS": "-rtc base=localtime"}, "volumes": volumes}

    def recreate(self, origin, extra):
        self.recreated.append(list(extra))
        self.extra = list(extra)


class PureTests(unittest.TestCase):
    def test_kvmfr_size(self):
        self.assertEqual(gpu_vm.kvmfr_size("options kvmfr static_size_mb=128\n"), 128)
        for bad in ("", "options kvmfr static_size_mb=4\n", "# options kvmfr static_size_mb=64\n"):
            with self.assertRaises(RuntimeError):
                gpu_vm.kvmfr_size(bad)

    def test_override_keeps_the_vm_arguments_and_adds_gpu_and_looking_glass(self):
        doc = gpu_vm.override("windows", "-rtc base=localtime", "0000:03:00.0", "14", "0000:03:00.1", "14", 64)
        service = doc["services"]["windows"]
        args = service["environment"]["ARGUMENTS"]
        self.assertTrue(args.startswith("-rtc base=localtime -device ivshmem-plain"))
        for part in ("mem-path=/dev/kvmfr0,size=64M,share=yes", "vfio-pci,host=0000:03:00.0,bus=oe-gpu-rp,addr=0x0.0,multifunction=on",
                     "vfio-pci,host=0000:03:00.1,bus=oe-gpu-rp,addr=0x0.1", "-spice unix=on,addr=/tmp/spice/spice.sock"):
            self.assertIn(part, args)
        self.assertEqual(service["devices"], ["/dev/kvmfr0:/dev/kvmfr0", "/dev/vfio/vfio:/dev/vfio/vfio", "/dev/vfio/14:/dev/vfio/14"])
        self.assertEqual(service["ulimits"]["memlock"], {"soft": -1, "hard": -1})
        self.assertNotIn("volumes", {k for k, v in service.items() if v == []})
        with self.assertRaises(ValueError):
            gpu_vm.override("windows", "", "0000:03:00.0; rm", "14", "", "", 64)

    def test_compose_origin_needs_compose_labels(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d, "docker-compose.yml")
            f.write_text("services: {}\n")
            docker = FakeDocker(f)
            self.assertEqual(gpu_vm.compose_origin(docker.inspect("w"))["files"], [str(f)])
            docker.extra = [str(gpu_vm.OVERRIDE)]
            self.assertEqual(gpu_vm.compose_origin(docker.inspect("w"))["files"], [str(f)], "own file left out")
            with self.assertRaises(RuntimeError):
                gpu_vm.compose_origin(FakeDocker(f, labels=False).inspect("w"))

    def test_folders_compared(self):
        before = gpu_vm.container_folders(FakeDocker("/x").inspect("w"))
        self.assertEqual(before, {"/storage": "/srv/win"}, "anonymous volume of the image left out")
        self.assertEqual(gpu_vm.folder_problems(before, {"/storage": "/srv/other"}), ["/storage: /srv/win -> /srv/other"])
        self.assertEqual(gpu_vm.config_folders({"volumes": [{"type": "volume", "source": "data", "target": "/storage"}]}, "win"),
                         {"/storage": "volume:win_data"})

    def test_audio_function_only_with_audio_class(self):
        with tempfile.TemporaryDirectory() as d:
            root = fake_sys(d)
            self.assertEqual(gpu_vm.audio_function("0000:03:00.0", root), "0000:03:00.1")
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(gpu_vm.audio_function("0000:03:00.0", fake_sys(d, audio=False)), "")


class ApplyRemoveTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.compose = self.dir / "docker-compose.yml"
        self.compose.write_text("services: {}\n")
        (self.dir / "kvmfr.conf").write_text("options kvmfr static_size_mb=64\n")
        (self.dir / "kvmfr0").write_text("")
        self.conf = {"CONTAINER": "windows", "AUTO_PAUSE": "yes"}
        self.updates = []
        patches = [mock.patch.object(gpu_vm, "OVERRIDE", self.dir / "etc/windows-gpu-compose.yml"),
                   mock.patch.object(gpu_vm, "STATE", self.dir / "lib/gpu-vm.json"),
                   mock.patch.object(gpu_vm, "KVMFR_CONF", self.dir / "kvmfr.conf"),
                   mock.patch.object(gpu_vm, "KVMFR_DEV", self.dir / "kvmfr0"),
                   mock.patch.object(gpu_vm, "SPICE_DIR", str(self.dir / "spice")),
                   mock.patch.object(gpu_vm, "_conf", lambda: self.conf),
                   mock.patch.object(gpu_vm, "_update_conf", lambda u: self.updates.append(u)),
                   mock.patch("oe.gpu_passthrough.configured_gpu", return_value="0000:03:00.0")]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.sys = fake_sys(self.dir / "sys")
        self.run = mock.Mock()

    def test_apply_then_remove(self):
        docker = FakeDocker(self.compose)
        lines = gpu_vm.apply(docker=docker, sys_root=self.sys, run=self.run)
        self.assertIn("GPU 0000:03:00.0 and its audio 0000:03:00.1 added to the Windows VM", lines)
        self.assertEqual(docker.recreated, [[str(gpu_vm.OVERRIDE)]])
        doc = json.loads(gpu_vm.OVERRIDE.read_text().split("\n", 1)[1])
        self.assertIn("ivshmem-plain", doc["services"]["windows"]["environment"]["ARGUMENTS"])
        self.assertEqual(oct(gpu_vm.OVERRIDE.stat().st_mode & 0o777), "0o644")
        self.assertEqual(self.updates[-1], {"AUTO_PAUSE": "no", "GPU_PASSTHROUGH": "vfio", "GPU_PCI": "0000:03:00.0"})
        self.assertTrue(gpu_vm.in_use())
        self.run.assert_called_once()
        gpu_vm.remove(docker=docker)
        self.assertEqual(docker.recreated[-1], [])
        self.assertFalse(gpu_vm.OVERRIDE.exists())
        self.assertFalse(gpu_vm.in_use())
        self.assertEqual(self.updates[-1], {"AUTO_PAUSE": "yes", "GPU_PASSTHROUGH": "off", "GPU_PCI": ""})

    def test_another_disk_is_refused_and_nothing_changes(self):
        docker = FakeDocker(self.compose, config_storage="/srv/empty")
        with self.assertRaisesRegex(RuntimeError, "other folders.*/storage: /srv/win -> /srv/empty"):
            gpu_vm.apply(docker=docker, sys_root=self.sys, run=self.run)
        self.assertEqual(docker.recreated, [])
        self.assertFalse(gpu_vm.OVERRIDE.exists())
        self.assertFalse(gpu_vm.in_use())
        self.assertEqual(self.updates, [])

    def test_running_vm_gpu_not_on_vfio_or_no_looking_glass_are_refused(self):
        with self.assertRaisesRegex(RuntimeError, "running"):
            gpu_vm.apply(docker=FakeDocker(self.compose, running=True), sys_root=self.sys, run=self.run)
        (self.dir / "kvmfr.conf").write_text("")
        with self.assertRaisesRegex(RuntimeError, "Looking Glass is not configured"):
            gpu_vm.apply(docker=FakeDocker(self.compose), sys_root=self.sys, run=self.run)
        other = fake_sys(self.dir / "sys2", driver="nvidia")
        with self.assertRaisesRegex(RuntimeError, "not on vfio-pci"):
            gpu_vm.apply(docker=FakeDocker(self.compose), sys_root=other, run=self.run)

    def test_remove_without_state_does_nothing(self):
        docker = FakeDocker(self.compose)
        self.assertIn("nothing to undo", gpu_vm.remove(docker=docker)[0])
        self.assertEqual(docker.recreated, [])

    def test_menu_entry(self):
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": ""}):
            path = gpu_vm.write_menu_entry(self.dir)
            text = path.read_text()
            self.assertIn("Exec=omarchy-launch-floating-terminal-with-presentation omarchy-enterprise gpu use-in-vm\n", text)
            gpu_vm.remove_menu_entry(self.dir)
            self.assertFalse(path.exists())


class ButtonTests(unittest.TestCase):
    def test_button_order_and_rollback(self):
        calls = []
        sudo = lambda *a: calls.append(a) or (1 if a == ("vm-apply",) else 0)
        with mock.patch("os.geteuid", return_value=1000), \
                mock.patch("oe.gpu_passthrough.panel_state", return_value={"setup_done": True}), \
                mock.patch("oe.gpu_passthrough._sudo", side_effect=sudo), \
                mock.patch.object(gpu_vm, "in_use", return_value=False), \
                mock.patch.object(gpu_vm, "_vm_running", return_value=False), \
                mock.patch("subprocess.run", return_value=mock.Mock(returncode=0)):
            self.assertEqual(gpu_vm.use_in_vm(yes=True), 1)
        self.assertEqual(calls, [("mode", "vm"), ("vm-apply",), ("mode", "host")], "GPU given back when the VM change fails")

    def _button(self, in_use, on_vfio=True, apply_rc=1):
        calls = []
        sudo = lambda *a: calls.append(a) or (apply_rc if a == ("vm-apply",) else 0)
        with mock.patch("os.geteuid", return_value=1000), \
                mock.patch("oe.gpu_passthrough.panel_state", return_value={"setup_done": True}), \
                mock.patch("oe.gpu_passthrough._sudo", side_effect=sudo), \
                mock.patch("oe.gpu_passthrough.looking_glass", return_value=0), \
                mock.patch.object(gpu_vm, "in_use", side_effect=in_use), \
                mock.patch.object(gpu_vm, "gpu_on_vfio", return_value=on_vfio), \
                mock.patch.object(gpu_vm, "_vm_running", return_value=False), \
                mock.patch.object(gpu_vm, "write_menu_entry"), \
                mock.patch.object(gpu_vm, "SPICE_DIR", "/"), \
                mock.patch("pathlib.Path.exists", return_value=True), \
                mock.patch("subprocess.call", return_value=0), \
                mock.patch("subprocess.run", return_value=mock.Mock(returncode=0)):
            rc = gpu_vm.use_in_vm(yes=True)
        return rc, calls

    def test_a_failed_vm_change_after_the_state_was_saved_is_undone_before_the_gpu_goes_back(self):
        rc, calls = self._button([False, True])
        self.assertEqual(rc, 1)
        self.assertEqual(calls, [("mode", "vm"), ("vm-apply",), ("vm-remove",), ("mode", "host")])

    def test_after_a_restart_the_gpu_is_given_to_the_vm_again(self):
        rc, calls = self._button([True], on_vfio=False)
        self.assertEqual((rc, calls), (0, [("mode", "vm")]))
        rc, calls = self._button([True], on_vfio=True)
        self.assertEqual((rc, calls), (0, []))

    def test_gpu_on_vfio_reads_the_recorded_gpu(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp, "gpu-vm.json")
            dev = Path(tmp, "sys/bus/pci/devices/0000:01:00.0")
            dev.mkdir(parents=True)
            Path(tmp, "drivers/vfio-pci").mkdir(parents=True)
            Path(tmp, "drivers/nvidia").mkdir(parents=True)
            self.assertFalse(gpu_vm.gpu_on_vfio(state, Path(tmp, "sys")))
            state.write_text(json.dumps({"gpu": "0000:01:00.0"}))
            (dev / "driver").symlink_to(Path(tmp, "drivers/nvidia"))
            self.assertFalse(gpu_vm.gpu_on_vfio(state, Path(tmp, "sys")))
            (dev / "driver").unlink()
            (dev / "driver").symlink_to(Path(tmp, "drivers/vfio-pci"))
            self.assertTrue(gpu_vm.gpu_on_vfio(state, Path(tmp, "sys")))

    def test_undoing_the_setup_takes_the_gpu_out_of_the_vm_first(self):
        from oe import gpu_passthrough
        with mock.patch("os.geteuid", return_value=1000), \
                mock.patch.object(gpu_vm, "in_use", return_value=True), \
                mock.patch.object(gpu_vm, "stop_using_in_vm", return_value=1) as stop, \
                mock.patch("oe.gpu_passthrough._sudo") as sudo, \
                mock.patch("subprocess.call") as call:
            self.assertEqual(gpu_passthrough.uninstall(yes=True), 1)
        stop.assert_called_once_with(True)
        sudo.assert_not_called()
        call.assert_not_called()

    def test_nothing_without_setup_or_as_root(self):
        with mock.patch("os.geteuid", return_value=0):
            self.assertEqual(gpu_vm.use_in_vm(yes=True), 1)
        with mock.patch("os.geteuid", return_value=1000), \
                mock.patch("oe.gpu_passthrough.panel_state", return_value={"setup_done": False}), \
                mock.patch("oe.gpu_passthrough._sudo") as sudo:
            self.assertEqual(gpu_vm.use_in_vm(yes=True), 1)
            sudo.assert_not_called()

    def test_the_idle_check_reads_the_same_state_file(self):
        from oe import vm_idle
        self.assertEqual(vm_idle.GPU_VM_STATE, gpu_vm.STATE)

    def test_panel_actions(self):
        from oe import gpu_passthrough
        self.assertEqual(gpu_passthrough.PANEL_ACTIONS["use-in-vm"], ["use-in-vm"])
        self.assertEqual(gpu_passthrough.PANEL_ACTIONS["stop-using-in-vm"], ["stop-using-in-vm"])


if __name__ == "__main__":
    unittest.main()
