# SPDX-License-Identifier: MIT
"""Read-only GPU capability detection and opt-in experimental VFIO/SR-IOV passthrough for the Windows VM.

All detection reads /sys directly without requiring lspci. Passthrough is strictly opt-in (GPU_PASSTHROUGH=off by
default) and never modifies bootloader/kernel command-line parameters or installs out-of-tree DKMS modules."""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

from . import windows_apps

PCI_ADDR = re.compile(r"^[0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7]$")
DISPLAY_CLASSES = ("0x0300", "0x0302", "0x0380")
VENDORS = {"0x8086": "Intel", "0x10de": "NVIDIA", "0x1002": "AMD", "0x1022": "AMD"}
GPU_MODES = ("off", "vfio", "sriov")
STATE_FILE = Path("/var/lib/omarchy-enterprise/windows-gpu-state.json")


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _read_int(path: Path, default: int = 0) -> int:
    text = _read_text(path)
    try:
        return int(text, 0)
    except ValueError:
        return default


def _link_name(path: Path) -> str:
    try:
        return os.path.basename(os.readlink(path))
    except OSError:
        return ""


def detect(sys_root: Path | str = Path("/sys")) -> dict:
    """Inspect /sys read-only for IOMMU groups, GPUs, and SR-IOV capability."""
    root = Path(sys_root)
    iommu_dir = root / "kernel" / "iommu_groups"
    try:
        iommu_groups = sum(1 for p in iommu_dir.iterdir() if p.is_dir())
    except OSError:
        iommu_groups = 0
    iommu_enabled = iommu_groups > 0

    pci_dir = root / "bus" / "pci" / "devices"
    gpus = []
    vfs = []
    try:
        entries = sorted(pci_dir.iterdir(), key=lambda p: p.name)
    except OSError:
        entries = []

    for dev in entries:
        if not PCI_ADDR.fullmatch(dev.name):
            continue
        cls = _read_text(dev / "class").lower()
        if not any(cls.startswith(prefix) for prefix in DISPLAY_CLASSES):
            continue
        vendor = _read_text(dev / "vendor").lower()
        device = _read_text(dev / "device").lower()
        info = {
            "pci": dev.name,
            "vendor": vendor,
            "vendor_name": VENDORS.get(vendor, vendor or "unknown"),
            "device": device,
            "class": cls,
            "boot_vga": _read_int(dev / "boot_vga", 0) == 1,
            "driver": _link_name(dev / "driver"),
            "iommu_group": _link_name(dev / "iommu_group"),
            "sriov_totalvfs": _read_int(dev / "sriov_totalvfs", 0),
            "sriov_numvfs": _read_int(dev / "sriov_numvfs", 0),
            "is_vf": (dev / "physfn").exists() or (dev / "physfn").is_symlink(),
            "physfn": _link_name(dev / "physfn"),
        }
        if info["is_vf"]:
            vfs.append(info)
        else:
            gpus.append(info)

    second_gpu = [g for g in gpus if not g["boot_vga"]] if len(gpus) >= 2 else []
    intel_sriov = [g for g in gpus if g["vendor"] == "0x8086" and g["sriov_totalvfs"] > 0]

    if second_gpu and intel_sriov:
        verdict = "possible with second GPU; Intel SR-IOV also capable (experimental, out-of-tree driver)"
    elif second_gpu:
        verdict = "possible with second GPU"
    elif intel_sriov:
        verdict = "Intel SR-IOV capable (experimental, out-of-tree driver)"
    else:
        verdict = "not available"

    if not iommu_enabled and verdict != "not available":
        verdict += " (IOMMU off)"

    return {
        "iommu_enabled": iommu_enabled,
        "iommu_groups": iommu_groups,
        "gpus": gpus,
        "vfs": vfs,
        "second_gpu_candidates": second_gpu,
        "intel_sriov_pfs": intel_sriov,
        "verdict": verdict,
    }


def summary_line(info: dict) -> str:
    """Compact one-line description for winapp doctor (INFO level)."""
    iommu = f"IOMMU on ({info['iommu_groups']} groups)" if info["iommu_enabled"] else "IOMMU off"
    parts = [iommu]
    if info["gpus"]:
        gpu_desc = []
        for g in info["gpus"]:
            tag = f"{g['vendor_name']} {g['pci']}"
            if g["sriov_totalvfs"] > 0:
                tag += f" (sriov_totalvfs={g['sriov_totalvfs']})"
            gpu_desc.append(tag)
        parts.append(", ".join(gpu_desc))
    else:
        parts.append("no PCI display devices found")
    parts.append(f"GPU passthrough: {info['verdict']}")
    return "; ".join(parts)


def compose_gpu_config(pci_addr: str, *, sys_root: Path | str = Path("/sys"), audio_pci: str | None = None) -> dict:
    """Return dockur/windows compose additions (devices, ARGUMENTS, ulimits) for a VFIO-bound PCI GPU."""
    if not PCI_ADDR.fullmatch(pci_addr):
        raise ValueError(f"Invalid PCI address: {pci_addr!r} (expected 0000:xx:yy.z)")
    root = Path(sys_root)
    dev_dir = root / "bus" / "pci" / "devices" / pci_addr
    group = _link_name(dev_dir / "iommu_group")
    if not group or not group.isdigit():
        raise ValueError(f"PCI device {pci_addr} has no IOMMU group (is IOMMU enabled?)")

    devices = ["/dev/vfio/vfio", f"/dev/vfio/{group}"]
    args = [
        "-device pcie-root-port,id=oe-gpu-rp,chassis=1,slot=1",
        f"-device vfio-pci,host={pci_addr},bus=oe-gpu-rp,addr=0x0.0" + (",multifunction=on" if audio_pci else ""),
    ]
    if audio_pci:
        if not PCI_ADDR.fullmatch(audio_pci):
            raise ValueError(f"Invalid audio PCI address: {audio_pci!r}")
        audio_group = _link_name(root / "bus" / "pci" / "devices" / audio_pci / "iommu_group")
        if not audio_group or not audio_group.isdigit():
            raise ValueError(f"Audio PCI device {audio_pci} has no IOMMU group")
        audio_node = f"/dev/vfio/{audio_group}"
        if audio_node not in devices:
            devices.append(audio_node)
        args.append(f"-device vfio-pci,host={audio_pci},bus=oe-gpu-rp,addr=0x0.1")

    return {
        "devices": devices,
        "environment": {"ARGUMENTS": " ".join(args)},
        "ulimits": {"memlock": {"soft": -1, "hard": -1}},
    }


def _iommu_hint(info: dict) -> str:
    vendors = {g["vendor"] for g in info["gpus"]}
    if "0x1002" in vendors or "0x1022" in vendors:
        return "amd_iommu=on iommu=pt (or intel_iommu=on iommu=pt on Intel CPUs)"
    return "intel_iommu=on iommu=pt (or amd_iommu=on iommu=pt on AMD CPUs)"


def _update_conf(conf_path: Path, updates: dict[str, str]) -> None:
    lines = conf_path.read_text(encoding="utf-8").splitlines() if conf_path.exists() else []
    seen = set()
    out = []
    for line in lines:
        key, sep, _val = line.partition("=")
        if sep and key in updates:
            out.append(f"{key}={updates[key]}")
            seen.add(key)
        else:
            out.append(line)
    for key, val in updates.items():
        if key not in seen:
            out.append(f"{key}={val}")
    conf_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = conf_path.with_suffix(conf_path.suffix + ".tmp")
    tmp.write_text("\n".join(out) + "\n", encoding="utf-8")
    tmp.replace(conf_path)


def _write_sysfs(path: Path, value: str) -> None:
    path.write_text(value, encoding="utf-8")


def _rebind_driver(root: Path, pci_addr: str, prev_driver: str) -> None:
    dev = root / "bus" / "pci" / "devices" / pci_addr
    cur_driver = _link_name(dev / "driver")
    if cur_driver and cur_driver != prev_driver:
        unbind = root / "bus" / "pci" / "drivers" / cur_driver / "unbind"
        if unbind.exists():
            try:
                _write_sysfs(unbind, pci_addr)
            except OSError:
                pass
    override = dev / "driver_override"
    if override.exists():
        try:
            _write_sysfs(override, "")
        except OSError:
            pass
    if prev_driver:
        bind = root / "bus" / "pci" / "drivers" / prev_driver / "bind"
        if bind.exists():
            try:
                _write_sysfs(bind, pci_addr)
                return
            except OSError:
                pass
    probe = root / "bus" / "pci" / "drivers_probe"
    if probe.exists():
        try:
            _write_sysfs(probe, pci_addr)
        except OSError:
            pass


def enable(mode: str, pci_addr: str | None = None, *,
           sys_root: Path | str = Path("/sys"),
           dev_root: Path | str = Path("/dev"),
           conf_path: Path | str = Path(windows_apps.VM_CONF),
           state_path: Path | str = STATE_FILE,
           run=subprocess.run,
           proc_root: Path | str = Path("/proc")) -> dict:
    """Enable experimental GPU passthrough (vfio or sriov) with strict safety guards and rollback."""
    if mode not in ("vfio", "sriov"):
        raise ValueError(f"Unsupported GPU passthrough mode: {mode!r} (expected 'vfio' or 'sriov')")

    root = Path(sys_root)
    dev_dir_root = Path(dev_root)
    conf_file = Path(conf_path)
    state_file = Path(state_path)

    info = detect(root)
    if not info["iommu_enabled"]:
        raise RuntimeError(
            "IOMMU is off (0 groups in /sys/kernel/iommu_groups). "
            "Enable VT-d / AMD-Vi in UEFI and add kernel parameters manually: "
            f"{_iommu_hint(info)}. Omarchy Enterprise does not edit your bootloader."
        )

    created_vf_on_pf = ""
    target = None

    if mode == "vfio":
        if len(info["gpus"]) < 2:
            raise RuntimeError(
                "VFIO passthrough requires a dedicated second GPU; refusing to unbind the host's only GPU."
            )
        if pci_addr:
            if not PCI_ADDR.fullmatch(pci_addr):
                raise ValueError(f"Invalid PCI address: {pci_addr!r}")
            matches = [g for g in info["gpus"] if g["pci"].lower() == pci_addr.lower()]
            if not matches:
                raise RuntimeError(f"PCI display device {pci_addr} not found")
            target = matches[0]
            if target["boot_vga"]:
                raise RuntimeError(
                    f"Refusing to pass through {target['pci']}: it drives the host display (boot_vga=1)."
                )
        else:
            if not info["second_gpu_candidates"]:
                raise RuntimeError("No secondary non-boot GPU available for VFIO passthrough.")
            target = info["second_gpu_candidates"][0]
    else:  # sriov
        if pci_addr:
            if not PCI_ADDR.fullmatch(pci_addr):
                raise ValueError(f"Invalid PCI address: {pci_addr!r}")
            vf_matches = [v for v in info["vfs"] if v["pci"].lower() == pci_addr.lower()]
            if vf_matches:
                target = vf_matches[0]
            else:
                pf_matches = [g for g in info["gpus"] if g["pci"].lower() == pci_addr.lower()]
                if pf_matches:
                    raise RuntimeError(
                        f"Refusing to bind physical GPU {pci_addr} directly in sriov mode; "
                        "pass a VF address or omit --pci to auto-pick a VF."
                    )
                raise RuntimeError(f"SR-IOV VF {pci_addr} not found")
        else:
            if info["vfs"]:
                target = info["vfs"][0]
            else:
                if not info["intel_sriov_pfs"]:
                    raise RuntimeError("No Intel SR-IOV-capable GPU found (sriov_totalvfs=0).")
                pf = info["intel_sriov_pfs"][0]
                numvfs_path = root / "bus" / "pci" / "devices" / pf["pci"] / "sriov_numvfs"
                if not numvfs_path.exists():
                    raise RuntimeError(
                        f"SR-IOV sriov_numvfs is unavailable on {pf['pci']}: an SR-IOV-capable driver "
                        "(such as i915-sriov-dkms with i915.enable_guc=3 i915.max_vfs=...) is required; "
                        "Omarchy Enterprise does not install DKMS modules."
                    )
                try:
                    _write_sysfs(numvfs_path, "1")
                except OSError as exc:
                    raise RuntimeError(
                        f"Driver on {pf['pci']} refused to create an SR-IOV VF ({exc}). "
                        "An SR-IOV-capable driver (such as i915-sriov-dkms with i915.enable_guc=3) is required; "
                        "Omarchy Enterprise does not install DKMS modules."
                    ) from exc
                created_vf_on_pf = pf["pci"]
                refreshed = detect(root)
                vf_for_pf = [v for v in refreshed["vfs"] if v["physfn"] == pf["pci"]] or refreshed["vfs"]
                if not vf_for_pf:
                    try:
                        _write_sysfs(numvfs_path, "0")
                    except OSError:
                        pass
                    raise RuntimeError(f"No VF appeared after setting sriov_numvfs=1 on {pf['pci']}.")
                target = vf_for_pf[0]

    pci = target["pci"]
    if target["boot_vga"] and not target["is_vf"]:
        raise RuntimeError(f"Refusing to pass through {pci}: it drives the host display (boot_vga=1).")
    if not target["is_vf"]:
        from . import gpu_passthrough  # same checks as `omarchy-enterprise gpu mode vm`
        busy = gpu_passthrough.host_use_problems(pci, sys_root=root, proc_root=Path(proc_root),
                                                 vendor=target.get("vendor", ""))
        if busy:
            raise RuntimeError(f"{pci} stays on the host: " + "; ".join(busy))
    group = target["iommu_group"]
    if not group or not group.isdigit():
        raise RuntimeError(f"PCI device {pci} has no IOMMU group.")

    prev_driver = target["driver"]
    dev_sys = root / "bus" / "pci" / "devices" / pci

    try:
        modprobe = run(["modprobe", "vfio-pci"], capture_output=True, text=True, timeout=15)
        if modprobe.returncode != 0:
            raise RuntimeError(f"modprobe vfio-pci failed: {(modprobe.stderr or modprobe.stdout).strip()}")

        if prev_driver and prev_driver != "vfio-pci":
            unbind = root / "bus" / "pci" / "drivers" / prev_driver / "unbind"
            if unbind.exists():
                _write_sysfs(unbind, pci)

        override = dev_sys / "driver_override"
        if not override.exists():
            raise RuntimeError(f"sysfs driver_override missing for {pci}")
        _write_sysfs(override, "vfio-pci")

        vfio_bind = root / "bus" / "pci" / "drivers" / "vfio-pci" / "bind"
        if not vfio_bind.exists():
            raise RuntimeError("vfio-pci driver bind path missing in /sys/bus/pci/drivers/vfio-pci/bind")
        if _link_name(dev_sys / "driver") != "vfio-pci":
            _write_sysfs(vfio_bind, pci)

        vfio_node = dev_dir_root / "vfio" / group
        if not vfio_node.exists():
            raise RuntimeError(f"VFIO group device {vfio_node} did not appear after binding {pci}")

        state = {
            "mode": mode,
            "pci": pci,
            "previous_driver": prev_driver,
            "iommu_group": group,
            "created_vf_on_pf": created_vf_on_pf,
        }
        state_file.parent.mkdir(parents=True, exist_ok=True)
        state_file.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
        _update_conf(conf_file, {"GPU_PASSTHROUGH": mode, "GPU_PCI": pci})
        return state
    except Exception:
        _rebind_driver(root, pci, prev_driver)
        if created_vf_on_pf:
            numvfs = root / "bus" / "pci" / "devices" / created_vf_on_pf / "sriov_numvfs"
            if numvfs.exists():
                try:
                    _write_sysfs(numvfs, "0")
                except OSError:
                    pass
        raise


def disable(*, sys_root: Path | str = Path("/sys"),
            conf_path: Path | str = Path(windows_apps.VM_CONF),
            state_path: Path | str = STATE_FILE) -> dict:
    """Disable GPU passthrough, restore previous host driver, and reset windows-vm.conf."""
    root = Path(sys_root)
    conf_file = Path(conf_path)
    state_file = Path(state_path)
    state = {}
    if state_file.exists():
        try:
            state = json.loads(state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            state = {}

    pci = state.get("pci", "")
    prev_driver = state.get("previous_driver", "")
    created_vf_on_pf = state.get("created_vf_on_pf", "")

    if pci and PCI_ADDR.fullmatch(pci):
        _rebind_driver(root, pci, prev_driver)

    if created_vf_on_pf and PCI_ADDR.fullmatch(created_vf_on_pf):
        numvfs = root / "bus" / "pci" / "devices" / created_vf_on_pf / "sriov_numvfs"
        if numvfs.exists():
            try:
                _write_sysfs(numvfs, "0")
            except OSError:
                pass

    if state_file.exists():
        try:
            state_file.unlink()
        except OSError:
            pass

    if conf_file.exists():
        _update_conf(conf_file, {"GPU_PASSTHROUGH": "off", "GPU_PCI": ""})

    return {"mode": "off", "restored_pci": pci, "restored_driver": prev_driver}

def ui_state(info: dict, conf: dict) -> dict:
    """Compute Control Center UI state for the GPU acceleration section (eligible devices, reasons, sensitivity)."""
    current_mode = conf.get("GPU_PASSTHROUGH", "off") or "off"
    if current_mode not in GPU_MODES:
        current_mode = "off"
    current_pci = conf.get("GPU_PCI", "")

    vfio_devices = [
        {"pci": g["pci"], "label": f"{g['vendor_name']} ({g['pci']})"}
        for g in info["second_gpu_candidates"]
    ]
    sriov_devices = [
        {"pci": v["pci"], "label": f"{v['vendor_name']} VF ({v['pci']})"}
        for v in info["vfs"]
    ]
    if not sriov_devices and info["intel_sriov_pfs"]:
        pf = info["intel_sriov_pfs"][0]
        sriov_devices = [{"pci": "", "label": f"Auto-pick VF on {pf['vendor_name']} ({pf['pci']})"}]

    iommu_hint = _iommu_hint(info)
    if not info["iommu_enabled"]:
        vfio_reason = (f"IOMMU is off. Enable VT-d / AMD-Vi in UEFI and add {iommu_hint} "
                       "to your kernel command line manually, then reboot.")
        sriov_reason = vfio_reason
    else:
        vfio_reason = "" if vfio_devices else "No dedicated second GPU found (cannot pass through the host display GPU)."
        sriov_reason = "" if sriov_devices else "No Intel SR-IOV-capable GPU found on this PC."

    return {
        "current_mode": current_mode,
        "current_pci": current_pci,
        "iommu_enabled": info["iommu_enabled"],
        "iommu_groups": info["iommu_groups"],
        "iommu_hint": iommu_hint,
        "verdict": info["verdict"],
        "summary": summary_line(info),
        "vfio_devices": vfio_devices,
        "sriov_devices": sriov_devices,
        "vfio_available": info["iommu_enabled"] and bool(vfio_devices),
        "sriov_available": info["iommu_enabled"] and bool(sriov_devices),
        "vfio_reason": vfio_reason,
        "sriov_reason": sriov_reason,
        "can_disable": current_mode != "off",
    }
