# SPDX-License-Identifier: MIT
"""The PowerShell scripts for the Windows VM must be complete: strings closed, brackets balanced, nothing pasted twice."""

from pathlib import Path
import shutil
import subprocess
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "windows-vm"
PAIRS = {")": "(", "]": "[", "}": "{"}


def problem(text):
    """First syntax problem of a script without here-strings and block comments, or "" (not a full parser)."""
    stack, i, line = [], 0, 1
    while i < len(text):
        char = text[i]
        if char == "\n":
            line += 1
        elif char == "`":
            i += 1
        elif char == "#":
            while i + 1 < len(text) and text[i + 1] != "\n":
                i += 1
        elif char in "'\"":
            start, i = line, i + 1
            while True:
                if i >= len(text) or text[i] == "\n":
                    return f"line {start}: string not closed"
                if char == '"' and text[i] == "`":
                    i += 2
                elif char == '"' and text.startswith("$(", i):
                    depth, i = 1, i + 2  # an expression inside the string, it may contain quotes
                    while i < len(text) and depth:
                        depth += {"(": 1, ")": -1}.get(text[i], 0)
                        i += 1
                elif text[i] == char:
                    if text[i + 1:i + 2] != char:
                        break
                    i += 2
                else:
                    i += 1
        elif char in "([{":
            stack.append((char, line))
        elif char in ")]}":
            if not stack or stack.pop()[0] != PAIRS[char]:
                return f"line {line}: unexpected {char}"
        i += 1
    return f"line {stack[-1][1]}: {stack[-1][0]} not closed" if stack else ""


class AgentSyntaxTests(unittest.TestCase):
    def test_checker_finds_damaged_scripts(self):
        self.assertEqual(problem("if($a -eq 'x{'){L \"run $(F 'a\"b') }\"} # it's (fine\n"), "")
        self.assertIn("string not closed", problem("if($a -match '^x+\n){L 'y'}"))
        self.assertIn("not closed", problem("while($true){L 'y'"))
        self.assertIn("unexpected", problem("L 'y')}"))

    def test_scripts_are_complete(self):
        for name in ("winapps-agent.ps1", "winapps-bootstrap.ps1"):
            self.assertEqual(problem((SCRIPTS / name).read_text(encoding="utf-8")), "", name)

    def test_main_loop_is_there_once(self):
        agent = (SCRIPTS / "winapps-agent.ps1").read_text(encoding="utf-8")
        for part in ("while($true){", "Start-Sleep -Milliseconds 500}", "L 'refused file'", "L 'refused request'", "logoff;break"):
            self.assertEqual(agent.count(part), 1, part)
        # The file must be under the shared home and must not climb out of it, at the end of the path either
        self.assertIn(r"""elseif($a -match '^\\\\tsclient\\home\\[^"\x00-\x1f]+$' -and $a -notmatch '\\\.\.(\\|$)'){""", agent)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell is not installed")
    def test_powershell_parses_the_scripts(self):
        for name in ("winapps-agent.ps1", "winapps-bootstrap.ps1"):
            code = ("$e=$null;[void][Management.Automation.Language.Parser]::ParseFile("
                    f"'{SCRIPTS / name}',[ref]$null,[ref]$e);$e|Out-String;exit $e.Count")
            result = subprocess.run(["pwsh", "-NoProfile", "-Command", code], capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout)


if __name__ == "__main__":
    unittest.main()
