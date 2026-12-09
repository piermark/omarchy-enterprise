# SPDX-License-Identifier: MIT
"""The administrator's Kerberos session and the domain controller to talk to.

The tools use the Kerberos ticket of the account signed in to Omarchy when it has one. Otherwise, or
to work as another administrator (RSAT's "run as"), `sign_in` runs kinit into a credential cache of
this process only, in the user's runtime directory (0600), removed by `sign_out` and at exit. The
password goes to kinit on its standard input and is not kept.
"""
from __future__ import annotations

import atexit
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass

from . import AdminError
from ..control_center.localization import _

SMB_CONF = "/etc/samba/smb.conf"
PRINCIPAL = re.compile(r"[A-Za-z0-9._$-]{1,104}(@[A-Za-z0-9.-]{1,253})?")
ENV = {"PATH": "/usr/bin:/usr/sbin:/bin:/sbin", "LC_ALL": "C.UTF-8"}


def _env():
    env = dict(ENV)
    for key in ("KRB5CCNAME", "KRB5_CONFIG", "HOME", "USER", "XDG_RUNTIME_DIR"):
        if key in os.environ:
            env[key] = os.environ[key]
    return env


def ticket_principal(run=subprocess.run):
    """The principal of a valid ticket in the current cache, or None."""
    if run(["klist", "-s"], env=_env(), capture_output=True, timeout=10).returncode != 0:
        return None
    out = run(["klist"], env=_env(), capture_output=True, text=True, timeout=10).stdout
    match = re.search(r"^Default principal:\s*(\S+)", out, flags=re.M)
    return match.group(1) if match else None


def principal_for(name, realm):
    """user, user@domain or DOMAIN\\user → user@REALM (the realm of this machine's domain)."""
    name = name.strip()
    if "\\" in name:
        name = name.split("\\", 1)[1]
    user, _sep, domain = name.partition("@")
    principal = f"{user}@{(domain or realm).upper()}"
    if not PRINCIPAL.fullmatch(principal):
        raise AdminError(_("Unexpected account name"))
    return principal


class Credentials:
    """The process' private credential cache, if sign_in made one."""

    def __init__(self):
        self.cache = None
        atexit.register(self.sign_out)

    def sign_in(self, principal, password, run=subprocess.run):
        if not PRINCIPAL.fullmatch(principal):
            raise AdminError(_("Unexpected account name"))
        directory = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
        fd, path = tempfile.mkstemp(prefix="oe-ad-admin-", suffix=".ccache", dir=directory)
        os.close(fd)
        os.chmod(path, 0o600)
        env = _env()
        env["KRB5CCNAME"] = f"FILE:{path}"
        result = run(["kinit", "-c", f"FILE:{path}", principal], input=password + "\n", env=env,
                     capture_output=True, text=True, timeout=30)
        if result.returncode != 0:
            os.unlink(path)
            message = (result.stderr or "").strip().splitlines()
            raise AdminError(message[-1].replace("kinit: ", "") if message else _("Sign-in failed"))
        self.sign_out()
        self.cache = path
        os.environ["KRB5CCNAME"] = f"FILE:{path}"
        return principal

    def sign_out(self):
        if self.cache:
            try:
                os.unlink(self.cache)
            except FileNotFoundError:
                pass
            if os.environ.get("KRB5CCNAME") == f"FILE:{self.cache}":
                del os.environ["KRB5CCNAME"]
            self.cache = None


@dataclass
class Domain:
    realm: str          # EXAMPLE.COM
    dns_name: str       # example.com
    netbios: str        # EXAMPLE
    dc: str             # dc01.example.com


def read_domain(smb_text):
    realm = workgroup = ""
    for raw in smb_text.splitlines():
        key, _sep, value = raw.strip().partition("=")
        key = key.strip().lower()
        if key == "realm":
            realm = value.strip().upper()
        elif key == "workgroup":
            workgroup = value.strip().upper()
    if not realm:
        raise AdminError(_("This computer is not joined to an Active Directory domain (no realm in smb.conf)"))
    return realm, workgroup


def loadparm():
    from samba.param import LoadParm
    lp = LoadParm()
    lp.load(SMB_CONF)
    return lp


def find_domain(lp=None):
    """Realm from smb.conf, then a writable DC through a CLDAP ping (what Windows clients do)."""
    from samba import credentials
    from samba.dcerpc import nbt
    from samba.net import Net

    with open(SMB_CONF, encoding="utf-8") as stream:
        realm, workgroup = read_domain(stream.read())
    lp = lp or loadparm()
    creds = credentials.Credentials()
    creds.guess(lp)
    flags = nbt.NBT_SERVER_LDAP | nbt.NBT_SERVER_DS | nbt.NBT_SERVER_WRITABLE
    try:
        reply = Net(creds, lp).finddc(domain=realm.lower(), flags=flags)
    except Exception as error:
        raise AdminError(_("No domain controller found for %(realm)s: %(error)s") % {"realm": realm, "error": error}) from error
    return Domain(realm=realm, dns_name=realm.lower(), netbios=workgroup or realm.split(".")[0],
                  dc=reply.pdc_dns_name)


def samba_credentials(lp):
    """Samba credentials that use the current Kerberos cache only (never a password)."""
    from samba import credentials
    creds = credentials.Credentials()
    creds.guess(lp)
    cache = os.environ.get("KRB5CCNAME")
    if cache:
        creds.set_named_ccache(cache, credentials.SPECIFIED, lp)
    creds.set_kerberos_state(credentials.MUST_USE_KERBEROS)
    return creds
