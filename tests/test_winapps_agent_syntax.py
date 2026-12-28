# SPDX-License-Identifier: MIT
"""The PowerShell scripts for the Windows VM must be complete: strings closed, brackets balanced, nothing pasted twice."""

from pathlib import Path
import json
import re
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

    def test_transparency_is_turned_off_once_before_the_first_app(self):
        agent = (SCRIPTS / "winapps-agent.ps1").read_text(encoding="utf-8")
        loop = agent.index("while($true){")
        self.assertIn(r"$th='HKCU:\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize'", agent[:loop])
        check = agent.index(".EnableTransparency -eq 0){L 'transparency effects already off'}")
        write = agent.index("-Name EnableTransparency -PropertyType DWord -Value 0 -Force")
        self.assertLess(check, agent.index("else{", check))
        self.assertLess(agent.index("else{", check), write)  # written only when it is not 0 already
        self.assertLess(write, loop)
        # New-Item -Force empties an existing key: only when the key is missing
        self.assertIn("if(-not (Test-Path -LiteralPath $th)){[void](New-Item -Path $th -Force)}", agent)
        # One log line: already off, turned off or failed; the broadcast, sent once and only after a change, logs nothing
        block = agent[agent.index("$th="):loop]
        self.assertEqual(block.count("L 'transparency") + block.count('L "transparency'), 3)
        self.assertEqual(agent.count("transparency effects"), 4)  # the three messages and the comment
        # transparency turned off, Omarchy theme applied before the loop and when it changes
        self.assertEqual(agent.count("$tell=$true"), 3)
        self.assertIn("if($tell){$tell=$false;try{Add-Type -Namespace OE -Name T ", agent[loop:])
        self.assertIn("SendMessageTimeout([IntPtr]0xffff,0x1A,[UIntPtr]::Zero,'ImmersiveColorSet',2,500,[ref]$r)", agent)

    def test_chromium_browsers_start_without_gpu(self):
        agent = (SCRIPTS / "winapps-agent.ps1").read_text(encoding="utf-8")
        loop = agent.index("while($true){")
        # the browser setting is changed only while the browser is not running, before the first app and before each start
        self.assertIn("(Get-Process -Name $k -ErrorAction SilentlyContinue)){continue}", agent)
        self.assertIn("\nNG\nwhile($true){", agent)
        start = agent.index("if([IO.Path]::GetFileNameWithoutExtension($p) -in @('msedge','chrome')){NG;$gx=@('--disable-gpu','--disable-gpu-compositing')}")
        self.assertGreater(start, loop)
        self.assertIn("Start-Process -FilePath $p -ArgumentList $gx", agent)
        self.assertIn("$r=@($gx)+@('\"'+$a+'\"')", agent)

    def test_local_state_edit(self):
        # the same two rules as the agent (.NET and Python regular expressions agree here)
        def edit(j):
            if re.search(r'"hardware_acceleration_mode"\s*:\s*\{\s*"enabled"\s*:\s*true', j):
                return re.sub(r'("hardware_acceleration_mode"\s*:\s*\{\s*"enabled"\s*:\s*)true', r"\g<1>false", j)
            if '"hardware_acceleration_mode"' not in j and j.startswith("{"):
                return '{"hardware_acceleration_mode":{"enabled":false},' + j[1:]
            return j
        agent = (SCRIPTS / "winapps-agent.ps1").read_text(encoding="utf-8")
        self.assertIn("""-replace '("hardware_acceleration_mode"\\s*:\\s*\\{\\s*"enabled"\\s*:\\s*)true','${1}false'""", agent)
        for before in ('{"a":1,"hardware_acceleration_mode":{"enabled":true},"b":{"c":2}}', '{"browser":{"x":true}}',
                       '{"hardware_acceleration_mode":{"enabled":false}}'):
            after = json.loads(edit(before))
            self.assertIs(after["hardware_acceleration_mode"]["enabled"], False)
            rest = {k: v for k, v in json.loads(before).items() if k != "hardware_acceleration_mode"}
            self.assertEqual({k: v for k, v in after.items() if k != "hardware_acceleration_mode"}, rest)

    def test_windows_outside_the_monitors_are_moved_in(self):
        agent = (SCRIPTS / "winapps-agent.ps1").read_text(encoding="utf-8")
        self.assertEqual(agent.count("Add-Type -Namespace OE -Name W3 "), 1)
        self.assertNotIn("[OE.W]", agent)  # the old type may still be loaded in the session with fewer methods
        self.assertIn("public static int Inside(System.Collections.Generic.HashSet<IntPtr> skip, uint pid)", agent)
        # windows Omarchy places, maximized, tool windows and windows larger than the monitor are left alone
        for part in ("skip.Contains(h) || IsZoomed(h)", "(GetWindowLong(h, -20) & 0x80) != 0", "if (w > a.R - a.L || t > a.B - a.T) return true;",
                     "SetWindowPos(h, IntPtr.Zero, x, y, 0, 0, 0x15)", "foreach($k in $last.Keys){[void]$sk.Add([IntPtr][long]$k)}"):
            self.assertIn(part, agent)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell is not installed")
    def test_powershell_parses_the_scripts(self):
        for name in ("winapps-agent.ps1", "winapps-bootstrap.ps1"):
            code = ("$e=$null;[void][Management.Automation.Language.Parser]::ParseFile("
                    f"'{SCRIPTS / name}',[ref]$null,[ref]$e);$e|Out-String;exit $e.Count")
            result = subprocess.run(["pwsh", "-NoProfile", "-Command", code], capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout)


if __name__ == "__main__":
    unittest.main()
