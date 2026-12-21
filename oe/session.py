# SPDX-License-Identifier: MIT
"""Propagate shared per-user Kerberos collections without exposing credentials."""

import os
import shutil
import subprocess
from urllib.parse import urlsplit

from . import ad_diagnostics, kerberos_ticket, policy


def shared_collection(name, uid):
    if not name:
        return False
    return name in ("KCM:", f"KCM:{uid}", f"KEYRING:persistent:{uid}")


def import_kerberos_collection():
    if not shared_collection(os.environ.get("KRB5CCNAME"), os.getuid()):
        return False
    try:
        process = subprocess.run(
            ["/usr/bin/systemctl", "--user", "import-environment", "KRB5CCNAME"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=5, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return process.returncode == 0


def smb_status(uri):
    parsed = urlsplit(uri)
    share = parsed.path.removeprefix("/")
    if (not policy.HOST.fullmatch(parsed.netloc) or not policy.SHARE.fullmatch(share)
            or uri != f"smb://{parsed.netloc}/{share}"):
        raise ValueError("Specify smb:// followed by a fully qualified host and one share name")
    ticket = kerberos_ticket.environment()
    if ticket is None:
        return "NO_VALID_CACHE" if shutil.which("klist") else "UNAVAILABLE"
    # Not --no-pass: for smbclient it is a password given by hand (an empty one), and the ticket is ignored
    status, _ = ad_diagnostics.execute("smbclient", f"//{parsed.netloc}/{share}",
                                       "--use-kerberos=required", "-c", "quit", ticket=ticket)
    return status


def require_ticket():
    state = ad_diagnostics.report()["Kerberos session cache"]
    if state == "NO_VALID_CACHE":
        raise ValueError("The Kerberos ticket is missing or expired. Sign in again or use interactive RDP.")
    if state != "PASS":
        raise ValueError("The Kerberos cache check is unavailable. Use interactive RDP.")
