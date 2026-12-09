# SPDX-License-Identifier: MIT
"""oe.proxy: HTTP proxy for every account (/etc/environment block + sudo drop-in)."""
import argparse
import io
import tempfile
import unittest
import unittest.mock
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace

from oe import proxy
from oe import services_apply as sa

STOCK = "#\n# This file is parsed by pam_env module\n#\n# Syntax: simple \"KEY=VAL\" pairs on separate lines\n#\n"


class FakeHost(sa.Host):
    def __init__(self, root, fail=()):
        super().__init__(root)
        self.calls, self.fail = [], fail

    def run(self, *args, input_text=None, timeout=60):
        self.calls.append(args)
        code = 1 if any(word in args for word in self.fail) else 0
        return SimpleNamespace(returncode=code, stdout="", stderr="syntax error" if code else "")


class ProxyTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.put(proxy.ENVIRONMENT, STOCK)

    def put(self, path, text):
        target = self.root / path.lstrip("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    def read(self, path):
        return (self.root / path.lstrip("/")).read_text()

    def enable(self, host=None, exceptions=(".example.com", "10.0.0.0/8")):
        host = host or FakeHost(self.root)
        return proxy.enable(host, sa._write, sa._restore, sa._ok, "proxy.example.com", 3128, list(exceptions))

    def test_enable_writes_the_block_and_the_sudo_drop_in(self):
        lines = self.enable()
        text = self.read(proxy.ENVIRONMENT)
        self.assertTrue(text.startswith(STOCK))
        for name in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
            self.assertIn(f"\n{name}=http://proxy.example.com:3128\n", text)
        self.assertIn("\nno_proxy=localhost,127.0.0.1,::1,.example.com,10.0.0.0/8\n", text)
        sudoers = self.root / proxy.SUDOERS.lstrip("/")
        self.assertEqual(sudoers.stat().st_mode & 0o777, 0o440)
        self.assertIn('env_keep += "http_proxy https_proxy HTTP_PROXY HTTPS_PROXY no_proxy NO_PROXY"', sudoers.read_text())
        self.assertIn("visudo -c: ok", lines)

    def test_enable_twice_replaces_the_block(self):
        self.enable()
        proxy.enable(FakeHost(self.root), sa._write, sa._restore, sa._ok, "other.example.com", 8080, [])
        text = self.read(proxy.ENVIRONMENT)
        self.assertEqual(text.count(proxy.BEGIN), 1)
        self.assertIn("http_proxy=http://other.example.com:8080", text)
        self.assertNotIn("proxy.example.com", text)

    def test_status_reads_back_what_enable_wrote(self):
        self.enable()
        current = proxy.status(FakeHost(self.root))
        self.assertEqual((current["enabled"], current["sudo"], current["host"], current["port"]),
                         (True, True, "proxy.example.com", 3128))
        self.assertEqual(current["exceptions"], ["localhost", "127.0.0.1", "::1", ".example.com", "10.0.0.0/8"])

    def test_status_suggests_the_domain_and_private_networks(self):
        self.put(proxy.LOGIN_SCREEN_CONF, "domain_label=EXAMPLE\ndomain_suffix=example.com\n")
        current = proxy.status(FakeHost(self.root))
        self.assertFalse(current["enabled"])
        self.assertIn(".example.com", current["exceptions"])
        self.assertIn("172.16.0.0/12", current["exceptions"])

    def test_disable_restores_the_file_and_removes_the_drop_in(self):
        self.enable()
        proxy.disable(FakeHost(self.root), sa._write, sa._restore, sa._ok)
        self.assertEqual(self.read(proxy.ENVIRONMENT), STOCK)
        self.assertFalse((self.root / proxy.SUDOERS.lstrip("/")).exists())

    def test_visudo_failure_rolls_everything_back(self):
        with self.assertRaises(RuntimeError):
            self.enable(FakeHost(self.root, fail=("visudo",)))
        self.assertEqual(self.read(proxy.ENVIRONMENT), STOCK)
        self.assertFalse((self.root / proxy.SUDOERS.lstrip("/")).exists())

    def test_lines_set_by_hand_are_not_overwritten(self):
        self.put(proxy.ENVIRONMENT, STOCK + "http_proxy=http://manual:3128\n")
        with self.assertRaises(ValueError):
            self.enable()
        self.assertIn("manual", self.read(proxy.ENVIRONMENT))

    def test_invalid_values_are_rejected(self):
        for host, port, exceptions in (("proxy example", 3128, []), ("proxy.example.com", 0, []),
                                       ("proxy.example.com", 70000, []), ("proxy.example.com", 3128, ["a b"]),
                                       ("proxy.example.com", 3128, ["x\nhttp_proxy=evil"]), ("http://p", 3128, [])):
            with self.assertRaises(ValueError):
                proxy.check(host, port, exceptions)

    def test_cli_status_and_enable(self):
        parser = argparse.ArgumentParser()
        sa.add_parser(parser.add_subparsers(dest="command"))
        host = FakeHost(self.root)
        args = parser.parse_args(["services-apply", "proxy", "enable", "--host", "proxy.example.com",
                                  "--port", "3128", "--exception", ".example.com"])
        with redirect_stdout(io.StringIO()):
            self.assertEqual(sa.main(args, host=host), 0)
        out = io.StringIO()
        with redirect_stdout(out):
            sa.main(parser.parse_args(["services-apply", "proxy", "status"]), host=host)
        self.assertIn('"enabled": true', out.getvalue())
        bad = parser.parse_args(["services-apply", "proxy", "enable", "--host", "bad host"])
        with redirect_stdout(io.StringIO()), unittest.mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(sa.main(bad, host=host), 2)


if __name__ == "__main__":
    unittest.main()
