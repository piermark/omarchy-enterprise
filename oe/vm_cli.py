# SPDX-License-Identifier: MIT
"""`omarchy-enterprise vm`: the Windows VM on demand (state, automatic suspension and shutdown)."""
from __future__ import annotations

import argparse
import os
import shutil
import sys

from . import vm_idle

COMMAND = "/usr/bin/omarchy-enterprise"


def add_arguments(commands) -> None:
    vm = commands.add_parser("vm", help="Windows VM on demand: state, automatic suspension and shutdown")
    actions = vm.add_subparsers(dest="vm_action", required=True)
    actions.add_parser("status", help="state of the VM (running, paused, stopped) and of the idle timer")
    idle = actions.add_parser("idle", help="suspend the VM when no Windows app is open (on by default, 15 minutes)")
    idle_actions = idle.add_subparsers(dest="idle_action", required=True)
    idle_actions.add_parser("status", help="settings and idle time")
    idle_on = idle_actions.add_parser("on", help="turn automatic suspension on (requires administrator rights)")
    idle_on.add_argument("--timeout", type=int, help="minutes without connections before suspending")
    idle_actions.add_parser("off", help="turn automatic suspension off (requires administrator rights)")
    idle_actions.add_parser("timeout", help="minutes before suspending (1-1440; requires administrator rights)") \
        .add_argument("minutes", type=int)
    idle_set = idle_actions.add_parser("set", help="change several settings at once (the Control Center; requires "
                                       "administrator rights)")
    idle_set.add_argument("--pause", choices=("on", "off"))
    idle_set.add_argument("--timeout", type=int, help="minutes before suspending")
    idle_set.add_argument("--shutdown", choices=("on", "off"))
    idle_set.add_argument("--shutdown-timeout", type=int, help="minutes before shutting down")
    idle_actions.add_parser("check", help=argparse.SUPPRESS)  # the timer, as root
    shutdown = actions.add_parser("shutdown", help="also shut Windows down after a longer time (off by default, 60 minutes)")
    shutdown_actions = shutdown.add_subparsers(dest="shutdown_action", required=True)
    shutdown_actions.add_parser("status", help="settings")
    shutdown_on = shutdown_actions.add_parser("on", help="turn automatic shutdown on (requires administrator rights)")
    shutdown_on.add_argument("--timeout", type=int, help="minutes without connections before shutting down")
    shutdown_actions.add_parser("off", help="turn automatic shutdown off (requires administrator rights)")
    shutdown_actions.add_parser("timeout", help="minutes before shutting down (5-10080; requires administrator rights)") \
        .add_argument("minutes", type=int)
    notice = actions.add_parser("notice", help=argparse.SUPPRESS)  # shown as each signed-in user
    notice.add_argument("kind", choices=vm_idle.NOTICES)
    wait = actions.add_parser("wait-rdp", help=argparse.SUPPRESS)  # the launcher: wait until Windows answers RDP
    wait.add_argument("--timeout", type=int, default=240)
    wait.add_argument("--notify", action="store_true", help="tell the user when it takes longer than usual")


def _as_root() -> int | None:
    """Changes need root: from a terminal ask through sudo (password prompt), otherwise explain."""
    if os.geteuid() == 0:
        return None
    if sys.stdin.isatty() and shutil.which("sudo") and os.path.exists(COMMAND):
        os.execvp("sudo", ["sudo", "--", COMMAND, *sys.argv[1:]])
    print("omarchy-enterprise vm: administrator rights are needed: run it with sudo, or change it in the Control Center",
          file=sys.stderr)
    return 1


def _print_status(info: dict) -> None:
    print("\n".join(vm_idle.status_lines(info)))


def main(args) -> int:
    try:
        if args.vm_action == "status":
            _print_status(vm_idle.status())
        elif args.vm_action == "notice":
            return 0 if vm_idle.send_notice(args.kind) else 1
        elif args.vm_action == "wait-rdp":
            conf = vm_idle.read_conf()
            system = vm_idle.System()
            ready = vm_idle.wait_rdp(
                conf.get("HOST", "127.0.0.1"), int(conf.get("PORT", "3389")), timeout=args.timeout,
                on_slow=(lambda: vm_idle.send_notice("slow")) if args.notify else None,
                alive=lambda: system.active(vm_idle.START_UNIT))
            return 0 if ready else 1
        elif args.vm_action == "idle":
            if args.idle_action == "status":
                _print_status(vm_idle.status())
            elif args.idle_action == "check":
                if os.geteuid() != 0:
                    print("omarchy-enterprise vm idle check: runs as root (omarchy-enterprise-windows-idle.timer)",
                          file=sys.stderr)
                    return 1
                return vm_idle.run_check()
            else:
                denied = _as_root()
                if denied is not None:
                    return denied
                if args.idle_action == "on":
                    vm_idle.configure(pause=True, pause_minutes=args.timeout)
                elif args.idle_action == "off":
                    vm_idle.configure(pause=False)
                elif args.idle_action == "set":
                    flag = {"on": True, "off": False, None: None}
                    vm_idle.configure(pause=flag[args.pause], pause_minutes=args.timeout,
                                      shutdown=flag[args.shutdown], shutdown_minutes=args.shutdown_timeout)
                else:
                    vm_idle.configure(pause_minutes=args.minutes)
                _print_status(vm_idle.status())
        else:  # shutdown
            if args.shutdown_action == "status":
                _print_status(vm_idle.status())
            else:
                denied = _as_root()
                if denied is not None:
                    return denied
                if args.shutdown_action == "on":
                    vm_idle.configure(shutdown=True, shutdown_minutes=args.timeout)
                elif args.shutdown_action == "off":
                    vm_idle.configure(shutdown=False)
                else:
                    vm_idle.configure(shutdown_minutes=args.minutes)
                _print_status(vm_idle.status())
    except (ValueError, RuntimeError, OSError) as error:
        print(f"omarchy-enterprise vm: {error}", file=sys.stderr)
        return 1
    return 0
