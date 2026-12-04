#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Read-only inventory for an explicitly selected supervised Hyprland test seat."""

import argparse
import json
import os
import re
import subprocess


def inventory(instance, runtime_directory):
    if (not re.fullmatch(r"[a-zA-Z0-9._-]{1,160}", instance) or instance.isdecimal() or instance in {".", ".."}
            or not runtime_directory.startswith("/")):
        raise ValueError("Expected an explicit Hyprland instance and runtime directory")
    result = subprocess.run(
        ["/usr/bin/hyprctl", "-i", instance, "-j", "monitors", "all"],
        stdin=subprocess.DEVNULL, capture_output=True, timeout=5,
        env={"PATH": "/usr/bin", "LC_ALL": "C", "XDG_RUNTIME_DIR": runtime_directory},
    )
    if result.returncode or len(result.stdout) > 1024**2:
        raise ValueError("Hyprland output inventory unavailable")
    outputs = json.loads(result.stdout)
    if type(outputs) is not list or any(type(output) is not dict for output in outputs):
        raise ValueError("Invalid Hyprland output inventory")
    # Output names and DPMS are insufficient evidence of isolation or lock state.
    return {"inventory": "PASS_OFFLINE", "listed_output_count": len(outputs),
            "selective_console_protection": "BLOCKED", "desktop_attachment": "NOT_TESTED",
            "next_gate": "independent verification of physical display, input and authenticated resume"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--instance", required=True, help="exact instance signature of the dedicated test seat")
    parser.add_argument("--confirm-dedicated-seat", required=True, choices=["YES"])
    args = parser.parse_args()
    try:
        report = inventory(args.instance, os.environ.get("XDG_RUNTIME_DIR", ""))
    except (OSError, ValueError, subprocess.SubprocessError):
        print(json.dumps({"inventory": "BLOCKED", "selective_console_protection": "BLOCKED"}))
        return 1
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
