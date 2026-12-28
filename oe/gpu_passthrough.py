# SPDX-License-Identifier: MIT
# Portions derived from omarchy-gpu-passthrough, omarchy-gpu-passthrough-utils, omarchy-gpu-passthrough-bind,
# omarchy-gpu-passthrough-setup and omarchy-looking-glass-install by Sławomir Andreasik (GitHub slawomir-andreasik),
# omacom/omarchy pull request #3454, MIT License, Copyright (c) Sławomir Andreasik and the Omarchy contributors
# (Copyright (c) David Heinemeier Hansson). See THIRD_PARTY_NOTICES.md.
"""EXPERIMENTAL GPU passthrough for the Windows VM: `omarchy-enterprise gpu`. Off unless set up explicitly.

The work is done by the scripts of Sławomir Andreasik (omacom/omarchy#3454), installed unchanged in their logic in
/usr/lib/omarchy-enterprise/gpu-passthrough (the changes are listed in gpu-passthrough/CHANGES.md). This module is
their entry point and adds what a managed workstation needs around them:

    gpu diagnose                    read-only: IOMMU, groups, GPUs, drivers, monitors, processes, verdict
    gpu info status|verify|detect|diagnose      the upstream reports
    gpu setup --experimental        warning (black screen, recovery from a text console), typed confirmation, a
                                    backup of every file the scripts may change, then the upstream wizard (which
                                    asks again before the bootloader and the initramfs); a failed wizard is undone
    gpu setup --uninstall           upstream uninstall, then every file back exactly as it was, groups included
    gpu mode [none|vm|host]         upstream binding, run as root after the password (no sudoers rule); vm and none
                                    refused while a monitor is connected, programs use the GPU or it is the only one
    gpu persistent [on|off]         upstream: GPU on vfio-pci from boot
    gpu status
    gpu looking-glass install|launch|status     optional; install shows the packages (AUR) and asks first

A PC with a single GPU is never changed: setup stops before the first file."""
from __future__ import annotations

import argparse
import grp
import json
import os
import pwd
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import windows_gpu

SCRIPTS = Path("/usr/lib/omarchy-enterprise/gpu-passthrough")
STATE_DIR = Path("/var/lib/omarchy-enterprise/gpu-passthrough")
UPSTREAM_CONF = Path("/etc/omarchy-gpu-passthrough.conf")
COMMAND = "/usr/bin/omarchy-enterprise"
LOOKING_GLASS_PACKAGES = ("looking-glass", "looking-glass-module-dkms")
BRIDGE_CLASSES = ("0x0604",)  # PCI bridges may share the GPU's IOMMU group
GROUPS = ("kvm", "video")      # the upstream setup and Looking Glass add the user to these

# Every system file the upstream scripts write (setup, binding service, Looking Glass), and the user's files.
SYSTEM_FILES = (
    "/etc/default/limine", "/etc/default/grub", "/etc/mkinitcpio.conf", "/etc/environment",
    "/etc/omarchy-gpu-passthrough.conf",
    "/etc/modprobe.d/vfio.conf", "/etc/modprobe.d/kvm.conf", "/etc/modprobe.d/blacklist-gpu-passthrough.conf",
    "/etc/modprobe.d/kvmfr.conf", "/etc/modules-load.d/kvmfr.conf",
    "/etc/systemd/system/omarchy-gpu-passthrough.service", "/etc/systemd/system/vfio-late-bind-gpu.service",
    "/etc/systemd/system/multi-user.target.wants/omarchy-gpu-passthrough.service",
    "/etc/systemd/system/multi-user.target.wants/vfio-late-bind-gpu.service",
    "/etc/tmpfiles.d/omarchy-gpu-passthrough.conf", "/etc/tmpfiles.d/omarchy-windows.conf",
    "/etc/udev/rules.d/90-vfio-pci-permissions.rules", "/etc/udev/rules.d/99-kvmfr.rules",
    "/etc/udev/rules.d/99-vfio-usb-override.rules",
    "/etc/sudoers.d/omarchy-gpu-passthrough", "/etc/sudoers.d/omarchy-looking-glass",
    # Omarchy 4.x: kernel parameter group (Limine, systemd-boot) and the initramfs drop-in
    "/etc/limine-entry-tool.d/gpu-passthrough.conf", "/etc/cmdline.d/gpu-passthrough.conf",
    "/etc/mkinitcpio.conf.d/zz-omarchy-gpu-passthrough.conf",
)
USER_FILES = (".config/hypr/hyprland.conf", ".config/uwsm/env", ".config/uwsm/env-hyprland",
              ".config/looking-glass/client.ini", ".local/share/applications/windows-looking-glass.desktop",
              ".local/share/applications/icons/windows.png")
BOOT_FILES = ("/etc/default/limine", "/etc/default/grub", "/etc/mkinitcpio.conf", "/etc/modprobe.d/vfio.conf",
              "/etc/modprobe.d/kvm.conf", "/etc/modprobe.d/blacklist-gpu-passthrough.conf",
              "/etc/modprobe.d/kvmfr.conf", "/etc/limine-entry-tool.d/gpu-passthrough.conf",
              "/etc/cmdline.d/gpu-passthrough.conf", "/etc/mkinitcpio.conf.d/zz-omarchy-gpu-passthrough.conf")
# copies the upstream scripts leave next to a file when they change or uninstall it
LEFTOVERS = re.compile(r"\.backup\.(uninstall\.)?[0-9-]+$")

WARNING = """\
EXPERIMENTAL: GPU passthrough gives a second graphics card of this PC to the Windows VM.

Risks:
  - the boot configuration changes (IOMMU kernel parameters, VFIO modules in the initramfs, a GPU driver rule);
  - on some hardware the screen stays BLACK at the first start after the change, or when the GPU leaves the host;
  - the GPU given to the VM can no longer be used by Omarchy until `omarchy-enterprise gpu mode host`;
  - not needed for office or administrative Windows apps: they keep working through RemoteApp without it.

Recovery from a black screen:
  1. press Ctrl+Alt+F2 (or F3) for a text console and sign in with an administrator account;
  2. run: omarchy-enterprise gpu setup --uninstall
  3. run: sudo reboot
If the PC does not start at all: in the boot menu choose an earlier snapshot (Limine), or edit the entry and remove
"intel_iommu=on", "amd_iommu=on", "iommu=pt" and "vfio-pci.ids=…", start, then run step 2.
Before any change a copy of every file is kept in /var/lib/omarchy-enterprise/gpu-passthrough."""


# ---------------------------------------------------------------- reading the hardware (read-only)

def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def drm_card(pci: str, sys_root=Path("/sys")) -> str:
    """cardN of a PCI GPU, '' when it has no DRM device (no driver, vfio-pci)."""
    drm = Path(sys_root) / "bus/pci/devices" / pci / "drm"
    try:
        cards = sorted(p.name for p in drm.iterdir() if re.fullmatch(r"card\d+", p.name))
    except OSError:
        return ""
    return cards[0] if cards else ""


def connected_monitors(pci: str, sys_root=Path("/sys")) -> list[str]:
    """Connectors of the GPU with a monitor plugged in (cardN-HDMI-A-1…)."""
    card = drm_card(pci, sys_root)
    if not card:
        return []
    found = []
    for status in sorted((Path(sys_root) / "bus/pci/devices" / pci / "drm" / card).glob(f"{card}-*/status")):
        if _read(status) == "connected":
            found.append(status.parent.name[len(card) + 1:])
    return found


def device_nodes(pci: str, sys_root=Path("/sys"), vendor: str = "") -> list[str]:
    nodes = []
    drm = Path(sys_root) / "bus/pci/devices" / pci / "drm"
    try:
        for entry in drm.iterdir():
            if re.fullmatch(r"(card|renderD)\d+", entry.name):
                nodes.append(f"/dev/dri/{entry.name}")
    except OSError:
        pass
    if vendor == "0x10de":
        nodes += ["/dev/nvidiactl", "/dev/nvidia-modeset", "/dev/nvidia-uvm"]
    return sorted(nodes)


def processes_using(nodes, proc_root=Path("/proc")) -> tuple[list[tuple[int, str]], bool]:
    """Processes with one of the device nodes open, and whether every process could be inspected (root)."""
    wanted = set(nodes)
    users, complete = [], True
    if not wanted:
        return users, complete
    try:
        pids = [p for p in Path(proc_root).iterdir() if p.name.isdigit()]
    except OSError:
        return users, False
    for pid in pids:
        try:
            fds = list((pid / "fd").iterdir())
        except PermissionError:
            complete = False
            continue
        except OSError:
            continue
        for fd in fds:
            try:
                target = os.readlink(fd)
            except OSError:
                continue
            if target in wanted:
                users.append((int(pid.name), _read(pid / "comm") or "?"))
                break
    return sorted(users), complete


def iommu_group_devices(pci: str, sys_root=Path("/sys")) -> list[str]:
    try:
        return sorted(p.name for p in (Path(sys_root) / "bus/pci/devices" / pci / "iommu_group" / "devices").iterdir())
    except OSError:
        return []


def group_conflicts(pci: str, sys_root=Path("/sys")) -> list[str]:
    """Devices in the GPU's IOMMU group that are neither one of its own functions nor a PCI bridge: they would go to
    the VM with it."""
    slot = pci.rsplit(".", 1)[0]
    others = []
    for dev in iommu_group_devices(pci, sys_root):
        if dev.rsplit(".", 1)[0] == slot:
            continue
        cls = _read(Path(sys_root) / "bus/pci/devices" / dev / "class").lower()
        if cls.startswith(BRIDGE_CLASSES):
            continue
        others.append(dev)
    return others


def cpu_info(proc_root=Path("/proc")) -> dict:
    text = _read(Path(proc_root) / "cpuinfo")
    flags = set()
    for line in text.splitlines():
        if line.startswith("flags"):
            flags.update(line.split(":", 1)[1].split())
            break
    vendor = "intel" if "GenuineIntel" in text else "amd" if "AuthenticAMD" in text else "unknown"
    return {"vendor": vendor, "virtualization": "vmx" in flags or "svm" in flags}


def bootloader(root=Path("/"), which=shutil.which, run=subprocess.run) -> str:
    """limine, grub, systemd-boot or unknown; on Omarchy 4.x, whose boot is managed by omarchy-boot-* (kernel
    parameters in their own group, Secure Boot signing), "omarchy-limine" or "omarchy-systemd-boot"."""
    root = Path(root)
    if root == Path("/") and which("omarchy-boot-backend") and which("omarchy-boot-cmdline") \
            and which("omarchy-boot-rebuild"):
        try:
            backend = run(["omarchy-boot-backend"], capture_output=True, text=True, timeout=15).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            backend = ""
        if backend in ("limine", "systemd-boot"):
            return "omarchy-" + backend
    if (root / "etc/default/limine").is_file():
        return "limine"
    if (root / "etc/default/grub").is_file():
        return "grub"
    if (root / "boot/loader/entries").is_dir():
        return "systemd-boot"
    return "unknown"


def diagnose(*, root=Path("/"), sys_root=None, proc_root=None) -> dict:
    """Everything `gpu diagnose` shows. Reads only: never writes a file, never loads a module."""
    root = Path(root)
    sys_root = Path(sys_root) if sys_root else root / "sys"
    proc_root = Path(proc_root) if proc_root else root / "proc"
    info = windows_gpu.detect(sys_root)
    cpu = cpu_info(proc_root)
    cmdline = _read(proc_root / "cmdline").split()
    gpus = []
    for gpu in info["gpus"]:
        nodes = device_nodes(gpu["pci"], sys_root, gpu["vendor"])
        users, complete = processes_using(nodes, proc_root)
        gpus.append(dict(gpu, card=drm_card(gpu["pci"], sys_root),
                         monitors=connected_monitors(gpu["pci"], sys_root),
                         processes=users, processes_complete=complete,
                         group_devices=iommu_group_devices(gpu["pci"], sys_root),
                         group_conflicts=group_conflicts(gpu["pci"], sys_root)))
    candidates = [g for g in gpus if not g["boot_vga"] and not g["monitors"] and not g["group_conflicts"]]
    if len(gpus) < 2:
        verdict = ("not possible: this PC has a single GPU, which Omarchy needs for its own screen. Nothing will be "
                   "changed; Windows apps keep working through RemoteApp.")
    elif not cpu["virtualization"]:
        verdict = "not possible: hardware virtualization (VT-x / AMD-V) is off in the firmware settings"
    elif any(p in ("iommu=off", "intel_iommu=off", "amd_iommu=off") for p in cmdline):
        verdict = ("not possible: the kernel command line turns the IOMMU off (iommu=off): someone chose it on "
                   "purpose; remove it by hand first if that is right")
    elif not candidates:
        verdict = ("not possible now: every GPU drives a monitor, is the boot display or shares its IOMMU group with "
                   "other devices (see above)")
    elif not info["iommu_enabled"]:
        verdict = (f"possible after setup: {candidates[0]['vendor_name']} {candidates[0]['pci']} (IOMMU is off: "
                   "`gpu setup --experimental` adds the kernel parameters; enable VT-d / AMD-Vi in the firmware too)")
    else:
        verdict = f"possible: {candidates[0]['vendor_name']} {candidates[0]['pci']}"
    return {
        "cpu": cpu,
        "iommu_enabled": info["iommu_enabled"],
        "iommu_groups": info["iommu_groups"],
        "iommu_cmdline": [p for p in cmdline if p.split("=")[0] in ("intel_iommu", "amd_iommu", "iommu")],
        "bootloader": bootloader(root),
        "gpus": gpus,
        "candidates": [g["pci"] for g in candidates],
        "verdict": verdict,
        "setup": load_state(root),
    }


def diagnose_lines(report: dict) -> list[str]:
    cpu = report["cpu"]
    lines = [f"CPU: {cpu['vendor']}, virtualization {'on' if cpu['virtualization'] else 'OFF (firmware settings)'}",
             f"IOMMU: {'on' if report['iommu_enabled'] else 'off'} ({report['iommu_groups']} groups); kernel parameters: "
             + (" ".join(report["iommu_cmdline"]) or "none"),
             f"Bootloader: {report['bootloader']}"]
    if not report["gpus"]:
        lines.append("GPUs: none found")
    for gpu in report["gpus"]:
        lines.append(f"GPU {gpu['pci']}: {gpu['vendor_name']} {gpu['device']}, driver {gpu['driver'] or 'none'}"
                     + (", boot display" if gpu["boot_vga"] else "")
                     + (f", IOMMU group {gpu['iommu_group']}" if gpu["iommu_group"] else ""))
        lines.append("  monitors: " + (", ".join(gpu["monitors"]) or "none connected"))
        procs = ", ".join(f"{name} ({pid})" for pid, name in gpu["processes"][:8])
        lines.append("  used by: " + (procs or "no process") + ("" if gpu["processes_complete"]
                                                                  else " (run as root to see every process)"))
        if gpu["group_conflicts"]:
            lines.append("  shares its IOMMU group with: " + ", ".join(gpu["group_conflicts"]))
    setup = report.get("setup") or {}
    lines.append("Setup: " + (f"done ({setup.get('pci')}, mode {setup.get('mode', 'host')})" if setup else "not done"))
    lines.append("Verdict: " + report["verdict"])
    return lines


# ---------------------------------------------------------------- safety before a GPU leaves the host

def leave_host_problems(pci: str, *, sys_root=Path("/sys"), proc_root=Path("/proc")) -> list[str]:
    """Why the GPU may not leave the host now (empty list: it may)."""
    info = windows_gpu.detect(sys_root)
    gpus = [g for g in info["gpus"] if g["pci"].lower() == pci.lower()]
    if not gpus:
        return [f"{pci} is not a GPU of this PC"]
    gpu = gpus[0]
    problems = []
    if len(info["gpus"]) < 2:
        problems.append("this is the only GPU of the PC: Omarchy needs it for its own screen")
    if gpu["boot_vga"]:
        problems.append("it is the boot display (move the monitor to the other GPU and set it as primary in the firmware)")
    problems += host_use_problems(pci, sys_root=sys_root, proc_root=proc_root, vendor=gpu["vendor"])
    conflicts = group_conflicts(pci, sys_root)
    if conflicts:
        problems.append("its IOMMU group also holds " + ", ".join(conflicts) + ", which would leave the host too")
    return problems


def host_use_problems(pci: str, *, sys_root=Path("/sys"), proc_root=Path("/proc"), vendor: str = "") -> list[str]:
    """Monitors connected to the GPU and programs that have it open (empty list: neither)."""
    problems = []
    monitors = connected_monitors(pci, sys_root)
    if monitors:
        problems.append("a monitor is connected to it (" + ", ".join(monitors) + "): the screen would go black. "
                        "Move the cable to the other GPU first")
    users, complete = processes_using(device_nodes(pci, sys_root, vendor), proc_root)
    if users:
        problems.append("programs are using it: " + ", ".join(f"{name} ({pid})" for pid, name in users[:8])
                        + ". Close them (or sign out and run the command from a text console, Ctrl+Alt+F2)")
    elif not complete:
        problems.append("could not check which programs use it (run as root)")
    return problems


def configured_gpu(conf=UPSTREAM_CONF) -> str:
    """PCI address chosen in the upstream setup ('' when not set up)."""
    try:
        text = Path(conf).read_text(encoding="utf-8")
    except OSError:
        return ""
    match = re.search(r'^GPU_PCI_ADDR="?([0-9A-Fa-f:.]+)"?\s*$', text, re.M)
    if not match:
        return ""
    pci = match.group(1)
    return pci if windows_gpu.PCI_ADDR.fullmatch(pci) else ("0000:" + pci if windows_gpu.PCI_ADDR.fullmatch("0000:" + pci) else "")


# ---------------------------------------------------------------- backup of everything the scripts may change

def _state_path(root=Path("/")) -> Path:
    return Path(root) / STATE_DIR.relative_to("/") / "state.json"


def load_state(root=Path("/")) -> dict:
    try:
        data = json.loads(_state_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_state(root, data: dict) -> None:
    path = _state_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    tmp = path.with_name("state.json.tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def _home(user: str) -> Path:
    return Path(pwd.getpwnam(user).pw_dir)


def tracked_files(user: str | None, *, root=Path("/"), home=None) -> list[str]:
    """Absolute paths (inside root) of every file the upstream scripts may write."""
    paths = list(SYSTEM_FILES)
    if user:
        base = Path(home) if home else _home(user)
        paths += [str(base / rel) for rel in USER_FILES]
    return paths


def _member(user: str, group: str) -> bool | None:
    try:
        entry = grp.getgrnam(group)
    except KeyError:
        return None
    try:
        primary = pwd.getpwnam(user).pw_gid == entry.gr_gid
    except KeyError:
        primary = False
    return primary or user in entry.gr_mem


def snapshot(user: str | None, *, root=Path("/"), home=None, now=None, member=_member) -> dict:
    """Copies every tracked file (or records that it is absent) and the user's group memberships. Keeps the first
    snapshot: a second setup or a Looking Glass install after the setup must not replace the original state."""
    root = Path(root)
    state = load_state(root)
    if state.get("files"):
        return state
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
    backup = STATE_DIR / f"backup-{stamp}"
    store = root / backup.relative_to("/")
    store.mkdir(parents=True, exist_ok=True)
    os.chmod(root / STATE_DIR.relative_to("/"), 0o700)
    files = []
    for number, path in enumerate(tracked_files(user, root=root, home=home)):
        target = root / path.lstrip("/")
        entry = {"path": path}
        if target.is_symlink():
            entry["link"] = os.readlink(target)
        elif target.is_file():
            copy = store / f"{number:02d}-{target.name}"
            shutil.copy2(target, copy)
            info = target.stat()
            entry.update(copy=str(backup / copy.name), mode=info.st_mode & 0o7777, uid=info.st_uid, gid=info.st_gid)
        else:
            entry["absent"] = True
        files.append(entry)
    groups = {}
    if user:
        for group in GROUPS:
            groups[group] = member(user, group)
    state = {"version": 1, "user": user, "backup": str(backup), "files": files, "groups": groups,
             "created": int(now if now is not None else time.time())}
    _save_state(root, state)
    return state


def _same(entry: dict, root: Path) -> bool:
    target = root / entry["path"].lstrip("/")
    if "link" in entry:
        return target.is_symlink() and os.readlink(target) == entry["link"]
    if entry.get("absent"):
        return not target.exists() and not target.is_symlink()
    if target.is_symlink() or not target.is_file():
        return False
    return target.read_bytes() == (root / entry["copy"].lstrip("/")).read_bytes()


def changed_files(root=Path("/")) -> list[str]:
    root = Path(root)
    return [e["path"] for e in load_state(root).get("files", []) if not _same(e, root)]


def regenerate_commands(root=Path("/"), which=shutil.which) -> list[list[str]]:
    loader = bootloader(root, which)
    if loader.startswith("omarchy-") and which("omarchy-boot-rebuild"):
        return [["omarchy-boot-rebuild"]]   # Omarchy 4.x: initramfs, boot entries and Secure Boot signatures
    if loader == "limine" and which("limine-mkinitcpio"):
        return [["limine-mkinitcpio"]]
    commands = [["mkinitcpio", "-P"]]
    if loader == "grub":
        commands.append(["grub-mkconfig", "-o", "/boot/grub/grub.cfg"])
    return commands


def restore(*, root=Path("/"), run=subprocess.run, which=shutil.which, member=_member) -> list[str]:
    """Every tracked file back as it was before the first change, the user out of the groups the scripts added,
    the copies the scripts left (*.backup.*) removed, then initramfs/bootloader regenerated if a boot file
    changed. The snapshot stays in its folder."""
    root = Path(root)
    state = load_state(root)
    if not state.get("files"):
        return ["GPU passthrough was not set up: nothing to restore"]
    messages, boot_changed = [], False
    for entry in state["files"]:
        if _same(entry, root):
            continue
        target = root / entry["path"].lstrip("/")
        boot_changed |= entry["path"] in BOOT_FILES
        if target.is_symlink() or (target.exists() and not target.is_dir()):
            target.unlink()
        if "link" in entry:
            target.parent.mkdir(parents=True, exist_ok=True)
            os.symlink(entry["link"], target)
        elif not entry.get("absent"):
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(root / entry["copy"].lstrip("/"), target)
            os.chmod(target, entry["mode"])
            try:
                os.chown(target, entry["uid"], entry["gid"])
            except PermissionError:
                pass
        messages.append(f"restored {entry['path']}" if not entry.get("absent") else f"removed {entry['path']}")
    created = state.get("created", 0)
    for entry in state["files"]:
        folder = (root / entry["path"].lstrip("/")).parent
        name = Path(entry["path"]).name
        try:
            extra = [p for p in folder.iterdir() if p.name.startswith(name) and LEFTOVERS.search(p.name)]
        except OSError:
            continue
        for leftover in extra:
            if leftover.is_file() and leftover.stat().st_mtime >= created:
                leftover.unlink()
                messages.append(f"removed {'/' + str(leftover.relative_to(root))}")
    user = state.get("user")
    for group, before in (state.get("groups") or {}).items():
        if before is False and user and member(user, group):
            run(["gpasswd", "-d", user, group], capture_output=True, text=True, timeout=30)
            messages.append(f"{user} removed from the {group} group")
    if root == Path("/"):
        for command in (["systemctl", "daemon-reload"], ["udevadm", "control", "--reload-rules"]):
            run(command, capture_output=True, text=True, timeout=60)
    if boot_changed:
        for command in regenerate_commands(root, which):
            done = run(command, capture_output=True, text=True, timeout=900)
            if done.returncode != 0:
                raise RuntimeError(f"files restored, but {shlex.join(command)} failed: "
                                   f"{(done.stderr or done.stdout).strip()[-400:]}. Run it again before restarting.")
            messages.append(f"ran {shlex.join(command)}")
    _state_path(root).unlink()
    messages.append(f"copy of the original files kept in {state['backup']}"
                    + ("; restart the PC" if boot_changed else ""))
    return messages


def settle(*, root=Path("/")) -> str:
    """After a wizard that ended without changing anything (declined): forget the snapshot."""
    if load_state(root).get("files") and not changed_files(root):
        _state_path(root).unlink()
        return "nothing was changed"
    return "changes recorded; undo with: omarchy-enterprise gpu setup --uninstall"


# ---------------------------------------------------------------- running the upstream scripts

def script(name: str) -> str:
    return str(Path(os.environ.get("OE_GPU_SCRIPTS", SCRIPTS)) / name)


def _vm_conf() -> dict:
    from . import vm_idle
    return vm_idle.read_conf()


def _sudo(*args) -> int:
    """This command as root: sudo asks for the password (no sudoers rule is ever added)."""
    return subprocess.call(["sudo", "--", COMMAND, "gpu", *args])


def _user() -> str:
    return os.environ.get("SUDO_USER") if os.geteuid() == 0 else pwd.getpwuid(os.getuid()).pw_name


def _confirm(question: str, yes: bool, word: str = "YES") -> bool:
    if yes:
        return True
    if not sys.stdin.isatty():
        print("omarchy-enterprise gpu: confirmation needed: run it in a terminal", file=sys.stderr)
        return False
    try:
        return input(f"{question} Type {word} to continue: ").strip() == word
    except EOFError:
        return False


def _as_root() -> int | None:
    if os.geteuid() == 0:
        return None
    if sys.stdin.isatty() and shutil.which("sudo"):
        os.execvp("sudo", ["sudo", "--", COMMAND, *sys.argv[1:]])
    print("omarchy-enterprise gpu: administrator rights are needed: run it in a terminal", file=sys.stderr)
    return 1


def setup(yes: bool = False) -> int:
    if os.geteuid() == 0:
        print("omarchy-enterprise gpu: run the setup as your own user (not with sudo): it asks for the password "
              "when needed and configures your session", file=sys.stderr)
        return 1
    report = diagnose()
    print("\n".join(diagnose_lines(report)) + "\n")
    if len(report["gpus"]) < 2:
        print("GPU passthrough is not possible on this PC: it has a single GPU. Nothing was changed.")
        return 1
    if report.get("verdict", "").startswith("not possible: the kernel command line"):
        print("GPU passthrough is not possible: the IOMMU is turned off on purpose (iommu=off). Nothing was changed.")
        return 1
    print(WARNING + "\n")
    if not _confirm("Set up the experimental GPU passthrough?", yes):
        print("nothing changed")
        return 1
    user = _user()
    if _sudo("backup", "--user", user) != 0:
        print("omarchy-enterprise gpu: the backup could not be made: nothing was changed", file=sys.stderr)
        return 1
    code = subprocess.call([script("omarchy-gpu-passthrough-setup")])
    if code != 0:
        print(f"\nThe setup stopped (exit {code}): putting every file back as it was…")
        _sudo("restore")
        return code
    _sudo("settle")
    return 0


def uninstall(yes: bool = False) -> int:
    if not _confirm("Remove the GPU passthrough setup and put every file back as it was?", yes):
        print("nothing changed")
        return 1
    from . import gpu_vm
    if os.geteuid() != 0 and gpu_vm.in_use():
        # The VM's container was made with the GPU: without this the Windows VM would no longer start.
        print("The GPU is in the Windows VM: taking it out first…")
        if gpu_vm.stop_using_in_vm(yes) != 0:
            print("omarchy-enterprise gpu: the GPU could not be taken out of the Windows VM: setup not removed",
                  file=sys.stderr)
            return 1
    if os.geteuid() != 0 and Path(script("omarchy-gpu-passthrough-setup")).exists() and UPSTREAM_CONF.exists():
        # upstream uninstall first: it gives the GPU back and stops its services; then the exact restore
        subprocess.call([script("omarchy-gpu-passthrough-setup"), "--uninstall"])
    if os.geteuid() != 0:
        return _sudo("restore")
    print("\n".join(restore()))
    return 0


def mode(target: str | None) -> int:
    bind = [script("omarchy-gpu-passthrough-bind"), "mode"] + ([target] if target else [])
    if target in ("vm", "none"):
        pci = configured_gpu()
        if pci:
            problems = leave_host_problems(pci)
            if problems:
                print(f"omarchy-enterprise gpu: {pci} stays on the host: " + "; ".join(problems), file=sys.stderr)
                return 1
    return subprocess.call(bind)


def looking_glass(action: str) -> int:
    if action == "status":
        for package in LOOKING_GLASS_PACKAGES:
            present = subprocess.run(["pacman", "-Q", package], capture_output=True).returncode == 0
            print(f"{package}: {'installed' if present else 'not installed'}")
        return 0
    if action == "install":
        if os.geteuid() == 0:
            print("omarchy-enterprise gpu: install Looking Glass as your own user (AUR packages are built without "
                  "root)", file=sys.stderr)
            return 1
        print("Looking Glass is optional: it shows the whole Windows desktop while the GPU is given to the VM. "
              "Windows apps do not need it (they keep using RemoteApp).")
        if _sudo("backup", "--user", _user()) != 0:
            return 1
        code = subprocess.call([script("omarchy-looking-glass-install")])
        _sudo("settle")
        return code
    from . import gpu_vm
    conf = _vm_conf()
    env = dict(os.environ, OE_WINDOWS_CONTAINER=conf.get("CONTAINER") or "windows")
    if conf.get("COMPOSE_FILE"):
        env["OE_WINDOWS_COMPOSE"] = conf["COMPOSE_FILE"]
    if gpu_vm.in_use():
        env["OE_WINDOWS_COMPOSE"] = str(gpu_vm.OVERRIDE)   # the compose file with the Looking Glass device
    return subprocess.call([script("omarchy-looking-glass-launch")], env=env)


# ---------------------------------------------------------------- Control Center

TERMINAL = "omarchy-launch-floating-terminal-with-presentation"
PANEL_ACTIONS = {
    "setup": ["setup", "--experimental"],
    "uninstall": ["setup", "--uninstall"],
    "vm": ["mode", "vm"],
    "host": ["mode", "host"],
    "none": ["mode", "none"],
    "looking-glass": ["looking-glass", "install"],
    "use-in-vm": ["use-in-vm"],
    "stop-using-in-vm": ["stop-using-in-vm"],
}


def open_terminal(action: str, popen=subprocess.Popen, which=shutil.which) -> list[str]:
    """The Control Center runs every change in a terminal: the warnings, the confirmations of the upstream wizard
    and the password prompt of sudo stay visible, as on the command line."""
    if action not in PANEL_ACTIONS:
        raise ValueError(f"unknown action {action!r}")
    if not which(TERMINAL):
        raise RuntimeError(f"{TERMINAL} is missing: run `omarchy-enterprise gpu {' '.join(PANEL_ACTIONS[action])}` "
                           "in a terminal")
    argv = [TERMINAL, shlex.join([COMMAND, "gpu", *PANEL_ACTIONS[action]])]
    popen(argv, start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
          stderr=subprocess.DEVNULL)
    return argv


def panel_state(report: dict | None = None) -> dict:
    """What the Control Center shows and which buttons it enables."""
    report = report if report is not None else diagnose()
    two = len(report.get("gpus", [])) >= 2
    done = bool(report.get("setup", {}).get("files")) or bool(configured_gpu())
    from . import gpu_vm
    in_vm = gpu_vm.in_use()
    return {
        "in_vm": in_vm,
        "can_use_in_vm": two and done,
        "verdict": report.get("verdict", ""),
        "gpus": ", ".join(f"{g.get('vendor_name', '?')} {g.get('pci', '')}" for g in report.get("gpus", [])),
        "setup_done": done,
        "can_setup": two and not done,
        "can_change": two and done,
    }


# ---------------------------------------------------------------- command line

def add_arguments(commands) -> None:
    gpu = commands.add_parser("gpu", help="EXPERIMENTAL GPU passthrough for the Windows VM (off unless set up)")
    actions = gpu.add_subparsers(dest="gpu_command", required=True)
    actions.add_parser("diagnose", help="read-only: IOMMU, groups, drivers, monitors, compatibility")
    info = actions.add_parser("info", help="upstream reports: status, verify, detect, diagnose")
    info.add_argument("info_args", nargs=argparse.REMAINDER)
    actions.add_parser("status", help="setup and mode")
    setup_p = actions.add_parser("setup", help="experimental setup (--experimental) or its removal (--uninstall)")
    which = setup_p.add_mutually_exclusive_group()
    which.add_argument("--experimental", action="store_true", help="set up, after a warning and a confirmation")
    which.add_argument("--uninstall", action="store_true", help="put every file back as it was")
    setup_p.add_argument("--yes", action="store_true", help=argparse.SUPPRESS)
    mode_p = actions.add_parser("mode", help="none, vm (vfio-pci) or host; without a value: the current mode")
    mode_p.add_argument("mode", nargs="?", choices=("none", "vm", "host"))
    persistent = actions.add_parser("persistent", help="upstream: GPU on vfio-pci from boot (on/off)")
    persistent.add_argument("value", nargs="?", choices=("on", "off"))
    lg = actions.add_parser("looking-glass", help="optional: the Windows desktop on the GPU of the VM")
    lg.add_argument("action", choices=("status", "install", "launch"))
    use = actions.add_parser("use-in-vm", help="one step: GPU to the Windows VM, VM with Looking Glass, then starts "
                                               "the VM and Looking Glass (after the setup)")
    use.add_argument("--yes", action="store_true", help=argparse.SUPPRESS)
    back = actions.add_parser("stop-using-in-vm", help="undo use-in-vm: VM without the GPU, GPU back to the host")
    back.add_argument("--yes", action="store_true", help=argparse.SUPPRESS)
    for hidden in ("backup", "restore", "settle", "vm-apply", "vm-remove"):
        h = actions.add_parser(hidden)
        if hidden == "backup":
            h.add_argument("--user", required=True)


def main(args) -> int:
    try:
        command = args.gpu_command
        if command == "diagnose":
            print("\n".join(diagnose_lines(diagnose())))
            return 0
        if command == "info":
            return subprocess.call([script("omarchy-gpu-passthrough-info"), *(args.info_args or ["status"])])
        if command == "status":
            state = load_state()
            print(f"setup={'done' if state.get('files') else 'not done'}")
            pci = configured_gpu()
            if pci:
                print(f"pci={pci}")
            if state.get("files"):
                print(f"backup={state['backup']}")
            return 0
        if command == "setup":
            if args.uninstall:
                return uninstall(args.yes)
            if not args.experimental:
                print("omarchy-enterprise gpu setup: GPU passthrough is experimental: run "
                      "`omarchy-enterprise gpu setup --experimental` (read the warning first), or "
                      "`omarchy-enterprise gpu diagnose` to check this PC without changing anything", file=sys.stderr)
                return 2
            return setup(args.yes)
        if command == "looking-glass":
            return looking_glass(args.action)
        if command == "use-in-vm":
            from . import gpu_vm
            return gpu_vm.use_in_vm(args.yes)
        if command == "stop-using-in-vm":
            from . import gpu_vm
            return gpu_vm.stop_using_in_vm(args.yes)
        if command in ("mode", "persistent") and (args.mode if command == "mode" else args.value) is None:
            target = [script("omarchy-gpu-passthrough-bind"), command]
            return subprocess.call(target)
        denied = _as_root()
        if denied is not None:
            return denied
        if command == "mode":
            return mode(args.mode)
        if command == "persistent":
            return subprocess.call([script("omarchy-gpu-passthrough-bind"), "persistent", args.value])
        if command == "backup":
            try:
                pwd.getpwnam(args.user)
            except KeyError:
                raise ValueError(f"unknown user {args.user!r}")
            state = snapshot(args.user)
            print(f"backup: {state['backup']}")
            return 0
        if command == "restore":
            print("\n".join(restore()))
            return 0
        if command == "settle":
            print(settle())
            return 0
        if command in ("vm-apply", "vm-remove"):
            from . import gpu_vm
            print("\n".join(gpu_vm.apply() if command == "vm-apply" else gpu_vm.remove()))
            return 0
        return 2
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as error:
        print(f"omarchy-enterprise gpu: {error}", file=sys.stderr)
        return 1
