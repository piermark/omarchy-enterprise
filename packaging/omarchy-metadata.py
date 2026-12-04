#!/usr/bin/env python3
"""Add Omarchy command metadata (# omarchy:summary=...) to the installed omarchy-enterprise* commands.

Omarchy lists every /usr/bin/omarchy-* command in its own CLI and menus ("omarchy enterprise ...") and reads
its description from comment lines right after the shebang. Fails if a command has no entry or an entry has
no command, so a new command cannot ship without a description."""
import json
import sys
from pathlib import Path

KEYS = ("summary", "args", "requires-sudo", "hidden")


def header(entry):
    return "".join(f"# omarchy:{key}={entry[key]}\n" for key in KEYS if key in entry)


def apply(bindir, table):
    commands = {p.name: p for p in Path(bindir).glob("omarchy-enterprise*") if p.is_file()}
    missing, extra = sorted(set(commands) - set(table)), sorted(set(table) - set(commands))
    if missing or extra:
        raise SystemExit(f"omarchy metadata: commands without entry {missing}, entries without command {extra}")
    for name, path in sorted(commands.items()):
        entry = table[name]
        if not entry.get("summary") or set(entry) - set(KEYS):
            raise SystemExit(f"omarchy metadata: invalid entry for {name}")
        text = path.read_text()
        if "\n# omarchy:summary=" in text[:2000]:
            continue
        shebang, sep, rest = text.partition("\n")
        if not shebang.startswith("#!"):
            raise SystemExit(f"omarchy metadata: {name} has no shebang")
        path.write_text(shebang + sep + header(entry) + rest)


if __name__ == "__main__":
    bindir, table = sys.argv[1], Path(sys.argv[2])
    apply(bindir, json.loads(table.read_text()))
