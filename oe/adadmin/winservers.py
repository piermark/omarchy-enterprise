# SPDX-License-Identifier: MIT
"""Windows server roles without a Linux management protocol, through WinRM (see remote.py):
Certification Authority (certutil on the CA), DFS Management (DFSN / DFSR modules) and Shared
Folders (SmbShare module). The servers come from Active Directory."""
from __future__ import annotations

import re

import ldb

from . import AdminError, remote
from ..control_center.localization import _
from .directory import all_values, check_value, first

CA_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._()-]{0,63}")
SHARE = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._$-]{0,79}")
ACCOUNT = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._@\\-]{0,255}")
REVOKE_REASONS = {0: "unspecified", 1: "key compromise", 2: "CA compromise", 3: "affiliation changed",
                  4: "superseded", 5: "cessation of operation", 6: "certificate hold"}
DISPOSITIONS = {"issued": 20, "pending": 9, "revoked": 21, "failed": 30}


def account(value):
    value = (value or "").strip()
    if not ACCOUNT.fullmatch(value):
        raise AdminError(_("An account is expected (DOMAIN\\name or Everyone)"))
    return value


def servers(directory):
    """Windows servers registered in AD (computer objects with a server operating system)."""
    found = directory._search(directory.base, "sub",
                              "(&(objectClass=computer)(operatingSystem=*Server*)(dNSHostName=*)"
                              "(!(userAccountControl:1.2.840.113556.1.4.803:=2)))", ["dNSHostName"])
    return sorted({first(m, "dNSHostName").lower() for m in found if remote.HOST.fullmatch(first(m, "dNSHostName"))})


# Certification Authority
def authorities(directory):
    config = str(directory.db.get_config_basedn())
    found = directory._search(f"CN=Enrollment Services,CN=Public Key Services,CN=Services,{config}", "one",
                              "(objectClass=pKIEnrollmentService)", ["name", "dNSHostName", "certificateTemplates"])
    return sorted(({"dn": str(m.dn), "name": first(m, "name"), "host": first(m, "dNSHostName").lower(),
                    "templates": sorted(all_values(m, "certificateTemplates"), key=str.lower)} for m in found),
                  key=lambda c: c["name"].lower())


def templates(directory):
    config = str(directory.db.get_config_basedn())
    found = directory._search(f"CN=Certificate Templates,CN=Public Key Services,CN=Services,{config}", "one",
                              "(objectClass=pKICertificateTemplate)", ["name", "displayName", "msPKI-Template-Schema-Version"])
    return sorted(({"name": first(m, "name"), "display": first(m, "displayName") or first(m, "name"),
                    "version": int(first(m, "msPKI-Template-Schema-Version", "1") or 1)} for m in found),
                  key=lambda t: t["display"].lower())


def set_template_issued(directory, ca_dn, template, issue=True):
    """Certificate Templates to Issue / Delete (what the CA console does in AD)."""
    names = {t["name"] for t in templates(directory)}
    if template not in names:
        raise AdminError(_("Unknown certificate template"))
    message = ldb.Message(ldb.Dn(directory.db, ca_dn))
    message["certificateTemplates"] = ldb.MessageElement(template, ldb.FLAG_MOD_ADD if issue else ldb.FLAG_MOD_DELETE,
                                                         "certificateTemplates")
    directory._modify(message)


CERTUTIL_CHECK = "  $ErrorActionPreference = 'Stop'\n  if ($LASTEXITCODE -ne 0) { throw (($out | Where-Object { $_ }) -join ' ') }\n"


class CertificateAuthority(remote.Remote):
    SCRIPTS = {
        "requests": """  $ErrorActionPreference = 'Continue'   # native stderr must not stop the script before the exit code is read
  $out = & certutil.exe -config $a.config -view -restrict ("Disposition=" + $a.disposition) `
    -out 'RequestID,RequesterName,CommonName,NotBefore,NotAfter,SerialNumber,CertificateTemplate' csv 2>&1
""" + CERTUTIL_CHECK + """  @($out | Select-Object -Skip 1 | ConvertFrom-Csv -Header id,requester,name,from,until,serial,template |
    Where-Object { $_.id -match '^[0-9]+$' }) | ConvertTo-Json -Depth 3 -Compress""",
        "revoke": """  $ErrorActionPreference = 'Continue'   # native stderr must not stop the script before the exit code is read
  $out = & certutil.exe -config $a.config -revoke $a.serial $a.reason 2>&1
""" + CERTUTIL_CHECK + "  '[]'",
        "unrevoke": """  $ErrorActionPreference = 'Continue'   # native stderr must not stop the script before the exit code is read
  $out = & certutil.exe -config $a.config -revoke $a.serial unrevoke 2>&1
""" + CERTUTIL_CHECK + "  '[]'",
        "issue": """  $ErrorActionPreference = 'Continue'   # native stderr must not stop the script before the exit code is read
  $out = & certutil.exe -config $a.config -resubmit $a.id 2>&1
""" + CERTUTIL_CHECK + "  '[]'",
        "deny": """  $ErrorActionPreference = 'Continue'   # native stderr must not stop the script before the exit code is read
  $out = & certutil.exe -config $a.config -deny $a.id 2>&1
""" + CERTUTIL_CHECK + "  '[]'",
        "publish_crl": """  $ErrorActionPreference = 'Continue'   # native stderr must not stop the script before the exit code is read
  $out = & certutil.exe -config $a.config -crl 2>&1
""" + CERTUTIL_CHECK + "  '[]'",
    }

    def __init__(self, host, name, runner=None):
        super().__init__(host, runner)
        if not CA_NAME.fullmatch(name or ""):
            raise AdminError(_("Unexpected certification authority name"))
        self.config = f"{host}\\{name}"

    def requests(self, which="issued"):
        if which not in DISPOSITIONS:
            raise AdminError(_("Unknown request list"))
        return self._run("requests", config=self.config, disposition=DISPOSITIONS[which])

    def revoke(self, serial, reason=0):
        serial = re.sub(r"\s", "", serial or "")
        if not re.fullmatch(r"[0-9A-Fa-f]{2,64}", serial) or int(reason) not in REVOKE_REASONS:
            raise AdminError(_("Unexpected serial number or reason"))
        self._run("revoke", config=self.config, serial=serial, reason=str(int(reason)))

    def unrevoke(self, serial):
        serial = re.sub(r"\s", "", serial or "")
        if not re.fullmatch(r"[0-9A-Fa-f]{2,64}", serial):
            raise AdminError(_("Unexpected serial number or reason"))
        self._run("unrevoke", config=self.config, serial=serial)

    def issue(self, request_id):
        self._run("issue", config=self.config, id=str(int(request_id)))

    def deny(self, request_id):
        self._run("deny", config=self.config, id=str(int(request_id)))

    def publish_crl(self):
        self._run("publish_crl", config=self.config)


# DFS Management
def namespace_paths(directory, dns_name):
    base = f"CN=Dfs-Configuration,CN=System,{directory.base}"
    try:
        found = directory._search(base, "one", "(|(objectClass=msDFS-Namespacev2)(objectClass=fTDfs))", ["name"])
    except AdminError:
        return []
    return sorted(f"\\\\{dns_name}\\{first(m, 'name')}" for m in found)


class Dfs(remote.Remote):
    MODULE = "DFSN"
    SCRIPTS = {
        "folders": """  @(Get-DfsnFolder -Path ($a.root + '\\*') | ForEach-Object {
    $f = $_
    [pscustomobject]@{ path = $f.Path; state = [string]$f.State; description = $f.Description;
      targets = @(Get-DfsnFolderTarget -Path $f.Path | ForEach-Object {
        [pscustomobject]@{ target = $_.TargetPath; state = [string]$_.State } }) }
  }) | ConvertTo-Json -Depth 4 -Compress""",
        "root_targets": """  @(Get-DfsnRootTarget -Path $a.root | ForEach-Object {
    [pscustomobject]@{ target = $_.TargetPath; state = [string]$_.State } }) | ConvertTo-Json -Depth 3 -Compress""",
        "new_folder": """  New-DfsnFolder -Path $a.path -TargetPath $a.target -Description $a.description | Out-Null
  '[]'""",
        "remove_folder": """  Remove-DfsnFolder -Path $a.path -Force
  '[]'""",
        "add_target": """  New-DfsnFolderTarget -Path $a.path -TargetPath $a.target | Out-Null
  '[]'""",
        "remove_target": """  Remove-DfsnFolderTarget -Path $a.path -TargetPath $a.target -Force
  '[]'""",
        "target_state": """  Set-DfsnFolderTarget -Path $a.path -TargetPath $a.target -State $a.state | Out-Null
  '[]'""",
        "replication": """  Import-Module DFSR
  @(Get-DfsReplicationGroup | ForEach-Object {
    $g = $_
    [pscustomobject]@{ name = $g.GroupName; state = [string]$g.State;
      folders = @(Get-DfsReplicatedFolder -GroupName $g.GroupName | ForEach-Object { $_.FolderName });
      members = @(Get-DfsrMember -GroupName $g.GroupName | ForEach-Object { $_.DnsName }) }
  }) | ConvertTo-Json -Depth 4 -Compress""",
    }

    def __init__(self, server, root, runner=None):
        super().__init__(server, runner)
        self.root = remote.unc(root)

    def _inside(self, path):
        path = remote.unc(path)
        if not path.lower().startswith(self.root.lower() + "\\"):
            raise AdminError(_("The folder must be inside the namespace %s") % self.root)
        return path

    def folders(self):
        return self._run("folders", root=self.root)

    def root_targets(self):
        return self._run("root_targets", root=self.root)

    def new_folder(self, name, target, description=""):
        name = check_value(name).strip("\\")
        if not name:
            raise AdminError(_("The folder needs a name"))
        self._run("new_folder", path=self._inside(f"{self.root}\\{name}"), target=remote.unc(target),
                  description=check_value(description))

    def remove_folder(self, path):
        self._run("remove_folder", path=self._inside(path))

    def add_target(self, path, target):
        self._run("add_target", path=self._inside(path), target=remote.unc(target))

    def remove_target(self, path, target):
        self._run("remove_target", path=self._inside(path), target=remote.unc(target))

    def set_target_online(self, path, target, online):
        self._run("target_state", path=self._inside(path), target=remote.unc(target),
                  state="Online" if online else "Offline")

    def replication(self):
        return self._run("replication")


# Shared Folders
class Shares(remote.Remote):
    MODULE = "SmbShare"
    SCRIPTS = {
        "shares": """  @(Get-SmbShare | Where-Object { $a.special -or -not $_.Special } | ForEach-Object {
    [pscustomobject]@{ name = $_.Name; path = $_.Path; description = $_.Description; special = [bool]$_.Special;
      sessions = [int]$_.CurrentUsers }
  }) | ConvertTo-Json -Depth 3 -Compress""",
        "access": """  @(Get-SmbShareAccess -Name $a.name | ForEach-Object {
    [pscustomobject]@{ account = $_.AccountName; right = [string]$_.AccessRight; control = [string]$_.AccessControlType }
  }) | ConvertTo-Json -Depth 3 -Compress""",
        "new_share": """  if (-not (Test-Path -LiteralPath $a.path)) { New-Item -ItemType Directory -Path $a.path | Out-Null }
  New-SmbShare -Name $a.name -Path $a.path -Description $a.description -ReadAccess 'Everyone' | Out-Null
  '[]'""",
        "remove_share": """  Remove-SmbShare -Name $a.name -Force
  '[]'""",
        "grant": """  Grant-SmbShareAccess -Name $a.name -AccountName $a.account -AccessRight $a.right -Force | Out-Null
  '[]'""",
        "revoke": """  Revoke-SmbShareAccess -Name $a.name -AccountName $a.account -Force | Out-Null
  '[]'""",
        "sessions": """  @(Get-SmbSession | ForEach-Object {
    [pscustomobject]@{ id = [string]$_.SessionId; user = $_.ClientUserName; client = $_.ClientComputerName;
      files = [int]$_.NumOpens; seconds = [int]$_.SecondsExists }
  }) | ConvertTo-Json -Depth 3 -Compress""",
        "close_session": """  Close-SmbSession -SessionId ([uint64]$a.id) -Force
  '[]'""",
        "open_files": """  @(Get-SmbOpenFile | ForEach-Object {
    [pscustomobject]@{ id = [string]$_.FileId; path = $_.Path; user = $_.ClientUserName; client = $_.ClientComputerName }
  }) | ConvertTo-Json -Depth 3 -Compress""",
        "close_file": """  Close-SmbOpenFile -FileId ([uint64]$a.id) -Force
  '[]'""",
    }

    @staticmethod
    def _share(name):
        name = (name or "").strip()
        if not SHARE.fullmatch(name):
            raise AdminError(_("Share names are letters, digits, spaces and . _ - $ (at most 80)"))
        return name

    def shares(self, special=False):
        return self._run("shares", special=bool(special))

    def access(self, name):
        return self._run("access", name=self._share(name))

    def new_share(self, name, path, description=""):
        self._run("new_share", name=self._share(name), path=remote.local_path(path), description=check_value(description))

    def remove_share(self, name):
        self._run("remove_share", name=self._share(name))

    def grant(self, name, who, right):
        if right not in ("Full", "Change", "Read"):
            raise AdminError(_("Unknown permission"))
        self._run("grant", name=self._share(name), account=account(who), right=right)

    def revoke(self, name, who):
        self._run("revoke", name=self._share(name), account=account(who))

    def sessions(self):
        return self._run("sessions")

    def close_session(self, session_id):
        if not str(session_id).isdigit():
            raise AdminError(_("Unexpected session"))
        self._run("close_session", id=str(session_id))

    def open_files(self):
        return self._run("open_files")

    def close_file(self, file_id):
        if not str(file_id).isdigit():
            raise AdminError(_("Unexpected file"))
        self._run("close_file", id=str(file_id))
