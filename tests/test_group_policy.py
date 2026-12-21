# SPDX-License-Identifier: MIT
"""oe.group_policy: Registry.pol merge, Omarchy settings, idempotent application, gpresult (no domain)."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from oe import enterprise_services as es
from oe import group_policy as gp
from oe import services_apply as sa

K = "Software\\Policies\\OmarchyEnterprise"
SMB = "[global]\n    workgroup = EXAMPLE\n    realm = EXAMPLE.COM\n    security = ADS\n"


def gpo(name, *entries):
    return ({"guid": "{" + name + "}", "name": name, "link": "", "omarchy_settings": len(entries)}, list(entries))


def listing(key, *items):
    return [(key, "**delvals.", b" \x00")] + [(key, str(i + 1), item) for i, item in enumerate(items)]


class FakeHost(sa.Host):
    def __init__(self, root, enabled=()):
        super().__init__(root)
        self.calls, self.enabled = [], set(enabled)

    def run(self, *args, input_text=None, timeout=60):
        self.calls.append(args)
        code = 0
        if args[:2] == ("systemctl", "is-enabled"):
            code = 0 if args[-1] in self.enabled else 1
        if args[:2] == ("getent", "group"):
            code = 0
        return SimpleNamespace(returncode=code, stdout="", stderr="")


class MergeTests(unittest.TestCase):
    def test_later_gpo_wins_and_deletions_apply(self):
        first = gpo("Base", (K + "\\RemoteDesktop", "Enabled", 1), (K + "\\RemoteDesktop", "MaxSessions", 5),
                    *listing(K + "\\RemoteDesktop\\AllowedGroups", "Domain Users", "rdp@other.example"),
                    ("Software\\Policies\\Microsoft\\Windows", "X", 1))
        second = gpo("OU", (K + "\\RemoteDesktop", "MaxSessions", 20), (K + "\\RemoteDesktop", "**del.Multisession", ""),
                     (K + "\\RemoteDesktop", "Multisession", 0))
        keys = gp.merge([first, second])
        self.assertNotIn("software\\policies\\microsoft\\windows", keys)
        configured = gp.settings(keys, "example.com")
        self.assertEqual(configured["rdp"], {"enabled": True, "max_sessions": 20, "session_mode": "workstation",
                                             "allowed_groups": ["domain users@example.com", "rdp@other.example"]})

    def test_utf16_strings_and_all_areas(self):
        text = lambda s: (s + "\x00").encode("utf-16-le")
        keys = gp.merge([gpo("All",
                             (K + "\\SSH", "Enabled", 1), (K + "\\SSH", "Kerberos", 0), *listing(K + "\\SSH\\Groups", text("Admins")),
                             (K + "\\Proxy", "Enabled", 1), (K + "\\Proxy", "Host", text("proxy.example.com")),
                             (K + "\\Proxy", "Port", 8080), *listing(K + "\\Proxy\\Exceptions", ".example.com"),
                             (K + "\\Firewall", "Enabled", 1), *listing(K + "\\Firewall\\RemoteDesktopFrom", "192.0.2.0/24"),
                             *listing(K + "\\Administrators\\Groups", "IT Staff"), (K + "\\LoginScreen", "Enterprise", 0))])
        configured = gp.settings(keys, "example.com")
        self.assertEqual(configured["ssh"], {"enabled": True, "groups": ["admins@example.com"], "kerberos": False})
        self.assertEqual(configured["proxy"], {"enabled": True, "host": "proxy.example.com", "port": 8080,
                                               "exceptions": [".example.com"]})
        self.assertEqual(configured["firewall"], {"enabled": True, "rdp_from": ["192.0.2.0/24"]})
        self.assertEqual(configured["admins"], {"groups": ["it staff"]})
        self.assertEqual(configured["login_screen"], {"enterprise": False})

    def test_client_printers_and_print_format(self):
        text = lambda s: (s + "\x00").encode("utf-16-le")
        keys = gp.merge([gpo("Printers", (K + "\\RemoteDesktop", "Enabled", 1), (K + "\\RemoteDesktop", "ClientPrinters", 0),
                             (K + "\\RemoteDesktop", "PrinterFormat", text("PCL")))])
        self.assertEqual(gp.settings(keys, "example.com")["rdp"],
                         {"enabled": True, "printer_redirection": False, "printer_format": "pcl"})
        keys = gp.merge([gpo("Unknown", (K + "\\RemoteDesktop", "Enabled", 1), (K + "\\RemoteDesktop", "PrinterFormat", text("xps")))])
        self.assertNotIn("printer_format", gp.settings(keys, "example.com")["rdp"], "an unknown format is ignored")

    def test_not_configured_is_absent(self):
        self.assertEqual(gp.settings(gp.merge([gpo("Empty")]), "example.com"), {})

    def test_real_registry_pol_format(self):
        from samba.dcerpc import misc, preg
        from samba.ndr import ndr_pack, ndr_unpack
        entry = preg.entry()
        entry.keyname, entry.valuename, entry.type, entry.data = K + "\\RemoteDesktop", "Enabled", misc.REG_DWORD, 0
        document = preg.file()
        document.num_entries, document.entries = 1, [entry]
        entry2 = preg.entry()
        entry2.keyname, entry2.valuename, entry2.type, entry2.data = K + "\\Proxy", "Host", misc.REG_SZ, "proxy.example.com"
        entry3 = preg.entry()
        entry3.keyname, entry3.valuename, entry3.type, entry3.data = "Software\\X", "Bin", misc.REG_BINARY, b"\xe0\x01\x02"
        document.num_entries, document.entries = 3, [entry, entry2, entry3]
        entries = gp.parse_registry_pol(ndr_pack(document))
        self.assertEqual(entries[1], (K + "\\Proxy", "Host", "proxy.example.com"))
        self.assertEqual(entries[2][2], b"\xe0\x01\x02", "binary values (Samba's reader fails on some) are kept as bytes")
        with self.assertRaises(ValueError):
            gp.parse_registry_pol(b"PReg\x01\x00\x00\x00[\x00")
        with self.assertRaises(ValueError):
            gp.parse_registry_pol(b"NotPReg!")
        self.assertEqual(gp.settings(gp.merge([gpo("Off", *entries)]), "example.com")["rdp"], {"enabled": False})


class SysvolTests(unittest.TestCase):
    def test_paths_are_checked(self):
        guid = "{3112B981-EF7E-45BC-AEF8-71F4715A3A89}"
        self.assertEqual(gp.sysvol_path("\\\\example.com\\SysVol\\example.com\\Policies\\" + guid),
                         "example.com/Policies/" + guid)
        for bad in ("", "\\\\example.com\\SysVol\\example.com\\Policies\\..",
                    "\\\\example.com\\SysVol\\example.com\\Policies\\" + guid + "\\..",
                    "\\\\example.com\\SysVol\\a b\\Policies\\" + guid, "\\\\example.com\\share\\x"):
            self.assertIsNone(gp.sysvol_path(bad), bad)

    def test_registry_pol_through_smbclient(self):
        directory = tempfile.mkdtemp()

        class Smb(sa.Host):
            def __init__(self, present):
                super().__init__("/")
                self.present, self.calls = present, []

            def run(self, *args, input_text=None, timeout=60):
                self.calls.append(args)
                if self.present:
                    Path(directory, "registry.pol").write_bytes(b"PReg\x01\x00\x00\x00")
                return SimpleNamespace(returncode=0 if self.present else 1, stdout="",
                                       stderr="" if self.present else "NT_STATUS_OBJECT_NAME_NOT_FOUND opening remote file\n"
                                       "ldb: Failed to connect to '/var/lib/samba/private/secrets.ldb'")

        host = Smb(True)
        raw, reason = gp._read_registry_pol(host, "dc1.example.com", "example.com/Policies/{X}", directory)
        self.assertEqual((raw[:4], reason), (b"PReg", ""))
        self.assertEqual(host.calls[0][:3], ("smbclient", "//dc1.example.com/SysVol", "--machine-pass"))
        self.assertIn("--option=client signing=required", host.calls[0])
        raw, reason = gp._read_registry_pol(Smb(False), "dc1.example.com", "example.com/Policies/{X}", directory)
        self.assertIsNone(raw)
        self.assertIn("NOT_FOUND", reason)


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.put("/etc/samba/smb.conf", SMB)

    def put(self, path, text):
        target = self.root / path.lstrip("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    def test_rdp_changes_only_when_different_and_state_is_recorded(self):
        current = es.rdp_validate(dict(es.RDP_DEFAULTS, allowed_groups=["domain users@example.com"]))
        self.put(es.RDP_CONFIG, es.rdp_render(current))
        (self.root / "var/lib/pacman/local/omarchy-enterprise-rdp-1.2.3-1").mkdir(parents=True)
        host = FakeHost(self.root, enabled={"oe-rdp"})
        same = gpo("Same", (K + "\\RemoteDesktop", "Enabled", 1),
                   *listing(K + "\\RemoteDesktop\\AllowedGroups", "domain users"))
        lines, state = gp.update(host, sa._write, sa._restore, sa._ok, fetch=lambda: ("dc1.example.com", [same]),
                                 now=lambda: 1000)
        self.assertIn("Remote Desktop: unchanged", lines)
        self.assertFalse(any(c[:2] == ("systemctl", "restart") for c in host.calls))
        recorded = json.loads((self.root / gp.STATE.lstrip("/")).read_text())
        self.assertEqual((recorded["dc"], recorded["changed"], recorded["gpos"][0]["name"]), ("dc1.example.com", [], "Same"))
        more = gpo("More", (K + "\\RemoteDesktop", "Enabled", 1), (K + "\\RemoteDesktop", "MaxSessions", 3),
                   *listing(K + "\\RemoteDesktop\\AllowedGroups", "domain users"))
        lines, state = gp.update(host, sa._write, sa._restore, sa._ok, fetch=lambda: ("dc1.example.com", [more]))
        self.assertEqual(state["changed"], ["rdp"])
        self.assertIn("max_sessions = 3", (self.root / es.RDP_CONFIG.lstrip("/")).read_text())
        self.assertTrue(any(c == ("systemctl", "restart", "oe-rdp") for c in host.calls))
        self.assertIn("Omarchy Enterprise settings from Group Policy:", gp.report(gp.read_state(host)))

    def test_dry_run_changes_nothing(self):
        host = FakeHost(self.root)
        off = gpo("Off", (K + "\\RemoteDesktop", "Enabled", 0))
        lines, state = gp.update(host, sa._write, sa._restore, sa._ok, fetch=lambda: ("dc1", [off]), dry_run=True)
        self.assertTrue(any(line.startswith("rdp: would apply") for line in lines))
        # read-only calls only: unit states and the installed versions for the inventory line
        self.assertEqual([c for c in host.calls if (c[0] != "systemctl" or c[1] != "is-enabled") and c[0] != "pacman"], [])
        self.assertTrue(all(c[:2] == ("pacman", "-Q") for c in host.calls if c[0] == "pacman"))
        self.assertFalse((self.root / gp.STATE.lstrip("/")).exists())

    def test_firewall_rules_follow_the_policy(self):
        rules = self.root / "etc/ufw"
        rules.mkdir(parents=True)
        (rules / "ufw.conf").write_text("ENABLED=yes\n")
        comment = ("omarchy-enterprise: " + gp.GPO_LABEL).encode().hex()
        (rules / "user.rules").write_text(f"### tuple ### allow tcp 3389 0.0.0.0/0 any 198.51.100.0/24 in comment={comment}\n")
        host = FakeHost(self.root)
        policy = gpo("FW", (K + "\\Firewall", "Enabled", 1), *listing(K + "\\Firewall\\RemoteDesktopFrom", "192.0.2.0/24"))
        lines, state = gp.update(host, sa._write, sa._restore, sa._ok, fetch=lambda: ("dc1", [policy]))
        ufw = [c for c in host.calls if c[0] == "ufw"]
        self.assertEqual(ufw[0][:6], ("ufw", "allow", "proto", "tcp", "from", "192.0.2.0/24"))
        self.assertEqual(ufw[0][-1], "omarchy-enterprise: gpo rdp")
        self.assertEqual(ufw[1][:4], ("ufw", "--force", "delete", "allow"))
        self.assertIn("198.51.100.0/24", ufw[1])

    def test_errors_in_one_area_do_not_stop_the_others(self):
        host = FakeHost(self.root)
        bad = gpo("Bad", (K + "\\Proxy", "Enabled", 1), (K + "\\Proxy", "Host", "not a host!"),
                  (K + "\\SSH", "Enabled", 0))
        lines, state = gp.update(host, sa._write, sa._restore, sa._ok, fetch=lambda: ("dc1", [bad]))
        self.assertTrue(state["errors"][0].startswith("proxy:"))
        self.assertIn("SSH for domain accounts: off (unchanged)", lines)

    def test_outside_a_domain(self):
        (self.root / "etc/samba/smb.conf").write_text("[global]\n")
        with self.assertRaises(gp.Unavailable):
            gp.update(FakeHost(self.root), sa._write, sa._restore, sa._ok, fetch=lambda: ("dc1", []))


if __name__ == "__main__":
    unittest.main()
