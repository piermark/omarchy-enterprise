import pathlib
import re
import subprocess
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
VM = ROOT / "windows-vm"


class WindowsVmLauncherTests(unittest.TestCase):
    def test_launcher_is_valid_bash_and_keeps_the_password_off_the_command_line(self):
        launcher = VM / "omarchy-enterprise-windows"
        subprocess.run(["bash", "-n", str(launcher)], check=True)
        text = launcher.read_text()
        self.assertIn("/args-from:stdin", text)
        self.assertNotRegex(text, r"xfreerdp3[^\n|]*/p:")
        self.assertIn("secret-tool store", text)

    def test_polkit_rule_allows_only_the_two_vm_units_for_seated_users(self):
        rule = (VM / "50-omarchy-enterprise-windows.rules").read_text()
        units = set(re.findall(r'"(omarchy-enterprise-windows-[a-z]+\.service)"', rule))
        self.assertEqual(units, {"omarchy-enterprise-windows-start.service", "omarchy-enterprise-windows-stop.service"})
        self.assertIn('action.lookup("verb") == "start"', rule)
        self.assertIn("subject.local && subject.active", rule)

    def test_units_take_the_container_from_the_configuration(self):
        for name in ("omarchy-enterprise-windows-start.service", "omarchy-enterprise-windows-stop.service"):
            unit = (VM / name).read_text()
            self.assertIn("EnvironmentFile=-/etc/omarchy-enterprise/windows-vm.conf", unit)
            self.assertIn("${CONTAINER}", unit)

    def _account(self, user, netbios=""):
        lines = (VM / "omarchy-enterprise-windows").read_text().splitlines()
        start = next(n for n, line in enumerate(lines) if line.startswith("if [[ -z $WIN_USER && $DOMAIN_LOGIN"))
        block = "\n".join(lines[start:start + 3])
        script = f'USER="{user}"; DOMAIN_LOGIN=yes; DOMAIN_NETBIOS="{netbios}"; WIN_USER=""\n{block}\nprintf %s "$WIN_USER"'
        return subprocess.run(["bash", "-c", script], check=True, capture_output=True, text=True).stdout

    def test_domain_users_of_any_domain_keep_their_account(self):
        self.assertEqual(self._account("user1@example.com"), "user1@example.com")
        self.assertEqual(self._account("anna@corp.example.org"), "anna@corp.example.org")
        self.assertEqual(self._account("anna@corp.example.org", "EXAMPLE"), "EXAMPLE\\anna")
        self.assertEqual(self._account("localuser"), "")

    def test_no_site_specific_values(self):
        for path in VM.iterdir():
            text = path.read_text().lower()
            self.assertNotRegex(text, r"\b[0-9a-f]{64}\b", f"{path.name}: certificate fingerprint")
            self.assertNotRegex(text, r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b(?<!127\.0\.0\.1)", f"{path.name}: address")
            for domain in re.findall(r"\b[a-z0-9-]+\.(?:net|com|org|local|lan|it)\b", text):
                if domain != "subject.local":  # polkit API, not a domain
                    self.assertTrue(domain.startswith("example."), f"{path.name}: domain {domain}")


if __name__ == "__main__":
    unittest.main()


class PackagePathConflictTests(unittest.TestCase):
    """Files installed by the package must not belong to Omarchy or any other installed package.

    0.6.0-4 first shipped /usr/bin/omarchy-windows-vm, which Omarchy 4.5 already owns."""

    def test_no_installed_package_owns_our_paths(self):
        import shutil, subprocess
        if not shutil.which("pacman"):
            self.skipTest("pacman not available")
        pkgbuild = (ROOT / "packaging" / "PKGBUILD").read_text()
        names = {"omarchy-enterprise-windows", "omarchy-enterprise-windows-start.service",
                 "omarchy-enterprise-windows-stop.service", "omarchy-enterprise-windows.desktop",
                 "50-omarchy-enterprise-windows.rules"}
        for name in names:
            self.assertIn(name, pkgbuild)
        owned = subprocess.run(["pacman", "-Ql"], capture_output=True, text=True).stdout
        for line in owned.splitlines():
            pkg, _, path = line.partition(" ")
            if pkg.startswith("omarchy-enterprise"):
                continue
            self.assertNotIn(path.rstrip("/").rsplit("/", 1)[-1], names, f"{path} belongs to {pkg}")
