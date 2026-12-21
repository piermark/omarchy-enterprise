# SPDX-License-Identifier: MIT
"""The signed-in user's valid Kerberos ticket, found the way klist does and then where SSSD keeps it.

User services and programs started from the desktop menu often lack KRB5CCNAME, while SSSD stores the sign-in
ticket in /tmp/krb5cc_<uid>_<random>, which is not the default cache name. The ticket is never copied, changed or
logged; publish() only tells the user's own systemd and D-Bus where it is.
"""
import os
import re
import shutil
import subprocess

from .windows_migration import own_ticket_cache


def environment(*, run=subprocess.run, environ=None, uid=None, dirs=("/tmp",)):
    """A copy of the environment in which the Kerberos tools find a valid ticket, or None without one.
    Order: KRB5CCNAME, the default cache, the newest private SSSD cache of the user."""
    klist = shutil.which("klist")
    if not klist:
        return None
    base = dict(os.environ if environ is None else environ)
    default = {key: value for key, value in base.items() if key != "KRB5CCNAME"}
    candidates = [base] + ([default] if "KRB5CCNAME" in base else [])
    cache = own_ticket_cache(uid, {}, dirs)
    if cache:
        candidates.append(dict(default, KRB5CCNAME=cache))
    for env in candidates:
        try:
            if run([klist, "-s"], capture_output=True, text=True, timeout=5, check=False, env=env).returncode == 0:
                return env
        except (OSError, subprocess.SubprocessError):
            continue
    return None


def publish(env, *, run=subprocess.run):
    """Tell the user's systemd and D-Bus where the ticket is, so that what they start (GVfs above all, which mounts
    with its own environment) finds it. GVfs is restarted only when it runs without mounts. True if published."""
    cache = env.get("KRB5CCNAME")
    if not cache or cache == os.environ.get("KRB5CCNAME"):
        return False

    def step(*cmd):
        try:
            return run(list(cmd), stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10,
                       check=False, env=dict(env, LC_ALL="C"))
        except (OSError, subprocess.SubprocessError):
            return None

    def done(result):
        return result is not None and result.returncode == 0

    told = done(step("systemctl", "--user", "set-environment", f"KRB5CCNAME={cache}"))
    step("dbus-update-activation-environment", f"KRB5CCNAME={cache}")
    # A GVfs that is not running starts with the new environment; asking it for mounts would start it
    if done(step("systemctl", "--user", "is-active", "--quiet", "gvfs-daemon.service")):
        mounts = step("gio", "mount", "-l")
        if done(mounts) and not re.search(r"^\s*Mount\(", mounts.stdout, re.MULTILINE):
            step("systemctl", "--user", "try-restart", "gvfs-daemon.service")
    return told
