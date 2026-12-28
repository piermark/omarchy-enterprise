# SPDX-License-Identifier: MIT
"""`omarchy-enterprise monitors`: monitors that disconnect when they go to standby.

Some monitors (often on HDMI) drop the hot-plug signal a few seconds after the screen is switched off.
Hyprland then removes the monitor and adds it back switched on, which wakes every screen: on the lock
screen, which switches the screens off after a few seconds, the screens go dark and light up again in a
loop. The cure is to keep the connector connected for the kernel (`video=<connector>:e`), so a monitor in
standby is no longer seen as unplugged.

- `test` (in the desktop, as the user): switches the screens off for a short time and records which
  monitors disconnect and come back.
- `hold` / `release` (root): adds or removes `video=<connector>:e` for the chosen connectors through
  Omarchy's boot command line groups (`omarchy-boot-cmdline`, `omarchy-boot-rebuild`). It takes effect
  at the next restart.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

GROUP = "omarchy-enterprise-monitors"
SYS_DRM = Path("/sys/class/drm")
CONNECTOR_RE = re.compile(r"^[A-Za-z]+(?:-[A-Za-z]+)?-[0-9]+$")
HOLD_RE = re.compile(r"(?:^|\s)video=([A-Za-z]+(?:-[A-Za-z]+)?-[0-9]+):e(?=\s|$)")
TEST_SECONDS = 20
FLAP_WINDOW = 5.0   # removed and added back within this time = disconnected in standby
COMMAND = "/usr/bin/omarchy-enterprise"
ENV = {"PATH": "/usr/bin:/usr/sbin:/bin:/sbin:/usr/share/omarchy/bin", "LC_ALL": "C.UTF-8"}


class Invalid(ValueError):
    pass


def _run(args, timeout=600):
    return subprocess.run(args, text=True, capture_output=True, timeout=timeout, env=ENV)


def connectors(sys_root: Path = SYS_DRM) -> list[dict]:
    """Connectors of every card, as the kernel names them (HDMI-A-3, DP-2...), with their state."""
    found = {}
    if not sys_root.is_dir():
        return []
    for entry in sorted(sys_root.iterdir()):
        card, sep, name = entry.name.partition("-")
        if not sep or not card.startswith("card") or not CONNECTOR_RE.match(name):
            continue
        try:
            status = (entry / "status").read_text().strip()
        except OSError:
            status = "unknown"
        if name not in found or status == "connected":
            found[name] = {"name": name, "status": status}
    return list(found.values())


def parse_held(text: str) -> list[str]:
    return sorted(set(HOLD_RE.findall(text or "")))


def boot_tools() -> bool:
    return all(shutil.which(tool, path=ENV["PATH"]) for tool in ("omarchy-boot-cmdline", "omarchy-boot-rebuild"))


def held_configured(run=_run) -> list[str]:
    """Connectors held at the next boot (the boot command line group)."""
    if not shutil.which("omarchy-boot-cmdline", path=ENV["PATH"]):
        return []
    try:
        done = run(["omarchy-boot-cmdline", "get", GROUP], timeout=30)
    except (OSError, subprocess.SubprocessError):
        return []
    return parse_held(done.stdout) if done.returncode == 0 else []


def held_active(cmdline: str | None = None) -> list[str]:
    """Connectors held in the running kernel."""
    if cmdline is None:
        try:
            cmdline = Path("/proc/cmdline").read_text()
        except OSError:
            cmdline = ""
    return parse_held(cmdline)


def state_path() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return Path(base) / "omarchy-enterprise" / "monitor-test.json"


def last_test() -> dict | None:
    try:
        return json.loads(state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def status(run=_run, sys_root: Path = SYS_DRM, cmdline: str | None = None) -> dict:
    return {
        "connectors": connectors(sys_root),
        "held_next_boot": held_configured(run),
        "held_now": held_active(cmdline),
        "boot_tools": boot_tools(),
        "last_test": last_test(),
    }


def status_lines(info: dict) -> list[str]:
    lines = []
    for item in info["connectors"]:
        if item["status"] != "connected" and item["name"] not in info["held_next_boot"]:
            continue
        flags = []
        if item["name"] in info["held_now"]:
            flags.append("kept connected")
        if item["name"] in info["held_next_boot"] and item["name"] not in info["held_now"]:
            flags.append("kept connected after the next restart")
        if item["name"] not in info["held_next_boot"] and item["name"] in info["held_now"]:
            flags.append("released after the next restart")
        lines.append(f"{item['name']}: {item['status']}" + (f" ({', '.join(flags)})" if flags else ""))
    test = info.get("last_test")
    if test:
        flapping = ", ".join(test.get("disconnected") or []) or "none"
        lines.append(f"last test {test.get('when', '?')}: disconnected in standby: {flapping}")
    else:
        lines.append("no test yet: run `omarchy-enterprise monitors test` in the desktop")
    if not info["boot_tools"]:
        lines.append("omarchy-boot-cmdline not found: keeping a monitor connected needs Omarchy 4.x")
    return lines


# --------------------------------------------------------------------------- test (user, in Hyprland)

def _socket2() -> str:
    signature = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE", "")
    runtime = os.environ.get("XDG_RUNTIME_DIR", "")
    if not signature or not runtime or "/" in signature:
        raise RuntimeError("run it in the Omarchy desktop (Hyprland not found)")
    path = os.path.join(runtime, "hypr", signature, ".socket2.sock")
    if not os.path.exists(path):
        raise RuntimeError("Hyprland event socket not found")
    return path


def flapping_from_events(events: list[tuple[float, str, str]], window: float = FLAP_WINDOW) -> list[str]:
    """Monitors removed and added back within `window` seconds. events: (time, kind, connector)."""
    removed = {}
    found = set()
    for when, kind, name in events:
        if kind == "monitorremoved":
            removed[name] = when
        elif kind == "monitoradded" and name in removed and when - removed.pop(name) <= window:
            found.add(name)
    return sorted(found)


def parse_event(line: str) -> tuple[str, str] | None:
    kind, sep, data = line.partition(">>")
    if not sep or kind not in ("monitorremoved", "monitoradded", "monitorremovedv2", "monitoraddedv2"):
        return None
    if kind.endswith("v2"):
        parts = data.split(",", 2)
        if len(parts) < 2:
            return None
        return kind[:-2], parts[1]
    return kind, data.strip()


def _dpms(action: str, run=_run) -> None:
    done = run(["hyprctl", "dispatch", f'hl.dsp.dpms({{ action = "{action}" }})'], timeout=10)
    if done.returncode != 0 or "ok" not in done.stdout.lower():
        # Hyprland with the classic (non-Lua) configuration.
        run(["hyprctl", "dispatch", "dpms", "off" if action == "disable" else "on"], timeout=10)


def run_test(seconds: int = TEST_SECONDS, out=print) -> dict:
    path = _socket2()
    events = []
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.connect(path)
    sock.settimeout(0.5)
    out(f"The screens switch off for {seconds} seconds: do not touch the mouse or the keyboard.")
    time.sleep(2)
    start = time.monotonic()
    _dpms("disable")
    buffer = b""
    try:
        while time.monotonic() - start < seconds:
            try:
                chunk = sock.recv(65536)
            except socket.timeout:
                continue
            if not chunk:
                break
            buffer += chunk
            *lines, buffer = buffer.split(b"\n")
            for raw in lines:
                parsed = parse_event(raw.decode("utf-8", "replace"))
                if parsed:
                    events.append((time.monotonic() - start, *parsed))
                    # A monitor added back is switched on by Hyprland: switch it off again to keep testing.
                    if parsed[0] == "monitoradded":
                        _dpms("disable")
    finally:
        sock.close()
        _dpms("enable")
    result = {
        "when": time.strftime("%Y-%m-%d %H:%M"),
        "seconds": seconds,
        "disconnected": flapping_from_events(events),
        "events": [{"t": round(t, 1), "kind": k, "connector": c} for t, k, c in events],
    }
    target = state_path()
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    target.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    os.chmod(target, 0o600)
    return result


# --------------------------------------------------------------------------- hold / release (root)

def _apply(names: list[str], run=_run) -> list[str]:
    if names:
        params = [f"video={name}:e" for name in names]
        done = run(["omarchy-boot-cmdline", "set", GROUP, *params], timeout=60)
    else:
        done = run(["omarchy-boot-cmdline", "unset", GROUP], timeout=60)
    if done.returncode != 0:
        raise RuntimeError((done.stderr or done.stdout).strip() or "omarchy-boot-cmdline failed")
    rebuilt = run(["omarchy-boot-rebuild"], timeout=900)
    if rebuilt.returncode != 0:
        raise RuntimeError("omarchy-boot-rebuild failed: " + ((rebuilt.stderr or rebuilt.stdout).strip()[-400:]))
    if names:
        return [f"kept connected after the next restart: {', '.join(names)}", "restart the PC to use it"]
    return ["no monitor kept connected after the next restart", "restart the PC to use it"]


def hold(requested: list[str], run=_run, sys_root: Path = SYS_DRM) -> list[str]:
    if not boot_tools():
        raise RuntimeError("omarchy-boot-cmdline not found: this needs Omarchy 4.x")
    known = {item["name"] for item in connectors(sys_root)}
    for name in requested:
        if not CONNECTOR_RE.match(name) or name not in known:
            raise Invalid(f"unknown connector: {name}")
    current = held_configured(run)
    wanted = sorted(set(current) | set(requested))
    if wanted == current:
        return [f"already kept connected: {', '.join(requested)}"]
    return _apply(wanted, run)


def release(requested: list[str], everything: bool = False, run=_run) -> list[str]:
    if not boot_tools():
        raise RuntimeError("omarchy-boot-cmdline not found: this needs Omarchy 4.x")
    current = held_configured(run)
    wanted = [] if everything else sorted(set(current) - set(requested))
    if wanted == current:
        return ["nothing to change"]
    return _apply(wanted, run)


# --------------------------------------------------------------------------- command line

def add_arguments(commands) -> None:
    monitors = commands.add_parser("monitors", help="monitors that disconnect in standby (screens that light up again on "
                                   "the lock screen)")
    actions = monitors.add_subparsers(dest="monitors_action", required=True)
    actions.add_parser("status", help="connected monitors, which ones are kept connected, last test")
    test = actions.add_parser("test", help="switch the screens off for a short time and find the monitors that disconnect "
                              "(in the desktop)")
    test.add_argument("--seconds", type=int, default=TEST_SECONDS)
    hold_parser = actions.add_parser("hold", help="keep a connector connected in standby (requires administrator rights; "
                                     "from the next restart)")
    hold_parser.add_argument("connector", nargs="+", help="for example HDMI-A-1")
    release_parser = actions.add_parser("release", help="stop keeping a connector connected (requires administrator rights; "
                                        "from the next restart)")
    release_parser.add_argument("connector", nargs="*")
    release_parser.add_argument("--all", action="store_true")


def _as_root() -> int | None:
    if os.geteuid() == 0:
        return None
    if sys.stdin.isatty() and shutil.which("sudo") and os.path.exists(COMMAND):
        os.execvp("sudo", ["sudo", "--", COMMAND, *sys.argv[1:]])
    print("omarchy-enterprise monitors: administrator rights are needed: run it with sudo, or use the Control Center",
          file=sys.stderr)
    return 1


def main(args) -> int:
    try:
        if args.monitors_action == "status":
            print("\n".join(status_lines(status())))
        elif args.monitors_action == "test":
            if not 5 <= args.seconds <= 120:
                raise Invalid("--seconds must be between 5 and 120")
            result = run_test(args.seconds)
            found = result["disconnected"]
            if found:
                print(f"Disconnected in standby: {', '.join(found)}")
                print(f"Fix: sudo omarchy-enterprise monitors hold {' '.join(found)}   (then restart the PC)")
            else:
                print("No monitor disconnected in standby.")
        else:
            if args.monitors_action == "release" and not args.connector and not args.all:
                raise Invalid("name a connector or use --all")
            denied = _as_root()
            if denied is not None:
                return denied
            if args.monitors_action == "hold":
                print("\n".join(hold(args.connector)))
            else:
                print("\n".join(release(args.connector, args.all)))
    except (Invalid, RuntimeError, OSError, subprocess.SubprocessError) as error:
        print(f"omarchy-enterprise monitors: {error}", file=sys.stderr)
        return 1
    return 0
