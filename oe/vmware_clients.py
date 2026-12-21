# SPDX-License-Identifier: MIT
"""VMware clients: Omnissa Horizon (virtual desktops) and vSphere (vCenter in the browser, VMware Remote Console).

Neither client can be shipped by Omarchy Enterprise (proprietary, behind the vendors' licence):
- Horizon is installed from the AUR package omnissa-horizon-client, the way Omarchy installs AUR software
  (omarchy-pkg-aur-add, in a terminal: the build runs as the user, pacman asks for the password);
- VMware Remote Console is installed from the .bundle the administrator downloaded from the Broadcom portal.
The servers are set by the administrator (Control Center or Group Policy) in /etc/omarchy-enterprise/vmware.json;
each one becomes a menu entry for every account (/usr/local/share/applications/omarchy-enterprise-vmware-*).
"""

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

CONFIG = "/etc/omarchy-enterprise/vmware.json"
ENTRIES = "/usr/local/share/applications"
PREFIX = "omarchy-enterprise-vmware-"
MAX_SERVERS = 16
HORIZON_PACKAGE = "omnissa-horizon-client"
HORIZON_CLIENT = "/usr/bin/horizon-client"
VMRC = "/usr/bin/vmrc"
# Broadcom names it VMware-Remote-Console-13.1.0.25236164.x86_64.bundle; older builds used "-" before the build
BUNDLE = re.compile(r"VMware-Remote-Console-[0-9]+(\.[0-9]+)*([-.][0-9]+)?\.x86_64\.bundle")
HOST = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*"
URL = re.compile(rf"(?:https://)?({HOST})(?::([0-9]{{1,5}}))?(/[A-Za-z0-9._~/-]*)?")
NAME = re.compile(r"[^\x00-\x1f\x7f]{1,60}")


def server(text, kind):
    """A server of the administrator: (name, https URL). Only plain https addresses: they go into menu entries."""
    name, _, address = text.partition("=") if "=" in text else ("", "", text)
    name, address = name.strip(), address.strip().rstrip("/")
    match = URL.fullmatch(address)
    if not match or (match.group(2) and not 0 < int(match.group(2)) < 65536):
        raise ValueError(f"not an https address: {address!r}")
    host, port, path = match.group(1).lower(), match.group(2), match.group(3) or ""
    if kind == "vsphere" and not path:
        path = "/ui"  # vSphere Client
    if name and not NAME.fullmatch(name):
        raise ValueError(f"name not allowed: {name!r}")
    return {"name": name or host.split(".")[0], "url": f"https://{host}{':' + port if port else ''}{path}"}


def check(horizon, vsphere):
    result = {"horizon": [server(item, "horizon") for item in horizon if item.strip()],
              "vsphere": [server(item, "vsphere") for item in vsphere if item.strip()]}
    if len(result["horizon"]) + len(result["vsphere"]) > MAX_SERVERS:
        raise ValueError(f"at most {MAX_SERVERS} servers")
    return result


def _slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "server"


def _desktop_value(text):
    return text.replace("\\", "\\\\").replace("\n", " ")


def _unique_name(files, kind, name):
    base = f"{PREFIX}{kind}-{_slug(name)}"
    candidate = f"{base}.desktop"
    n = 2
    while candidate in files:
        candidate = f"{base}-{n}.desktop"
        n += 1
    return candidate


def entries(config):
    """Menu entries {file name: content} for the configured servers."""
    files = {}
    for item in config.get("horizon", []):
        host = re.sub(r"^https://", "", item["url"]).split("/")[0]
        files[_unique_name(files, "horizon", item["name"])] = "\n".join([
            "[Desktop Entry]", "Type=Application", f"Name=Horizon – {_desktop_value(item['name'])}",
            f"Comment=Virtual desktops of {host} (Omnissa Horizon)", f"TryExec={HORIZON_CLIENT}",
            f"Exec={HORIZON_CLIENT} --serverURL={host}", "Icon=horizon-client", "StartupWMClass=Horizon-client",
            "Categories=Network;RemoteAccess;", "X-Omarchy-Enterprise=vmware", ""])
    for item in config.get("vsphere", []):
        files[_unique_name(files, "vsphere", item["name"])] = "\n".join([
            "[Desktop Entry]", "Type=Application", f"Name=vSphere – {_desktop_value(item['name'])}",
            "Comment=vSphere Client (vCenter) in the browser", f"Exec=omarchy-launch-webapp {item['url']}",
            "Icon=network-server", "Categories=Network;System;", "X-Omarchy-Enterprise=vmware", ""])
    return files


def read_config(host):
    path = host.path(CONFIG)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"horizon": [], "vsphere": []}
    return {"horizon": list(data.get("horizon") or []), "vsphere": list(data.get("vsphere") or [])}


def status(host):
    config = read_config(host)
    package = host.run("pacman", "-Q", HORIZON_PACKAGE)
    return {**config,
            "horizon_installed": host.path(HORIZON_CLIENT).exists(),
            "horizon_version": package.stdout.split()[-1] if package.returncode == 0 and package.stdout.split() else "",
            "vmrc_installed": host.path(VMRC).exists()}


def apply(host, write, restore, horizon, vsphere):
    """Writes vmware.json and the menu entries; entries of servers no longer configured are removed."""
    config = check(horizon, vsphere)
    lines, done = [], []
    wanted = entries(config)
    try:
        done.append((CONFIG, write(host, CONFIG, json.dumps(config, indent=2) + "\n", 0o644)))
        lines.append(f"wrote {CONFIG}")
        for name, content in wanted.items():
            path = f"{ENTRIES}/{name}"
            done.append((path, write(host, path, content, 0o644)))
            lines.append(f"wrote {path}")
    except Exception:
        for path, backup in reversed(done):
            restore(host, path, backup)
        raise
    directory = host.path(ENTRIES)
    if directory.is_dir():
        for old in sorted(directory.glob(f"{PREFIX}*.desktop")):
            if old.name not in wanted and "X-Omarchy-Enterprise=vmware" in old.read_text(encoding="utf-8", errors="replace"):
                old.unlink()
                lines.append(f"removed {ENTRIES}/{old.name}")
        for backup in directory.glob(f"{PREFIX}*.desktop.bak-*"):
            backup.unlink()  # the menu would show the copies
    if not config["horizon"] and not config["vsphere"]:
        lines.append("no VMware servers: menu entries removed")
    return lines


INITDIR = "/etc/init.d"
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def install_vmrc(host, bundle, accept_eula, run=subprocess.run):
    """Installs VMware Remote Console from the administrator's .bundle (root, after the licence was accepted)."""
    if not accept_eula:
        raise ValueError("the VMware licence must be accepted (--accept-eula)")
    source = Path(bundle)
    if not BUNDLE.fullmatch(source.name):
        raise ValueError("expected the Linux file of VMware Remote Console: VMware-Remote-Console-<version>-<build>.x86_64.bundle")
    try:
        fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as error:
        raise ValueError(f"cannot open {source.name}: {error.strerror}") from error
    lines = []
    with tempfile.TemporaryDirectory(prefix="oe-vmrc-") as directory:  # a private copy: the user's file can't change under us
        copy = Path(directory) / source.name
        with os.fdopen(fd, "rb") as stream, open(copy, "xb") as out:
            if not stat_regular(stream.fileno()):
                raise ValueError(f"{source.name} is not a regular file")
            if os.fstat(stream.fileno()).st_mode & 0o022:
                raise ValueError(f"{source.name} can be changed by other users: move it into your own folder "
                                 "(for example: install -m 600 FILE ~/Downloads/) and try again")
            shutil.copyfileobj(stream, out, 1 << 20)
        digest = run(["sha256sum", str(copy)], capture_output=True, text=True).stdout.split()[:1]
        lines.append(f"{source.name} sha256 {digest[0] if digest else '?'}")
        # Arch has no /etc/init.d: the installer then asks where service scripts go and stops on the closed stdin
        # ("System service scripts directory", EOFError). An empty /etc/init.d is its answer; systemd ignores it.
        initdir = host.path(INITDIR)
        if not initdir.exists():
            initdir.mkdir(mode=0o755, parents=True)
            lines.append(f"created the empty {INITDIR} the VMware installer requires")
        result = run(["/bin/sh", str(copy), "--console", "--required", "--eulas-agreed"],
                     capture_output=True, text=True, timeout=900, stdin=subprocess.DEVNULL)
        output = ANSI.sub("\n", result.stdout + result.stderr).replace("\r", "\n")  # cursor moves split the lines
        tail = [line.strip() for line in output.splitlines() if line.strip() and "%" not in line][-5:]
        lines += [f"  {line}" for line in tail]
        if result.returncode != 0:
            detail = "; ".join(tail) if tail else "no output"
            raise RuntimeError(f"the VMware installer stopped (exit {result.returncode}): {detail}")
    lines.append("VMware Remote Console installed" if host.path(VMRC).exists()
                 else "the installer finished but /usr/bin/vmrc is missing: see the lines above")
    return lines


def stat_regular(fd):
    import stat as _stat
    return _stat.S_ISREG(os.fstat(fd).st_mode)


HORIZON_INSTALL = ["omarchy-launch-floating-terminal-with-presentation", f"omarchy-pkg-aur-add {HORIZON_PACKAGE}"]


def install_horizon(popen=subprocess.Popen):
    """Opens a terminal that installs Horizon from the AUR as the user (pacman asks for the password there)."""
    if not shutil.which("omarchy-pkg-aur-add"):
        raise RuntimeError("omarchy-pkg-aur-add is missing: install yay and omnissa-horizon-client by hand")
    popen(HORIZON_INSTALL, start_new_session=True, stdin=subprocess.DEVNULL,
          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
