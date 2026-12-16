# SPDX-License-Identifier: MIT
"""Migration from a Windows PC of the domain, in one step, started by a technician.

The technician (a domain administrator, who has administrator rights on the old PC) names the old PC and the user;
Omarchy Enterprise reads the old PC over the network with the technician's own Kerberos ticket, as Windows tools do:
- C$ (SMB, signed): the user's folders (Desktop, Documents, Pictures, Music, Videos, Downloads, also when Windows
  moved them, for example into OneDrive) and the browser bookmarks (Edge, Chrome, Firefox);
- WinRM (encrypted): the user's mapped network drives, shared printers and default printer, where Windows keeps
  the folders, and the programs installed on the PC.

Everything is written on Omarchy by a process running as the user (runuser): files land in the user's own folders
and never replace a file already there; bookmarks go to Chromium/Chrome (when the browser is closed) and to an HTML
file; drives become bookmarks of the file manager (smb://); printers become CUPS queues that print through the
print server with the Kerberos ticket of whoever prints (backend oe-smb). At the end a report lists what was moved
and, for each program of the old PC, where it runs on Omarchy: Wine (catalog), web app, Windows VM, a Linux
program, or no match. No password is asked or stored. The system journal records each migration
(`journalctl -t omarchy-enterprise-migrate`), without file names.
"""
from __future__ import annotations

import json
import os
import pwd
import re
import shutil
import stat
import subprocess
import tempfile
import time
from pathlib import Path, PurePosixPath, PureWindowsPath

IDENT = "omarchy-enterprise-migrate"
COMMAND = "/usr/bin/omarchy-enterprise"
BACKEND = "/usr/lib/cups/backend/oe-smb"
HOST = re.compile(r"[A-Za-z0-9]([A-Za-z0-9-]{0,62})(\.[A-Za-z0-9]([A-Za-z0-9-]{0,62}))*")
ACCOUNT = re.compile(r"[A-Za-z0-9._ -]{1,64}")
PARTS = ("files", "bookmarks", "drives", "printers", "apps")
SMB_TIMEOUT = 60
DU_TIMEOUT = 300
COPY_TIMEOUT = 6 * 3600
MAX_BOOKMARKS = 20000
MAX_DEPTH = 20
# The user's folders: (kind, XDG key, value name in "User Shell Folders", default folder in the profile)
FOLDERS = (
    ("desktop", "DESKTOP", "Desktop", "Desktop"),
    ("documents", "DOCUMENTS", "Personal", "Documents"),
    ("pictures", "PICTURES", "My Pictures", "Pictures"),
    ("music", "MUSIC", "My Music", "Music"),
    ("videos", "VIDEOS", "My Video", "Videos"),
    ("downloads", "DOWNLOAD", "{374DE290-123F-4565-9164-39C4925E467B}", "Downloads"),
)
XDG_DEFAULTS = {"DESKTOP": "Desktop", "DOCUMENTS": "Documents", "PICTURES": "Pictures", "MUSIC": "Music",
                "VIDEOS": "Videos", "DOWNLOAD": "Downloads"}
SKIPPED_NAMES = {"desktop.ini", "thumbs.db", "~$"}
SKIPPED_SUFFIXES = (".lnk", ".tmp")
# Outlook data files: often many GB, useless on Omarchy (no Outlook; the mail stays in Exchange/Microsoft 365)
OUTLOOK_SUFFIXES = (".pst", ".ost")
CHROMIUM_BROWSERS = (("Edge", "AppData/Local/Microsoft/Edge/User Data"),
                     ("Chrome", "AppData/Local/Google/Chrome/User Data"))
CHROMIUM_PROFILE = re.compile(r"Default|Profile [0-9]{1,3}")
FIREFOX_PROFILES = "AppData/Roaming/Mozilla/Firefox/Profiles"
OMARCHY_BROWSERS = (("chromium", ".config/chromium/Default/Bookmarks"),
                    ("chrome", ".config/google-chrome/Default/Bookmarks"))
PPDS = {"postscript": "drv:///sample.drv/generic.ppd", "pcl": "drv:///sample.drv/generpcl.ppd",
        "pdf": "lsb/usr/cupsfilters/Generic-PDF_Printer-PDF.ppd"}
# Programs of the old PC → Omarchy: profile of the Windows apps catalog (by the name Windows shows)
APP_PROFILES = (
    (r"^7-zip\b", "7zip"), (r"^putty\b", "putty"), (r"^winscp\b", "winscp"), (r"^notepad\+\+", "notepadpp"),
    (r"^keepass", "keepass"), (r"^irfanview", "irfanview"), (r"^winmerge", "winmerge"), (r"^sumatra ?pdf", "sumatra"),
    (r"^microsoft (365|office)|^microsoft 365 apps", "microsoft-365"), (r"\bteams\b", "teams"),
    (r"^adobe acrobat", "acrobat"),
)
# Components that come with Windows, drivers and runtimes: counted, not listed one by one
SYSTEM_APPS = re.compile(r"^(microsoft (visual c\+\+|\.net|edge|update health|windows desktop runtime|onedrive|"
                         r"gameinput|asp\.net|windows sdk)|windows |intel\(r\)|realtek|nvidia|amd |update for|"
                         r"security update|hotfix|microsoft policy platform|microsoft search in bing)", re.I)

PROFILE_SCRIPT = r"""
$sid = (New-Object Security.Principal.NTAccount($a.account)).Translate([Security.Principal.SecurityIdentifier]).Value
$p = Get-CimInstance Win32_UserProfile -Filter "SID='$sid'"
if (-not $p) { throw 'the account has no profile on this PC' }
$hive = "Registry::HKEY_USERS\$sid"; $tmp = $null
if (-not (Test-Path $hive)) {
  $tmp = 'OE_MIGRATION_' + [guid]::NewGuid().ToString('N')
  & reg.exe load "HKU\$tmp" (Join-Path $p.LocalPath 'NTUSER.DAT') | Out-Null
  if ($LASTEXITCODE) { throw 'the registry of the account cannot be read' }
  $hive = "Registry::HKEY_USERS\$tmp"
}
try {
  $drives = @(Get-ChildItem "$hive\Network" -ErrorAction SilentlyContinue | ForEach-Object {
    [pscustomobject]@{ letter = [string]$_.PSChildName; path = [string]$_.GetValue('RemotePath') } })
  $printers = @(Get-ChildItem "$hive\Printers\Connections" -ErrorAction SilentlyContinue | ForEach-Object {
    [string]($_.PSChildName -replace ',', '\') })
  $k = Get-Item "$hive\Software\Microsoft\Windows NT\CurrentVersion\Windows" -ErrorAction SilentlyContinue
  $default = if ($k) { [string]$k.GetValue('Device') } else { '' }
  $folders = @{}
  $k = Get-Item "$hive\Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders" -ErrorAction SilentlyContinue
  if ($k) { foreach ($n in $a.folders) {
    $v = $k.GetValue($n, $null, 'DoNotExpandEnvironmentNames')
    if ($v) { $folders[$n] = ([string]$v) -replace '%USERPROFILE%', $p.LocalPath } } }
  $keys = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*',
          'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*',
          "$hive\Software\Microsoft\Windows\CurrentVersion\Uninstall\*"
  $apps = @(Get-ItemProperty $keys -ErrorAction SilentlyContinue |
    Where-Object { $_.DisplayName -and -not $_.SystemComponent -and -not $_.ParentKeyName -and -not $_.ReleaseType } |
    ForEach-Object { [pscustomobject]@{ name = [string]$_.DisplayName; version = [string]$_.DisplayVersion;
                                        publisher = [string]$_.Publisher } } | Sort-Object name -Unique)
  [pscustomobject]@{ profile = [string]$p.LocalPath; loaded = [bool]$p.Loaded; drives = $drives;
                     printers = $printers; default = $default; folders = $folders; apps = $apps } |
    ConvertTo-Json -Depth 4 -Compress
} finally {
  if ($tmp) { $k = $null; [gc]::Collect(); [gc]::WaitForPendingFinalizers(); & reg.exe unload "HKU\$tmp" | Out-Null }
}
"""


class MigrationError(Exception):
    pass


# ------------------------------------------------------------------ names

def computer_name(value, domain):
    """The old PC as a DNS name (Kerberos needs it): PC-01 → pc-01.example.com."""
    value = (value or "").strip().lower().rstrip(".")
    if value.startswith("\\\\"):
        value = value[2:]
    if not HOST.fullmatch(value) or len(value) > 253:
        raise MigrationError("a computer name is expected (for example PC-01)")
    if "." not in value and domain:
        value = f"{value}.{domain}"
    return value


def account(value, domain, workgroup):
    """(sam, Windows account DOMAIN\\sam, Omarchy name sam@domain) from sam, DOMAIN\\sam or sam@domain."""
    value = (value or "").strip()
    if "\\" in value:
        value = value.split("\\", 1)[1]
    sam, _sep, suffix = value.partition("@")
    if not ACCOUNT.fullmatch(sam) or (suffix and suffix.lower() != domain.lower()):
        raise MigrationError("an account of this PC's domain is expected (user, DOMAIN\\user or user@domain)")
    return sam, f"{workgroup}\\{sam}", f"{sam}@{domain}".lower()


def target_user(name, *, getpwnam=pwd.getpwnam):
    """The account on Omarchy: it must have signed in once (its home folder exists)."""
    try:
        entry = getpwnam(name)
    except KeyError as error:
        raise MigrationError(f"{name} is not known on this PC (domain users are listed by SSSD)") from error
    home = Path(entry.pw_dir)
    try:
        info = home.lstat()
    except OSError:
        info = None
    if info is None or not home.is_dir() or info.st_uid != entry.pw_uid:
        raise MigrationError(f"{name} has never signed in on this PC: the home folder is created at the first "
                             "sign-in, then the migration can run")
    if entry.pw_uid < 1000:
        raise MigrationError("system accounts are not migrated")
    return entry


def ticket_cache(value, caller_uid):
    """The technician's own ticket cache (FILE:), owned by the user who asked for the migration."""
    path = (value or "").removeprefix("FILE:")
    if not path.startswith("/"):
        raise MigrationError("a Kerberos ticket in a file is needed (FILE: cache): sign in again or run kinit")
    try:
        info = os.lstat(path)
    except OSError as error:
        raise MigrationError("no Kerberos ticket: sign in again or run kinit") from error
    if (info.st_mode & 0o170000) != 0o100000 or info.st_uid != caller_uid or info.st_mode & 0o077:
        raise MigrationError("the Kerberos ticket cache is not the technician's own")
    return f"FILE:{path}"


def own_ticket_cache(uid=None, environ=None, dirs=("/tmp",)):
    """The caller's Kerberos ticket file. Apps started from the Omarchy menu often lack KRB5CCNAME, while SSSD
    keeps the domain sign-in ticket in /tmp/krb5cc_<uid>_<random>: the newest private one of the caller is used."""
    uid = os.getuid() if uid is None else uid
    environ = os.environ if environ is None else environ
    name = environ.get("KRB5CCNAME", "")
    if name.startswith("FILE:") or name.startswith("/"):
        return name if name.startswith("FILE:") else f"FILE:{name}"
    found = []
    for directory in dirs:
        try:
            entries = list(os.scandir(directory))
        except OSError:
            continue
        for entry in entries:
            if entry.name != f"krb5cc_{uid}" and not entry.name.startswith(f"krb5cc_{uid}_"):
                continue
            try:
                info = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode) and info.st_uid == uid and not info.st_mode & 0o077:
                found.append((info.st_mtime, entry.path))
    return f"FILE:{max(found)[1]}" if found else ""


def progress_writer(path, uid, out):
    """out() that also appends each line to the caller's progress file (the Control Center shows the last one).
    The file must already exist, belong to the caller and be private: root never creates or follows it."""
    if not path:
        return out
    try:
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW)
    except OSError as error:
        raise MigrationError(f"progress file: {error.strerror}") from error
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != uid or info.st_mode & 0o077:
        os.close(fd)
        raise MigrationError("progress file: not a private file of the technician")
    stream = os.fdopen(fd, "a", encoding="utf-8")

    def write(line):
        out(line)
        try:
            stream.write(line.replace("\n", " ") + "\n")
            stream.flush()
        except OSError:
            pass
    return write


def caller_uid():
    for key in ("PKEXEC_UID", "SUDO_UID"):
        if os.environ.get(key, "").isdigit():
            return int(os.environ[key])
    return os.getuid()


def windows_to_share(path):
    r"""C:\Users\a\Documents → Users/a/Documents (path inside C$); None for other drives or network folders."""
    path = (path or "").strip().replace("/", "\\")
    match = re.fullmatch(r"[Cc]:\\(.+?)\\?", path)
    if not match:
        return None
    parts = [p for p in match.group(1).split("\\") if p]
    if not parts or any(p in (".", "..") or re.search(r"[\x00-\x1f*?\"<>|:]", p) for p in parts):
        return None
    return "/".join(parts)


def smb_url(unc):
    r"""\\server\share\folder → smb://server/share/folder (spaces and other characters escaped)."""
    from urllib.parse import quote
    match = re.fullmatch(r"\\\\([A-Za-z0-9.-]+)\\(.+)", (unc or "").strip().rstrip("\\"))
    if not match or re.search(r"[\x00-\x1f]", match.group(2)):
        return None
    return f"smb://{match.group(1).lower()}/" + "/".join(quote(p) for p in match.group(2).split("\\") if p)


def printer_share(unc):
    r"""\\server\printer → (server, printer) or None."""
    match = re.fullmatch(r"\\\\([A-Za-z0-9.-]{1,253})\\([^\\/\x00-\x1f\"]{1,200})", (unc or "").strip())
    return (match.group(1).lower(), match.group(2)) if match else None


def queue_name(server, printer):
    """CUPS queue name for a shared printer: Kyocera 3554ci on PRN01 → Kyocera_3554ci_prn01."""
    name = re.sub(r"_+", "_", re.sub(r"[^A-Za-z0-9_-]+", "_", f"{printer}_{server.split('.')[0]}")).strip("_")
    return name[:100] or "printer"


# ------------------------------------------------------------------ the old PC

class OldPC:
    """The old PC read with the technician's ticket: SMB (C$) and WinRM."""

    def __init__(self, host, ccache, *, technician=None, run=subprocess.run, popen=subprocess.Popen, winrm=None):
        self.host, self.run, self.popen = host, run, popen
        self.technician = technician
        home = "/root"
        if technician is not None:
            try:
                home = pwd.getpwnam(technician).pw_dir
            except KeyError:
                pass
        self.env = {"PATH": "/usr/bin:/usr/sbin", "LC_ALL": "C.UTF-8", "KRB5CCNAME": ccache, "HOME": home}
        self.winrm = winrm

    def smb_args(self, *extra):
        # smbclient runs as the technician: as root, Samba does not use another account's ticket
        # (session setup fails with NT_STATUS_INVALID_PARAMETER, seen live), and the old PC is read with the
        # technician's rights only.
        prefix = ["runuser", "-u", self.technician, "--"] if self.technician else []
        return prefix + ["smbclient", f"//{self.host}/C$", "--use-kerberos=required", "-m", "SMB3",
                         "--client-protection=sign", *extra]

    def smb(self, command):
        result = self.run(self.smb_args("-c", command), env=self.env, stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, timeout=SMB_TIMEOUT)
        text = (result.stdout or "") + (result.stderr or "")
        status = re.findall(r"NT_STATUS_[A-Z_]+", text)
        if result.returncode != 0 or status:
            raise MigrationError(status[-1] if status else (text.strip().splitlines() or ["smbclient failed"])[-1])
        return result.stdout

    def listdir(self, path):
        """[(name, is_dir)] of a folder of C$ (path with /), without . and .."""
        out = self.smb(f'ls "{path.replace("/", chr(92))}\\*"')
        entries = []
        for line in out.splitlines():
            match = re.match(r"^  (.+?)\s+([A-Z]*)\s+\d+\s+\w{3} \w{3}\s+\d+ [\d:]+ \d{4}$", line)
            if match and match.group(1) not in (".", ".."):
                entries.append((match.group(1), "D" in match.group(2)))
        return entries

    def size(self, path):
        """Bytes of a folder of C$ and everything inside it, or None (smbclient du)."""
        try:
            result = self.run(self.smb_args("-c", f'recurse ON; du "{path.replace("/", chr(92))}\\*"'), env=self.env,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=DU_TIMEOUT)
        except subprocess.TimeoutExpired:
            return None
        match = re.findall(r"Total number of bytes: ([0-9]+)", result.stdout or "")
        return int(match[-1]) if match else None

    def exists(self, path):
        try:
            self.smb(f'ls "{path.replace("/", chr(92))}"')
            return True
        except MigrationError:
            return False

    def get(self, path, local):
        self.smb(f'get "{path.replace("/", chr(92))}" "{local}"')

    def tar(self, path):
        """A process writing the folder as a tar stream on its standard output."""
        return self.popen(self.smb_args("-Tc", "-", path.replace("/", "\\")), env=self.env,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def profile(self, windows_account):
        """What WinRM tells about the account on the PC, or None (WinRM off or refused)."""
        from .adadmin import AdminError
        from .adadmin.remote import Remote

        class Profile(Remote):
            SCRIPTS = {"profile": PROFILE_SCRIPT}
        try:
            remote = Profile(self.host, runner=self.winrm)
            os.environ["KRB5CCNAME"] = self.env["KRB5CCNAME"]  # pywinrm's Kerberos reads the default cache
            answer = remote._run("profile", account=windows_account, folders=[f[2] for f in FOLDERS])
        except AdminError as error:
            return None, str(error)
        return (answer[0] if answer else None), ""


def find_profile(pc, sam):
    """The profile folder (in C$) of the account when WinRM cannot tell: Users\\sam, else one Users\\sam.*"""
    names = [name for name, is_dir in pc.listdir("Users") if is_dir]
    exact = [n for n in names if n.lower() == sam.lower()]
    if exact:
        return f"Users/{exact[0]}"
    near = [n for n in names if n.lower().startswith(sam.lower() + ".")]
    if len(near) == 1:
        return f"Users/{near[0]}"
    raise MigrationError(f"no single profile folder of {sam} in C:\\Users")


# ------------------------------------------------------------------ bookmarks

def _chromium_tree(node, depth=0, count=None):
    count = count if count is not None else [0]
    if depth > MAX_DEPTH or count[0] >= MAX_BOOKMARKS or not isinstance(node, dict):
        return None
    if node.get("type") == "url":
        url = str(node.get("url") or "")
        if not re.match(r"^(https?|ftp)://", url, re.I) or len(url) > 8192:
            return None
        count[0] += 1
        return {"name": str(node.get("name") or url)[:500], "url": url}
    children = [c for c in (_chromium_tree(x, depth + 1, count) for x in node.get("children") or []) if c]
    return {"name": str(node.get("name") or "")[:500], "children": children} if children else None


def chromium_bookmarks(text):
    """Edge/Chrome "Bookmarks" file → [folder…] (bar, other, mobile), links only."""
    data = json.loads(text)
    roots = data.get("roots") or {}
    out = []
    for key in ("bookmark_bar", "other", "synced"):
        tree = _chromium_tree(roots.get(key))
        if tree:
            out.append(tree)
    return out


def firefox_bookmarks(path):
    """places.sqlite (read-only copy) → [folder…], links only."""
    import sqlite3
    db = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)
    try:
        rows = db.execute("SELECT b.id, b.parent, b.type, b.title, p.url FROM moz_bookmarks b "
                          "LEFT JOIN moz_places p ON p.id = b.fk ORDER BY b.parent, b.position").fetchall()
    finally:
        db.close()
    children = {}
    for row in rows:
        children.setdefault(row[1], []).append(row)
    count = [0]

    def build(row, depth):
        bid, _parent, kind, title, url = row
        if depth > MAX_DEPTH or count[0] >= MAX_BOOKMARKS:
            return None
        if kind == 1:
            if not url or not re.match(r"^(https?|ftp)://", url, re.I) or len(url) > 8192:
                return None
            count[0] += 1
            return {"name": (title or url)[:500], "url": url}
        if kind == 2:
            items = [c for c in (build(r, depth + 1) for r in children.get(bid, [])) if c]
            return {"name": (title or "")[:500], "children": items} if items else None
        return None
    roots = [r for r in rows if r[1] == 1 and r[2] == 2]  # menu, toolbar, unfiled, mobile under the root (id 1)
    return [t for t in (build(r, 1) for r in roots) if t]


def count_links(trees):
    return sum(count_links(t["children"]) if "children" in t else 1 for t in trees)


# ------------------------------------------------------------------ programs

def classify_apps(apps):
    """Programs of the old PC → ([(name, version, where, detail)], number of system components)."""
    from . import wine_apps
    rows, system = [], 0
    for app in apps or []:
        name = str(app.get("name") or "").strip()
        if not name:
            continue
        if SYSTEM_APPS.search(name):
            system += 1
            continue
        profile = next((wine_apps.profile(pid) for pattern, pid in APP_PROFILES if re.search(pattern, name, re.I)),
                       None)
        if profile is None:
            where, detail = "vm", "no profile: Windows VM, or try it with Wine"
        elif profile.get("web"):
            where, detail = "web", profile["web"]["url"]
        elif profile["engine"] == "wine":
            where = "wine"
            detail = ("one click in the catalog" if profile.get("download") else "Wine profile") + (
                f"; on Linux: {profile['native']}" if profile.get("native") else "")
        else:
            where, detail = "vm", profile.get("reason", "")
        rows.append((name, str(app.get("version") or ""), where, detail))
    return rows, system


# ------------------------------------------------------------------ the migration (root)

def _xdg_kind_dirs():
    return {kind: key for kind, key, _v, _d in FOLDERS}


def human_size(size):
    for unit in ("bytes", "KiB", "MiB", "GiB"):
        if size < 1024 or unit == "GiB":
            return f"{size:.0f} {unit}" if unit == "bytes" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TiB"


def plan(pc, sam, windows_account, parts, profile_info):
    """What would be copied: {"profile", "folders": [(kind, share path)], "skipped": [...], "drives", "printers",
    "default", "apps", "notes"}"""
    notes = []
    info = profile_info or {}
    profile = windows_to_share(info.get("profile", "")) if info else None
    if profile is None:
        profile = find_profile(pc, sam)
    folders, skipped = [], []
    redirected = info.get("folders") or {}
    for kind, _key, value, default in FOLDERS:
        where = redirected.get(value)
        if where and not windows_to_share(where):
            skipped.append((kind, where))  # on a server (folder redirection) or another drive: already reachable
            continue
        folders.append((kind, windows_to_share(where) if where else f"{profile}/{default}"))
    if info.get("loaded"):
        notes.append("the user is signed in on the old PC: files open there may be copied as they were last saved")
    return {"profile": profile, "folders": folders if "files" in parts else [], "skipped": skipped,
            "drives": [d for d in info.get("drives") or [] if smb_url(d.get("path"))] if "drives" in parts else [],
            "printers": [p for p in info.get("printers") or [] if printer_share(p)] if "printers" in parts else [],
            "default": (info.get("default") or "").split(",")[0], "apps": info.get("apps") or [],
            "notes": notes}


def _receiver(user, *args, run=subprocess.run, popen=None, stdin=None):
    argv = ["runuser", "-u", user.pw_name, "--", COMMAND, "migrate-receive", *args]
    env = {"PATH": "/usr/bin", "HOME": user.pw_dir, "USER": user.pw_name, "LANG": os.environ.get("LANG", "C.UTF-8")}
    if popen:
        return popen(argv, env=env, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return run(argv, env=env, input=stdin, capture_output=True, text=True, timeout=300)


def copy_folder(pc, user, kind, path, *, popen=subprocess.Popen, outlook=False):
    """One folder of the old PC into the user's matching folder; the receiver's summary (dict)."""
    source = pc.tar(path)
    receiver = _receiver(user, "files", kind, path, *(["--outlook"] if outlook else []), popen=popen,
                         stdin=source.stdout)
    source.stdout.close()
    try:
        out, err = receiver.communicate(timeout=COPY_TIMEOUT)
        source_err = source.stderr.read().decode("utf-8", "replace") if source.stderr else ""
        source.wait(timeout=60)
    except subprocess.TimeoutExpired as error:
        source.kill()
        receiver.kill()
        raise MigrationError(f"copy of {kind} took too long") from error
    status = re.findall(r"NT_STATUS_[A-Z_]+", source_err)
    try:
        summary = json.loads((out or b"").decode("utf-8", "replace").strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError):
        message = (err or b"").decode("utf-8", "replace").strip().splitlines()
        raise MigrationError(f"copy of {kind}: {message[-1] if message else 'no answer'}") from None
    if status and status[-1] not in ("NT_STATUS_NO_SUCH_FILE", "NT_STATUS_OBJECT_NAME_NOT_FOUND"):
        summary["warning"] = status[-1]
    return summary


def read_bookmarks(pc, profile, technician):
    """collect_bookmarks in a private folder that smbclient (running as the technician) can write into."""
    temporary = tempfile.mkdtemp(prefix="oe-migrate-")
    try:
        if pc.technician:
            os.chown(temporary, technician, -1)
        return collect_bookmarks(pc, profile, temporary, owner=technician if pc.technician else None)
    finally:
        shutil.rmtree(temporary, ignore_errors=True)


def _copied(local, owner):
    """A file smbclient wrote: regular, not a link, of the reader (root reads it: no link to another file)."""
    info = os.lstat(local)
    if not stat.S_ISREG(info.st_mode) or (owner is not None and info.st_uid != owner):
        raise OSError(f"{local}: not the copied file")
    return local


def collect_bookmarks(pc, profile, temporary, owner=None):
    """[(browser, trees)] read from the old PC (copied into a private folder, parsed there)."""
    found = []
    for browser, relative in CHROMIUM_BROWSERS:
        try:  # Default and the other profiles of the browser (Profile 1, …: e.g. a work account in Edge)
            names = [n for n, is_dir in pc.listdir(f"{profile}/{relative}") if is_dir and CHROMIUM_PROFILE.fullmatch(n)]
        except MigrationError:
            names = ["Default"]
        names = sorted(names, key=lambda n: (n != "Default", n))[:5]
        for index, name in enumerate(names):
            local = Path(temporary) / f"{browser}-{index}.json"
            try:
                pc.get(f"{profile}/{relative}/{name}/Bookmarks", str(local))
                trees = chromium_bookmarks(_copied(local, owner).read_text(encoding="utf-8", errors="replace"))
            except (MigrationError, OSError, ValueError):
                continue
            if trees:
                found.append((browser if name == "Default" else f"{browser} ({name})", trees))
    try:
        firefox = [name for name, is_dir in pc.listdir(f"{profile}/{FIREFOX_PROFILES}") if is_dir]
    except MigrationError:
        firefox = []
    for index, name in enumerate(firefox[:5]):
        local = Path(temporary) / f"firefox-{index}.sqlite"
        try:
            pc.get(f"{profile}/{FIREFOX_PROFILES}/{name}/places.sqlite", str(local))
            trees = firefox_bookmarks(_copied(local, owner))
        except Exception:  # a locked or damaged database: skipped, reported as no bookmarks
            continue
        if trees:
            label = "Firefox" if len(firefox) == 1 else f"Firefox ({name.split('.', 1)[-1]})"
            if any(label == used for used, _trees in found):
                label = f"Firefox ({name})"  # two profiles named alike: the folder name tells them apart
            found.append((label, trees))
    return found


def add_printers(printers, old_pc, *, run=subprocess.run, ppd=None):
    """CUPS queues for the user's shared printers (oe-smb backend, Kerberos of whoever prints); [(unc, queue, error)]"""
    from . import enterprise_services
    if ppd is None:
        try:
            text = Path(enterprise_services.RDP_CONFIG).read_text(encoding="utf-8")
            ppd = PPDS[enterprise_services.rdp_parse(text)["printer_format"]]
        except (OSError, ValueError, KeyError):
            ppd = PPDS["postscript"]  # the format chosen for Remote Desktop printers, else PostScript
    done = []
    existing = run(["lpstat", "-v"], capture_output=True, text=True, timeout=30).stdout
    for unc in printers:
        server, printer = printer_share(unc)
        uri = f"oe-smb://{server}/{printer}"
        name = queue_name(server, printer)
        same = re.search(rf"^device for (\S+): {re.escape(uri)}$", existing, re.M)
        if same:
            done.append((unc, same.group(1), ""))
            continue
        base, index = name, 2
        while re.search(rf"^device for {re.escape(name)}:", existing, re.M):
            name, index = f"{base}_{index}", index + 1
        result = run(["lpadmin", "-p", name, "-E", "-v", uri, "-m", ppd, "-o", "auth-info-required=negotiate",
                      "-o", "printer-is-shared=false", "-D", f"{printer} ({server.split('.')[0]})",
                      "-L", f"Migrated from {old_pc}"], capture_output=True, text=True, timeout=60)
        done.append((unc, name, "" if result.returncode == 0 else (result.stderr.strip() or "lpadmin failed")))
    return done


def log(technician, user, old_pc, outcome, **counts):
    import syslog
    fields = " ".join(f"{k}={v}" for k, v in counts.items())
    syslog.openlog(IDENT, 0, syslog.LOG_USER)
    syslog.syslog(syslog.LOG_NOTICE, f'event={outcome} technician_uid={technician} user="{user}" '
                                     f'from="{old_pc}" {fields}'.strip())


def migrate(old_pc, user_name, ccache, *, parts=PARTS, dry_run=False, outlook=False, progress=None, out=print,
            run=subprocess.run,
            popen=subprocess.Popen, winrm=None, getpwnam=pwd.getpwnam, domain=None, workgroup=None, uid=None):
    """The whole migration (as root). Returns 0 when everything was moved, 1 with errors."""
    if domain is None or workgroup is None:
        domain, workgroup = _domain()
    technician = caller_uid() if uid is None else uid
    out = progress_writer(progress, technician, out)
    host = computer_name(old_pc, domain)
    sam, windows_account, omarchy_name = account(user_name, domain, workgroup)
    user = target_user(omarchy_name, getpwnam=getpwnam)
    cache = ticket_cache(ccache, technician)
    unknown = set(parts) - set(PARTS)
    if unknown:
        raise MigrationError(f"unknown parts: {', '.join(sorted(unknown))}")
    try:
        reader = pwd.getpwuid(technician).pw_name if technician != os.getuid() else None
    except KeyError as error:
        raise MigrationError(f"the technician's account (uid {technician}) is not known on this PC") from error
    pc = OldPC(host, cache, technician=reader, run=run, popen=popen, winrm=winrm)
    out(f"Old PC: {host} · account {windows_account} → {user.pw_name} ({user.pw_dir})")
    info, why = pc.profile(windows_account)
    if info is None:
        out(f"WinRM not available ({why}): files and bookmarks only, from C:\\Users")
    try:
        p = plan(pc, sam, windows_account, set(parts), info)
    except MigrationError as error:
        raise MigrationError(f"C$ of {host}: {error}") from error
    out(f"Profile: C:\\{p['profile'].replace('/', chr(92))}")
    total = 0
    for kind, path in p["folders"]:
        size = pc.size(path) if dry_run else None
        total += size or 0
        out(f"  {kind}: C:\\{path.replace('/', chr(92))}" + (f" — {human_size(size)}" if size is not None else ""))
    if dry_run and total:
        out(f"  total: {human_size(total)}" + ("" if outlook else " (Outlook data files .pst/.ost included in the "
                                                                 "sizes, not copied)"))
    for kind, where in p["skipped"]:
        out(f"  {kind}: {where} (on a server or another drive: not copied)")
    for note in p["notes"]:
        out(f"Note: {note}")
    out(f"Network drives: {len(p['drives'])}, shared printers: {len(p['printers'])}")
    bookmarks = []
    if "bookmarks" in parts:
        bookmarks = read_bookmarks(pc, p["profile"], technician)
        for browser, trees in bookmarks:
            out(f"Bookmarks of {browser}: {count_links(trees)}")
        if not bookmarks:
            out("Bookmarks: none found (Edge, Chrome, Firefox)")
    if dry_run:
        out("Dry run: nothing copied.")
        return 0
    errors, report = 0, {"old_pc": host, "account": windows_account, "folders": [], "skipped": p["skipped"],
                         "drives": p["drives"], "printers": [], "bookmarks": [], "apps": [], "system_apps": 0,
                         "default_printer": ""}
    copied = renamed = 0
    for kind, path in p["folders"]:
        if not pc.exists(path):
            continue
        out(f"Copying {kind}…")
        try:
            summary = copy_folder(pc, user, kind, path, popen=popen, outlook=outlook)
        except MigrationError as error:
            errors += 1
            out(f"  {error}")
            report["folders"].append({"kind": kind, "error": str(error)})
            continue
        copied += summary.get("files", 0)
        renamed += summary.get("renamed", 0)
        out(f"  {summary.get('files', 0)} files, {summary.get('bytes', 0) // 1048576} MiB, "
            f"{summary.get('renamed', 0)} renamed (a file with that name was already there), "
            f"{summary.get('skipped', 0)} skipped"
            + (f", {summary['outlook']} Outlook data files not copied" if summary.get("outlook") else "")
            + (f", {summary['warning']}" if summary.get("warning") else ""))
        report["folders"].append(dict(summary, kind=kind))
    report["bookmarks"] = bookmarks
    if p["printers"]:
        for unc, queue, error in add_printers(p["printers"], host, run=run):
            if error:
                errors += 1
                out(f"Printer {unc}: {error}")
            else:
                out(f"Printer {unc} → queue {queue}")
                report["printers"].append({"unc": unc, "queue": queue})
                if p["default"].lower() == unc.lower():
                    report["default_printer"] = queue
    if "apps" in parts:
        report["apps"], report["system_apps"] = classify_apps(p["apps"])
    result = _receiver(user, "settings", run=run, stdin=json.dumps(report))
    if result.returncode != 0:
        errors += 1
        out(f"Settings: {(result.stderr or '').strip().splitlines()[-1:] or 'failed'}")
    else:
        for line in (result.stdout or "").strip().splitlines():
            out(line)
    log(technician, user.pw_name, host, "migrated" if not errors else "migrated-with-errors", files=copied,
        renamed=renamed, bookmarks=sum(count_links(t) for _b, t in report["bookmarks"]),
        drives=len(p["drives"]), printers=len(report["printers"]), apps=len(report["apps"]))
    out("Done." if not errors else f"Done with {errors} problem(s): see above.")
    return 1 if errors else 0


def _domain():
    """(DNS domain, NetBIOS name) of this PC's domain, from smb.conf."""
    text = Path("/etc/samba/smb.conf").read_text(encoding="utf-8", errors="replace")
    realm = re.search(r"^\s*realm\s*=\s*(\S+)", text, re.M | re.I)
    workgroup = re.search(r"^\s*workgroup\s*=\s*(\S+)", text, re.M | re.I)
    if not realm or not workgroup:
        raise MigrationError("this PC is not in a domain")
    return realm.group(1).lower(), workgroup.group(1).upper()


# ------------------------------------------------------------------ the receiving side (as the user)

def user_dir(key, home=None):
    """A folder of the user (XDG user-dirs, e.g. Documenti), created if missing."""
    home = Path(home or Path.home())
    path = home / XDG_DEFAULTS[key]
    config = home / ".config/user-dirs.dirs"
    try:
        for line in config.read_text(encoding="utf-8").splitlines():
            match = re.fullmatch(rf'XDG_{key}_DIR="\$HOME/([^"]+)"', line.strip())
            if match and ".." not in match.group(1).split("/"):
                path = home / match.group(1)
    except OSError:
        pass
    path.mkdir(parents=True, exist_ok=True)
    return path


def free_name(path):
    """path, or "name (Windows).ext", "name (Windows 2).ext"… when a file is already there."""
    if not os.path.lexists(path):
        return path, False
    stem, suffix = path.stem, path.suffix
    for index in range(1, 1000):
        label = "Windows" if index == 1 else f"Windows {index}"
        candidate = path.with_name(f"{stem} ({label}){suffix}")
        if not os.path.lexists(candidate):
            return candidate, True
    raise OSError("too many files with the same name")


def receive_files(stream, kind, prefix, *, home=None, outlook=False):
    """Writes a tar stream of a Windows folder into the user's matching folder: regular files and folders only,
    names checked, no file replaced. Returns the summary."""
    import tarfile
    key = _xdg_kind_dirs()[kind]
    destination = user_dir(key, home).resolve()
    strip = [p.lower() for p in PurePosixPath(prefix).parts]
    summary = {"files": 0, "bytes": 0, "renamed": 0, "skipped": 0, "folder": str(destination)}
    try:
        tar = tarfile.open(fileobj=stream, mode="r|")
    except tarfile.ReadError as error:
        raise ValueError("no data came from the old PC") from error
    with tar:
        try:
            for member in tar:
                parts = [p for p in member.name.replace("\\", "/").split("/") if p not in ("", ".")]
                if [p.lower() for p in parts[:len(strip)]] == strip:
                    parts = parts[len(strip):]
                if (not parts or any(p == ".." or "\x00" in p or len(p) > 255 for p in parts)
                        or not (member.isfile() or member.isdir())):
                    summary["skipped"] += 1 if parts and not member.isdir() else 0
                    continue
                if member.isdir():
                    (destination.joinpath(*parts)).mkdir(parents=True, exist_ok=True)
                    continue
                name = parts[-1]
                if name.lower() in SKIPPED_NAMES or name.startswith("~$") or name.lower().endswith(SKIPPED_SUFFIXES):
                    summary["skipped"] += 1
                    continue
                if not outlook and name.lower().endswith(OUTLOOK_SUFFIXES):
                    summary["outlook"] = summary.get("outlook", 0) + 1
                    continue
                folder = destination.joinpath(*parts[:-1])
                folder.mkdir(parents=True, exist_ok=True)
                if not folder.resolve().is_relative_to(destination):
                    summary["skipped"] += 1
                    continue
                path, was_renamed = free_name(folder / name)
                source = tar.extractfile(member)
                with source, open(path, "xb") as out:
                    shutil.copyfileobj(source, out, 1 << 20)
                os.utime(path, (member.mtime, member.mtime))
                summary["files"] += 1
                summary["bytes"] += member.size
                summary["renamed"] += int(was_renamed)
        except tarfile.TarError as error:
            raise ValueError(f"the copy was interrupted: {error}") from error
    return summary


DESKTOP_BROWSERS = {"google-chrome.desktop": "chrome", "chromium.desktop": "chromium"}


def default_browser(home):
    """chrome / chromium from the user's mimeapps.list (Omarchy sets it), or None."""
    try:
        text = (home / ".config/mimeapps.list").read_text(encoding="utf-8")
    except OSError:
        return None
    match = re.search(r"^x-scheme-handler/https=([^;\s]+)", text, flags=re.M)
    return DESKTOP_BROWSERS.get(match.group(1)) if match else None


def browser_targets(home):
    """Bookmark files to merge into: of every browser already used (profile Default), and always of the default
    browser, created when the browser has no bookmarks yet."""
    chosen = default_browser(home)
    targets = []
    for name, relative in OMARCHY_BROWSERS:
        path = home / relative
        if path.exists() or path.parent.joinpath("Preferences").exists() or name == chosen:
            targets.append(path)
    return targets or [home / OMARCHY_BROWSERS[0][1]]


def _browser_running(names=("chromium", "chrome")):
    me = os.getuid()
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if entry.stat().st_uid == me and (entry / "comm").read_text().strip() in names:
                return True
        except OSError:
            continue
    return False


def merge_into_chromium(path, folders):
    """Adds folders ([(title, trees)]) to the bookmark bar of a Chromium/Chrome "Bookmarks" file (created if
    missing). The checksum is dropped: the browser recomputes it."""
    import uuid
    path = Path(path)
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
    else:
        data = {"roots": {"bookmark_bar": {"children": [], "name": "Bookmarks bar", "type": "folder"},
                          "other": {"children": [], "name": "Other bookmarks", "type": "folder"},
                          "synced": {"children": [], "name": "Mobile bookmarks", "type": "folder"}},
                "version": 1}
    data.pop("checksum", None)
    for index, key in enumerate(("bookmark_bar", "other", "synced"), start=1):
        root = data["roots"].setdefault(key, {"children": [], "name": key, "type": "folder"})
        if not root.get("id"):
            root["id"] = str(index)
    ids = [0]

    def walk(node):
        if isinstance(node, dict):
            if str(node.get("id", "")).isdigit():
                ids.append(int(node["id"]))
            for child in node.get("children") or []:
                walk(child)
    for root in data["roots"].values():
        walk(root)
    next_id = [max(ids) + 1]
    stamp = str(int((time.time() + 11644473600) * 1000000))

    def node(tree):
        item = {"id": str(next_id[0]), "guid": str(uuid.uuid4()), "date_added": stamp, "name": tree["name"]}
        next_id[0] += 1
        if "url" in tree:
            return dict(item, type="url", url=tree["url"])
        return dict(item, type="folder", date_modified=stamp, children=[node(c) for c in tree["children"]])
    bar = data["roots"]["bookmark_bar"]
    for title, trees in folders:
        bar.setdefault("children", []).append(node({"name": title, "children": trees}))
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".oe-migration")
    temporary.write_text(json.dumps(data, indent=3, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, path)


def bookmarks_html(folders):
    """Netscape bookmark file (any browser imports it)."""
    from html import escape
    lines = ["<!DOCTYPE NETSCAPE-Bookmark-file-1>", '<META HTTP-EQUIV="Content-Type" CONTENT="text/html; charset=UTF-8">',
             "<TITLE>Bookmarks</TITLE>", "<H1>Bookmarks</H1>", "<DL><p>"]

    def add(tree, depth):
        pad = "    " * depth
        if "url" in tree:
            lines.append(f'{pad}<DT><A HREF="{escape(tree["url"])}">{escape(tree["name"])}</A>')
        else:
            lines.append(f"{pad}<DT><H3>{escape(tree['name'])}</H3>")
            lines.append(f"{pad}<DL><p>")
            for child in tree["children"]:
                add(child, depth + 1)
            lines.append(f"{pad}</DL><p>")
    for title, trees in folders:
        add({"name": title, "children": trees}, 1)
    lines.append("</DL><p>")
    return "\n".join(lines) + "\n"


def add_drive_bookmarks(drives, home=None):
    """Mapped drives → bookmarks of the file manager (GTK bookmarks, read by Folio): "smb://… Z: name"."""
    home = Path(home or Path.home())
    path = home / ".config/gtk-3.0/bookmarks"
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    present = {line.split(" ", 1)[0] for line in lines}
    added = 0
    for drive in drives:
        url = smb_url(drive.get("path"))
        if not url or url in present:
            continue
        letter = re.sub(r"[^A-Za-z]", "", str(drive.get("letter") or ""))[:1].upper()
        label = PureWindowsPath(drive["path"].rstrip("\\")).name or url
        lines.append(f"{url} {letter + ': ' if letter else ''}{label}".strip())
        present.add(url)
        added += 1
    if added:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return added


# Browser passwords are encrypted on Windows with a key of the user's own sign-in (DPAPI): the technician cannot
# read them, and the migration does not try. The user moves them in two minutes.
PASSWORDS_HELP = """Browser passwords (not moved: Windows encrypts them with your own sign-in)
  1. On the old PC, in Edge: Settings → Profiles → Passwords → ⋯ → Export passwords (a .csv file;
     in Chrome: Settings → Passwords → Export passwords).
  2. Here, in Chromium or Chrome: open chrome://password-manager/settings → Import passwords → choose the .csv.
  3. Delete the .csv everywhere (the old PC, the USB key or share, this PC): it holds the passwords in clear text.
  With browser sync (Microsoft or Google account) or a company password manager, sign in there instead."""

def report_text(report, results):
    where_names = {"wine": "Wine on Omarchy", "web": "web app on Omarchy", "vm": "Windows VM"}
    lines = [f"Migration from {report['old_pc']} ({report['account']}) — {time.strftime('%d/%m/%Y %H:%M')}", ""]
    lines.append("Folders")
    for folder in report["folders"]:
        if folder.get("error"):
            lines.append(f"  {folder['kind']}: NOT copied — {folder['error']}")
        else:
            lines.append(f"  {folder['kind']}: {folder['files']} files into {folder['folder']}"
                         + (f", {folder['renamed']} renamed as \"… (Windows)\"" if folder.get("renamed") else "")
                         + (f"; {folder['outlook']} Outlook data files (.pst/.ost) not copied: the mail stays on the "
                            "mail server" if folder.get("outlook") else "")
                         + (f"; some files could not be read ({folder['warning']}: open or locked on the old PC?)"
                            if folder.get("warning") else ""))
    for kind, where in report["skipped"]:
        lines.append(f"  {kind}: {where} — on a server or another drive, not copied")
    lines += ["", "Bookmarks"] + [f"  {line}" for line in results["bookmarks"] or ["none found"]]
    lines += ["", "Network drives (bookmarks of the file manager)"]
    lines += [f"  {d.get('letter', '')}: {d['path']}" for d in report["drives"]] or ["  none"]
    lines += ["", "Printers"]
    lines += [f"  {p['unc']} → {p['queue']}" + (" (default)" if p["queue"] == report.get("default_printer") else "")
              for p in report["printers"]] or ["  none"]
    lines += ["", "Programs of the old PC"]
    for name, version, where, detail in report["apps"]:
        lines.append(f"  {name} {version}".rstrip() + f" — {where_names.get(where, where)}" + (f": {detail}" if detail else ""))
    if report.get("system_apps"):
        lines.append(f"  (+ {report['system_apps']} Windows components, drivers and runtimes)")
    lines += ["", PASSWORDS_HELP]
    return "\n".join(lines) + "\n"


def receive_settings(report, *, home=None, run=subprocess.run, browser_running=_browser_running):
    """Bookmarks, drives, default printer and the report, written as the user. Returns lines for the technician."""
    home = Path(home or Path.home())
    out = []
    folders = [(f"From Windows ({browser})", trees) for browser, trees in report.get("bookmarks") or []]
    results = {"bookmarks": []}
    if folders:
        documents = user_dir("DOCUMENTS", home)
        html, _renamed = free_name(documents / "Bookmarks from Windows.html")
        html.write_text(bookmarks_html(folders), encoding="utf-8")
        results["bookmarks"].append(f"all bookmarks in {html} (to import into any browser)")
        if browser_running():
            results["bookmarks"].append("the browser was open (Chrome also stays open in the background with no window: "
                                        "menu ⋮ → Exit): import the HTML file from chrome://settings/importData, "
                                        "or close the browser and move the bookmarks again")
        else:
            targets = browser_targets(home)
            for target in targets:
                try:
                    merge_into_chromium(target, folders)
                    results["bookmarks"].append(f"added to the bookmark bar of {target.parent.parent.name}")
                except (OSError, ValueError, KeyError) as error:
                    results["bookmarks"].append(f"{target}: {error}")
        out.extend(results["bookmarks"])
    added = add_drive_bookmarks(report.get("drives") or [], home)
    if added:
        out.append(f"{added} network drive(s) added to the file manager")
    if report.get("default_printer"):
        run(["lpoptions", "-d", report["default_printer"]], capture_output=True, text=True, timeout=30)
        out.append(f"default printer: {report['default_printer']}")
    documents = user_dir("DOCUMENTS", home)
    path, _renamed = free_name(documents / f"Migration from {report['old_pc'].split('.')[0].upper()}.txt")
    path.write_text(report_text(report, results), encoding="utf-8")
    out.append(f"report: {path}")
    return out
