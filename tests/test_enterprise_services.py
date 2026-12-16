# SPDX-License-Identifier: MIT
import tomllib
import unittest

from oe import enterprise_services as es


class RemoteDesktopService(unittest.TestCase):
    def test_render_round_trips_and_matches_the_service_schema(self):
        doc = {"session_mode": "multisession", "allowed_groups": ["domain users@example.com", "domain admins@example.com"],
               "max_sessions": 10, "disconnected_timeout_minutes": 120}
        text = es.rdp_render(doc)
        data = tomllib.loads(text)
        self.assertEqual(data["allowed_groups"], ["domain users@example.com", "domain admins@example.com"])
        self.assertEqual(data["session_cpu_quota"], "200%")
        self.assertNotIn("enabled_at_boot", data, "start at boot is a systemd setting, not a service key")
        back = es.rdp_parse(text, enabled_at_boot=False)
        self.assertEqual(back["session_mode"], "multisession")
        self.assertFalse(back["enabled_at_boot"])
        self.assertIs(data["allow_ip_logon"], True, "connections by IP address are allowed by default")
        self.assertIs(es.rdp_parse(es.rdp_render(doc | {"allow_ip_logon": False}))["allow_ip_logon"], False)
        self.assertIs(data["printer_redirection"], True, "client printers are on by default")
        self.assertEqual(data["printer_format"], "postscript")
        back = es.rdp_parse(es.rdp_render(doc | {"printer_redirection": False, "printer_format": "pdf"}))
        self.assertEqual((back["printer_redirection"], back["printer_format"]), (False, "pdf"))
        self.assertIs(data["microphone_redirection"], True, "the client microphone is on by default")
        self.assertIs(es.rdp_parse(es.rdp_render(doc | {"microphone_redirection": False}))["microphone_redirection"], False)

    def test_invalid_documents_name_the_field(self):
        base = {"allowed_groups": ["g"]}
        for change, field in [({"session_mode": "server"}, "session_mode"), ({"allowed_groups": []}, "allowed_groups"),
                              ({"allowed_groups": ["a,b"]}, "allowed_groups"), ({"allowed_groups": ["G", "g"]}, "allowed_groups"),
                              ({"max_sessions": 0}, "max_sessions"), ({"session_memory_max": "4 GB"}, "session_memory_max"),
                              ({"session_cpu_quota": "2"}, "session_cpu_quota"), ({"session_tasks_max": 1}, "session_tasks_max"),
                              ({"allow_ip_logon": "yes"}, "allow_ip_logon"), ({"extra": 1}, "extra"),
                              ({"printer_format": "xps"}, "printer_format"), ({"printer_redirection": 1}, "printer_redirection"),
                              ({"microphone_redirection": "on"}, "microphone_redirection")]:
            with self.subTest(change=change):
                with self.assertRaises(es.Invalid) as raised:
                    es.rdp_validate(base | change)
                self.assertIn(field, str(raised.exception))


LDAP = {"servers": ["ldaps://ldap.example.com"], "search_base": "dc=example,dc=com",
        "allowed_groups": ["rdp-users"], "bind_dn": "cn=reader,dc=example,dc=com"}


class LdapDirectory(unittest.TestCase):
    def test_sssd_domain_is_enabled_on_its_own_and_has_no_password(self):
        text = es.sssd_render(LDAP, bind_password_present=True)
        self.assertIn("[domain/omarchy-ldap]", text)
        self.assertIn("enabled = true", text)
        self.assertIn("ldap_tls_reqcert = demand", text)
        self.assertIn("ldap_id_use_start_tls = false", text)
        self.assertIn("simple_allow_groups = rdp-users", text)
        self.assertIn("ldap_default_authtok_type = password", text)
        self.assertNotIn("ldap_default_authtok =", text, "the password is appended by services-apply")

    def test_clear_text_ldap_for_logins_needs_a_ca_for_starttls(self):
        plain = LDAP | {"servers": ["ldap://ldap.example.com"]}
        with self.assertRaises(es.Invalid):
            es.ldap_validate(plain)
        text = es.sssd_render(plain | {"ca_certificate": "/etc/ssl/certs/company.pem"}, bind_password_present=False)
        self.assertIn("ldap_id_use_start_tls = true", text)
        self.assertNotIn("authtok", text)
        # An address book only (no logins) may use plain LDAP.
        es.ldap_validate(plain | {"use_for_login": False})

    def test_bad_values_are_refused(self):
        for change in [{"servers": ["http://x"]}, {"servers": ["ldaps://x/path"]}, {"servers": ["ldaps://u@x"]},
                       {"search_base": "example.com"}, {"ca_certificate": "relative.pem"},
                       {"allowed_groups": []}, {"use_for_login": False, "use_as_address_book": False},
                       {"address_book_name": 'a"b'}, {"servers": ["ldaps://bad host"]}]:
            with self.subTest(change=change):
                with self.assertRaises(es.Invalid):
                    es.ldap_validate(LDAP | change)


class Thunderbird(unittest.TestCase):
    def test_nothing_configured_renders_nothing(self):
        self.assertIsNone(es.thunderbird_render(None, None))
        self.assertIsNone(es.thunderbird_render(LDAP | {"use_as_address_book": False}, {"carddav_url": ""}))

    def test_ldap_carddav_and_caldav_become_autoconfig_defaults(self):
        dav = {"carddav_url": "https://cloud.example.com/remote.php/dav/addressbooks/users/{user}/contacts/",
               "caldav_url": "https://cloud.example.com/remote.php/dav/calendars/{user}/personal/"}
        pref, cfg = es.thunderbird_render(LDAP, dav)
        self.assertIn('pref("general.config.filename", "omarchy-enterprise.cfg");', pref)
        self.assertTrue(cfg.startswith("//"), "AutoConfig ignores the first line")
        self.assertIn('"ldaps://ldap.example.com/dc=example,dc=com??sub?(objectclass=*)"', cfg)
        self.assertIn('dirType", 102', cfg)
        self.assertIn('"https://cloud.example.com/remote.php/dav/addressbooks/users/" + oeUser + "/contacts/"', cfg)
        self.assertIn('calendar.registry.omarchy-caldav.type", "caldav"', cfg)
        self.assertIn('split("@")[0]', cfg)
        self.assertNotIn("defaultPref(\"\"", cfg)

    def test_dav_urls_must_be_https_without_credentials(self):
        for url in ["http://cloud/x", "https://u:p@cloud/x", 'https://cloud/x"y', "https://cloud/{user}/{user}"]:
            with self.subTest(url=url):
                with self.assertRaises(es.Invalid):
                    es.dav_validate({"carddav_url": url})


class VCard(unittest.TestCase):
    def test_counts_contacts_and_refuses_other_files(self):
        data = b"BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Mario\r\nEND:VCARD\r\nBEGIN:VCARD\r\nFN:Luigi\r\nEND:VCARD\r\n"
        self.assertEqual(es.vcard_count(data), 2)
        for bad in [b"", b"hello", b"BEGIN:VCARD\nFN:x\n"]:
            with self.assertRaises(es.Invalid):
                es.vcard_count(bad)


if __name__ == "__main__":
    unittest.main()


class DirectoryGroupsWithSpaces(unittest.TestCase):
    def test_domain_users_and_domain_admins_are_accepted_and_escaped_for_sudoers(self):
        from oe import directory
        files = directory.render("example.com", "EXAMPLE", "Domain Users", "Domain Admins")
        sssd = next(v for k, v in files.items() if "sssd" in k)
        self.assertIn("simple_allow_groups = Domain Users@example.com, Domain Admins@example.com", sssd)
        self.assertEqual(files["enterprise-sudoers"], "%Domain\\ Admins@example.com ALL=(ALL:ALL) ALL\n")
        for bad in (" leading", "trailing ", "double  space", "semi;colon", "Domain Users"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                directory.render("example.com", "EXAMPLE", bad, "domain users" if bad == "Domain Users" else "admins")
