# Windows VM launcher

`omarchy-enterprise-windows` opens a Windows virtual machine that runs in a Docker container
([dockur/windows](https://github.com/dockur/windows)) with its RDP port published on localhost.

- If the VM is off, the launcher starts it (`omarchy-enterprise-windows-start.service`) and waits for it.
  The unit stays active while Windows runs: when the workstation shuts down or reboots, Windows receives an
  orderly shutdown and has up to 120 s to close before Docker stops.
  A polkit rule lets **any user seated at the workstation** (local or domain account) start or shut down
  that VM; it grants nothing else (no Docker group, no other units). In a Remote Desktop session the user is not
  seated: starting, resuming or shutting down the VM asks for an administrator password, in a window of that
  session.
- **Domain users** sign in to the VM with the **same account** they use on Omarchy (`user@domain`, for any
  domain; `DOMAIN_NETBIOS` switches to `NETBIOS\user`), as on a domain-joined Windows PC; the VM must be joined
  to the domain (`DOMAIN_LOGIN=yes`, the default).
- The first time, each user is asked for the password (local users also for the Windows account; the Linux
  user name is suggested). The password is kept in the user's keyring (libsecret) and is never put on a command line.
- Problems are reported with desktop notifications.

## Setup

```sh
sudo install -Dm644 /usr/share/omarchy-enterprise/windows-vm.conf.example /etc/omarchy-enterprise/windows-vm.conf
sudoedit /etc/omarchy-enterprise/windows-vm.conf     # container name, certificate fingerprint
```

Keep the VM's RDP port bound to `127.0.0.1`. Set `CERT_FINGERPRINT` to the SHA-256 fingerprint of the VM's
RDP certificate; when it is empty FreeRDP trusts the certificate on first use.

### Domain users who are not administrators

Windows lets into Remote Desktop only administrators and members of its local group *Remote Desktop
Users*. For every domain user of this PC, run once in the VM, in PowerShell as an administrator
(the SID works whatever the language of Windows):

```powershell
Add-LocalGroupMember -SID S-1-5-32-555 -Member "EXAMPLE\Domain Users"
Get-LocalGroupMember -SID S-1-5-32-555
```

The VM listens on `127.0.0.1` only: it is reachable by the users signed in to this PC, not from the network.

## Use

| Command | Effect |
|---|---|
| `omarchy-enterprise-windows` (menu entry **Windows**) | start the VM if needed and connect |
| `omarchy-enterprise-windows --stop` | shut the VM down |
| `omarchy-enterprise-windows --pause` | suspend the running VM immediately (`docker pause`) |
| `omarchy-enterprise-windows --resume` | resume a suspended VM |
| `omarchy-enterprise-windows --status` | print VM state and automatic suspension settings |
| `omarchy-enterprise-windows --forget-password` | forget this user's Windows account and password |
| `omarchy-enterprise-windows --prestart` | start the VM in the background (run at login, see below) |

Windows 11 allows one interactive remote session: when a second user connects, the first is disconnected.


## Windows apps on Omarchy (RemoteApp)

Programs installed in the VM (Office, a management program, anything with an .exe) can open as their own
windows on Omarchy, with an icon in the menu, without showing the Windows desktop and without installing
anything on Omarchy. The VM starts by itself in the background when an app is opened.

1. **Once, in the VM** (Windows 10/11 Pro or Enterprise): Command Prompt as administrator:

   ```
   reg add "HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Terminal Server\TSAppAllowList" /v fDisabledAllowList /t REG_DWORD /d 1 /f
   reg add "HKLM\SOFTWARE\Policies\Microsoft\Windows NT\Terminal Services" /v fAllowUnlistedRemotePrograms /t REG_DWORD /d 1 /f
   schtasks /Create /TN "OmarchyEnterprise-TimeSync" /SC MINUTE /MO 1 /RU SYSTEM /TR "w32tm /resync /nowait" /F
   ```

   The third line keeps the Windows clock right after the VM resumes from suspension (see below); domain
   logons fail when the clock is more than 5 minutes off.
2. **Control Center → Windows VM → Windows apps on Omarchy**: *Find the apps installed in the VM* (the hidden
   PowerShell of the apps connection lists the Start menu programs of the VM, with their icons; open apps stay
   open), or choose a common one (Word, Excel, PowerPoint,
   Outlook…), or type the path of any program; **Add to the menu**.
3. Open the app from the Omarchy menu like any other.

Command line: `omarchy-enterprise winapp list | add NAME PATH | remove ID | run ID [FILE] | presets | scan | doctor`.

Notes: an app opens only when no full Windows desktop session of the same account is open (close the
Windows window first). Each user has their own list (~/.config/omarchy-enterprise/windows-apps.json).
Windows sees the same account and password as the Windows icon.
Several apps (also several copies of the same one) can be open together: they share one connection and
one Windows session; a small hidden PowerShell in the VM starts each program you open. After the last app is closed the Windows session stays ready for 2 minutes, so an app opened again soon starts at once; then it is logged off. The app windows have
the Omarchy title bar and buttons like every other app and follow every Omarchy window mode (tiling,
scrolling, floating, full screen, workspaces); Windows still draws the app's own header inside. A newly opened
app joins the tiling (its dialogs float); Super+T floats it.
The Windows window follows the size and place Omarchy gives it (tiled, floating, resized, moved to another
monitor), with one monitor or several, also of different resolutions and scales: Windows gets every monitor
(`xorg-xrandr` is needed with two or more; `omarchy-enterprise winapp doctor` checks it).
The apps follow Omarchy's theme: light or dark like the theme, title bars in its background colour, selections in
its accent colour (set in the Windows account at each connection and when the theme changes; Windows still draws
its own controls and fonts). Edge and Chrome run in the VM without hardware
acceleration (the VM has no real GPU): with it their picture stayed where the window was before Omarchy moved or
resized it. The starter turns it off in the browser's own setting while the browser is closed, and starts them with
`--disable-gpu`. A dialog or menu that opens partly outside the monitors is moved inside the nearest one.
The windows are drawn from the Windows desktop at their real position (`APP_GRAPHICS=classic`, the default in
`windows-vm.conf`); `APP_GRAPHICS=gfx` uses FreeRDP's per-window pictures, which can stay behind when a window is
moved, resized or tiled.

Windows' own title bar and frame are taken off the app windows where Windows draws them (`APP_TITLE_BARS=omarchy`,
the default): a tiled app has no title bar and a floating one has Omarchy's, as for Linux apps (Super+W closes).
Programs that draw their own title bar (Edge, Chrome, Office, the new Notepad) keep it. `APP_TITLE_BARS=windows` in
`windows-vm.conf` or in `~/.config/omarchy-enterprise-windows.conf` keeps Windows' title bars (for windows opened
after the next connection).
Windows that cannot be resized in Windows (dialogs such as PuTTY's configuration) float at their own size,
centred, as fixed-size dialogs of Linux apps do; resizable windows tile. An app tiled smaller than its minimum size in
Windows (it looked cut) floats at that minimum instead. Helper windows of Windows (input, shell, start menu) go to a
hidden workspace instead of becoming empty tiles.
Windows 11 menus (for example *File* in Notepad) are translucent, and RemoteApp showed them as an empty grey rectangle:
at each connection the hidden PowerShell turns off the *Transparency effects* of the Windows account (Settings →
Personalization → Colors; `EnableTransparency=0` in its registry), if they are on. The full Windows desktop of the same
account has no transparency either.
For the same reason the shadows under menus and tooltips and the menu and tooltip animations (black translucent boxes
over Edge and the other apps in RemoteApp) are turned off for the same account (Advanced system settings → Performance
→ Visual effects). Popups (menus, tooltips, link previews) keep the place and size Windows gives them.

### Suspension, start at login, reconnection

- **Windows on demand** (1.3.0, suggested by @jdeal1725-sys in #4): you never start Windows by hand. Opening a Windows app, *Open With Windows*
  or the Windows desktop starts the VM if it is stopped, or resumes it if it is suspended: a notification says
  "Starting Windows…" (or "Resuming Windows…") and the app opens as soon as Windows answers Remote Desktop
  (the launcher waits for a real RDP answer, not only for the port, so no connection error while Windows boots;
  after a minute it says that Windows is slow and keeps waiting).
- **Automatic suspension** (on by default, 15 minutes): when no Windows app, Windows desktop or noVNC viewer
  of any user of this PC has been connected for `SUSPEND_AFTER_MINUTES`, the VM is suspended (`docker pause`:
  memory and open programs are kept, no CPU used) and a notification says so; the next app resumes it at once.
  `AUTO_PAUSE=no` turns it off (`SUSPEND_AFTER_MINUTES=0` too, as in 1.2).
- **Automatic shutdown** (off by default, 60 minutes): `AUTO_SHUTDOWN=yes` shuts Windows down cleanly (`docker
  stop`: Windows gets an ACPI shutdown and up to `SHUTDOWN_TIMEOUT`, 300 s, to close) after
  `SHUTDOWN_AFTER_MINUTES` without connections, counted from the last connection, also while it is suspended.
  Never while a connection is open (checked again right before), and never while Windows is busy: if the
  container uses more than `BUSY_CPU_PERCENT` (25%) of CPU over 30 s, usually Windows Update, the shutdown is
  postponed by 30 minutes and Windows is left running so that the updates finish. A suspended VM is resumed for a
  minute before this check. The next app starts Windows again.
- **Safeguards**: one check at a time (a lock), nothing in the first 5 minutes after Windows starts or resumes (no
  start/suspend loops), connections that cannot be counted (`ss` missing or failing) mean "in use". Every
  decision is written to the journal: `journalctl -u omarchy-enterprise-windows-idle`.
- **Settings**: Control Center → Windows VM (*Automatic suspension*, *Minutes before suspension*, *Automatic
  shutdown*, *Minutes before shutdown*) or the command line:

  | Command | |
  |---|---|
  | `omarchy-enterprise vm status` | state (running, paused, stopped), timers, idle time |
  | `omarchy-enterprise vm idle on [--timeout 15]` / `off` / `timeout N` / `status` | automatic suspension |
  | `omarchy-enterprise vm shutdown on [--timeout 60]` / `off` / `timeout N` / `status` | automatic shutdown |

  Changes need administrator rights (`sudo` asks for the password). `omarchy-enterprise diagnostics` and
  `omarchy-enterprise winapp doctor` show the state and the timers too.
- Manual: `omarchy-enterprise-windows --pause` / `--resume` / `--status`, or Control Center → Windows VM.
  A real hibernation to disk (libvirt *managedsave*) is not possible: the VM runs in a Docker container.
- **Start at login**: `PRESTART=apps` (default) starts the VM in the background when a user who has Windows apps of
  the VM in the menu logs in, so the first app opens quickly; `all` for every user, `no` never.
- **Reconnection**: after a short network break, a PC suspend or a VM resume the apps connection reconnects by
  itself (FreeRDP auto-reconnect, then up to 3 new attempts on the same Windows session, where the apps are still
  open).

### Window classes, opening files, HiDPI

- Each app window has its own window class `oe-winapp-<app id>` (programs that are not in the menu:
  `oe-winapp-<program name>`), on the one shared connection: the dock groups them and window rules can tell
  Word from Excel. The hidden PowerShell writes which program owns each window title; Omarchy sets the class.
- **Open with**: menu entries accept a file (`omarchy-enterprise winapp run ID FILE`, or *Open with* in the file
  manager for the types the program knows: Word, Excel, PowerPoint, PDF…). The home folder is shared with the
  apps session as `\\tsclient\home`, so `~/Documents/a.docx` opens as `\\tsclient\home\Documents\a.docx`.
  Only files in the home folder. Wine apps get the file as `Z:\…`.
- **HiDPI**: Windows draws the apps at the scale of the Omarchy monitor that has focus when the apps connection
  opens (`/scale-desktop`, any percentage, for example 125% or 150%); Windows has one text size for all monitors.
- The list of the VM's programs is refreshed by itself once per apps connection; the Control Center shows the
  last one.
- **Fallback**: without XWayland or `xfreerdp3`, the Windows icon opens the Windows desktop with `sdl-freerdp3`
  (native Wayland); RemoteApp windows need `xfreerdp3`.

### Diagnosis

`omarchy-enterprise winapp doctor` (also **Diagnose Windows apps** in the Control Center) checks: VM running,
suspended or stopped, the RDP port taken by another service, the FreeRDP client, the account and whether a
password is in the keyring (never shown), an open Windows desktop window (apps cannot open next to it), RemoteApp
not allowed in the VM, a refused logon, a Windows session left from an earlier connection, programs that did not
start, and menu apps that are no longer in the VM. Exit code 1 when a problem is found.

## Windows apps with Wine (no VM)

Programs that work with Wine can run on Omarchy itself: they open in a moment, use little memory and the VM
stays off. Each app is installed in a Wine prefix of its own (`~/.local/share/omarchy-enterprise/wine/<app>`).

Wine runtime (Group Policy, *Wine runtime for new apps*):

- **System** (default): the `wine` package of the PC. Signed Arch packages, nothing downloaded when apps are
  installed or opened. An update of `wine` may change how an app behaves (the version used at install time is
  recorded in the app list).
- **umu-launcher**: each app keeps the Proton build it was installed with, isolated from updates. It downloads
  the Steam Linux Runtime from `repo.steampowered.com` (once per user, about 1 GB with Proton); company firewalls
  often block it as the application *Steam* (category *Game*): allow that host first.

1. An administrator installs Wine once: `sudo pacman -S wine wine-mono wine-gecko winetricks` (for umu-launcher:
   `sudo pacman -S umu-launcher`, multilib; choose the 32-bit Vulkan driver of the PC's GPU when asked).
2. **Control Center → Windows VM → Add a Windows app with Wine**: choose a profile (7-Zip, PuTTY, WinSCP,
   Notepad++, older .NET Framework 4.x program) or *Other program…*, then the installer: a file, or **From the
   shared folder** when Group Policy names one (read with your Kerberos ticket). **Install and add to the menu**.
   **One click** for the catalog (7-Zip, PuTTY, Notepad++, WinMerge, Sumatra PDF): choose the profile and press
   **Install and add to the menu** without choosing a file. The installer comes from the shared folder when it
   holds it, otherwise from the maker's official site over HTTPS, through the proxy of the session; its version,
   size and SHA-256 are fixed in Omarchy Enterprise and a file that differs is deleted unused. Verified installers
   are kept in `~/.cache/omarchy-enterprise/installers`. Group Policy can forbid downloads (*Programs of the catalog
   may be downloaded from their official sites*).
3. The app is in the Omarchy menu with the RemoteApps; each app has **Open with: Automatic / Wine / Windows VM**.

**When Wine fails** (apps of the catalog, Windows VM set up): if Wine cannot install the program, or the program
closes with an error within 30 seconds at its first start, the app moves to the Windows VM and stays there
(remembered, shown on the page). At its next start its installer opens in Windows: install it there once, then
open the app again from the menu. A Group Policy rule that imposes Wine is never overridden. Programs outside the
catalog only report the error.

Honest compatibility: profiles say what works with Wine; programs that need the VM are never opened with Wine by
a user's choice. A program without a profile can be tried, without promises. The page also names the Linux program
doing the same job.

| Profile | With Wine | On Linux there is also |
|---|---|---|
| 7-Zip, PuTTY | tested on Omarchy Enterprise | 7zip / File Roller, putty / ssh |
| WinSCP, Notepad++, KeePass 2, IrfanView, WinMerge, Sumatra PDF | reported working by the Wine community: to be tried | FileZilla, Omarchy editors, KeePassXC, image viewer, Meld, PDF viewer |
| Older .NET Framework 4.x programs | installs .NET 4.8 first (about 10 minutes); WinForms mostly works, WPF often not | |
| Microsoft Teams | does not work: use the **web app** (*Add to the menu* in the list) | Teams in the browser: calls with microphone, camera and screen sharing |
| Microsoft 365 / Office, Adobe Acrobat, anti-cheat / DRM / kernel drivers, USB license keys, smart card signing, device drivers | **needs the Windows VM** | |

**Microsoft Teams** is the web app on Omarchy (Microsoft makes no Teams app for Linux, and calls in the VM would carry
the audio twice over RDP). *Add to the menu* in the list (or `winapp add-web teams`) runs `omarchy-webapp-install`
for `https://teams.cloud.microsoft/`; the first call asks for the microphone in the browser: allow it. Calls prefer
UDP 3478–3481 to Microsoft; when the firewall or the proxy blocks them, Teams falls back to TCP 443 with lower
quality. In a Remote Desktop session to Omarchy, Teams uses the client's microphone when mstsc records from it
(*Remote audio → Record from this computer*).

**Program without installation (.exe)**: a program that runs by itself (no installer) is copied into the app's own
prefix (`C:\Programs\<app>`), with its whole folder if it needs the files next to it; the original can then stay on
a USB stick or a network folder. Command line: `winapp add-wine FILE.exe --portable [--folder] --name NAME`.

**Automatic**: the profile decides; a program without a profile opens in the VM, or with Wine when the PC has
no VM. The administrator decides centrally with Group Policy (*Windows apps: Wine or Windows VM*): default
engine, rules per app (value name = profile such as `7zip` or program file such as `winword.exe`; value =
`auto`, `wine` or `vm`), whether users may change it, shared folder of the installers.

Command line: `omarchy-enterprise winapp profiles | add-wine INSTALLER [--profile ID] [--name N]
[--program PATH] [--from-share] | add-catalog ID | installers [--profile ID] | engine ID auto|wine|vm`.


## Open With Windows

In Files (Folio), right-click a Windows program, installer or PowerShell script → **Open With Windows**. In other
file managers, choose **Windows** in *Open with*. The entry appears only for `.exe`, `.msi` and `.ps1` files:
documents open with the apps of this PC, and `.bat`/`.cmd` files are not offered (they cannot be signed and no
policy controls them). Omarchy Enterprise chooses where the file runs:

- **Program or installer** (`.exe`, `.msi`): with Wine on this PC in a prefix of its own (`windows-programs`), unless
  Group Policy says the VM (rule for the file name, such as `setup.exe`, or default engine `vm`) or Wine is missing.
  When it closes with an error within 30 seconds, it opens in the VM instead (unless a rule imposes Wine).
- **PowerShell script** (`.ps1`): always in the Windows VM (Wine has no PowerShell), with
  `powershell.exe -NoExit -File \\tsclient\home\…`: its window stays open to read the output. The file must be in
  the home folder. Windows' execution policy applies and is never bypassed: Windows 11's default (*Restricted*) runs
  no script, so set one with Group Policy (*Turn on Script Execution*), for example *Allow only signed scripts*.
  Scripts from `\\tsclient` count as remote, so with *RemoteSigned* they must be signed too.

**Confirmation.** Before a program, installer or script starts, a window shows its name and folder, its SHA-256 and its
Authenticode signature: signer, issuing certificate authority, root authority and time of signing (from the
timestamp). *Open* is blue for a valid signature, red otherwise; Enter alone cancels.

| Signature | Meaning | Opens |
| --- | --- | --- |
| Valid | intact, and it chains up to a root authority of this PC | after confirmation |
| Intact, unknown authority | intact, but its root is not among this PC's | after confirmation |
| No signature | the program is not signed | after confirmation |
| Changed after signing, broken, not a Windows program | — | never |

The root authorities are those of `/etc/ssl/certs` (Mozilla's list) plus the PEM or DER certificates the
administrator puts in `/etc/omarchy-enterprise/code-signing-roots/`. Mozilla's list leaves out roots meant only for
code signing that Windows trusts (for example *GlobalSign Code Signing Root R45*, used by Notepad++): export them
from a Windows PC (*certmgr.msc → Trusted Root Certification Authorities*) to trust them here too. Revocation is
not checked; `.msi` signatures are not checked; a `.ps1` script's signature is checked by Windows when it runs.

**Log.** Every file opened with Windows goes to the system journal: user, file, SHA-256, signature status and
signer, the answer (`opened`, `cancelled`, `blocked`, `moved-to-vm`) and where it ran (`engine=wine|vm`). The
journal adds the user's uid itself. Administrators read it with:

    journalctl -t omarchy-enterprise-open

Command line: `omarchy-enterprise winapp open FILE…` (it asks for confirmation in a window; without a graphical
session nothing runs).

## GPU acceleration (experimental)

By default, the Windows VM uses software rendering (`GPU_PASSTHROUGH=off`). For typical office and
administrative workloads over localhost RDP/RemoteApp, a passed-through GPU gives virtually no benefit and is
not recommended.

> **Not for gaming.** GPU passthrough in Omarchy Enterprise is intended only for Windows applications that
> genuinely require hardware graphics (such as CAD or specialized graphics viewers), not for games:
> RDP/RemoteApp adds latency, and many anti-cheat systems block virtual machines. For gaming on Linux, use
> Steam with Proton (which Omarchy installs from its own menu). This is also distinct from Omarchy Enterprise's
> `umu-launcher`/Proton option for running office Windows apps directly on the host.

For a complete setup on a PC with two GPUs (boot configuration, GPU modes, Looking Glass) see the
[full GPU passthrough guide](gpu-passthrough.md) (`omarchy-enterprise gpu`, based on the work of Sławomir
Andreasik, omacom/omarchy#3454).

### Checking your hardware

Run `omarchy-enterprise winapp gpu status` (or `omarchy-enterprise winapp doctor`) to inspect IOMMU groups,
PCI display devices, and SR-IOV capability read-only.

### Supported opt-in paths

- **None (`GPU_PASSTHROUGH=off`, default)**: safest option; works with automatic VM suspension (`docker pause`).
- **Dedicated second GPU via VFIO (`GPU_PASSTHROUGH=vfio`)**: passes a secondary, non-boot GPU through
  `vfio-pci` into the `dockur/windows` container (`/dev/vfio/vfio`, `/dev/vfio/<group>`, QEMU `ARGUMENTS` with
  `-device vfio-pci,host=...`, and unlimited `memlock`). Omarchy Enterprise refuses to unbind the host's
  primary display GPU (`boot_vga=1`) or only GPU.
- **Intel SR-IOV virtual function (`GPU_PASSTHROUGH=sriov`)**: passes an Intel SR-IOV VF when the host uses
  an SR-IOV-capable driver such as [strongtz/i915-sriov-dkms](https://github.com/strongtz/i915-sriov-dkms)
  (out-of-tree DKMS). Omarchy Enterprise **never** installs DKMS modules or edits your bootloader/kernel
  parameters automatically. Note that upstream `xe` SR-IOV currently has known IOMMU DMA fault issues on
  Alder Lake-S iGPUs.

### Enabling and undoing

1. Enable VT-d / AMD-Vi in UEFI and add `intel_iommu=on iommu=pt` (or `amd_iommu=on iommu=pt`) to your
   kernel command line manually, then reboot.
2. Enable passthrough from **Control Center → Windows VM → GPU acceleration (experimental)**, or as root from the command line:
   ```sh
   sudo omarchy-enterprise winapp gpu enable --mode vfio [--pci 0000:xx:yy.z]
   # or, if an SR-IOV driver is already installed and configured:
   sudo omarchy-enterprise winapp gpu enable --mode sriov [--pci 0000:xx:yy.z]
   ```
3. Set `SUSPEND_AFTER_MINUTES=0` in `/etc/omarchy-enterprise/windows-vm.conf` while VFIO passthrough is
   active (`docker pause` is generally incompatible with VFIO PCI devices), and recreate the container with
   the generated VFIO devices and `ARGUMENTS`.
4. To undo at any time and restore the previous host driver:
   ```sh
   sudo omarchy-enterprise winapp gpu disable
   ```

### Risks and upstream references

- **Experimental**: GPU passthrough is opt-in and untested on real hardware (1.2.4 and 1.3.0); see also [gpu-passthrough.md](gpu-passthrough.md).
- Out-of-tree DKMS drivers (`i915-sriov-dkms`) can break on Arch/Omarchy kernel updates and affect the host
  display.
- Upstream `dockur/windows` `GPU: "Y"` + `/dev/dri` is meant for Linux video transcoding, not a Windows
  Display Adapter; full GPU passthrough to Windows requires VFIO.
- References: [dockur/windows](https://github.com/dockur/windows),
  [dockur/windows#22](https://github.com/dockur/windows/issues/22),
  [strongtz/i915-sriov-dkms](https://github.com/strongtz/i915-sriov-dkms).
