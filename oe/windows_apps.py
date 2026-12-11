# SPDX-License-Identifier: MIT
"""Windows apps as Omarchy apps: programs installed in the Windows VM of this PC (for example Office) open as
their own windows on Omarchy (RemoteApp); the Windows desktop is never shown and nothing new is installed on
Omarchy. The VM starts by itself in the background through the Windows launcher
(omarchy-enterprise-windows --app), with the same account and keyring password as the Windows icon.
RemoteApp must be allowed in the VM once (VM_REGISTRY, run as administrator in Windows 10/11 Pro/Enterprise).

Each app gets a menu entry (~/.local/share/applications/omarchy-enterprise-winapp-<id>.desktop) that runs
`omarchy-enterprise winapp run <id>`. Everything is per user; nothing needs root.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

ID = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
WINDOWS_PATH = re.compile(r"[A-Za-z]:\\(?!.*\.\.)[^\x00-\x1f\"<>|*?]{1,250}\.[Ee][Xx][Ee]")
MAX_NAME = 60
VM_LAUNCHER = "/usr/bin/omarchy-enterprise-windows"
VM_CONF = "/etc/omarchy-enterprise/windows-vm.conf"
OFFICE = "C:\\Program Files\\Microsoft Office\\root\\Office16\\"
# Ready-made programs for the VM (standard install paths; any other path can be typed)
VM_PRESETS = (
    ("Word", OFFICE + "WINWORD.EXE"), ("Excel", OFFICE + "EXCEL.EXE"), ("PowerPoint", OFFICE + "POWERPNT.EXE"),
    ("Outlook", OFFICE + "OUTLOOK.EXE"), ("OneNote", OFFICE + "ONENOTE.EXE"), ("Access", OFFICE + "MSACCESS.EXE"),
    ("Publisher", OFFICE + "MSPUB.EXE"), ("Microsoft Edge", "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe"),
    ("Explorer", "C:\\Windows\\explorer.exe"), ("Notepad", "C:\\Windows\\System32\\notepad.exe"),
    ("Command Prompt", "C:\\Windows\\System32\\cmd.exe"),
    ("PowerShell", "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe"),
)
# Run once in the VM as administrator to allow RemoteApp (Windows 10/11 Pro or Enterprise)
VM_REGISTRY = (
    'reg add "HKLM\\SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion\\Terminal Server\\TSAppAllowList" '
    '/v fDisabledAllowList /t REG_DWORD /d 1 /f\n'
    'reg add "HKLM\\SOFTWARE\\Policies\\Microsoft\\Windows NT\\Terminal Services" '
    '/v fAllowUnlistedRemotePrograms /t REG_DWORD /d 1 /f')


def data_home():
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")


def config_path():
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "omarchy-enterprise" / "windows-apps.json"


def desktop_path(app_id):
    return data_home() / "applications" / f"omarchy-enterprise-winapp-{app_id}.desktop"


def icon_path(app_id):
    return data_home() / "icons" / f"omarchy-enterprise-winapp-{app_id}.png"


def queue_dir():
    """The private queue the launcher shares with the starter in the VM (\\\\tsclient\\oelaunch)."""
    return Path(os.environ.get("XDG_RUNTIME_DIR") or "/nonexistent") / "omarchy-enterprise-winapps" / "queue"


PNG = b"\x89PNG\r\n\x1a\n"
MAX_ICON = 64 * 1024


def check_icon(data):
    """Icon of a program as found in the VM: a PNG of at most 64 KiB (anything else is dropped)."""
    if isinstance(data, str):
        import base64
        import binascii
        try:
            data = base64.b64decode(data, validate=True)
        except (binascii.Error, ValueError):
            return None
    return data if isinstance(data, bytes) and data.startswith(PNG) and len(data) <= MAX_ICON else None


def tools():
    return {"freerdp": shutil.which("xfreerdp3") is not None,
            "vm": os.access(VM_LAUNCHER, os.X_OK) and Path(VM_CONF).exists()}


def load():
    try:
        apps = json.loads(config_path().read_text(encoding="utf-8")).get("apps", [])
    except (OSError, ValueError, AttributeError):
        return []
    return [a for a in apps if isinstance(a, dict) and ID.fullmatch(str(a.get("id", ""))) and a.get("kind") == "vm"
            and WINDOWS_PATH.fullmatch(str(a.get("program", "")))]


def save(apps):
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps({"apps": apps}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.chmod(temporary, 0o600)
    temporary.replace(path)


def find(app_id):
    for app in load():
        if app["id"] == app_id:
            return app
    raise ValueError(f"no Windows app with id {app_id}")


def check_name(name):
    name = (name or "").strip()
    if not name or len(name) > MAX_NAME or re.search(r"[\x00-\x1f]", name):
        raise ValueError("the name is required (at most 60 characters, one line)")
    return name


def new_id(name, taken):
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:30] or "app"
    candidate, n = base, 2
    while candidate in taken:
        candidate, n = f"{base}-{n}", n + 1
    return candidate


# Windows VM of this PC
def add_vm(name, program, icon=None):
    program = (program or "").strip()
    if not WINDOWS_PATH.fullmatch(program):
        raise ValueError("the program path is not valid (for example C:\\Program Files\\App\\app.exe)")
    name = check_name(name)
    app = {"id": new_id(name, {a["id"] for a in load()}), "kind": "vm", "name": name, "program": program}
    icon = check_icon(icon)
    if icon:
        path = icon_path(app["id"])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(icon)
    return _add(app)


# Menu entries
def _add(app):
    apps = [a for a in load() if a["id"] != app["id"]] + [app]
    save(apps)
    write_desktop(app)
    return app


def write_desktop(app):
    path = desktop_path(app["id"])
    path.parent.mkdir(parents=True, exist_ok=True)

    path.write_text("[Desktop Entry]\nType=Application\n"
                    f"Name={app['name']}\nComment=Windows app (Windows VM)\n"
                    f"Exec=/usr/bin/omarchy-enterprise winapp run {app['id']}\n"
                    f"Icon={icon_path(app['id']) if icon_path(app['id']).is_file() else 'windows'}\n"
                    "Terminal=false\nCategories=Office;\n"
                    "StartupWMClass=oe-winapp\n"
                    f"X-Omarchy-Enterprise-WindowsApp={app['id']}\n",
                    encoding="utf-8")
    return path


def remove(app_id):
    app = find(app_id)
    save([a for a in load() if a["id"] != app_id])
    desktop_path(app_id).unlink(missing_ok=True)
    icon_path(app_id).unlink(missing_ok=True)
    return app


def run(app_id, *, popen=subprocess.Popen):
    app = find(app_id)
    if not tools()["vm"]:
        raise RuntimeError("the Windows VM launcher is not configured")
    write_desktop(app)  # entries written before 1.0.0-20 named one window class per app
    return popen([VM_LAUNCHER, "--app", app["program"], app["name"], app_id], stdin=subprocess.DEVNULL,
                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def scan(*, popen=subprocess.Popen, timeout=420, poll=0.5):
    """Programs of the VM's Start menu: [{"name", "program", "icon"}] (icon: PNG bytes or None).

    `omarchy-enterprise-windows --scan` asks the starter in the VM (it opens the shared app connection, and the
    VM, if needed); the answer is apps.json (or apps-error.txt) in the private queue. Apps already open stay
    open, and the connection is left running for the apps opened next."""
    import time
    if not tools()["vm"]:
        raise RuntimeError("the Windows VM launcher is not configured")
    queue = queue_dir()
    for name in ("apps.json", "apps-error.txt"):
        (queue / name).unlink(missing_ok=True)
    process = popen([VM_LAUNCHER, "--scan"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, start_new_session=True)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if (queue / "apps.json").exists() or (queue / "apps-error.txt").exists():
            break
        code = process.poll()
        if code is not None and code != 0:
            raise RuntimeError("the VM did not open the Windows apps connection (is RemoteApp allowed in the VM? "
                               "Close an open Windows desktop session first)")
        time.sleep(poll)
    if (queue / "apps-error.txt").exists():
        raise RuntimeError("PowerShell in the VM could not list the programs")
    try:
        raw = (queue / "apps.json").read_bytes()[:8_000_000]
    except OSError:
        raise RuntimeError("the VM did not answer in time") from None
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError):
        raise RuntimeError("the list returned by the VM is not readable") from None
    out, seen = [], set()
    for item in data if isinstance(data, list) else [data]:
        if not isinstance(item, dict):
            continue
        name, program = str(item.get("name", "")).strip()[:MAX_NAME], str(item.get("program", "")).strip()
        if name and not re.search(r"[\x00-\x1f]", name) and WINDOWS_PATH.fullmatch(program) and program.lower() not in seen:
            seen.add(program.lower())
            out.append({"name": name, "program": program, "icon": check_icon(item.get("icon"))})
    return sorted(out, key=lambda a: a["name"].lower())
