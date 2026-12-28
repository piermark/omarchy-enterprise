# SPDX-License-Identifier: MIT
"""`omarchy-enterprise printers`: PostScript queues that print the PostScript code as text.

A network printer added with the generic PostScript driver (socket://, lpd://) receives PostScript with
no language announcement. Printers that do not detect the language by themselves (several Kyocera,
Ricoh, Sharp models, or a printer set to PCL) then print the code as text ("%!PS-Adobe..."). PJL
`ENTER LANGUAGE = POSTSCRIPT` before each job fixes it: `pjl add` adds the three JCL lines to the
queue's PPD (CUPS sends them around every job), `pjl remove` puts the previous PPD back.

The queue's PPD is read through CUPS (http://localhost:631/printers/<queue>.ppd), so `status` needs no
privileges; changes need root.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

QUEUE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,127}$")
CUPS_URL = "http://localhost:631/printers/{queue}.ppd"
PPD_DIR = Path("/etc/cups/ppd")
BACKUP_DIR = Path("/var/lib/omarchy-enterprise/printer-ppd")
JCL_LINES = (
    '*JCLBegin: "<1B>%-12345X@PJL JOB<0A>"',
    '*JCLToPSInterpreter: "@PJL ENTER LANGUAGE = POSTSCRIPT<0A>"',
    '*JCLEnd: "<1B>%-12345X@PJL EOJ<0A><1B>%-12345X"',
)
# Device URIs that send the job to the printer as it is (no driver on the other side).
RAW_SCHEMES = ("socket", "lpd", "ipp", "ipps", "http", "https", "usb")
COMMAND = "/usr/bin/omarchy-enterprise"
ENV = {"PATH": "/usr/bin:/usr/sbin:/bin:/sbin", "LC_ALL": "C.UTF-8"}


class Invalid(ValueError):
    pass


def _run(args, timeout=60):
    return subprocess.run(args, text=True, capture_output=True, timeout=timeout, env=ENV)


def queues(run=_run) -> dict[str, str]:
    """Queue name → device URI, from `lpstat -v` (language independent: the URI is the last field)."""
    try:
        done = run(["lpstat", "-v"], timeout=15)
    except (OSError, subprocess.SubprocessError):
        return {}
    found = {}
    for line in done.stdout.splitlines():
        head, sep, uri = line.rpartition(": ")
        if not sep:
            continue
        words = head.replace(":", " ").split()
        # "device for Q" / "dispositivo per Q": the queue is the last word before the colon.
        if words and QUEUE_RE.match(words[-1]):
            found[words[-1]] = uri.strip()
    return found


def read_ppd(queue: str, opener=urllib.request.urlopen) -> str | None:
    if not QUEUE_RE.match(queue):
        return None
    try:
        with opener(CUPS_URL.format(queue=queue), timeout=5) as response:
            return response.read(4 * 1024 * 1024).decode("utf-8", "replace")
    except (OSError, urllib.error.URLError, ValueError):
        return None


def ppd_info(text: str) -> dict:
    def value(key):
        match = re.search(rf'^\*{key}:\s*"([^"]*)"', text, re.M)
        return match.group(1) if match else ""
    return {
        "model": value("NickName") or value("ModelName"),
        "postscript": bool(re.search(r"^\*(LanguageLevel|PSVersion):", text, re.M))
                      and not re.search(r"^\*cupsFilter2?:.*(pcl|rastertopclx|rastertokpsl|rastertoqpdl)", text, re.M | re.I),
        "pjl": bool(re.search(r"^\*JCLToPSInterpreter:", text, re.M)),
        "generic": "generic" in (value("Manufacturer") + " " + value("NickName")).lower(),
    }


def assess(queue: str, uri: str, text: str | None) -> dict:
    scheme = uri.split(":", 1)[0].lower()
    item = {"queue": queue, "uri_scheme": scheme, "model": "", "postscript": False, "pjl": False,
            "generic": False, "advice": "unknown"}
    if text is None:
        return item
    item.update(ppd_info(text))
    if item["pjl"]:
        item["advice"] = "pjl"
    elif item["postscript"] and item["generic"] and scheme in RAW_SCHEMES:
        item["advice"] = "suggested"   # generic PostScript straight to the printer: the classic case
    elif item["postscript"] and scheme in RAW_SCHEMES:
        item["advice"] = "possible"
    else:
        item["advice"] = "not-needed"
    return item


def status(run=_run, opener=urllib.request.urlopen) -> list[dict]:
    return [assess(queue, uri, read_ppd(queue, opener)) for queue, uri in sorted(queues(run).items())]


ADVICE_TEXT = {
    "pjl": "PJL added",
    "suggested": "may print PostScript as text: add PJL",
    "possible": "PostScript sent to the printer: add PJL if it prints code",
    "not-needed": "nothing to do",
    "unknown": "driver not readable",
}


def status_lines(items: list[dict]) -> list[str]:
    if not items:
        return ["no printer queue"]
    return [f"{item['queue']}: {item['model'] or '?'} ({item['uri_scheme']}) - {ADVICE_TEXT[item['advice']]}"
            for item in items]


def add_jcl(text: str) -> str:
    """The PPD with the PJL lines after *NickName (or after the header when there is none)."""
    if re.search(r"^\*JCLBegin:", text, re.M):
        raise Invalid("the driver already has PJL/JCL lines")
    if not re.search(r"^\*(LanguageLevel|PSVersion):", text, re.M):
        raise Invalid("not a PostScript driver")
    lines = text.splitlines(keepends=True)
    newline = "\r\n" if lines and lines[0].endswith("\r\n") else "\n"
    insert = [line + newline for line in JCL_LINES]
    for index, line in enumerate(lines):
        if line.startswith("*NickName:"):
            return "".join(lines[:index + 1] + insert + lines[index + 1:])
    for index, line in enumerate(lines):
        if line.startswith("*PPD-Adobe:"):
            return "".join(lines[:index + 1] + insert + lines[index + 1:])
    raise Invalid("not a PPD file")


def remove_jcl(text: str) -> str:
    """The PPD without the three PJL lines added by `add_jcl` (or by the same lines added by hand)."""
    kept = [line for line in text.splitlines(keepends=True) if line.rstrip("\r\n") not in JCL_LINES]
    if len(kept) == len(text.splitlines(keepends=True)):
        raise Invalid("the driver has no PJL lines added by Omarchy Enterprise")
    return "".join(kept)


def _ppd_path(queue: str, ppd_dir: Path) -> Path:
    path = ppd_dir / f"{queue}.ppd"
    if path.is_symlink() or not path.is_file():
        raise Invalid(f"no driver file for {queue}")
    return path


def pjl_add(queue: str, run=_run, ppd_dir: Path = PPD_DIR, backup_dir: Path = BACKUP_DIR) -> list[str]:
    if not QUEUE_RE.match(queue) or queue not in queues(run):
        raise Invalid(f"unknown printer queue: {queue}")
    path = _ppd_path(queue, ppd_dir)
    original = path.read_text(encoding="utf-8", errors="surrogateescape")
    changed = add_jcl(original)
    backup_dir.mkdir(parents=True, exist_ok=True, mode=0o755)
    backup = backup_dir / f"{queue}.ppd"
    if not backup.exists():
        backup.write_text(original, encoding="utf-8", errors="surrogateescape")
        os.chmod(backup, 0o600)
    with tempfile.NamedTemporaryFile("w", suffix=".ppd", dir=backup_dir, delete=False, encoding="utf-8",
                                     errors="surrogateescape") as stream:
        stream.write(changed)
        temporary = Path(stream.name)
    try:
        done = run(["lpadmin", "-p", queue, "-P", str(temporary)])
    finally:
        temporary.unlink(missing_ok=True)
    if done.returncode != 0:
        raise RuntimeError((done.stderr or done.stdout).strip() or "lpadmin failed")
    return [f"{queue}: PJL added (PostScript announced to the printer before each job)",
            f"previous driver kept in {backup}; undo: omarchy-enterprise printers pjl remove {queue}"]


def pjl_remove(queue: str, run=_run, ppd_dir: Path = PPD_DIR, backup_dir: Path = BACKUP_DIR) -> list[str]:
    if not QUEUE_RE.match(queue) or queue not in queues(run):
        raise Invalid(f"unknown printer queue: {queue}")
    backup = backup_dir / f"{queue}.ppd"
    if not backup.is_symlink() and backup.is_file():
        source, temporary = backup, None
    else:
        # PJL added another way (by hand, or before this command existed): take the same three lines out.
        changed = remove_jcl(_ppd_path(queue, ppd_dir).read_text(encoding="utf-8", errors="surrogateescape"))
        backup_dir.mkdir(parents=True, exist_ok=True, mode=0o755)
        with tempfile.NamedTemporaryFile("w", suffix=".ppd", dir=backup_dir, delete=False, encoding="utf-8",
                                         errors="surrogateescape") as stream:
            stream.write(changed)
            source = temporary = Path(stream.name)
    try:
        done = run(["lpadmin", "-p", queue, "-P", str(source)])
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    if done.returncode != 0:
        raise RuntimeError((done.stderr or done.stdout).strip() or "lpadmin failed")
    if temporary is None:
        backup.unlink()
    return [f"{queue}: PJL removed"]


def add_arguments(commands) -> None:
    printers = commands.add_parser("printers", help="PostScript printer queues that print code instead of the document")
    actions = printers.add_subparsers(dest="printers_action", required=True)
    actions.add_parser("status", help="printer queues and whether PJL is needed")
    pjl = actions.add_parser("pjl", help="add or remove PJL (ENTER LANGUAGE = POSTSCRIPT) on a queue "
                             "(requires administrator rights)")
    pjl.add_argument("pjl_action", choices=("add", "remove"))
    pjl.add_argument("queue")


def _as_root() -> int | None:
    if os.geteuid() == 0:
        return None
    if sys.stdin.isatty() and shutil.which("sudo") and os.path.exists(COMMAND):
        os.execvp("sudo", ["sudo", "--", COMMAND, *sys.argv[1:]])
    print("omarchy-enterprise printers: administrator rights are needed: run it with sudo, or use the Control Center",
          file=sys.stderr)
    return 1


def main(args) -> int:
    try:
        if args.printers_action == "status":
            print("\n".join(status_lines(status())))
            return 0
        denied = _as_root()
        if denied is not None:
            return denied
        result = pjl_add(args.queue) if args.pjl_action == "add" else pjl_remove(args.queue)
        print("\n".join(result))
    except (Invalid, RuntimeError, OSError, subprocess.SubprocessError) as error:
        print(f"omarchy-enterprise printers: {error}", file=sys.stderr)
        return 1
    return 0
