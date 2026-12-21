# SPDX-License-Identifier: MIT
"""Enterprise Guard after a package upgrade: files as delivered refresh the baseline, any other change is reported."""

import gzip
import hashlib
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent


def packaged_guard():
    """The script as the package installs it."""
    spec = importlib.util.spec_from_file_location("build_reference", ROOT / "packaging/build-reference.py")
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    name = build.PREFIX + "guard"
    return build.adapt("guard", (ROOT / "reference-import" / name).read_text(encoding="utf-8"))


class GuardBaselineTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.tool = self.root / "usr/bin/tool"
        self.other = self.root / "usr/bin/other"
        self.config = self.root / "etc/tool.conf"
        for path, mode in ((self.tool, 0o755), (self.other, 0o755), (self.config, 0o600)):
            path.parent.mkdir(parents=True, exist_ok=True)
            self.put(path, f"{path.name} 1\n", mode)
        self.base, self.db = self.root / "backups", self.root / "pacman"
        text = packaged_guard()
        start = text.index("FILES=(")
        end = text.index("\n)\n", start) + 3
        text = text[:start] + f"FILES=(\n{self.tool}\n{self.other}\n{self.config}\n)\n" + text[end:]
        for old, new in (('BASE="/var/lib/omarchy-enterprise/backups"', f'BASE="{self.base}"'),
                         ('PACMAN_DB="/var/lib/pacman/local"', f'PACMAN_DB="{self.db}"'),
                         ("$EUID -ne 0", "0 -ne 0"), ("-o root -g root ", "")):
            self.assertIn(old, text)
            text = text.replace(old, new)
        self.script = self.root / "guard"
        self.script.write_text(text, encoding="utf-8")
        self.package("1.0-1")
        self.assertEqual(self.guard("backup").returncode, 0)

    @staticmethod
    def put(path, text, mode=0o755):
        path.write_text(text, encoding="utf-8")
        path.chmod(mode)

    def package(self, version, name="omarchy-enterprise", files=None):
        """pacman's record of an installed package that delivered these files as they are now."""
        for old in self.db.glob(f"{name}-[0-9]*"):
            (old / "mtree").unlink()
            old.rmdir()
        lines = ["#mtree", f"/set type=file uid={os.getuid()} gid={os.getgid()} mode=644",
                 "./usr time=1.0 mode=755 type=dir", "/set mode=755"]
        for path in files or (self.tool, self.other):
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            lines.append(f".{path} time=1.0 size={path.stat().st_size} sha256digest={digest}")
        folder = self.db / f"{name}-{version}"
        folder.mkdir(parents=True)
        (folder / "mtree").write_bytes(gzip.compress("\n".join(lines).encode() + b"\n"))

    def guard(self, action="check"):
        return subprocess.run(["bash", str(self.script), action], capture_output=True, text=True, timeout=30,
                              check=False, env={"PATH": "/usr/bin", "LC_ALL": "C"})

    def saved(self, path):
        return (self.base / "latest" / str(path).lstrip("/")).read_text(encoding="utf-8")

    def test_upgrade_refreshes_the_baseline_of_the_packaged_files(self):
        first = (self.base / "latest").resolve()
        self.put(self.tool, "tool 2\n")
        self.package("1.1-1")
        result = self.guard()
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stdout)
        self.assertIn(f"[PACKAGE] {self.tool}", result.stdout)
        self.assertNotIn("[CHANGED]", result.stdout)
        self.assertEqual(self.saved(self.tool), "tool 2\n")
        self.assertEqual(self.saved(self.config), "tool.conf 1\n")
        # The previous baseline stays as it was, and the next check has nothing left to do
        self.assertEqual((first / str(self.tool).lstrip("/")).read_text(), "tool 1\n")
        count = len(list(self.base.glob("backup-*")))
        self.assertIn("Unchanged: 3", self.guard().stdout)
        self.assertEqual(len(list(self.base.glob("backup-*"))), count)

    def test_external_changes_are_still_reported_during_an_upgrade(self):
        self.put(self.tool, "tool 2\n")
        self.package("1.1-1")
        self.put(self.other, "tampered\n")
        self.put(self.config, "edited\n", 0o600)
        for _ in range(2):  # refreshing one file never hides the others, at the next check either
            result = self.guard()
            self.assertEqual(result.returncode, 1)
            self.assertIn(f"[CHANGED] {self.other}", result.stdout)
            self.assertIn(f"[CHANGED] {self.config}", result.stdout)
            self.assertNotIn(f"[CHANGED] {self.tool}", result.stdout)
        self.assertEqual(self.saved(self.other), "other 1\n")
        self.assertEqual(self.saved(self.config), "tool.conf 1\n")

    def test_mode_link_and_missing_file_are_external_changes(self):
        self.put(self.tool, "tool 2\n")
        self.package("1.1-1")
        self.tool.chmod(0o777)
        self.assertIn(f"[CHANGED] {self.tool}", self.guard().stdout)
        copy = self.root / "copy"
        self.put(copy, "tool 2\n")
        self.tool.unlink()
        self.assertIn(f"[CHANGED] {self.tool}", self.guard().stdout)
        self.tool.symlink_to(copy)
        self.assertIn(f"[CHANGED] {self.tool}", self.guard().stdout)

    def test_only_the_record_of_this_package_counts(self):
        self.put(self.config, "edited\n", 0o755)
        self.package("9.0-1", name="omarchy-enterprise-rdp", files=(self.config,))
        self.assertIn(f"[CHANGED] {self.config}", self.guard().stdout)
        self.put(self.tool, "tool 2\n")
        for folder in self.db.glob("omarchy-enterprise-1*"):
            (folder / "mtree").unlink()
        result = self.guard()
        self.assertEqual((result.returncode, result.stderr), (1, ""))
        self.assertIn(f"[CHANGED] {self.tool}", result.stdout)


if __name__ == "__main__":
    unittest.main()
