# SPDX-License-Identifier: MIT
"""Unit tests for oe.network_drives and NetworkDrives Group Policy integration."""

import os
from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired
import tempfile
import unittest
from unittest.mock import patch

from oe import group_policy as gp, network_drives, services_apply as sa


class NetworkDrivesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_off_by_default_writes_nothing_and_does_not_touch_pam(self):
        st = network_drives.status(self.root)
        self.assertFalse(st["enabled"])
        self.assertFalse(st["service_installed"])
        lines = network_drives.apply({"enabled": False, "drives": ["Shared | smb://fs.example.com/shared"]}, root=self.root)
        self.assertEqual(lines, ["Network drives at login: off (unchanged)"])
        self.assertFalse((self.root / "etc/pam.d").exists())
        self.assertEqual(network_drives.mount_all(root=self.root), [])

    def test_apply_and_disable_manage_user_service_only(self):
        network_drives.apply({
            "enabled": True,
            "timeout_seconds": 8,
            "drives": [
                r"Finance | \\files.example.com\finance | finance@example.com",
                "Public | smb://files.example.com/public",
            ],
        }, root=self.root)
        st = network_drives.status(self.root)
        self.assertTrue(st["enabled"])
        self.assertTrue(st["service_enabled"])
        self.assertEqual(st["drives"][0]["uri"], "smb://files.example.com/finance")
        self.assertFalse((self.root / "etc/pam.d").exists())

        unit = (self.root / network_drives.USER_SERVICE.lstrip("/")).read_text(encoding="utf-8")
        self.assertIn("ExecStart=-/usr/bin/omarchy-enterprise network-drives mount", unit)

        network_drives.disable(root=self.root)
        st2 = network_drives.status(self.root)
        self.assertFalse(st2["enabled"])
        self.assertFalse(st2["service_installed"])
        self.assertFalse(st2["service_enabled"])

    def test_group_filtering_and_nonblocking_timeout_and_failure(self):
        network_drives.apply({
            "enabled": True,
            "timeout_seconds": 5,
            "drives": [
                {"name": "Finance", "uri": "smb://fs.example.com/finance", "groups": ["finance@example.com"]},
                {"name": "IT", "uri": "smb://fs.example.com/it", "groups": ["it-staff"]},
                {"name": "Public", "uri": "smb://fs.example.com/public", "groups": []},
            ],
        }, root=self.root)

        def fake_run(cmd, **_kwargs):
            if "klist" in cmd[0]:
                return CompletedProcess(cmd, 0, "", "")
            if cmd[-1].endswith("/finance"):
                raise TimeoutExpired(cmd, 5)
            return CompletedProcess(cmd, 0, "", "")

        with patch("oe.network_drives.shutil.which", side_effect=lambda name: f"/usr/bin/{name}"):
            res = network_drives.mount_all(
                root=self.root,
                run=fake_run,
                user_groups={"finance", "domain users@example.com"},
            )
        by_name = {r["name"]: r["status"] for r in res}
        self.assertEqual(by_name, {"Finance": "timeout", "Public": "mounted"})
        self.assertNotIn("IT", by_name)

    def test_groups_with_spaces_and_any_case(self):
        out = "Domain Users@example.com\0EXAMPLE\\IT Staff\0wheel\0"

        def fake_run(cmd, **_kwargs):
            self.assertEqual(cmd[1:], ["-Gnz"])
            return CompletedProcess(cmd, 1, out, "id: cannot find name for group ID 5000")

        groups = network_drives.current_user_groups(run=fake_run)
        self.assertEqual(groups, {"domain users@example.com", "example\\it staff", "wheel"})
        for wanted in ("domain users", "DOMAIN USERS@example.com", "EXAMPLE\\Domain Users", "It Staff"):
            self.assertTrue(network_drives._group_matches([wanted], groups), wanted)
        for wanted in ("users", "domain", "domain admins", "staff"):
            self.assertFalse(network_drives._group_matches([wanted], groups), wanted)

    def test_real_id_output_is_understood(self):
        self.assertTrue(network_drives.current_user_groups())

    def _mount(self, ticket, mounts=""):
        network_drives.apply({"enabled": True, "drives": ["Public | smb://fs.example.com/public"]}, root=self.root)
        calls = []

        def fake_run(cmd, env=None, **_kwargs):
            calls.append((cmd, (env or {}).get("KRB5CCNAME")))
            out = f"{os.getpid()}\n" if "--property=MainPID" in cmd else mounts if cmd[1:] == ["mount", "-l"] else ""
            return CompletedProcess(cmd, 0, out, "")

        with patch("oe.network_drives.shutil.which", side_effect=lambda name: f"/usr/bin/{name}"), \
             patch("oe.network_drives.kerberos_ticket.environment", return_value=ticket), \
             patch.dict(os.environ):
            os.environ.pop("KRB5CCNAME", None)
            return network_drives.mount_all(root=self.root, run=fake_run, user_groups=set()), calls

    def test_sssd_ticket_reaches_gvfs(self):
        cache = "FILE:/tmp/krb5cc_1000_AbC123"
        restart = ["systemctl", "--user", "try-restart", "gvfs-daemon.service"]
        result, calls = self._mount({"KRB5CCNAME": cache})
        self.assertEqual(result[0]["status"], "mounted")
        commands = [cmd for cmd, _cache in calls]
        self.assertIn(["systemctl", "--user", "set-environment", f"KRB5CCNAME={cache}"], commands)
        self.assertIn(restart, commands)
        self.assertEqual(calls[-1], (["/usr/bin/gio", "mount", "smb://fs.example.com/public"], cache))
        # Outside a sign-in GVfs is never restarted under a mount in use
        _result, calls = self._mount({"KRB5CCNAME": cache}, "Mount(0): data -> smb://fs.example.com/data/\n")
        self.assertNotIn(restart, [cmd for cmd, _cache in calls])

    def test_missing_ticket_is_logged(self):
        with self.assertLogs("oe.network_drives", "WARNING") as log:
            result, calls = self._mount(None)
        self.assertEqual(result, [{"uri": "smb://fs.example.com/public", "status": "skipped_no_ticket"}])
        self.assertEqual(calls, [])
        self.assertIn("no valid Kerberos ticket", log.output[0])

    def test_validation_rejects_bad_uri_and_traversal(self):
        with self.assertRaises(network_drives.Invalid):
            network_drives.normalize_uri("http://files.example.com/share")
        with self.assertRaises(network_drives.Invalid):
            network_drives.normalize_uri("smb://files.example.com/../etc")

    def test_gpo_network_drives_integration(self):
        K = "Software\\Policies\\OmarchyEnterprise"
        entry = ({"guid": "{ND}", "name": "ND", "link": "", "omarchy_settings": 2}, [
            (K + "\\NetworkDrives", "Enabled", 1),
            (K + "\\NetworkDrives", "TimeoutSeconds", 12),
            (K + "\\NetworkDrives\\Drives", "1", "Shared | smb://fs.example.com/shared | domain users"),
        ])
        keys = gp.merge([entry])
        cfg = gp.settings(keys, "example.com")
        host = sa.Host(self.root)
        lines, changed, errors = gp.apply(host, sa._write, sa._restore, sa._ok, cfg)
        self.assertEqual(errors, [])
        self.assertIn("network_drives", changed)
        self.assertTrue(network_drives.status(self.root)["service_enabled"])


if __name__ == "__main__":
    unittest.main()
