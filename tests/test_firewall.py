# SPDX-License-Identifier: MIT
"""oe.firewall: ufw rules read from ufw's files, changes through the ufw command (fake host)."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from oe import firewall as fw
from oe import services_apply as sa

RULES = """*filter
### tuple ### allow tcp 22 0.0.0.0/0 any 0.0.0.0/0 in
### tuple ### allow tcp 3389 0.0.0.0/0 any 192.0.2.10 in comment=6f652d726470
### tuple ### allow udp 53 172.17.0.1 any 172.16.0.0/12 in
### tuple ### allow any 22 0.0.0.0/0 any 0.0.0.0/0 OpenSSH - in
"""
RULES6 = "### tuple ### allow tcp 22 ::/0 any ::/0 in\n"


class FakeHost(sa.Host):
    def __init__(self, root, fail=False):
        super().__init__(root)
        self.calls, self.fail = [], fail

    def run(self, *args, input_text=None, timeout=60):
        self.calls.append(args)
        return SimpleNamespace(returncode=1 if self.fail else 0, stdout="Rule added", stderr="ERROR: bad" if self.fail else "")


class FirewallTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        for path, text in ((fw.UFW_CONF, "ENABLED=yes\n"), (fw.DEFAULTS, 'DEFAULT_INPUT_POLICY="DROP"\n'),
                           (fw.RULE_FILES[0], RULES), (fw.RULE_FILES[1], RULES6)):
            target = self.root / path.lstrip("/")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)

    def test_status_reads_rules_without_privileges(self):
        state = fw.status(FakeHost(self.root))
        self.assertTrue(state["enabled"])
        self.assertEqual(state["default_input"], "drop")
        ports = [rule.get("port") for rule in state["rules"]]
        self.assertEqual(ports.count("22"), 1, "IPv4 and IPv6 copies of an any-to-any rule are shown once")
        rdp = next(rule for rule in state["rules"] if rule.get("port") == "3389")
        self.assertEqual((rdp["from"], rdp["to"], rdp["comment"], rdp["editable"]), ("192.0.2.10", "any", "oe-rdp", True))
        self.assertFalse(state["rules"][-1]["editable"], "application profiles are only shown")

    def test_missing_ufw(self):
        self.assertFalse(fw.status(FakeHost(Path(tempfile.mkdtemp())))["installed"])

    def test_allow_service_and_port(self):
        host = FakeHost(self.root)
        fw.allow(host, sa._ok, service="rdp", source="192.0.2.0/24", destination="192.0.2.5")
        fw.allow(host, sa._ok, port="6000:6010", proto="udp", source="2001:db8::/32")
        self.assertEqual(host.calls[0], ("ufw", "allow", "proto", "tcp", "from", "192.0.2.0/24", "to", "192.0.2.5",
                                         "port", "3389", "comment", "omarchy-enterprise: rdp"))
        self.assertEqual(host.calls[1][:9], ("ufw", "allow", "proto", "udp", "from", "2001:db8::/32", "to", "any", "port"))

    def test_values_are_checked_before_ufw(self):
        host = FakeHost(self.root)
        for kwargs in ({"service": "telnet"}, {"port": "0"}, {"port": "70000"}, {"port": "22; rm"},
                       {"port": "10:5"}, {"port": "22", "proto": "icmp"}, {"port": "22", "source": "example"},
                       {"port": "6000:6010", "proto": "any"}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                fw.allow(host, sa._ok, **kwargs)
        self.assertEqual(host.calls, [])
        self.assertEqual(fw.check_address("192.0.2.7/32"), "192.0.2.7")
        self.assertEqual(fw.check_address("0.0.0.0/0"), "any")

    def test_delete_by_specification_and_errors(self):
        host = FakeHost(self.root)
        fw.delete(host, sa._ok, action="allow", proto="tcp", port="3389", source="192.0.2.10", destination="any")
        self.assertEqual(host.calls[0], ("ufw", "--force", "delete", "allow", "proto", "tcp", "from", "192.0.2.10",
                                         "to", "any", "port", "3389"))
        with self.assertRaises(RuntimeError):
            fw.turn(FakeHost(self.root, fail=True), sa._ok, True)


if __name__ == "__main__":
    unittest.main()
