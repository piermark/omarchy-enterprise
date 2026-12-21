# SPDX-License-Identifier: MIT
"""The signed-in user's valid Kerberos ticket, found the way klist does and then where SSSD keeps it.

User services and programs started from the desktop menu often lack KRB5CCNAME, while SSSD stores the sign-in
ticket in /tmp/krb5cc_<uid>_<random>, which is not the default cache name. Nothing is copied, changed or logged.
"""
import os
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
