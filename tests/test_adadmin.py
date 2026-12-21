# SPDX-License-Identifier: MIT
"""oe.adadmin: Active Directory tools. The directory runs on a real (local) ldb database; DNS and
WinRM are replaced by fakes, so nothing here talks to a domain controller."""
import ast
import base64
import gettext
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from oe.adadmin import AdminError, admincenter, adsi, dhcp, directory, dns, gpo, remote, session, sites, trusts, winservers

ROOT = Path(__file__).resolve().parents[1]
BASE = "DC=example,DC=com"

try:
    import ldb
except ImportError:  # samba's Python bindings
    ldb = None


def message(dn, **attributes):
    values = {key: [v.encode() if isinstance(v, str) else v for v in (value if isinstance(value, list) else [value])]
              for key, value in attributes.items()}
    return SimpleNamespace(dn=dn, get=values.get)


class Pure(unittest.TestCase):
    def test_principal(self):
        self.assertEqual(session.principal_for("adm1", "EXAMPLE.COM"), "adm1@EXAMPLE.COM")
        self.assertEqual(session.principal_for("EXAMPLE\\adm1", "EXAMPLE.COM"), "adm1@EXAMPLE.COM")
        self.assertEqual(session.principal_for("adm1@other.example", "EXAMPLE.COM"), "adm1@OTHER.EXAMPLE")
        for bad in ("a b", "x@y@z", "", "a;rm"):
            with self.assertRaises(AdminError):
                session.principal_for(bad, "EXAMPLE.COM")

    def test_read_domain(self):
        self.assertEqual(session.read_domain("[global]\n workgroup = EXAMPLE\n realm = example.com\n"),
                         ("EXAMPLE.COM", "EXAMPLE"))
        with self.assertRaises(AdminError):
            session.read_domain("[global]\n workgroup = X\n")

    def test_ticket_principal(self):
        calls = []

        def run(args, **kwargs):
            calls.append(args)
            if args == ["klist", "-s"]:
                return SimpleNamespace(returncode=0)
            return SimpleNamespace(returncode=0, stdout="Ticket cache: KCM:1\nDefault principal: adm1@EXAMPLE.COM\n")

        self.assertEqual(session.ticket_principal(run), "adm1@EXAMPLE.COM")
        self.assertIsNone(session.ticket_principal(lambda args, **k: SimpleNamespace(returncode=1)))

    def test_sign_in_private_cache_and_password_on_stdin(self):
        seen = {}

        def run(args, input=None, env=None, **kwargs):
            seen.update(args=args, input=input, cache=env["KRB5CCNAME"])
            path = args[2].split(":", 1)[1]
            seen["mode"] = stat.S_IMODE(os.stat(path).st_mode)
            return SimpleNamespace(returncode=0, stderr="")

        with tempfile.TemporaryDirectory() as runtime:
            old = dict(os.environ)
            os.environ["XDG_RUNTIME_DIR"] = runtime
            try:
                creds = session.Credentials()
                creds.sign_in("adm1@EXAMPLE.COM", "s3cret", run)
                self.assertEqual(seen["input"], "s3cret\n")
                self.assertNotIn("s3cret", " ".join(seen["args"]))
                self.assertEqual(seen["mode"], 0o600)
                self.assertEqual(os.environ["KRB5CCNAME"], seen["cache"])
                path = creds.cache
                creds.sign_out()
                self.assertFalse(os.path.exists(path))
                self.assertNotIn("KRB5CCNAME", os.environ)
                with self.assertRaises(AdminError):
                    creds.sign_in("adm1@EXAMPLE.COM", "bad", lambda *a, **k: SimpleNamespace(
                        returncode=1, stderr="kinit: Password incorrect while getting initial credentials\n"))
                self.assertEqual(os.listdir(runtime), [])
            finally:
                os.environ.clear()
                os.environ.update(old)

    def test_account_states(self):
        self.assertEqual(directory.uac_state(0x202), {"disabled": True, "locked": False, "password_never_expires": False})
        self.assertTrue(directory.uac_state(0x200, "133000000000000000")["locked"])
        self.assertEqual(directory.group_kind(-2147483646), ("global", True))
        self.assertEqual(directory.group_kind(8), ("universal", False))
        self.assertIsNone(directory.filetime(0))
        self.assertIsNone(directory.filetime(0x7FFFFFFFFFFFFFFF))
        self.assertEqual(directory.filetime(116444736000000000).year, 1970)
        self.assertEqual(directory.kind(["top", "person", "organizationalPerson", "user", "computer"]), "computer")

    def test_summary(self):
        entry = directory.summary(message("CN=Ann,OU=Staff," + BASE, name="Ann", objectClass=["top", "user"],
                                          userAccountControl="514", sAMAccountName="ann"))
        self.assertEqual((entry["kind"], entry["disabled"], entry["account"]), ("user", True, "ann"))

    def test_checks(self):
        for bad in ("", "a" * 21, "x/y", "a@b", "line\nbreak"):
            with self.assertRaises(AdminError):
                directory.check_account(bad)
        self.assertEqual(directory.check_account(" ann.rossi "), "ann.rossi")


@unittest.skipIf(ldb is None, "samba's ldb bindings are not installed")
class DirectoryOnLdb(unittest.TestCase):
    """Directory's LDAP logic on a local ldb file shaped like a small domain."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.calls = []
        calls = self.calls

        class FakeSamDB(ldb.Ldb):
            def domain_dn(self):
                return ldb.Dn(self, BASE)

            def get_config_basedn(self):
                return ldb.Dn(self, "CN=Configuration," + BASE)

            def create_ou(self, dn, description=None, name=None, sd=None):
                self.add({"dn": dn, "objectClass": ["top", "organizationalUnit"], "name": ldb.Dn(self, dn).get_rdn_value(),
                          **({"description": description} if description else {})})

            def setpassword(self, search_filter, password, force_change_at_next_login=False, username=None):
                calls.append(("setpassword", search_filter, force_change_at_next_login))

            def enable_account(self, search_filter):
                calls.append(("enable", search_filter))

            def disable_account(self, search_filter):
                calls.append(("disable", search_filter))

        db = FakeSamDB(os.path.join(self.tmp, "test.ldb"))
        self.db = db
        add = db.add
        add({"dn": BASE, "objectClass": ["top", "domain"], "name": "example"})
        add({"dn": "OU=Staff," + BASE, "objectClass": ["top", "organizationalUnit"], "name": "Staff"})
        add({"dn": "CN=System," + BASE, "objectClass": ["top", "container"], "name": "System", "showInAdvancedViewOnly": "TRUE"})
        add({"dn": "CN=Users," + BASE, "objectClass": ["top", "container"], "name": "Users"})
        add({"dn": "CN=Ann,OU=Staff," + BASE, "objectClass": ["top", "person", "user"], "name": "Ann",
             "sAMAccountName": "ann", "userAccountControl": "512", "lockoutTime": "133000000000000000", "givenName": "Ann"})
        add({"dn": "CN=Team,OU=Staff," + BASE, "objectClass": ["top", "group"], "name": "Team", "groupType": "-2147483646"})
        add({"dn": "CN=WS01,OU=Staff," + BASE, "objectClass": ["top", "user", "computer"], "name": "WS01",
             "userAccountControl": "4096", "operatingSystem": "Omarchy"})
        self.dir = directory.Directory(db)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_tree_hides_advanced_containers(self):
        names = [e["name"] for e in self.dir.containers()]
        self.assertEqual(names, ["Staff", "Users"])

    def test_children_sorted_by_kind(self):
        kinds = [(e["kind"], e["name"]) for e in self.dir.children("OU=Staff," + BASE)]
        self.assertEqual(kinds, [("user", "Ann"), ("group", "Team"), ("computer", "WS01")])
        ann = self.dir.children("OU=Staff," + BASE)[0]
        self.assertTrue(ann["locked"])

    def test_modify_only_editable(self):
        dn = "CN=Ann,OU=Staff," + BASE
        self.assertTrue(self.dir.modify(dn, {"title": "Engineer", "givenName": ""}))
        values = self.dir.properties(dn)["values"]
        self.assertEqual(values["title"], ["Engineer"])
        self.assertEqual(values["givenName"], [])
        self.assertFalse(self.dir.modify(dn, {"title": "Engineer"}))
        with self.assertRaises(AdminError):
            self.dir.modify(dn, {"userAccountControl": "512"})
        with self.assertRaises(AdminError):
            self.dir.modify(dn, {"title": "two\nlines"})

    def test_unlock_and_membership(self):
        dn = "CN=Ann,OU=Staff," + BASE
        self.dir.unlock(dn)
        self.assertFalse(self.dir.properties(dn)["locked"])
        self.dir.set_membership("CN=Team,OU=Staff," + BASE, dn, True)
        self.assertEqual([m["name"] for m in self.dir.members("CN=Team,OU=Staff," + BASE)], ["Ann"])
        self.dir.set_membership("CN=Team,OU=Staff," + BASE, dn, False)
        self.assertEqual(self.dir.members("CN=Team,OU=Staff," + BASE), [])

    def test_password_and_enable_use_escaped_filters(self):
        dn = "CN=Ann,OU=Staff," + BASE
        self.dir.reset_password(dn, "N3w-pass", must_change=True, unlock=False)
        self.dir.set_enabled(dn, False)
        self.assertEqual(self.calls[0], ("setpassword", f"(distinguishedName={dn})", True))
        self.assertEqual(self.calls[1][0], "disable")
        with self.assertRaises(AdminError):
            self.dir.reset_password(dn, "")

    def test_ou_move_rename_delete(self):
        ou = self.dir.create_ou(BASE, "Lab, North", "test")
        self.assertEqual(ou, "OU=Lab\\, North," + BASE)
        moved = self.dir.move("CN=WS01,OU=Staff," + BASE, ou)
        self.assertEqual(moved, "CN=WS01," + ou)
        renamed = self.dir.rename(moved, "WS02")
        self.assertEqual(renamed, "CN=WS02," + ou)
        # Deleting a non-empty OU is refused by AD itself (error 66, mapped below); a local ldb allows it.
        self.assertEqual(directory._ldb_message(ldb.LdbError(66, "x")), "The container is not empty")
        self.dir.delete(renamed)
        self.dir.delete(ou)
        self.assertNotIn("Lab, North", [e["name"] for e in self.dir.containers()])

    def test_relative_container(self):
        self.assertIsNone(self.dir._relative(BASE))
        self.assertEqual(self.dir._relative("OU=Staff," + BASE), "OU=Staff")
        with self.assertRaises(AdminError):
            self.dir._relative("OU=x,DC=other,DC=com")


class DnsTests(unittest.TestCase):
    def test_checks(self):
        self.assertEqual(dns.check_data("A", " 192.0.2.5 "), "192.0.2.5")
        self.assertEqual(dns.check_data("MX", "mail.example.com 10"), "mail.example.com 10")
        for rtype, bad in (("A", "300.1.1.1"), ("AAAA", "192.0.2.1"), ("MX", "mail"), ("SRV", "h 1 2"),
                           ("CNAME", "bad host"), ("A", "")):
            with self.assertRaises(AdminError):
                dns.check_data(rtype, bad)
        with self.assertRaises(AdminError):
            dns.check_data("HINFO", "x")
        self.assertEqual(dns.check_name(""), "@")
        with self.assertRaises(AdminError):
            dns.check_name("bad name")

    @unittest.skipIf(ldb is None, "samba's Python bindings are not installed")
    def test_add_delete_update_build_records(self):
        calls = []
        conn = SimpleNamespace(DnssrvUpdateRecord2=lambda *args: calls.append(args))
        server = dns.Dns(conn, "dc01.example.com")
        server.add("example.com", "www", "A", "192.0.2.10")
        server.update("example.com", "www", "A", "192.0.2.10", "192.0.2.11")
        server.delete("example.com", "www", "A", "192.0.2.11")
        add, update, delete = calls
        self.assertEqual(add[4], "www")
        self.assertEqual(str(add[5].rec.data), "192.0.2.10")
        self.assertIsNone(add[6])
        self.assertEqual((str(update[5].rec.data), str(update[6].rec.data)), ("192.0.2.11", "192.0.2.10"))
        self.assertIsNone(delete[5])
        with self.assertRaises(AdminError):
            server.add("example.com", "www", "A", "not-an-ip")
        self.assertEqual(len(calls), 3)


class DhcpTests(unittest.TestCase):
    def test_script_carries_values_as_base64_json_only(self):
        hostile = "x'; Remove-Item C:\\ -Recurse; '"
        text = dhcp.script("add_reservation", {"name": hostile, "scope": "192.0.2.0"})
        self.assertNotIn("Remove-Item", text)
        encoded = re.search(r"FromBase64String\('([A-Za-z0-9+/=]+)'\)", text).group(1)
        self.assertEqual(json.loads(base64.b64decode(encoded))["name"], hostile)

    def test_values(self):
        self.assertEqual(dhcp.mac("00:15:5D:01:02:03"), "00-15-5d-01-02-03")
        for bad in ("00:15", "zz-15-5d-01-02-03"):
            with self.assertRaises(AdminError):
                dhcp.mac(bad)
        with self.assertRaises(AdminError):
            dhcp.ip("192.0.2")
        with self.assertRaises(AdminError):
            dhcp.Dhcp("bad host;")

    def test_server_names(self):
        entries = [message("CN=DhcpRoot", name="DhcpRoot",
                           dhcpServers=["i192.0.2.5$rcn=dhcp01.example.com$f0x00000000$sdhcp01.example.com$"]),
                   message("CN=dhcp02.example.com", name="dhcp02.example.com")]
        self.assertEqual(dhcp.server_names(entries), ["dhcp01.example.com", "dhcp02.example.com"])

    def test_runner_results_and_errors(self):
        scripts = []

        def runner(text):
            scripts.append(text)
            return '{"scope":"192.0.2.0","name":"Office","state":"Active"}'

        server = dhcp.Dhcp("dhcp01.example.com", runner)
        self.assertEqual(server.scopes()[0]["name"], "Office")      # a single object becomes a list
        server.add_reservation("192.0.2.0", "192.0.2.50", "00155d010203", "printer", "floor 1")
        self.assertIn("Add-DhcpServerv4Reservation", scripts[-1])
        with self.assertRaises(AdminError):
            server.add_reservation("192.0.2.0", "192.0.2.50", "00155d010203", "")
        with self.assertRaises(AdminError):
            dhcp.Dhcp("dhcp01.example.com", lambda t: "not json").scopes()
        self.assertEqual(dhcp.Dhcp("dhcp01.example.com", lambda t: "").leases("192.0.2.0"), [])

    def test_clixml_error_is_readable(self):
        raw = '<Objs><S S="Error">Failed to add reservation_x000D__x000A_</S></Objs>'
        self.assertEqual(dhcp._clean(raw), "Failed to add reservation")


class GpoTests(unittest.TestCase):
    def test_links(self):
        value = "[LDAP://cn={A},cn=policies,cn=system,DC=example,DC=com;0][LDAP://cn={B},cn=policies,cn=system,DC=example,DC=com;3]"
        self.assertEqual(gpo.parse_links(value), [("cn={A},cn=policies,cn=system,DC=example,DC=com", True, False),
                                                  ("cn={B},cn=policies,cn=system,DC=example,DC=com", False, True)])
        self.assertEqual(gpo.gpo_status(2), "computer settings disabled")

    def test_policies_with_links(self):
        policy_dn = "CN={A},CN=Policies,CN=System," + BASE

        class FakeDirectory:
            base = BASE

            def _search(self, base, scope, expression, attrs):
                if "groupPolicyContainer" in expression:
                    return [message(policy_dn, displayName="Default Domain Policy", name="{A}", flags="0",
                                    versionNumber=str((3 << 16) | 7))]
                return [message("OU=Staff," + BASE, name="Staff", gPLink=f"[LDAP://{policy_dn.lower()};2]")]

        policies = gpo.policies(FakeDirectory())
        self.assertEqual((policies[0]["user_version"], policies[0]["computer_version"]), (3, 7))
        self.assertEqual(policies[0]["links"], [{"target": "OU=Staff," + BASE, "name": "Staff", "enabled": True,
                                                 "enforced": True}])


class AccountAndToolsOnLdb(DirectoryOnLdb):
    """Account options, password settings, sites and UPN suffixes on the same local ldb."""

    def setUp(self):
        super().setUp()
        add = self.db.add
        config = "CN=Configuration," + BASE
        add({"dn": "CN=Password Settings Container,CN=System," + BASE, "objectClass": ["top", "container"], "name": "PSC"})
        add({"dn": config, "objectClass": ["top", "configuration"], "name": "Configuration"})
        add({"dn": "CN=Partitions," + config, "objectClass": ["top", "crossRefContainer"], "name": "Partitions"})
        add({"dn": "CN=Sites," + config, "objectClass": ["top", "sitesContainer"], "name": "Sites"})
        for site in ("Main", "Branch"):
            add({"dn": f"CN={site},CN=Sites," + config, "objectClass": ["top", "site"], "name": site})
            add({"dn": f"CN=Servers,CN={site},CN=Sites," + config, "objectClass": ["top", "serversContainer"], "name": "Servers"})
        add({"dn": "CN=DC01,CN=Servers,CN=Main,CN=Sites," + config, "objectClass": ["top", "server"], "name": "DC01",
             "dNSHostName": "dc01.example.com"})
        add({"dn": "CN=NTDS Settings,CN=DC01,CN=Servers,CN=Main,CN=Sites," + config, "objectClass": ["top", "nTDSDSA"],
             "name": "NTDS Settings", "options": "1"})
        add({"dn": "CN=Subnets,CN=Sites," + config, "objectClass": ["top", "subnetContainer"], "name": "Subnets"})
        add({"dn": "CN=192.0.2.0/24,CN=Subnets,CN=Sites," + config, "objectClass": ["top", "subnet"], "name": "192.0.2.0/24",
             "siteObject": "CN=Main,CN=Sites," + config})
        add({"dn": "CN=Inter-Site Transports,CN=Sites," + config, "objectClass": ["top", "container"], "name": "IST"})
        add({"dn": "CN=IP,CN=Inter-Site Transports,CN=Sites," + config, "objectClass": ["top", "interSiteTransport"], "name": "IP"})

    def test_account_options_round_trip(self):
        dn = "CN=Ann,OU=Staff," + BASE
        options = self.dir.account_options(dn)
        self.assertFalse(options["password_never_expires"])
        self.assertEqual(options["expires"], "")
        self.assertTrue(self.dir.set_account_options(dn, {"password_never_expires": True, "must_change": True,
                                                          "expires": "2026-12-31", "smartcard_required": False}))
        options = self.dir.account_options(dn)
        self.assertTrue(options["password_never_expires"] and options["must_change"])
        self.assertEqual(options["expires"], "2026-12-31")
        self.assertFalse(self.dir.set_account_options(dn, {"password_never_expires": True, "expires": "2026-12-31"}))
        self.assertTrue(self.dir.set_account_options(dn, {"expires": ""}))
        self.assertEqual(self.dir.account_options(dn)["expires"], "")
        with self.assertRaises(AdminError):
            self.dir.set_account_options(dn, {"expires": "31/12/2026"})
        with self.assertRaises(AdminError):
            self.dir.account_options("CN=Team,OU=Staff," + BASE)

    def test_password_settings(self):
        center = admincenter.AdminCenter(self.dir)
        dn = center.create_password_settings("Admins", {"min_length": 16, "max_age_days": 60})
        rows = center.password_settings()
        self.assertEqual([(r["name"], r["min_length"], r["max_age_days"], r["complexity"]) for r in rows],
                         [("Admins", 16, 60, True)])
        center.update_password_settings(dn, {"lockout_duration_minutes": 30, "complexity": False})
        row = center.password_settings()[0]
        self.assertEqual((row["lockout_duration_minutes"], row["complexity"]), (30, False))
        center.set_applies_to(dn, "CN=Team,OU=Staff," + BASE)
        self.assertEqual(center.password_settings()[0]["applies_to"], ["CN=Team,OU=Staff," + BASE])
        with self.assertRaises(AdminError):
            center.update_password_settings(dn, {"min_length": 300})
        with self.assertRaises(AdminError):
            center.update_password_settings(dn, {"history": "many"})

    def test_sites_subnets_links(self):
        tool = sites.Sites(self.dir)
        found = tool.sites()
        self.assertEqual([s["name"] for s in found], ["Branch", "Main"])
        self.assertEqual([(x["name"], x["global_catalog"]) for x in found[1]["servers"]], [("DC01", True)])
        self.assertEqual([(s["name"], s["site"]) for s in tool.subnets()], [("192.0.2.0/24", "Main")])
        tool.create_site_link("Main-Branch", ["Main", "Branch"], 50, 60)
        link = tool.site_links()[0]
        self.assertEqual((link["sites"], link["cost"], link["interval"]), (["Branch", "Main"], 50, 60))
        tool.update_site_link(link["dn"], ["Main", "Branch"], 10, 15)
        self.assertEqual(tool.site_links()[0]["cost"], 10)
        for bad in ((["Main"], 10, 60), (["Main", "Nowhere"], 10, 60), (["Main", "Branch"], 0, 60), (["Main", "Branch"], 10, 5)):
            with self.assertRaises(AdminError):
                tool.update_site_link(link["dn"], *bad)
        tool.describe(found[1]["dn"], "Head office", "")
        self.assertEqual(tool.sites()[1]["description"], "Head office")
        tool.describe(found[1]["dn"], "", "")
        self.assertEqual(tool.sites()[1]["description"], "")

    def test_upn_suffixes(self):
        tool = trusts.Trusts(self.dir)
        tool.set_upn_suffix("Example.org")
        self.assertEqual(tool.upn_suffixes(), ["example.org"])
        self.assertEqual(self.dir.domain_suffixes(), ["example.com", "example.org"])
        tool.set_upn_suffix("example.org", add=False)
        self.assertEqual(tool.upn_suffixes(), [])
        for bad in ("nodot", "a b.org", "-x.org"):
            with self.assertRaises(AdminError):
                tool.set_upn_suffix(bad)


class ToolChecks(unittest.TestCase):
    def test_ticks(self):
        self.assertEqual(admincenter.from_ticks("-36288000000000", "days"), 42)
        self.assertEqual(admincenter.from_ticks("-9223372036854775808", "days"), 0)
        self.assertEqual(admincenter.to_ticks(30, "minutes"), "-18000000000")
        self.assertEqual(directory.filetime(directory.expiry("2026-12-31")).isoformat(), "2027-01-01T00:00:00+00:00")
        self.assertEqual(directory.expiry(""), directory.NEVER)

    def test_subnet_and_trust_flags(self):
        self.assertEqual(sites.check_subnet("192.0.2.0/24"), "192.0.2.0/24")
        for bad in ("192.0.2.1/24", "x", ""):
            with self.assertRaises(AdminError):
                sites.check_subnet(bad)
        self.assertEqual(trusts.trust_flags(0x8), ["transitive", "forest trust"])
        self.assertEqual(trusts.trust_flags(0x5), ["non-transitive", "SID filtering"])
        self.assertEqual(trusts.server_of("CN=NTDS Settings,CN=DC01,CN=Servers,CN=Main,CN=Sites,CN=Configuration," + BASE), "DC01")

    def test_reverse_zones(self):
        self.assertEqual(dns.reverse_zone("192.0.2.0/24"), "2.0.192.in-addr.arpa")
        self.assertEqual(dns.reverse_zone("10.0.0.0/8"), "10.in-addr.arpa")
        self.assertEqual(dns.reverse_zone("2001:db8::/32"), "8.b.d.0.1.0.0.2.ip6.arpa")
        for bad in ("192.0.2.0/25", "192.0.2.1/24", "2001:db8::/30"):
            with self.assertRaises(AdminError):
                dns.reverse_zone(bad)
        self.assertEqual(dns.check_zone("Example.COM."), "example.com")
        with self.assertRaises(AdminError):
            dns.check_zone("bad zone")

    def test_zone_operations(self):
        calls = []

        class Conn:
            def DnssrvOperation2(self, *args):
                calls.append(args)

        server = dns.Dns(Conn(), "dc01.example.com")
        server.create_zone("Example.org", forest=True)
        server.set_zone_option("example.org", "AllowUpdate", 2)
        server.delete_zone("example.org")
        self.assertEqual([c[5] for c in calls], ["ZoneCreate", "ResetDwordProperty", "DeleteZoneFromDs"])
        self.assertEqual(calls[0][7].pszZoneName, "example.org")
        self.assertEqual((calls[1][7].pszNodeName, calls[1][7].dwParam), ("AllowUpdate", 2))
        for option, value in (("AllowUpdate", 3), ("Nonsense", 1)):
            with self.assertRaises(AdminError):
                server.set_zone_option("example.org", option, value)

    def test_remote_scripts_carry_values_only_as_base64(self):
        seen = []
        hostile = "x'; Remove-Item C:\\ -Recurse #"
        settings = dns.DnsServerSettings("dc01.example.com", lambda text: (seen.append(text), "")[1])
        settings.add_conditional_forwarder("partner.example", ["192.0.2.53"])
        shares = winservers.Shares("fs01.example.com", lambda text: (seen.append(text), "")[1])
        with self.assertRaises(AdminError):
            shares.new_share(hostile, "D:\\Shares\\X")
        shares.new_share("Office", "D:\\Shares\\Office", hostile)
        for text in seen:
            self.assertNotIn("Remove-Item", text)
            self.assertNotIn("192.0.2.53", text)
        payload = re.search(r"FromBase64String\('([^']+)'\)", seen[-1]).group(1)
        self.assertEqual(json.loads(base64.b64decode(payload))["description"], hostile)
        self.assertIn("Import-Module SmbShare", seen[-1])

    def test_remote_checks(self):
        with self.assertRaises(AdminError):
            winservers.Shares("bad host;")
        with self.assertRaises(AdminError):
            dns.DnsServerSettings("dc01.example.com", lambda t: "").add_conditional_forwarder("x.example", [])
        with self.assertRaises(AdminError):
            dns.DnsServerSettings("dc01.example.com", lambda t: "").set_forwarders(["not an ip"])
        shares = winservers.Shares("fs01.example.com", lambda t: "")
        for call in (lambda: shares.grant("Office", "EXAMPLE\\ann", "Owner"), lambda: shares.grant("Office", "a;b", "Read"),
                     lambda: shares.close_session("1; x"), lambda: shares.new_share("Office", "\\\\fs\\x")):
            with self.assertRaises(AdminError):
                call()
        ca = winservers.CertificateAuthority("ca01.example.com", "Example CA", lambda t: "")
        with self.assertRaises(AdminError):
            ca.revoke("zz", 0)
        with self.assertRaises(AdminError):
            ca.revoke("6100aa", 9)
        with self.assertRaises(AdminError):
            winservers.CertificateAuthority("ca01.example.com", "CA; evil")
        dfs = winservers.Dfs("dc01.example.com", "\\\\example.com\\Data", lambda t: "")
        with self.assertRaises(AdminError):
            dfs.remove_folder("\\\\example.com\\Other\\x")
        dfs.remove_folder("\\\\example.com\\Data\\x")

    def test_certificate_requests_parse(self):
        def runner(text):
            self.assertIn("certutil.exe", text)
            self.assertIn("ErrorActionPreference = 'Continue'", text)
            return json.dumps([{"id": "7", "requester": "EXAMPLE\\ws01$", "name": "ws01", "serial": "61aa"}])
        ca = winservers.CertificateAuthority("ca01.example.com", "Example CA", runner)
        self.assertEqual(ca.requests("issued")[0]["serial"], "61aa")
        with self.assertRaises(AdminError):
            ca.requests("all")

    def test_dhcp_scopes_and_options(self):
        seen = []
        server = dhcp.Dhcp("dhcp01.example.com", lambda text: (seen.append(text), "")[1])
        server.add_scope("Office", "192.0.2.50", "192.0.2.200", "255.255.255.0", 24)
        server.set_option(6, "192.0.2.10, 192.0.2.11", "192.0.2.0")
        server.set_option(15, "example.com")
        args = [json.loads(base64.b64decode(re.search(r"FromBase64String\('([^']+)'\)", t).group(1))) for t in seen]
        self.assertEqual(args[1], {"id": 6, "values": ["192.0.2.10", "192.0.2.11"], "scope": "192.0.2.0"})
        self.assertEqual(args[2], {"id": 15, "values": ["example.com"], "scope": ""})
        for call in (lambda: server.add_scope("X", "192.0.2.50", "192.0.3.10", "255.255.255.0"),
                     lambda: server.add_scope("X", "192.0.2.90", "192.0.2.10", "255.255.255.0"),
                     lambda: server.add_scope("X", "192.0.2.1", "192.0.2.9", "255.255.255.0", 0),
                     lambda: server.set_option(252, "x"), lambda: server.set_option(3, "router")):
            with self.assertRaises(AdminError):
                call()

    def test_gpo_admin_through_samba_tool(self):
        calls = []

        def runner(args):
            calls.append(list(args))
            if args[0] == "create":
                return "GPO 'Desktop' created as {6AC1786C-016F-11D2-945F-00C04FB984F9}\n"
            if args[0] == "show":
                return ("GPO          : {X}\nACL          : O:DA\nPolicies     :\n" + json.dumps(
                    [{"keyname": "Software\\Policies\\Example", "valuename": "On", "class": "MACHINE", "type": "REG_DWORD", "data": 1}]))
            if args[0] in ("load", "remove"):
                with open(args[3]) as stream:
                    calls[-1].append(json.load(stream))
            return ""

        class FakeDirectory:
            base = BASE
        admin = gpo.GpoAdmin(FakeDirectory(), "dc01.example.com", runner)
        guid = admin.create("Desktop")
        self.assertEqual(guid, "{6AC1786C-016F-11D2-945F-00C04FB984F9}")
        admin.link("OU=Staff," + BASE, guid, enforced=True)
        admin.set_inheritance("OU=Staff," + BASE, True)
        self.assertEqual(admin.settings(guid)[0]["valuename"], "On")
        admin.set_setting(guid, "user", "Software\\Policies\\Example", "Message", "REG_MULTI_SZ", "one\ntwo")
        admin.remove_setting(guid, "machine", "Software\\Policies\\Example", "On")
        self.assertEqual(calls[1], ["setlink", "OU=Staff," + BASE, guid, "--enforce"])
        self.assertEqual(calls[2], ["setinheritance", "OU=Staff," + BASE, "block"])
        self.assertEqual(calls[4][-1], [{"keyname": "Software\\Policies\\Example", "valuename": "Message", "class": "USER",
                                         "type": "REG_MULTI_SZ", "data": ["one", "two"]}])
        self.assertEqual(calls[5][-1], [{"keyname": "Software\\Policies\\Example", "valuename": "On", "class": "MACHINE"}])
        for call in (lambda: admin.create("--help"), lambda: admin.link("OU=x,DC=other,DC=com", guid),
                     lambda: admin.delete("not-a-guid"),
                     lambda: admin.set_setting(guid, "machine", "Software\\Policies", "V", "REG_DWORD", "-1"),
                     lambda: admin.set_setting(guid, "both", "Software\\Policies", "V", "REG_SZ", "x"),
                     lambda: admin.set_setting(guid, "user", "", "V", "REG_SZ", "x"),
                     lambda: admin.set_setting(guid, "user", "Software\\Policies", "V", "REG_BINARY", "00")):
            with self.assertRaises(AdminError):
                call()

    def test_security_entries_and_presets(self):
        from samba.dcerpc import security
        from samba.ndr import ndr_pack
        sd = security.descriptor.from_sddl("O:DAG:DAD:(A;;RPWP;;;S-1-5-11)(A;CIID;GA;;;DA)", security.dom_sid("S-1-5-21-1-2-3"))
        written = []

        class FakeDirectory:
            base = BASE
            db = None

            def _search(self, *a, **k):
                return []

        tool = adsi.Adsi(FakeDirectory())
        tool._descriptor = lambda dn, which=7: sd
        tool._write_dacl = lambda dn, new: written.append(ndr_pack(new))
        tool.resolve_sid = lambda name: "S-1-5-21-1-2-3-1105"
        tool.sid_name = lambda sid: str(sid)
        info = tool.access(BASE)
        self.assertEqual(info["entries"][0]["trustee"], "S-1-5-11")
        self.assertEqual(info["entries"][0]["rights"], ["read properties", "write properties"])
        self.assertTrue(info["entries"][1]["inherited"])
        from samba.ndr import ndr_unpack
        tool.add_access(BASE, "helpdesk", "reset_password")
        tool.add_access(BASE, "helpdesk", "change_password", allow=False)
        added = ndr_unpack(security.descriptor, written[-1])
        # canonical order: explicit deny, explicit allow, inherited
        self.assertEqual([(str(a.trustee)[-4:], a.type) for a in added.dacl.aces],
                         [("1105", security.SEC_ACE_TYPE_ACCESS_DENIED_OBJECT), ("5-11", security.SEC_ACE_TYPE_ACCESS_ALLOWED),
                          ("-512", security.SEC_ACE_TYPE_ACCESS_ALLOWED)])
        sd2 = security.descriptor.from_sddl("O:DAG:DAD:(A;;RPWP;;;S-1-5-11)(OA;;CR;00299570-246d-11d0-a768-00aa006e0529;;S-1-5-21-1-2-3-1105)"
                                            "(A;CIID;GA;;;DA)", security.dom_sid("S-1-5-21-1-2-3"))
        tool._descriptor = lambda dn, which=7: sd2
        self.assertEqual(str(tool.access(BASE)["entries"][1]["target"]), "reset_password")
        with self.assertRaises(AdminError):
            tool.remove_access(BASE, 2)          # inherited
        tool.remove_access(BASE, 0)
        remaining = ndr_unpack(security.descriptor, written[-1])
        self.assertEqual([str(a.trustee) for a in remaining.dacl.aces],
                         [str(a.trustee) for a in sd2.dacl.aces][1:])
        with self.assertRaises(AdminError):
            tool.add_access(BASE, "helpdesk", "own_everything")
        self.assertEqual(len(written), 3)

    def test_shown_values(self):
        from samba.dcerpc import security
        from samba.ndr import ndr_pack
        sid = ndr_pack(security.dom_sid("S-1-5-21-1-2-3-500"))
        self.assertEqual(adsi.shown_values("objectSid", [sid]), ["S-1-5-21-1-2-3-500"])
        self.assertEqual(adsi.shown_values("description", [b"Office"]), ["Office"])
        self.assertTrue(adsi.shown_values("unicodePwd", [b"\x00" * 8])[0].startswith("(binary"))
        self.assertEqual(adsi.mask_names(0x10000000), ["full control"])


class Catalog(unittest.TestCase):
    def test_italian_catalog_covers_the_tools(self):
        msgfmt = shutil.which("msgfmt")
        if not msgfmt:
            self.skipTest("gettext tools unavailable")
        with tempfile.TemporaryDirectory() as name:
            compiled = Path(name) / "catalog.mo"
            subprocess.run([msgfmt, "--check", "-o", compiled, ROOT / "locale/it/LC_MESSAGES/omarchy-enterprise.po"], check=True)
            with compiled.open("rb") as stream:
                italian = gettext.GNUTranslations(stream)
        strings = {node.args[0].value for path in (ROOT / "oe/adadmin").glob("*.py")
                   for node in ast.walk(ast.parse(path.read_text())) if isinstance(node, ast.Call)
                   and isinstance(node.func, ast.Name) and node.func.id == "_" and isinstance(node.args[0], ast.Constant)}
        strings |= {"global", "domain local", "universal", "active", "inactive", "enabled", "user settings disabled",
                    "computer settings disabled", "all settings disabled", "Active", "Inactive", "Declined", "Expired",
                    "ActiveReservation", "InactiveReservation", "Offered"}
        self.assertGreater(len(strings), 200)
        for text in strings:
            self.assertIn(text, italian._catalog, text)

    def test_desktop_entries(self):
        import configparser
        for page in ("", "-dns", "-dhcp", "-gpo", "-powershell", "-fleet"):
            parsed = configparser.ConfigParser(interpolation=None)
            parsed.optionxform = str
            parsed.read(ROOT / "templates" / f"omarchy-enterprise-ad{page}.desktop")
            entry = parsed["Desktop Entry"]
            self.assertTrue(entry["Exec"].startswith("/usr/bin/omarchy-enterprise-ad --page "))
            self.assertIn("Name[it]", entry)



class PackagingAndLintRegressionTests(unittest.TestCase):
    def test_pkgbuild_has_autostart_backup_jq_and_no_duplicate_optdepends(self):
        import re
        repo = Path(__file__).resolve().parent.parent
        pkg = (repo / "packaging/PKGBUILD").read_text(encoding="utf-8")
        self.assertIn("backup=('etc/xdg/autostart/omarchy-enterprise-windows-prestart.desktop')", pkg)
        m = re.search(r"optdepends=\((.*?)\)\n", pkg, re.S)
        self.assertIsNotNone(m)
        names = [line.split(":")[0].strip().strip("'") for line in m.group(1).splitlines() if ":" in line]
        self.assertIn("jq", names)
        self.assertEqual(len(names), len(set(names)), f"duplicate optdepends: {names}")

    def test_adadmin_app_has_no_import_time_translation_default(self):
        repo = Path(__file__).resolve().parent.parent
        src = (repo / "oe/adadmin/app.py").read_text(encoding="utf-8")
        self.assertNotIn('def form(parent, heading, fields, on_ok, *, ok=_("OK")', src)

    def test_italian_po_contains_ad_account_prompts(self):
        repo = Path(__file__).resolve().parent.parent
        po = (repo / "locale/it/LC_MESSAGES/omarchy-enterprise.po").read_text(encoding="utf-8")
        self.assertIn('msgid "Account (DOMAIN\\\\name or Everyone)"', po)
        self.assertIn('msgid "An account is expected (DOMAIN\\\\name or Everyone)"', po)

if __name__ == "__main__":
    unittest.main()


class WinrmKerberosCheck(unittest.TestCase):
    def test_missing_pykerberos_is_reported(self):
        import sys, types
        fake = types.ModuleType("winrm"); fake.transport = types.ModuleType("winrm.transport")
        fake.transport.HAVE_KERBEROS = False
        saved = {k: sys.modules.get(k) for k in ("winrm", "winrm.transport")}
        sys.modules["winrm"], sys.modules["winrm.transport"] = fake, fake.transport
        try:
            with self.assertRaisesRegex(remote.AdminError, "pykerberos"):
                remote.Remote("dc01.example.com")._winrm("x")
        finally:
            for k, v in saved.items():
                if v is None: sys.modules.pop(k, None)
                else: sys.modules[k] = v


class BulkOnLdb(DirectoryOnLdb):
    """Phase 5: CSV, operations on many objects, operations log, LAPS read/reset."""

    def test_export_csv_neutralises_formulas(self):
        from oe.adadmin import bulk
        text = bulk.export_csv([{"name": "=cmd", "kind": "user", "account": "x", "description": "+1", "dn": "CN=a"}])
        self.assertIn("'=cmd", text)
        self.assertIn("'+1", text)
        self.assertTrue(text.startswith("name,type,account"))

    def test_parse_users(self):
        from oe.adadmin import bulk
        rows, problems = bulk.parse_users("﻿account;given_name;surname;password;groups;extra\n"
                                          "jdoe;John;Doe;;Team; VPN\n;x;y;;;\njdoe;J;D;;;\nann2;Ann;B;Pw-1234567;;\n")
        self.assertEqual([r["account"] for r in rows], ["jdoe", "ann2"])
        self.assertEqual(rows[0]["groups"], ["Team"])
        self.assertTrue(rows[0]["must_change"])
        self.assertEqual(len(problems), 3)  # empty account, duplicate, ignored column
        with self.assertRaises(AdminError):
            bulk.parse_users("name,surname\na,b\n")
        rows, _p = bulk.parse_users(bulk.import_template())
        self.assertEqual(rows[0]["groups"], ["Sales Team", "VPN Users"])

    def test_create_users_without_password_are_disabled(self):
        from oe.adadmin import bulk
        made = []

        class FakeDirectory:
            def create_user(self, parent, account, password, **kw):
                if account == "bad":
                    raise AdminError("exists")
                made.append((account, len(password), kw["disabled"]))
                return f"CN={account},{parent}"

            def modify(self, dn, changes):
                pass

            def search(self, text):
                return [{"kind": "group", "name": "Team", "dn": "CN=Team," + BASE}]

            def set_membership(self, group, dn, add):
                made.append(("member", group, dn))

        rows, _p = bulk.parse_users("account,password,groups\nnew1,,Team\nbad,Pw-1,\nnew2,Pw-2,Missing\n")
        results = bulk.create_users(FakeDirectory(), "OU=Staff," + BASE, rows)
        self.assertEqual(made[0], ("new1", 24, True))
        self.assertEqual(made[1], ("member", "CN=Team," + BASE, "CN=new1,OU=Staff," + BASE))
        self.assertEqual([r[1] for r in results], [True, False, True])
        self.assertNotIn("Pw-2", repr(results))

    def test_apply_many_and_log(self):
        from oe.adadmin import bulk
        log = bulk.OperationsLog(path=os.path.join(self.tmp, "log", "ad.log"), principal="admin@EXAMPLE.COM", dc="dc1")
        bulk.attach_log(self.dir, log)
        entries = self.dir.children("OU=Staff," + BASE)
        results = bulk.apply_many(self.dir, entries, "add_to_group", "CN=Team,OU=Staff," + BASE)
        self.assertEqual([r[1] for r in results], [True, False, True])  # a group cannot join itself here
        self.assertEqual([m["name"] for m in self.dir.members("CN=Team,OU=Staff," + BASE)], ["Ann", "WS01"])
        results = bulk.apply_many(self.dir, entries, "unlock")
        self.assertEqual([r[1] for r in results], [True, False, False])
        self.dir.reset_password("CN=Ann,OU=Staff," + BASE, "Secret-Pass-1", unlock=False)
        recorded = (Path(self.tmp) / "log/ad.log").read_text()
        self.assertNotIn("Secret-Pass-1", recorded)
        self.assertEqual(oct(os.stat(Path(self.tmp) / "log/ad.log").st_mode & 0o777), "0o600")
        latest = log.entries()
        self.assertEqual(latest[0]["operation"], "reset_password")
        with self.assertRaises(AdminError):
            self.dir.delete("CN=Nobody,OU=Staff," + BASE)
        self.assertEqual((log.entries()[0]["operation"], log.entries()[0]["ok"]), ("delete", False))
        with self.assertRaises(AdminError):
            bulk.apply_many(self.dir, entries, "format_disk")

    def test_laps_read_and_reset(self):
        import json
        ws = "CN=WS01,OU=Staff," + BASE
        self.assertEqual(self.dir.laps(ws)["kind"], "")
        self.db.modify(ldb.Message.from_dict(self.db, {"dn": ws, "ms-Mcs-AdmPwd": "Example-1",
                                                       "ms-Mcs-AdmPwdExpirationTime": "134000000000000000"},
                                             ldb.FLAG_MOD_ADD))
        info = self.dir.laps(ws)
        self.assertEqual((info["kind"], info["password"]), ("LAPS", "Example-1"))
        self.assertTrue(info["expires"].startswith("2025"))
        self.dir.laps_reset(ws)
        self.assertLess(int(self.db.search(ws, scope=ldb.SCOPE_BASE)[0]["ms-Mcs-AdmPwdExpirationTime"][0]),
                        134000000000000000 + 10**16)
        self.db.modify(ldb.Message.from_dict(self.db, {"dn": ws, "msLAPS-Password": json.dumps({"n": "Administrator", "p": "Win-2"})},
                                             ldb.FLAG_MOD_ADD))
        self.assertEqual(self.dir.laps(ws)["account"], "Administrator")
        with self.assertRaises(AdminError):
            self.dir.laps("CN=Ann,OU=Staff," + BASE)


class PowerShellTests(unittest.TestCase):
    def test_script_travels_base64_and_cannot_break_the_wrapper(self):
        from oe.adadmin import powershell
        text = "Write-Output '}' ; \"x\" }  # ' \"\nGet-ADUser -Filter *"
        wrapped = powershell.wrap(text)
        self.assertNotIn("Get-ADUser", wrapped)
        encoded = re.search(r"FromBase64String\('([A-Za-z0-9+/=]+)'\)", wrapped).group(1)
        self.assertEqual(base64.b64decode(encoded).decode("utf-8"), text)
        with self.assertRaises(AdminError):
            powershell.wrap("   ")
        with self.assertRaises(AdminError):
            powershell.wrap("x" * (65 * 1024))

    def test_results_and_clixml_errors(self):
        from oe.adadmin import powershell
        err = ('#< CLIXML\r\n<Objs Version="1.1.0.1" xmlns="http://schemas.microsoft.com/powershell/2004/04">'
               '<S S="Error">Get-ADUser : Cannot find an object_x000D__x000A_</S><S S="Error">At line:1 &lt;x&gt;</S></Objs>')
        seen = []
        console = powershell.Console("dc01.example.com", runner=lambda s: (seen.append(s), (1, b"partial\r\n", err.encode()))[1])
        result = console.run("Get-ADUser nobody")
        self.assertEqual(result, {"output": "partial", "ok": False,
                                  "errors": "Get-ADUser : Cannot find an object\nAt line:1 <x>"})
        ok = powershell.Console("pc01.example.com", runner=lambda s: (0, "Città\n".encode(), b"")).run("hostname")
        self.assertEqual((ok["ok"], ok["output"]), (True, "Città"))
        with self.assertRaises(AdminError):
            powershell.Console("bad host;rm")

    def test_snippets_are_plain_read_only_commands(self):
        from oe.adadmin import powershell
        for label, text in powershell.SNIPPETS:
            self.assertFalse(re.search(r"\b(Remove|Set|New|Disable|Enable|Restart|Stop)-", text), label)


class FleetOnLdb(DirectoryOnLdb):
    def test_inventory_summary_and_probe(self):
        from datetime import datetime, timezone
        from oe.adadmin import fleet
        now = datetime(2026, 12, 11, tzinfo=timezone.utc)
        recent = str(int((now.timestamp() - 86400) * 10_000_000) + 116444736000000000)
        future = str(int((now.timestamp() + 86400 * 20) * 10_000_000) + 116444736000000000)
        add = self.db.add
        add({"dn": "CN=OE01,OU=Staff," + BASE, "objectClass": ["top", "user", "computer"], "name": "OE01",
             "dNSHostName": "oe01.example.com", "operatingSystem": "Omarchy Enterprise",
             "operatingSystemVersion": "1.0.0-14 (Omarchy 4.6.1)", "userAccountControl": "4096",
             "lastLogonTimestamp": recent, "ms-Mcs-AdmPwdExpirationTime": future})
        add({"dn": "CN=OE02,OU=Staff," + BASE, "objectClass": ["top", "user", "computer"], "name": "OE02",
             "dNSHostName": "oe02.example.com", "operatingSystem": "Omarchy Enterprise",
             "operatingSystemVersion": "1.0.0-9 (Omarchy 4.6)", "userAccountControl": "4096", "lastLogonTimestamp": recent})
        add({"dn": "CN=PC01,CN=Users," + BASE, "objectClass": ["top", "user", "computer"], "name": "PC01",
             "dNSHostName": "pc01.example.com", "operatingSystem": "Windows 11 Pro", "userAccountControl": "4098"})
        add({"dn": "CN=SRV1,CN=Users," + BASE, "objectClass": ["top", "user", "computer"], "name": "SRV1",
             "operatingSystem": "Windows Server 2022 Standard", "userAccountControl": "4096"})
        computers = fleet.inventory(self.dir, now=now)
        self.assertEqual([c["name"] for c in computers], ["OE01", "OE02", "PC01", "WS01"])  # no server
        by = {c["name"]: c for c in computers}
        self.assertEqual((by["OE01"]["laps"], by["OE01"]["inactive"], by["OE02"]["laps"]), ("ok", False, "missing"))
        self.assertTrue(by["PC01"]["disabled"])
        self.assertEqual(by["OE01"]["ou"], "Staff")
        st = fleet.summary(computers)
        self.assertEqual((st["omarchy"], st["windows"], st["outdated"], st["newest"]), (3, 1, 1, "1.0.0-14 (Omarchy 4.6.1)"))
        self.assertTrue(by["OE02"]["outdated"])
        calls = []
        reach = fleet.probe(computers, connect=lambda h, p, t: calls.append((h, p)) or (p == 22 and h == "oe01.example.com"))
        self.assertEqual(reach["oe01.example.com"], {"rdp": False, "ssh": True})
        self.assertNotIn("pc01.example.com", reach)  # disabled: not probed
        self.assertEqual(len(calls), 4)
