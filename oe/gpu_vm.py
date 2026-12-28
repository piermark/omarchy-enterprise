# SPDX-License-Identifier: MIT
"""One button: "Use the GPU in the VM" (and back).

After the experimental GPU passthrough setup (`omarchy-enterprise gpu setup --experimental`, restart), this gives
the set-up GPU to the Windows VM and shows the whole Windows desktop with Looking Glass:

1. checks: setup done, Looking Glass installed (offers to install it), the Windows VM made with docker compose;
2. shuts the Windows VM down (after a confirmation), moves the GPU to vfio-pci (`gpu mode vm`, with its checks),
   adds a compose file of its own to the VM (GPU, its audio function, Looking Glass shared memory, SPICE for
   keyboard, mouse, sound and clipboard) and makes the container again with it; the Windows disk is not touched:
   the change is refused unless the compose files give the container exactly the folders it has now; the automatic
   suspension of the VM is turned off (docker pause does not work with a passed-through GPU);
3. starts the VM and Looking Glass.

`gpu stop-using-in-vm` undoes it: container made again from the VM's own compose files, suspension as before, GPU
back to the host. Windows apps (RemoteApp) work in both cases; with the GPU they draw on it.

The steps that need root run as hidden subcommands (`gpu vm-apply`, `gpu vm-remove`) through sudo, which asks for
the password: no sudoers rule is added."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

OVERRIDE = Path("/etc/omarchy-enterprise/windows-gpu-compose.yml")
STATE = Path("/var/lib/omarchy-enterprise/gpu-vm.json")
KVMFR_CONF = Path("/etc/modprobe.d/kvmfr.conf")
KVMFR_DEV = Path("/dev/kvmfr0")
SPICE_DIR = "/var/run/omarchy-windows"     # created by the Looking Glass install (tmpfiles, root:kvm 0770)
START_UNIT = "omarchy-enterprise-windows-start.service"
STOP_UNIT = "omarchy-enterprise-windows-stop.service"
PCI = re.compile(r"^[0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7]$")
# Container paths that only this file adds (left out when the folders of the old and new container are compared)
OWN_TARGETS = {"/tmp/spice"}


# ---------------------------------------------------------------- pure parts (tested without Docker)

def kvmfr_size(text: str) -> int:
    """Looking Glass shared memory size in MB, from /etc/modprobe.d/kvmfr.conf (written by its install)."""
    match = re.search(r"^\s*options\s+kvmfr\s+.*\bstatic_size_mb=(\d+)", text, re.M)
    if not match or not 8 <= int(match.group(1)) <= 1024:
        raise RuntimeError("Looking Glass is not configured (no static_size_mb in /etc/modprobe.d/kvmfr.conf): "
                           "run `omarchy-enterprise gpu looking-glass install`")
    return int(match.group(1))


def compose_origin(inspect: dict) -> dict:
    """Project, compose files, folder and service of a container made by docker compose (from its labels)."""
    labels = (inspect.get("Config") or {}).get("Labels") or {}
    project = labels.get("com.docker.compose.project", "")
    files = [f for f in labels.get("com.docker.compose.project.config_files", "").split(",") if f]
    workdir = labels.get("com.docker.compose.project.working_dir", "")
    service = labels.get("com.docker.compose.service", "")
    files = [f for f in files if f != str(OVERRIDE)]
    if not (project and files and workdir and service):
        raise RuntimeError("the Windows VM container was not made with docker compose: the GPU cannot be added to it "
                           "safely (see the GPU passthrough guide to add it by hand)")
    for f in files:
        if not f.startswith("/") or not Path(f).is_file():
            raise RuntimeError(f"compose file of the Windows VM not found: {f}")
    return {"project": project, "files": files, "workdir": workdir, "service": service}


def container_folders(inspect: dict) -> dict:
    """{container path: host folder or volume name} of a container."""
    out = {}
    for m in inspect.get("Mounts") or []:
        target = m.get("Destination", "")
        if not target or target in OWN_TARGETS:
            continue
        if m.get("Type") == "volume" and re.fullmatch(r"[0-9a-f]{64}", m.get("Name") or ""):
            continue   # anonymous volume of the image: docker compose keeps it when it makes the container again
        out[target] = m.get("Source", "") if m.get("Type") == "bind" else "volume:" + (m.get("Name") or "")
    return out


def config_folders(service: dict, project: str) -> dict:
    """The same, as the compose files describe the service (docker compose config --format json)."""
    out = {}
    for v in service.get("volumes") or []:
        target = v.get("target", "")
        if not target or target in OWN_TARGETS:
            continue
        if v.get("type") == "bind":
            out[target] = v.get("source", "")
        elif v.get("type") == "volume":
            source = v.get("source", "")
            out[target] = "volume:" + (f"{project}_{source}" if source and "/" not in source else source)
    return out


def folder_problems(before: dict, after: dict) -> list[str]:
    """Differences between two {container path: source} maps (a different disk = a new Windows installation)."""
    problems = []
    for target in sorted(set(before) | set(after)):
        if before.get(target) != after.get(target):
            problems.append(f"{target}: {before.get(target, 'none')} -> {after.get(target, 'none')}")
    return problems


def audio_function(gpu: str, sys_root=Path("/sys")) -> str:
    """The HDMI/DisplayPort audio function of the same card (function .1, class 0x0403), or ""."""
    candidate = gpu[:-1] + "1"
    dev = Path(sys_root) / "bus/pci/devices" / candidate
    try:
        if (dev / "class").read_text().strip().startswith("0x0403"):
            return candidate
    except OSError:
        pass
    return ""


def iommu_group(pci: str, sys_root=Path("/sys")) -> str:
    try:
        group = os.path.basename(os.readlink(Path(sys_root) / "bus/pci/devices" / pci / "iommu_group"))
    except OSError:
        group = ""
    if not group.isdigit():
        raise RuntimeError(f"{pci} has no IOMMU group (is the IOMMU on? restart after the setup)")
    return group


def override(service: str, base_arguments: str, gpu: str, gpu_group: str, audio: str, audio_group: str,
             ivshmem_mb: int) -> dict:
    """The compose file added to the VM. QEMU options as in omacom/omarchy#3454 (Looking Glass with passthrough)."""
    for pci in filter(None, (gpu, audio)):
        if not PCI.match(pci):
            raise ValueError(f"invalid PCI address {pci!r}")
    args = [base_arguments.strip()] if base_arguments.strip() else []
    args += [
        "-device ivshmem-plain,id=shmem0,memdev=looking-glass",
        f"-object memory-backend-file,id=looking-glass,mem-path=/dev/kvmfr0,size={ivshmem_mb}M,share=yes",
        "-device pcie-root-port,id=oe-gpu-rp,chassis=1,slot=1",
        f"-device vfio-pci,host={gpu},bus=oe-gpu-rp,addr=0x0.0" + (",multifunction=on" if audio else ""),
    ]
    if audio:
        args.append(f"-device vfio-pci,host={audio},bus=oe-gpu-rp,addr=0x0.1")
    args += [
        "-audiodev spice,id=spice", "-device intel-hda", "-device hda-duplex,audiodev=spice",
        "-spice unix=on,addr=/tmp/spice/spice.sock,disable-ticketing=on,agent-mouse=off",
        "-device virtio-serial-pci", "-device virtserialport,chardev=spicechannel0,name=com.redhat.spice.0",
        "-chardev spicevmc,id=spicechannel0,name=vdagent", "-device virtio-mouse-pci", "-device virtio-keyboard-pci",
    ]
    devices = ["/dev/kvmfr0:/dev/kvmfr0", "/dev/vfio/vfio:/dev/vfio/vfio", f"/dev/vfio/{gpu_group}:/dev/vfio/{gpu_group}"]
    if audio and audio_group != gpu_group:
        devices.append(f"/dev/vfio/{audio_group}:/dev/vfio/{audio_group}")
    return {"services": {service: {
        "environment": {"ARGUMENTS": " ".join(args)},
        "devices": devices,
        "volumes": [f"{SPICE_DIR}:/tmp/spice"],
        "ulimits": {"memlock": {"soft": -1, "hard": -1}},
    }}}


# ---------------------------------------------------------------- root steps (sudo omarchy-enterprise gpu vm-…)

class Docker:
    def __init__(self, run=subprocess.run):
        self.run = run

    def inspect(self, name: str) -> dict:
        r = self.run(["docker", "inspect", name], capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            raise RuntimeError(f"Windows VM container {name!r} not found")
        return json.loads(r.stdout)[0]

    def compose(self, origin: dict, extra: list[str], *args, timeout=600):
        files = [x for f in origin["files"] + extra for x in ("-f", f)]
        return self.run(["docker-compose", "-p", origin["project"], "--project-directory", origin["workdir"], *files,
                         *args], capture_output=True, text=True, timeout=timeout)

    def config(self, origin: dict, extra: list[str]) -> dict:
        r = self.compose(origin, extra, "config", "--format", "json", timeout=60)
        if r.returncode != 0:
            raise RuntimeError("docker compose cannot read the VM's compose files: " + (r.stderr or r.stdout).strip()[-300:])
        return json.loads(r.stdout)["services"][origin["service"]]

    def recreate(self, origin: dict, extra: list[str]) -> None:
        r = self.compose(origin, extra, "up", "--no-start", "--force-recreate", origin["service"])
        if r.returncode != 0:
            raise RuntimeError("docker compose could not make the container: " + (r.stderr or r.stdout).strip()[-300:])


def _conf():
    from . import vm_idle
    return vm_idle.read_conf()


def _update_conf(updates: dict) -> None:
    from . import windows_apps, windows_gpu
    windows_gpu._update_conf(Path(windows_apps.VM_CONF), updates)


def _container() -> str:
    return _conf().get("CONTAINER") or "windows"


def _check(docker: Docker, name: str, origin: dict, extra: list[str]) -> dict:
    """Nothing is changed unless the compose files (+ extra) give the container exactly the folders it has."""
    old = docker.inspect(name)
    if (old.get("State") or {}).get("Running"):
        raise RuntimeError("the Windows VM is running: shut it down first")
    before = container_folders(old)
    planned = config_folders(docker.config(origin, extra), origin["project"])
    problems = folder_problems(before, planned)
    if problems:
        raise RuntimeError("the VM's compose files would give Windows other folders than it has now, nothing was "
                           "changed (" + "; ".join(problems) + ")")
    return before


def _make_again(docker: Docker, name: str, origin: dict, extra: list[str], before: dict) -> None:
    docker.recreate(origin, extra)
    problems = folder_problems(before, container_folders(docker.inspect(name)))
    if problems:
        raise RuntimeError("the new container has other folders: it is not started (" + "; ".join(problems) + ")")


def apply(*, docker=None, sys_root=Path("/sys"), run=subprocess.run) -> list[str]:
    from . import gpu_passthrough
    docker = docker or Docker()
    gpu = gpu_passthrough.configured_gpu()
    if not gpu or not PCI.match(gpu):
        raise RuntimeError("no GPU is set up for the VM: run the GPU passthrough setup first")
    try:
        driver = os.path.basename(os.readlink(Path(sys_root) / "bus/pci/devices" / gpu / "driver"))
    except OSError:
        driver = ""
    if driver != "vfio-pci":
        raise RuntimeError(f"{gpu} is not on vfio-pci yet (omarchy-enterprise gpu mode vm)")
    size = kvmfr_size(KVMFR_CONF.read_text() if KVMFR_CONF.exists() else "")
    run(["modprobe", "kvmfr"], capture_output=True, timeout=30)
    if not KVMFR_DEV.exists():
        raise RuntimeError("/dev/kvmfr0 is missing: the Looking Glass module did not load (Secure Boot? see "
                           "`omarchy-enterprise gpu looking-glass launch` for a diagnosis)")
    Path(SPICE_DIR).mkdir(mode=0o770, parents=True, exist_ok=True)
    name = _container()
    origin = compose_origin(docker.inspect(name))
    base = (docker.config(origin, []).get("environment") or {}).get("ARGUMENTS") or ""
    audio = audio_function(gpu, sys_root)
    doc = override(origin["service"], base, gpu, iommu_group(gpu, sys_root), audio,
                   iommu_group(audio, sys_root) if audio else "", size)
    OVERRIDE.parent.mkdir(parents=True, exist_ok=True)
    tmp = OVERRIDE.with_suffix(".tmp")
    tmp.write_text("# Omarchy Enterprise: GPU and Looking Glass for the Windows VM (gpu use-in-vm). JSON is YAML.\n"
                   + json.dumps(doc, indent=2) + "\n")
    tmp.chmod(0o644)
    tmp.replace(OVERRIDE)
    conf = _conf()
    previous = json.loads(STATE.read_text()) if STATE.exists() else {}
    state = {"container": name, "origin": origin, "gpu": gpu, "audio": audio,
             "auto_pause": previous.get("auto_pause", conf.get("AUTO_PAUSE", "yes"))}
    try:
        before = _check(docker, name, origin, [str(OVERRIDE)])
    except Exception:
        if not previous:
            OVERRIDE.unlink(missing_ok=True)
        raise
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, indent=2) + "\n")   # before the change: `gpu stop-using-in-vm` can undo it
    _make_again(docker, name, origin, [str(OVERRIDE)], before)
    _update_conf({"AUTO_PAUSE": "no", "GPU_PASSTHROUGH": "vfio", "GPU_PCI": gpu})
    return [f"GPU {gpu}" + (f" and its audio {audio}" if audio else "") + " added to the Windows VM",
            f"Looking Glass shared memory {size} MB", "automatic suspension of the VM: off (was "
            + ("on" if state["auto_pause"].lower() not in ("no", "off", "0", "false") else "off") + ")"]


def remove(*, docker=None) -> list[str]:
    docker = docker or Docker()
    if not STATE.exists():
        OVERRIDE.unlink(missing_ok=True)
        return ["the GPU was not in the Windows VM: nothing to undo"]
    state = json.loads(STATE.read_text())
    name = state.get("container") or _container()
    origin = compose_origin(docker.inspect(name))
    _make_again(docker, name, origin, [], _check(docker, name, origin, []))
    OVERRIDE.unlink(missing_ok=True)
    STATE.unlink()
    _update_conf({"AUTO_PAUSE": state.get("auto_pause", "yes"), "GPU_PASSTHROUGH": "off", "GPU_PCI": ""})
    return ["Windows VM made again without the GPU (same disk)", "automatic suspension as before"]


def in_use() -> bool:
    return STATE.exists()


def gpu_on_vfio(state_path=None, sys_root=Path("/sys")) -> bool:
    """Whether the GPU recorded for the VM is on vfio-pci now. `gpu mode vm` lasts until the next restart (unless
    `gpu persistent on`): after a restart the GPU is back with Omarchy and the container made for it cannot start."""
    try:
        gpu = json.loads(Path(state_path or STATE).read_text()).get("gpu", "")
    except (OSError, ValueError, AttributeError):
        return False
    if not isinstance(gpu, str) or not PCI.match(gpu):
        return False
    try:
        return os.path.basename(os.readlink(Path(sys_root) / "bus/pci/devices" / gpu / "driver")) == "vfio-pci"
    except OSError:
        return False


TERMINAL = "omarchy-launch-floating-terminal-with-presentation"


def menu_entry_path(home=None) -> Path:
    base = Path(os.environ.get("XDG_DATA_HOME") or Path(home or Path.home()) / ".local/share")
    return base / "applications/omarchy-enterprise-windows-gpu.desktop"


def write_menu_entry(home=None) -> Path:
    """"Windows (GPU)" in the menu while the GPU is in the VM: the same steps as the button (VM and Looking Glass)."""
    path = menu_entry_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("[Desktop Entry]\nType=Application\nName=Windows (GPU)\nName[it]=Windows (GPU)\n"
                    "Comment=The whole Windows desktop on the GPU of the VM (Looking Glass)\n"
                    "Comment[it]=Il desktop di Windows intero sulla GPU della VM (Looking Glass)\n"
                    f"Exec={TERMINAL} omarchy-enterprise gpu use-in-vm\nIcon=omarchy-enterprise\n"
                    "Terminal=false\nCategories=System;Emulator;\n")
    path.chmod(0o644)
    return path


def remove_menu_entry(home=None) -> None:
    menu_entry_path(home).unlink(missing_ok=True)


# ---------------------------------------------------------------- the button (runs as the user, in a terminal)

def _ask(question: str, yes: bool) -> bool:
    if yes:
        return True
    if not sys.stdin.isatty():
        print("omarchy-enterprise gpu: confirmation needed: run it in a terminal", file=sys.stderr)
        return False
    try:
        return input(f"{question} [y/N] ").strip().lower() in ("y", "yes", "s", "si", "sì")
    except EOFError:
        return False


def _vm_running() -> bool:
    return subprocess.run(["systemctl", "is-active", "--quiet", START_UNIT]).returncode == 0


def _stop_vm(yes: bool) -> bool:
    if not _vm_running():
        return True
    if not _ask("The Windows VM is running: save your work in Windows, then shut it down now?", yes):
        print("nothing changed")
        return False
    if subprocess.call(["systemctl", "start", STOP_UNIT]) != 0:
        print("omarchy-enterprise gpu: the Windows VM could not be shut down: nothing changed", file=sys.stderr)
        return False
    return True


def use_in_vm(yes: bool = False, *, launch: bool = True) -> int:
    from . import gpu_passthrough as gp
    if os.geteuid() == 0:
        print("omarchy-enterprise gpu: run it as your own user (not with sudo): sudo asks for the password when needed",
              file=sys.stderr)
        return 1
    state = gp.panel_state()
    if not state["setup_done"]:
        print("First set up the GPU passthrough (Control Center: Set up (experimental)…, or "
              "`omarchy-enterprise gpu setup --experimental`) and restart the PC. Nothing was changed.")
        return 1
    if subprocess.run(["pacman", "-Q", "looking-glass"], capture_output=True).returncode != 0:
        if not _ask("Looking Glass is not installed (it shows the Windows desktop of the GPU). Install it now?", yes):
            print("nothing changed")
            return 1
        if gp.looking_glass("install") != 0:
            print("omarchy-enterprise gpu: Looking Glass was not installed: nothing else was changed", file=sys.stderr)
            return 1
    if not in_use():
        if not _stop_vm(yes):
            return 1
        print("\n== GPU to the VM")
        if gp._sudo("mode", "vm") != 0:
            print("omarchy-enterprise gpu: the GPU stays with Omarchy (see above): nothing else was changed",
                  file=sys.stderr)
            return 1
        print("\n== Windows VM with the GPU and Looking Glass")
        if gp._sudo("vm-apply") != 0:
            if in_use():
                # The state was saved before the container was made again: undo that too, otherwise the next
                # click would start a container made for a GPU that is back with Omarchy.
                print("Making the Windows VM again without the GPU…")
                gp._sudo("vm-remove")
            print("Giving the GPU back to Omarchy…")
            gp._sudo("mode", "host")
            return 1
    elif not gpu_on_vfio():
        # After a restart the GPU is back with Omarchy (gpu mode vm lasts until then): give it to the VM again.
        if not _stop_vm(yes):
            return 1
        print("\n== GPU to the VM (it went back to Omarchy at the last restart)")
        if gp._sudo("mode", "vm") != 0:
            print("omarchy-enterprise gpu: the GPU stays with Omarchy (see above); to use the VM without it: "
                  "Control Center → Give the GPU back to Omarchy", file=sys.stderr)
            return 1
    print("\n== Starting Windows")
    if not _vm_running() and subprocess.call(["systemctl", "start", START_UNIT]) != 0:
        print("omarchy-enterprise gpu: the Windows VM did not start", file=sys.stderr)
        return 1
    for _ in range(90):
        if Path(SPICE_DIR, "spice.sock").exists():
            break
        time.sleep(2)
    write_menu_entry()
    print("\nFirst time only, in Windows: install the driver of the graphics card (NVIDIA or AMD) and the Looking Glass "
          "host program, and connect a monitor or a dummy plug to the card. Windows apps from the menu keep working "
          "(RemoteApp) and draw on the GPU.")
    if not launch:
        return 0
    return gp.looking_glass("launch")


def stop_using_in_vm(yes: bool = False) -> int:
    from . import gpu_passthrough as gp
    if os.geteuid() == 0:
        print("omarchy-enterprise gpu: run it as your own user (not with sudo)", file=sys.stderr)
        return 1
    if not in_use():
        print("The GPU is not in the Windows VM.")
        return 0
    if not _stop_vm(yes):
        return 1
    print("\n== Windows VM without the GPU")
    if gp._sudo("vm-remove") != 0:
        return 1
    print("\n== GPU back to Omarchy")
    if gp._sudo("mode", "host") != 0:
        print("omarchy-enterprise gpu: the GPU is still on vfio-pci: `omarchy-enterprise gpu mode host`", file=sys.stderr)
        return 1
    remove_menu_entry()
    print("\nDone: the Windows VM starts again without the GPU when a Windows app is opened.")
    return 0
