import importlib.util
import json
import pathlib
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
TABLE = json.loads((ROOT / "packaging" / "omarchy-command-metadata.json").read_text())
spec = importlib.util.spec_from_file_location("omarchy_metadata", ROOT / "packaging" / "omarchy-metadata.py")
metadata = importlib.util.module_from_spec(spec)
spec.loader.exec_module(metadata)


class OmarchyCommandMetadataTests(unittest.TestCase):
    """Omarchy 4.5 lists /usr/bin/omarchy-* in its CLI and text menu: every command needs a description."""

    def test_entries_are_valid(self):
        for name, entry in TABLE.items():
            self.assertTrue(name.startswith("omarchy-enterprise"), name)
            self.assertTrue(entry.get("summary"), name)
            self.assertLessEqual(set(entry), set(metadata.KEYS), name)
            for key in ("hidden", "requires-sudo"):
                self.assertIn(entry.get(key, "true"), ("true",), name)
        self.assertNotIn("hidden", TABLE["omarchy-enterprise-windows"])

    def test_inserted_after_shebang_and_rejects_unknown_commands(self):
        with tempfile.TemporaryDirectory() as directory:
            bindir = pathlib.Path(directory)
            (bindir / "omarchy-enterprise-windows").write_text("#!/bin/bash\nset -e\necho ok\n")
            table = {"omarchy-enterprise-windows": TABLE["omarchy-enterprise-windows"]}
            metadata.apply(bindir, table)
            metadata.apply(bindir, table)  # idempotent
            lines = (bindir / "omarchy-enterprise-windows").read_text().splitlines()
            self.assertEqual(lines[0], "#!/bin/bash")
            self.assertTrue(lines[1].startswith("# omarchy:summary=Start the Windows VM"))
            self.assertEqual(sum(line.startswith("# omarchy:summary=") for line in lines), 1)
            (bindir / "omarchy-enterprise-new").write_text("#!/bin/bash\n")
            with self.assertRaises(SystemExit):
                metadata.apply(bindir, table)

    def test_omarchy_reads_the_description(self):
        omarchy = shutil.which("omarchy")
        if not omarchy:
            self.skipTest("omarchy not installed")
        with tempfile.TemporaryDirectory() as directory:
            bindir = pathlib.Path(directory)
            shutil.copy(omarchy, bindir / "omarchy")
            shutil.copy(ROOT / "windows-vm" / "omarchy-enterprise-windows", bindir)
            metadata.apply(bindir, {"omarchy-enterprise-windows": TABLE["omarchy-enterprise-windows"]})
            out = subprocess.run([str(bindir / "omarchy"), "enterprise", "windows", "--help"],
                                 capture_output=True, text=True, timeout=30, cwd=directory).stdout
            self.assertIn("Start the Windows VM", out)
