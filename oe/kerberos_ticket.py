# SPDX-License-Identifier: MIT
"""The signed-in user's valid Kerberos ticket, found the way klist does and then where SSSD keeps it.

User services and programs started from the desktop menu often lack KRB5CCNAME, while SSSD stores the sign-in
ticket in /tmp/krb5cc_<uid>_<random>, which is not the default cache name. The ticket is never copied, changed or
logged; publish() only tells the user's own systemd and D-Bus where it is.
"""
import os
from pathlib import Path
import re
import shutil
import subprocess

from .windows_migration import own_ticket_cache


def environment(*, run=subprocess.run, environ=None, uid=None, dirs=("/tmp",), newest=False):
    """A copy of the environment in which the Kerberos tools find a valid ticket, or None without one.
    Order: KRB5CCNAME, the default cache, the newest private SSSD cache of the user. newest: at a sign-in, a
    KRB5CCNAME that names an SSSD cache may be the one of an earlier sign-in, so the newest cache goes first."""
    klist = shutil.which("klist")
    if not klist:
        return None
    base = dict(os.environ if environ is None else environ)
    default = {key: value for key, value in base.items() if key != "KRB5CCNAME"}
    candidates = [base] + ([default] if "KRB5CCNAME" in base else [])
    cache = own_ticket_cache(uid, {}, dirs)
    if cache:
        named = base.get("KRB5CCNAME", "") + "_"
        first = newest and any(named.startswith(f"FILE:{folder}/krb5cc_{os.getuid() if uid is None else uid}_")
                               for folder in dirs)
        candidates.insert(0 if first else len(candidates), dict(default, KRB5CCNAME=cache))
    for env in candidates:
        try:
            if run([klist, "-s"], capture_output=True, text=True, timeout=5, check=False, env=env).returncode == 0:
                return env
        except (OSError, subprocess.SubprocessError):
            continue
    return None


def publish(env, *, run=subprocess.run, proc=Path("/proc"), sign_in=False):
    """Tell the user's systemd and D-Bus where the ticket is, so that what they start (GVfs above all, which mounts
    with its own environment) finds it. A GVfs that runs with another cache is restarted: with mounts only at a sign-in,
    when its network shares are then mounted again with the new ticket. True if something changed."""
    cache = env.get("KRB5CCNAME")
    if not cache:
        return False

    def step(*cmd):
        try:
            return run(list(cmd), stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10,
                       check=False, env=dict(env, LC_ALL="C"))
        except (OSError, subprocess.SubprocessError):
            return None

    def done(result):
        return result is not None and result.returncode == 0

    # The manager's own environment: the caller's may differ from it
    known = step("systemctl", "--user", "show-environment")
    told = False
    if not done(known) or f"KRB5CCNAME={cache}" not in known.stdout.splitlines():
        told = done(step("systemctl", "--user", "set-environment", f"KRB5CCNAME={cache}"))
    step("dbus-update-activation-environment", f"KRB5CCNAME={cache}")
    # Uwsm and Omarchy may already have told systemd, while GVfs still runs from the previous sign-in: look at GVfs
    # itself. One that is not running starts with the new environment; asking it for mounts would start it.
    main = step("systemctl", "--user", "show", "--property=MainPID", "--value", "gvfs-daemon.service")
    pid = main.stdout.strip() if done(main) else ""
    if not pid.isdigit() or pid == "0":
        return told
    try:
        current = f"KRB5CCNAME={cache}".encode() in (proc / pid / "environ").read_bytes().split(b"\0")
    except OSError:
        current = not told
    if current:
        return told
    mounts = step("gio", "mount", "-l")
    if not done(mounts) or (not sign_in and re.search(r"^\s*Mount\(", mounts.stdout, re.MULTILINE)):
        return told
    shares = re.findall(r"^\s*Mount\(\d+\): .* -> (?!file:)(\S+://\S+)\s*$", mounts.stdout, re.MULTILINE)
    if done(step("systemctl", "--user", "try-restart", "gvfs-daemon.service")):
        for share in dict.fromkeys(shares):
            step("gio", "mount", share)
        return True
    return told
