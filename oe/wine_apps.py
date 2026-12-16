# SPDX-License-Identifier: MIT
"""Windows apps run on Omarchy itself with Wine (no VM): one Wine prefix per app.

Runtime ("wine_runtime" of the Group Policy): "system" (default) = the Wine of the Arch repository (wine, wine-mono,
wine-gecko, winetricks): signed packages, nothing downloaded at run time; an update of the wine package may change how
an app behaves (the Wine version used at install time is recorded and shown). "umu" = umu-launcher with a Proton build
pinned at install time, isolated from system updates; it needs the Steam Linux Runtime from repo.steampowered.com, which
many company firewalls block (application "Steam", category "Game").

The engine of each app (Wine, Windows VM or automatic) is chosen per app and may be decided centrally by Group
Policy (Computer Configuration > Administrative Templates > Omarchy Enterprise > Windows apps), written by
`omarchy-enterprise gpupdate` to POLICY. Everything else is per user; nothing here needs root.

Profiles say honestly which programs work with Wine and which need the Windows VM (Microsoft 365, Teams,
anti-cheat or DRM). Installers come from a file chosen by the user, from the shared folder set by the administrator
(Group Policy), or, for the profiles of the catalog, from their maker's official address: the version, the size and
the SHA-256 of each file are fixed here and a download that differs is deleted unused. Group Policy can forbid
downloads (allow_download). winetricks downloads .NET Framework from Microsoft for the .NET profile.
"""
from __future__ import annotations

import fnmatch
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.parse import urlparse

POLICY = "/etc/omarchy-enterprise/windows-apps-policy.json"
ENGINES = ("auto", "wine", "vm")
RUNTIMES = ("system", "umu")
INSTALL_TIMEOUT = 1800
UNC = re.compile(r"\\\\([A-Za-z0-9][A-Za-z0-9.-]{0,252})\\([^\\/\x00-\x1f]{1,80})((?:\\[^\\/\x00-\x1f]{1,255})*)\\?")

# engine: "wine" = works with Wine, "vm" = needs the Windows VM. tested: tried on Omarchy Enterprise (the others are
# reported working by the Wine community, with switches and paths from their makers' documentation: to be tried).
# web: a web app of the maker that does the job on Omarchy (preferred to the VM; added with omarchy-webapp-install).
# installer: file name patterns looked for in the shared folder; silent: switches of an unattended install (.msi:
# msiexec /qn); programs: where the program lands in the prefix (the first one present is used); native: a Linux
# program doing the same job. download: the installer at its maker's official address, with the size and SHA-256
# published by the maker (GitHub release digest or the maker's checksum file; Sumatra PDF publishes none: the
# SHA-256 of the file served over HTTPS by its official site).
PROFILES = (
    {"id": "7zip", "name": "7-Zip", "engine": "wine", "tested": True, "installer": ["7z*-x64.exe", "7z*.exe"], "silent": ["/S"],
     "download": {"version": "26.06", "url": "https://github.com/ip7z/7zip/releases/download/26.06/7z2606-x64.exe",
                  "sha256": "9b697f65ecc2d9b0152f5ee96d72dde522a7827690349d9307935dacf40f42ec", "size": 1659704},
     "programs": ["C:\\Program Files\\7-Zip\\7zFM.exe", "C:\\Program Files (x86)\\7-Zip\\7zFM.exe"],
     "native": "7-Zip for Linux (7zip) or File Roller"},
    {"id": "putty", "name": "PuTTY", "engine": "wine", "tested": True, "installer": ["putty-64bit-*-installer.msi", "putty-*.msi"],
     "silent": [],
     "download": {"version": "0.85", "url": "https://the.earth.li/~sgtatham/putty/0.85/w64/putty-64bit-0.85-installer.msi",
                  "sha256": "2213ebacf962b709411d654a40087508a694756bc4e41c5a1c24ad86596b2511", "size": 3846144},
     "programs": ["C:\\Program Files\\PuTTY\\putty.exe", "C:\\Program Files (x86)\\PuTTY\\putty.exe"],
     "native": "PuTTY for Linux (putty) or the terminal's ssh"},
    {"id": "winscp", "name": "WinSCP", "engine": "wine", "installer": ["WinSCP-*-Setup.exe"],
     "silent": ["/VERYSILENT", "/ALLUSERS", "/NORESTART"],
     "programs": ["C:\\Program Files (x86)\\WinSCP\\WinSCP.exe", "C:\\Program Files\\WinSCP\\WinSCP.exe"],
     "native": "FileZilla, or the file manager (sftp://)"},
    {"id": "notepadpp", "name": "Notepad++", "engine": "wine", "installer": ["npp.*.Installer.x64.exe", "npp.*.Installer.exe"],
     "download": {"version": "8.9.9.1", "url": "https://github.com/notepad-plus-plus/notepad-plus-plus/releases/download/v8.9.9.1/npp.8.9.9.1.Installer.x64.exe",
                  "sha256": "ce3267f5c4e7e42f847e00f4b20234da6150647203033cdde34a69593efc3152", "size": 7048536},
     "silent": ["/S"], "programs": ["C:\\Program Files\\Notepad++\\notepad++.exe",
                                    "C:\\Program Files (x86)\\Notepad++\\notepad++.exe"],
     "native": "the Omarchy editors"},
    {"id": "keepass", "name": "KeePass 2", "engine": "wine", "installer": ["KeePass-2.*-Setup.exe"],
     "silent": ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"],
     "programs": ["C:\\Program Files\\KeePass Password Safe 2\\KeePass.exe",
                  "C:\\Program Files (x86)\\KeePass Password Safe 2\\KeePass.exe"],
     "native": "KeePassXC (it opens the same .kdbx files)"},
    {"id": "irfanview", "name": "IrfanView", "engine": "wine", "installer": ["iview*_x64_setup.exe", "iview*_setup.exe"],
     "silent": ["/silent"], "programs": ["C:\\Program Files\\IrfanView\\i_view64.exe",
                                         "C:\\Program Files (x86)\\IrfanView\\i_view32.exe",
                                         "C:\\Program Files\\IrfanView\\i_view32.exe"],
     "native": "the Omarchy image viewer"},
    {"id": "winmerge", "name": "WinMerge", "engine": "wine", "installer": ["WinMerge-*-x64-Setup.exe", "WinMerge-*-Setup.exe"],
     "download": {"version": "2.16.60.2", "url": "https://github.com/WinMerge/winmerge/releases/download/v2.16.60.2/WinMerge-2.16.60.2-x64-Setup.exe",
                  "sha256": "7b31e9fe35c8be9537237ba30a6b67941855ff0a47721432cc7dde1743f20b34", "size": 18728120},
     "silent": ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-"],
     "programs": ["C:\\Program Files\\WinMerge\\WinMergeU.exe", "C:\\Program Files (x86)\\WinMerge\\WinMergeU.exe"],
     "native": "Meld"},
    {"id": "sumatra", "name": "Sumatra PDF", "engine": "wine", "installer": ["SumatraPDF-*-64-install.exe", "SumatraPDF-*-install.exe"],
     "download": {"version": "3.6.1", "url": "https://www.sumatrapdfreader.org/dl/rel/3.6.1/SumatraPDF-3.6.1-64-install.exe",
                  "sha256": "1eee71cccd2ea6e94d5bcea54ee2f759844da3e1a0ee2f6045035b1d17b94381", "size": 11075960},
     "silent": ["-s", "-all-users"], "programs": ["C:\\Program Files\\SumatraPDF\\SumatraPDF.exe",
                                                  "C:\\Program Files (x86)\\SumatraPDF\\SumatraPDF.exe"],
     "native": "the Omarchy PDF viewer"},
    {"id": "dotnet", "name": "Older .NET Framework program (4.x)", "engine": "wine", "installer": [],
     "silent": [], "programs": [], "winetricks": ["dotnet48"],
     "note": "installs .NET Framework 4.8 in the app's prefix first (slow, about 10 minutes); most WinForms tools "
             "work, WPF programs often do not"},
    {"id": "microsoft-365", "name": "Microsoft 365 / Office (Word, Excel, Outlook…)", "engine": "vm",
     "reason": "Microsoft 365 activation and its services do not work with Wine"},
    {"id": "teams", "name": "Microsoft Teams", "engine": "vm",
     "reason": "Teams is built on WebView2 and Windows services that Wine does not provide",
     "web": {"name": "Microsoft Teams", "url": "https://teams.cloud.microsoft/",
             "note": "recommended: the Teams web app on Omarchy, with calls, microphone, camera and screen sharing "
                     "(Microsoft makes no Teams app for Linux)"}},
    {"id": "acrobat", "name": "Adobe Acrobat (Reader or Pro)", "engine": "vm",
     "reason": "its protected mode and the Adobe account sign-in do not work reliably with Wine"},
    {"id": "protected", "name": "Programs with anti-cheat, DRM or kernel drivers", "engine": "vm",
     "reason": "they need Windows drivers, which Wine cannot load"},
    {"id": "hardware", "name": "Programs with USB license keys, smart card signing or device drivers", "engine": "vm",
     "reason": "they need Windows drivers, which Wine cannot load"},
)
PORTABLE = "portable"  # a program that runs without installation: copied into C:\\Programs\\<app> of its prefix
MAX_FOLDER_BYTES = 2 * 1024 ** 3
MAX_FOLDER_FILES = 20000
# Programs that need the VM, recognized by file name (also for apps added before the profiles existed)
VM_PROGRAMS = {"winword.exe": "microsoft-365", "excel.exe": "microsoft-365", "powerpnt.exe": "microsoft-365",
               "outlook.exe": "microsoft-365", "onenote.exe": "microsoft-365", "msaccess.exe": "microsoft-365",
               "mspub.exe": "microsoft-365", "olk.exe": "microsoft-365", "teams.exe": "teams", "ms-teams.exe": "teams",
               "acrord32.exe": "acrobat", "acrobat.exe": "acrobat"}


def profile(profile_id):
    for p in PROFILES:
        if p["id"] == profile_id:
            return p
    return None


def profile_of(app):
    """The profile of an app: the one it was installed with, else the one its program name belongs to."""
    found = profile(app.get("profile") or "")
    if found:
        return found
    name = PureWindowsPath(app.get("program") or "").name.lower()
    if name in VM_PROGRAMS:
        return profile(VM_PROGRAMS[name])
    for p in PROFILES:
        if any(PureWindowsPath(x).name.lower() == name for x in p.get("programs", [])):
            return p
    return None


# ------------------------------------------------------------------ the engine of an app

def read_policy(path=None):
    """Group Policy for Windows apps, or None when not configured."""
    try:
        data = json.loads(Path(path or POLICY).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    engines = {str(k).strip().lower(): str(v).strip().lower() for k, v in (data.get("engines") or {}).items()
               if str(v).strip().lower() in ENGINES}
    default = str(data.get("default_engine", "auto")).lower()
    runtime = str(data.get("wine_runtime", "system")).lower()
    return {"default_engine": default if default in ENGINES else "auto",
            "allow_user_choice": data.get("allow_user_choice") is not False,
            "engines": engines, "installer_share": str(data.get("installer_share") or "").strip(),
            "allow_download": data.get("allow_download") is not False,
            "wine_runtime": runtime if runtime in RUNTIMES else "system"}


def engine(app, policy=None, vm_available=True):
    """(engine, source, note): the engine that opens the app ("wine" or "vm") and who chose it ("policy", "user",
    "automatic"). A program that needs the VM never runs with Wine unless Group Policy says so explicitly."""
    p = profile_of(app)
    keys = {k for k in ((app.get("profile") or ""), (p or {}).get("id", ""),
                        PureWindowsPath(app.get("program") or "").name.lower(), app.get("id", "")) if k}
    rule = next((policy["engines"][k] for k in keys if policy and k in policy["engines"]), None)
    chosen, source = "auto", "automatic"
    if rule:
        chosen, source = rule, "policy"
    elif (policy is None or policy["allow_user_choice"]) and app.get("engine") in ("wine", "vm"):
        chosen, source = app["engine"], "user"
    elif policy:
        chosen, source = policy["default_engine"], ("policy" if policy["default_engine"] != "auto" else "automatic")
    note = ""
    if chosen == "auto":
        if p:
            chosen = p["engine"]
        else:
            chosen = "vm" if vm_available else "wine"
    if chosen == "wine" and p and p["engine"] == "vm":
        if source == "policy":
            note = p["reason"]
        else:
            chosen, note = "vm", p["reason"]
    return chosen, source, note


# ------------------------------------------------------------------ Wine prefixes

def tools():
    return {"wine": shutil.which("wine") is not None, "winetricks": shutil.which("winetricks") is not None,
            "umu": shutil.which("umu-run") is not None, "smbclient": shutil.which("smbclient") is not None}


MISSING = {"system": "Wine is not installed (sudo pacman -S wine wine-mono wine-gecko winetricks)",
           "umu": "umu-launcher is not installed (sudo pacman -S umu-launcher)"}


def runtime_for_new_apps(policy=None):
    """The runtime new Wine apps are installed with: the Group Policy's, else the system Wine."""
    return (policy or read_policy() or {}).get("wine_runtime", "system")


def check_runtime(runtime):
    if not tools()["wine" if runtime == "system" else "umu"]:
        raise RuntimeError(MISSING[runtime])


def data_home():
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")


def state_home():
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")


def prefix_dir(app_id):
    return data_home() / "omarchy-enterprise" / "wine" / app_id


def log_path(app_id):
    """What happened at install time (commands and exit codes, the last lines of Wine's output); no environment."""
    return state_home() / "omarchy-enterprise" / "wine" / f"{app_id}.log"


def linux_path(prefix, program):
    """C:\\Program Files\\App\\app.exe → <prefix>/drive_c/Program Files/App/app.exe (C: only)."""
    windows = PureWindowsPath(program)
    if windows.drive.upper() != "C:" or ".." in windows.parts:
        raise ValueError("Wine apps live on drive C: of their prefix")
    return Path(prefix) / "drive_c" / Path(*windows.parts[1:])


def protons():
    """Proton builds downloaded by umu-launcher (newest first)."""
    base = data_home() / "Steam" / "compatibilitytools.d"
    try:
        found = [d for d in base.iterdir() if d.is_dir() and (d / "proton").exists()]
    except OSError:
        return []
    return sorted(found, key=lambda d: d.stat().st_mtime, reverse=True)


def wine_version(*, run=None):
    try:
        done = (run or subprocess.run)(["wine", "--version"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout.strip()[:40] if done.returncode == 0 else ""


def environment(app_id, runtime="system", proton=None, base=None):
    env = dict(os.environ if base is None else base)
    env.update({"WINEPREFIX": str(prefix_dir(app_id)), "WINEDEBUG": "-all"})
    for name in ("PROTONPATH", "GAMEID", "STORE"):
        env.pop(name, None)
    if runtime == "umu":
        env.update({"GAMEID": "umu-default", "STORE": "none", "UMU_HTTP_TIMEOUT": "30"})
        if proton and Path(proton, "proton").exists():
            env["PROTONPATH"] = str(proton)  # pinned: updates of Proton do not change an installed app
    return env


def command(runtime, app_id, program, *args):
    """The command that runs program (a Linux path, or "msiexec"/"wineboot") in the app's prefix."""
    if runtime == "umu":
        if program == "msiexec":  # umu-run wants a file: msiexec.exe of the prefix by its full path
            program = str(linux_path(prefix_dir(app_id), "C:\\windows\\system32\\msiexec.exe"))
        return ["umu-run", str(program), *args]
    return ["wine", str(program), *args]


def installed_program(app):
    """The Linux path of an installed Wine app's program, or None."""
    if not app.get("program"):
        return None
    try:
        path = linux_path(prefix_dir(app["id"]), app["program"])
    except ValueError:
        return None
    return path if path.is_file() else None


# ------------------------------------------------------------------ installers

def check_installer(path):
    path = Path(path)
    if path.suffix.lower() not in (".exe", ".msi") or not path.is_file():
        raise ValueError("choose the program's installer (.exe or .msi)")
    return path


def parse_unc(share):
    """\\\\server\\share\\folder → (server, share, folder) or None (a local folder)."""
    match = UNC.fullmatch((share or "").strip())
    if not match:
        return None
    return match.group(1), match.group(2), match.group(3).strip("\\")


def _smbclient(server, share, folder, command, *, run=subprocess.run, timeout=60):
    args = ["smbclient", f"//{server}/{share}", "--use-kerberos=required"]
    if folder:
        args += ["-D", folder]
    return run(args + ["-c", command], capture_output=True, text=True, timeout=timeout,
               env=dict(os.environ, LC_ALL="C"))


def share_installers(share, p, *, run=subprocess.run):
    """Installer files in the shared folder matching profile p (newest name last), or all .exe/.msi files."""
    patterns = (p or {}).get("installer") or ["*.exe", "*.msi"]
    unc = parse_unc(share)
    if unc is None:
        try:
            names = [f.name for f in Path(share).iterdir() if f.is_file()]
        except OSError as error:
            raise RuntimeError(f"the shared folder cannot be read: {error.strerror or error}") from None
    else:
        done = _smbclient(*unc, "ls", run=run)
        if done.returncode != 0:
            raise RuntimeError("the shared folder cannot be read with your Kerberos ticket")
        names = []
        for line in done.stdout.splitlines():
            match = re.match(r"\s{2}(.+?)\s+[ADHNRS]*\s+\d+\s+\w{3} \w{3}\s+\d+ [\d:]+ \d{4}$", line)
            if match and match.group(1) not in (".", ".."):
                names.append(match.group(1))
    found = [n for n in names if n.lower().endswith((".exe", ".msi"))
             and any(fnmatch.fnmatch(n.lower(), pat.lower()) for pat in patterns)]
    return sorted(set(found), key=str.lower)


def fetch_installer(share, name, *, run=subprocess.run):
    """A copy of an installer from the shared folder, in a private temporary folder (the caller deletes it)."""
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        raise ValueError("not a file name")
    unc = parse_unc(share)
    directory = Path(tempfile.mkdtemp(prefix="oe-wine-installer-", dir=os.environ.get("XDG_RUNTIME_DIR") or None))
    target = directory / name
    if unc is None:
        shutil.copyfile(Path(share) / name, target)
    else:
        done = _smbclient(*unc, f'get "{name}" "{target}"', run=run, timeout=600)
        if done.returncode != 0 or not target.is_file():
            shutil.rmtree(directory, ignore_errors=True)
            raise RuntimeError("the installer could not be copied from the shared folder")
    return target


# ------------------------------------------------------------------ catalog downloads

INSTALLER_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,120}\.(?:exe|msi)")


def cache_dir():
    """Verified installers, kept in the home: a Wine install that fails can then be tried in the Windows VM, which
    sees the home as \\\\tsclient\\home."""
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "omarchy-enterprise" / "installers"


def sha256_of(path):
    import hashlib
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def download_installer(p, *, run=None, timeout=900):
    """The installer of catalog profile p: from the cache when its SHA-256 matches, else downloaded from the official
    address (HTTPS only, through the proxy of the session) and checked. Nothing that differs is kept."""
    run = run or subprocess.run
    d = (p or {}).get("download")
    if not d:
        raise ValueError("this program has no download in the catalog: choose its installer")
    name = PurePosixPath(urlparse(d["url"]).path).name
    if urlparse(d["url"]).scheme != "https" or not INSTALLER_NAME.fullmatch(name):
        raise ValueError("the catalog address is not valid")
    directory = cache_dir()
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(directory, 0o700)
    target = directory / name
    if (target.is_file() and not target.is_symlink() and target.stat().st_size == d["size"]
            and sha256_of(target) == d["sha256"]):
        return target
    part = directory / (name + ".part")
    part.unlink(missing_ok=True)
    try:
        done = run(["curl", "--fail", "--silent", "--show-error", "--location", "--proto", "=https",
                    "--proto-redir", "=https", "--max-filesize", str(d["size"]), "--connect-timeout", "20",
                    "--max-time", str(timeout), "--retry", "2", "--output", str(part), d["url"]],
                   stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout + 60)
        if done.returncode != 0:
            raise RuntimeError(f"the installer could not be downloaded from {urlparse(d['url']).hostname}: "
                               f"{_last_line(done.stderr) or 'curl exit %d' % done.returncode}")
        if not part.is_file() or part.stat().st_size != d["size"] or sha256_of(part) != d["sha256"]:
            raise RuntimeError("the downloaded installer is not the file of the catalog (SHA-256 differs): it was "
                               "deleted unused")
        os.chmod(part, 0o600)
        part.replace(target)
        return target
    finally:
        part.unlink(missing_ok=True)


def catalog_installer(p, policy=None, *, run=None):
    """(installer, temporary) for the one-click install of profile p: the administrator's shared folder when it
    holds the program, else the verified download. temporary: the caller deletes the file's folder."""
    run = run or subprocess.run
    share = (policy or {}).get("installer_share", "")
    if share:
        try:
            found = share_installers(share, p, run=run)
        except RuntimeError:
            found = []
        if found:
            return fetch_installer(share, found[-1], run=run), True
    if policy and not policy.get("allow_download", True):
        raise RuntimeError("downloading installers is turned off by Group Policy on this PC: choose the installer "
                           "file, or ask for it in the shared folder")
    return download_installer(p, run=run), False


# ------------------------------------------------------------------ install, run

def _windows_arg(path):
    """A Linux path as Wine sees it (drive Z: is /)."""
    return "Z:" + str(Path(path).resolve()).replace("/", "\\")


def _last_line(text):
    lines = [l.strip() for l in (text or "").splitlines() if l.strip()]
    return lines[-1][:200] if lines else ""


def install(app, installer, *, run=None, timeout=INSTALL_TIMEOUT, log=None, runtime=None):
    """Installs installer in the app's own prefix (created now); returns the app with "program", "runtime" and the
    Wine version or Proton build set. app: {"id", "name", "profile", "program" (optional for profiles that know it)}."""
    run = run or subprocess.run
    runtime = runtime or runtime_for_new_apps()
    check_runtime(runtime)
    installer = check_installer(installer)
    p = profile(app.get("profile") or "")
    if p and p["engine"] != "wine":
        raise ValueError(f"{p['name']} needs the Windows VM: {p['reason']}")
    prefix = prefix_dir(app["id"])
    prefix.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(prefix, 0o700)
    env = environment(app["id"], runtime, app.get("proton"))
    out = log if log is not None else []
    record = log_path(app["id"])
    record.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    last = [""]

    def step(args, what, wait=True):
        try:
            done = run(args, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
            code, text = done.returncode, (done.stdout or "") + (done.stderr or "")
        except subprocess.TimeoutExpired:
            code, text = -1, f"timed out after {timeout} s"
        if wait and runtime == "system":
            try:  # installers often leave child processes running: wait until the prefix is idle
                run(["wineserver", "-w"], env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
            except (subprocess.TimeoutExpired, OSError):
                pass
        tail = [l for l in text.splitlines() if l.strip()][-15:]
        out.append(f"{what}: exit {code}")
        last[0] = _last_line(text) or last[0]
        with open(record, "a", encoding="utf-8") as stream:
            stream.write(f"$ {what} (exit {code})\n" + "".join(f"  {l[:300]}\n" for l in tail))
        os.chmod(record, 0o600)
        return code

    record.write_text(f"{app['name']} ({app.get('profile') or 'no profile'}), runtime {runtime}\n", encoding="utf-8")
    if runtime == "umu":
        code = step(["umu-run", "createprefix"], "create the prefix (umu)", wait=False)
    else:
        code = step(["wineboot", "--init"], "create the prefix (wineboot)")
    if code != 0:
        raise RuntimeError(f"the Wine prefix could not be created: {last[0] or 'exit %d' % code} (details: {record})")
    for verb in (p or {}).get("winetricks", []):
        tricks = ["umu-run", "winetricks", "-q", verb] if runtime == "umu" else ["winetricks", "-q", verb]
        if step(tricks, f"winetricks {verb}") != 0:
            raise RuntimeError(f"winetricks {verb} failed in the app's prefix (details: {record})")
    before = _program_files(prefix)
    if installer.suffix.lower() == ".msi":
        code = step(command(runtime, app["id"], "msiexec", "/i", _windows_arg(installer), "/qn"), "msiexec")
    else:
        code = step(command(runtime, app["id"], installer, *((p or {}).get("silent") or [])), "installer")
    candidates = [app["program"]] if app.get("program") else list((p or {}).get("programs", []))
    program = next((c for c in candidates if linux_path(prefix, c).is_file()), None)
    if not program and not candidates:
        program = _found_program(prefix, before, installer, app, record, out)
    if not program:
        hint = "" if candidates else "; type the path of the program installed (C:\\Program Files\\…)"
        raise RuntimeError(f"the installer finished (exit {code}) but the program was not found in the prefix{hint}"
                           + (f": {last[0]}" if last[0] else "") + f" (details: {record})")
    done = dict(app, program=program, runtime=runtime)
    if runtime == "umu":
        pinned = protons()
        done["proton"] = str(pinned[0]) if pinned else app.get("proton")
    else:
        done["wine_version"] = wine_version(run=run)
    return done


def _check_folder_size(source):
    files, size = 0, 0
    for path in source.rglob("*"):
        if path.is_symlink():
            continue
        if path.is_file():
            files, size = files + 1, size + path.stat().st_size
            if files > MAX_FOLDER_FILES or size > MAX_FOLDER_BYTES:
                raise ValueError("the folder is too large to copy (at most 20000 files, 2 GB): choose only the .exe")


_UNINSTALLER = re.compile(r"(?i)^(unins\d*|uninstall.*|uninst.*|setup|update.*)\.exe$")


def _program_files(prefix):
    """The .exe files under Program Files of a prefix, as Windows paths."""
    found = set()
    drive = prefix / "drive_c"
    for folder in ("Program Files", "Program Files (x86)"):
        root = drive / folder
        if root.is_dir():
            for path in root.rglob("*"):
                if path.suffix.lower() == ".exe" and path.is_file() and not path.is_symlink():
                    found.add("C:\\" + "\\".join(path.relative_to(drive).parts))
    return found


def _found_program(prefix, before, installer, app, record, out):
    """"Other program" without a path: the one program the installer added, or, if it added none and is itself an
    .exe, the program runs without installation and is kept as such (copied into C:\\Programs\\<app>)."""
    added = sorted(p for p in _program_files(prefix) - before if not _UNINSTALLER.match(PureWindowsPath(p).name))
    if len(added) == 1:
        message = f"program found: {added[0]}"
        program = added[0]
    elif not added and installer.suffix.lower() == ".exe":
        target = prefix / "drive_c" / "Programs" / app["id"]
        target.mkdir(parents=True, exist_ok=True)
        shutil.copy2(installer, target / installer.name)
        program = f"C:\\Programs\\{app['id']}\\{installer.name}"
        message = f"nothing was installed: {installer.name} runs without installation, copied into C:\\Programs\\{app['id']}"
    else:
        return None
    out.append(message)
    with open(record, "a", encoding="utf-8") as stream:
        stream.write(message + "\n")
    return program


def _copy_folder(source, target):
    _check_folder_size(source)
    shutil.copytree(source, target, symlinks=False, ignore_dangling_symlinks=True,
                    ignore=lambda folder, names: [n for n in names if (Path(folder) / n).is_symlink()])


def install_portable(app, exe, *, whole_folder=False, run=None, timeout=INSTALL_TIMEOUT, log=None, runtime=None):
    """A program that runs without installation: copied (with its folder, if asked) into C:\\Programs\\<app> of a new
    prefix of its own. The original may then be removed (a USB stick, a network folder)."""
    run = run or subprocess.run
    runtime = runtime or runtime_for_new_apps()
    check_runtime(runtime)
    exe = Path(exe)
    if exe.suffix.lower() != ".exe" or not exe.is_file():
        raise ValueError("choose the program (.exe)")
    if not re.fullmatch(r"[^\\/:*?\"<>|\x00-\x1f]{1,120}", exe.name):
        raise ValueError("the program's file name is not usable in Windows")
    source = exe.resolve().parent
    if whole_folder and (source == Path("/") or source == Path.home().resolve() or len(source.parts) < 3):
        raise ValueError("this folder is too wide to copy: put the program in a folder of its own")
    if whole_folder:
        _check_folder_size(source)  # before a prefix is created for nothing
    prefix = prefix_dir(app["id"])
    prefix.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(prefix, 0o700)
    env = environment(app["id"], runtime)
    record = log_path(app["id"])
    record.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    record.write_text(f"{app['name']} (program without installation), runtime {runtime}\n", encoding="utf-8")
    os.chmod(record, 0o600)
    init = ["umu-run", "createprefix"] if runtime == "umu" else ["wineboot", "--init"]
    try:
        done = run(init, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
        code, text = done.returncode, (done.stdout or "") + (done.stderr or "")
        if runtime == "system":
            run(["wineserver", "-w"], env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        code, text = -1, f"timed out after {timeout} s"
    with open(record, "a", encoding="utf-8") as stream:
        stream.write(f"$ create the prefix (exit {code})\n")
    if code != 0:
        raise RuntimeError(f"the Wine prefix could not be created: {_last_line(text) or 'exit %d' % code} (details: {record})")
    target = prefix / "drive_c" / "Programs" / app["id"]
    if whole_folder:
        _copy_folder(source, target)
    else:
        target.mkdir(parents=True, exist_ok=True)
        shutil.copy2(exe, target / exe.name)
    with open(record, "a", encoding="utf-8") as stream:
        stream.write(f"copied {'the folder of ' if whole_folder else ''}{exe.name} into C:\\Programs\\{app['id']}\n")
    if log is not None:
        log.append(f"copied {'the folder of ' if whole_folder else ''}{exe.name}")
    done = dict(app, program=f"C:\\Programs\\{app['id']}\\{exe.name}", runtime=runtime, profile=PORTABLE)
    if runtime == "system":
        done["wine_version"] = wine_version(run=run)
    return done


def app_runtime(app):
    return app.get("runtime") or ("umu" if app.get("proton") else "system")


def windows_file(path):
    """A Linux file as Wine sees it: drive Z: is the root of the file system."""
    return "Z:" + str(path).replace("/", "\\")


def start(app, file=None, *, popen=subprocess.Popen):
    path = installed_program(app)
    runtime = app_runtime(app)
    check_runtime(runtime)
    if path is None:
        raise RuntimeError("the app is not installed with Wine on this PC: install it from the Control Center")
    return popen(command(runtime, app["id"], path, *([windows_file(file)] if file else [])), env=environment(app["id"], runtime, app.get("proton")),
                 cwd=str(path.parent), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                 start_new_session=True)


def remove_prefix(app_id):
    prefix = prefix_dir(app_id)
    if prefix.is_dir() and prefix.parent == data_home() / "omarchy-enterprise" / "wine":
        shutil.rmtree(prefix)
    log_path(app_id).unlink(missing_ok=True)
