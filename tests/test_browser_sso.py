# SPDX-License-Identifier: MIT
"""Unit tests for oe.browser_sso and BrowserSSO Group Policy integration."""

import json
from pathlib import Path
import tempfile
import unittest

from oe import browser_sso, group_policy as gp, services_apply as sa


class BrowserSsoTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_off_by_default_writes_nothing(self):
        st = browser_sso.status(self.root)
        self.assertFalse(st["enabled"])
        self.assertFalse(st["firefox_active"])
        self.assertEqual(st["chromium_files"], [])

        lines = browser_sso.apply({"enabled": False, "allowlist": [".example.com"]}, root=self.root)
        self.assertEqual(lines, ["Browser Kerberos SSO: off (unchanged)"])
        self.assertFalse((self.root / browser_sso.FIREFOX_POLICY.lstrip("/")).exists())
        for rel in browser_sso.CHROMIUM_POLICIES:
            self.assertFalse((self.root / rel.lstrip("/")).exists())

    def test_empty_allowlist_writes_nothing(self):
        lines = browser_sso.apply({"enabled": True, "allowlist": []}, root=self.root)
        self.assertEqual(lines, ["Browser Kerberos SSO: off (unchanged)"])
        self.assertFalse((self.root / browser_sso.FIREFOX_POLICY.lstrip("/")).exists())

    def test_apply_and_disable_clean_removal(self):
        lines = browser_sso.apply({
            "enabled": True,
            "allowlist": [".example.com", "intranet.example.com"],
            "delegated": ["sharepoint.example.com"],
            "allow_non_fqdn": True,
        }, root=self.root)
        self.assertTrue(any("policies.json" in line for line in lines))

        ff = json.loads((self.root / browser_sso.FIREFOX_POLICY.lstrip("/")).read_text(encoding="utf-8"))
        self.assertEqual(ff["policies"]["Authentication"]["SPNEGO"], [".example.com", "intranet.example.com"])
        self.assertEqual(ff["policies"]["Authentication"]["Delegated"], ["sharepoint.example.com"])
        self.assertEqual(ff["policies"]["Authentication"]["AllowNonFQDN"], {"SPNEGO": True, "NTLM": False})

        for rel in browser_sso.CHROMIUM_POLICIES:
            c = json.loads((self.root / rel.lstrip("/")).read_text(encoding="utf-8"))
            self.assertEqual(c["AuthServerAllowlist"], "*.example.com,intranet.example.com")
            self.assertEqual(c["AuthNegotiateDelegateAllowlist"], "sharepoint.example.com")

        browser_sso.disable(root=self.root)
        self.assertFalse((self.root / browser_sso.FIREFOX_POLICY.lstrip("/")).exists())
        for rel in browser_sso.CHROMIUM_POLICIES:
            self.assertFalse((self.root / rel.lstrip("/")).exists())
        self.assertFalse(browser_sso.read_config(self.root)["enabled"])

    def test_preserves_existing_admin_policies(self):
        ff_path = self.root / browser_sso.FIREFOX_POLICY.lstrip("/")
        ff_path.parent.mkdir(parents=True, exist_ok=True)
        ff_path.write_text(json.dumps({
            "policies": {
                "DisableTelemetry": True,
                "Authentication": {"PrivateBrowsing": True},
            }
        }), encoding="utf-8")

        other_chromium = self.root / "etc/chromium/policies/managed/admin-custom.json"
        other_chromium.parent.mkdir(parents=True, exist_ok=True)
        other_chromium.write_text(json.dumps({"HomepageLocation": "https://portal.example.com"}), encoding="utf-8")

        browser_sso.apply({"enabled": True, "allowlist": [".example.com"]}, root=self.root)
        ff = json.loads(ff_path.read_text(encoding="utf-8"))
        self.assertTrue(ff["policies"]["DisableTelemetry"])
        self.assertTrue(ff["policies"]["Authentication"]["PrivateBrowsing"])
        self.assertEqual(ff["policies"]["Authentication"]["SPNEGO"], [".example.com"])

        browser_sso.disable(root=self.root)
        self.assertTrue(ff_path.exists())
        ff_after = json.loads(ff_path.read_text(encoding="utf-8"))
        self.assertTrue(ff_after["policies"]["DisableTelemetry"])
        self.assertTrue(ff_after["policies"]["Authentication"]["PrivateBrowsing"])
        self.assertNotIn("SPNEGO", ff_after["policies"]["Authentication"])
        self.assertTrue(other_chromium.exists())

    def test_invalid_domain_rejected(self):
        with self.assertRaises(browser_sso.Invalid):
            browser_sso.validate({"enabled": True, "allowlist": ["https://bad/path"]})
        with self.assertRaises(browser_sso.Invalid):
            browser_sso.validate({"enabled": True, "allowlist": ["bad host"]})

    def test_gpo_browser_sso_integration(self):
        K = "Software\\Policies\\OmarchyEnterprise"
        entry = ({"guid": "{SSO}", "name": "SSO", "link": "", "omarchy_settings": 3}, [
            (K + "\\BrowserSSO", "Enabled", 1),
            (K + "\\BrowserSSO", "AllowNonFQDN", 0),
            (K + "\\BrowserSSO\\Allowlist", "1", ".example.com"),
            (K + "\\BrowserSSO\\Delegated", "1", "intranet.example.com"),
        ])
        keys = gp.merge([entry])
        cfg = gp.settings(keys, "example.com")
        self.assertEqual(cfg["browser_sso"], {
            "enabled": True,
            "allowlist": [".example.com"],
            "delegated": ["intranet.example.com"],
            "allow_non_fqdn": False,
        })
        host = sa.Host(self.root)
        lines, changed, errors = gp.apply(host, sa._write, sa._restore, sa._ok, cfg)
        self.assertEqual(errors, [])
        self.assertIn("browser_sso", changed)
        self.assertTrue(browser_sso.status(self.root)["firefox_active"])


if __name__ == "__main__":
    unittest.main()
