# Changelog

## Omarchy Enterprise 1.3.0

Packages `omarchy-enterprise 1.3.0-15` and `omarchy-enterprise-rdp 1.3.0-2`, tested on Omarchy 4.6.1.
Covered by the offline regression tests (899 for the console, 900 for Remote Desktop). Tried on the reference
workstation: the keyboard over Remote Desktop, the Windows apps on two monitors (placement, title bars, helper windows),
the VM suspension when no app is open. GPU passthrough is experimental and has not been tried on a real PC with two
GPUs.

### Installation

- The packages an Active Directory workstation needs (`samba`, `sssd`, `krb5`, `smbclient`) stay optional, because
  the Standalone profile does not need them; the installation guide (EN/IT) now says when to install them and gives
  the command, the README points to it and the domain setup's missing-command error includes it (#5, #6).

### Screens and printers

- Screens that go dark and light up again on the lock screen: some monitors (seen with one on HDMI) disconnect a few
  seconds after the screen is switched off and come back switched on, which wakes every screen; the lock screen switches
  them off again after 5 seconds, in a loop. Sign-in & SSH → *Test the monitors* finds them, *Keep connected* adds
  `video=<connector>:e` to the kernel command line through Omarchy's boot tools (from the next restart; *Release* takes
  it away). Also `omarchy-enterprise monitors status|test|hold|release`.
- A network printer with the generic PostScript driver printing pages of code (`%!PS-Adobe...`): Printers → *Add PJL*
  tells the printer the language before each job (`@PJL ENTER LANGUAGE = POSTSCRIPT`), *Remove PJL* puts the previous
  driver back. Also `omarchy-enterprise printers status|pjl add|pjl remove`.
- The *Keep connected*, *Release*, *Add PJL* and *Remove PJL* buttons are centred in their rows (they filled the row's
  height). README: what's new in 1.3.0, with new pictures of the Control Center (example data).

### Remote Desktop (`omarchy-enterprise-rdp 1.3.0-2`)

- Colours: with the hardware encoder (VA-API, the usual case) the picture was converted to BT.601 limited range, while
  Remote Desktop clients decode BT.709 full range: on mstsc blacks were grey, whites dull and colours slightly
  shifted. The conversion now asks the driver for BT.709 full range (checked on an Intel UHD 770: black 0, white 255,
  red as expected). The software conversion rounds instead of truncating (white was 254).
- Upper and lower case: characters that the client sends as Unicode (touch keyboard, input methods, Remote Desktop
  apps for macOS, iOS and Android) were typed inverted with Caps Lock on ("a" arrived as "A"). Shift now follows the
  real Caps Lock state. Checked on a remote-session Hyprland with Omarchy's configuration: keys, Shift, Caps Lock,
  lock synchronization, a Hyprland reload, Shift+Caps Lock and Unicode input type the case a Windows client expects.
- Separate remote sessions draw on the render node of the boot display's GPU (`oe-rdp-render-node`), never on a GPU
  given to the Windows VM or without a driver; until now always `/dev/dri/renderD128`. On a PC with one GPU nothing
  changes.

### Windows apps on one or more monitors

- With two monitors the apps of the Windows VM opened transparent (Notepad) or white (Edge): FreeRDP gave Windows only
  the monitor under the mouse, and Windows does not draw app windows outside its desktop. The launcher now gives
  Windows every monitor (`/multimon`, the monitor at X 0,0 as Windows' primary).
- Large black boxes over Edge (and other apps) while moving the mouse over a page: the transparent popups Windows opens
  (hover cards, link and status bubbles, menus) were placed by Hyprland as large cascaded floating windows, and that
  size was sent back to Windows. Popups (no title bar and no sizing border, or tool windows) now keep the size and
  place Windows gives them, in Windows and in Omarchy, also when Windows hides and shows the same popup again (Edge's
  link bubble came back large and cascaded), and when the popup starts outside every monitor (the link bubble of a window
  that straddles two monitors): it goes to the nearest monitor.
- A floating app window that went past the edge of its monitor (Edge opening floating, larger than the space left) was
  cut: once it stops moving it is made to fit inside its monitor, as large as it can be (never while it is dragged).
- Untitled windows (Edge's hover popups that have a sizing border) are treated as popups too: never resized in Windows,
  and an untitled window not yet recognised as an app is never sent to Windows at Hyprland's size.
- On an Omarchy floating workspace every new window opens at the mode's size (up to 1100x734, centred): each Edge link
  bubble or hover card opened as a large black box for a moment. Untitled RemoteApp windows now float on their own
  account (an Omarchy float rule), so the floating mode leaves them at Windows' size.
- The shadows under menus and tooltips (separate translucent windows in Windows 11) and the fade and slide animations of
  menus and tooltips reached Omarchy as black translucent boxes: they are turned off for the account the apps run in
  (as the transparency effects already were), and shadows still open are hidden.
- The window rectangles sent to Windows are X11 coordinates: XWayland lays the monitors out in Hyprland's monitor
  order, not at Hyprland's positions, so with the second monitor on the left Windows got positions one monitor
  away and a floating window kept sliding off screen.
- Monitors of different resolutions and scales side by side: each window is measured at its own monitor's scale
  (until now the sizes were sent only when every monitor had the same scale).
- `winapp doctor` warns when there are several monitors and no `xrandr` (optional dependency `xorg-xrandr`).
- Omarchy's theme in the Windows apps: at each connection, and when the theme changes in Omarchy, the starter in the
  VM sets the Windows account to light or dark like the theme, title bars in the theme's background colour and
  selections in its accent colour (colours from Omarchy's `omarchy-theme-color`; only values that differ are written).
- Edge and Chrome in the Windows apps: their picture stayed where the window was before Omarchy moved or resized it
  (part black, part cut off, clicks in the wrong place). They draw with the GPU, which the VM does not really have:
  the starter turns their hardware acceleration off in the browser's own setting (while it is closed) and starts
  them with `--disable-gpu`.
- Windows app windows are drawn from the Windows desktop at each window's real position (`APP_GRAPHICS=classic`,
  the new default): with FreeRDP's per-window pictures (`gfx`) the picture stayed where the window was when Omarchy
  moved, resized or tiled/floated it, in Edge and Notepad alike. `APP_GRAPHICS=gfx` in
  `/etc/omarchy-enterprise/windows-vm.conf` (or in the user's `~/.config/omarchy-enterprise-windows.conf`) goes back.
- Windows app windows look like the other Omarchy windows: Windows' own title bar and frame are taken off where
  Windows draws them, so a tiled app has no title bar and a floating one has Omarchy's (Super+W closes, as for Linux
  apps). Programs that draw their own title bar (Edge, Chrome, Office, the new Notepad) and tool windows are left as
  they are. `APP_TITLE_BARS=windows` keeps them.
- Every app window is placed, also windows without a title and windows with the same title as another (two
  "Untitled" documents): FreeRDP no longer gets a fixed window class, so each window keeps the Windows window id
  (`RAIL:<id>`) as its initial class in Hyprland and the launcher sends that id with its position. The starter uses
  it only when the window still has the same title. The visible frame of a window with an invisible Windows border
  now fills the Omarchy window exactly (it was a few pixels narrower).
- Windows that cannot be resized in Windows (dialogs such as PuTTY's configuration) float in Omarchy at their own size,
  centred, as fixed-size dialogs of Linux apps do: tiled they were larger, with the app in a corner and the rest grey.
- A Windows app tiled smaller than its minimum size (it looked cut) floats at that minimum; helper windows of Windows
  (TextInputHost, ShellAppRuntime, start menu, search, rdpinit, windows of no size) go to a hidden workspace instead of
  becoming empty tiles or a grey layer.
- The FreeRDP messages of the Windows apps connection no longer fill memory: FreeRDP repeats a "TODO: implement"
  message for the Windows tray icons many times a second for as long as the connection is open, into a file in
  `XDG_RUNTIME_DIR` (memory). Those lines are dropped and at most 2000 lines are kept per connection.
- GPU for the Windows VM in one button: **Use the GPU in the VM** (Control Center, Windows VM; `omarchy-enterprise
  gpu use-in-vm`) installs Looking Glass if missing, shuts the VM down, gives the set-up GPU to the VM, adds a compose
  file of its own (GPU and its audio, Looking Glass shared memory, SPICE) and makes the container again without
  touching the Windows disk (refused if the folders would change), turns the automatic suspension off, then starts
  Windows and Looking Glass; **Windows (GPU)** goes into the menu. **Give the GPU back to Omarchy…**
  (`gpu stop-using-in-vm`) undoes it. With the GPU in the VM, Edge and Chrome keep their hardware acceleration.
- After a restart a GPU given to the VM is back with Omarchy (`gpu mode vm` lasts until the restart, unless
  `gpu persistent on`): **Use the GPU in the VM** and **Windows (GPU)** give it to the VM again before starting
  Windows, and a Windows app opened meanwhile says what to do instead of failing to start the VM. A failed change of
  the VM after its state was saved is undone too, and **Undo the setup** takes the GPU out of the VM first. While the
  GPU is in the VM the automatic suspension cannot be turned back on (docker pause does not work with it).
- GPU passthrough setup: a physical PC whose kernel log mentions `kvm` (the kvm_amd and kvm_intel modules always do)
  was taken for a virtual machine and the setup stopped; only the line a guest kernel writes ("Hypervisor detected")
  counts now. Twenty checks of the form `command | grep -q` could answer "not found" under `pipefail` when the line
  was there (grep closes the pipe early): IOMMU, Intel IOMMU forced on, kvmfr loaded, the previous boot, the kvm and
  video groups and others now read the whole output.
  Experimental, not tried on a real PC with two GPUs.
- A dialog, menu or popup of a Windows app that opens partly outside the monitors is moved inside the nearest one
  (windows that Omarchy places, maximized windows and tool windows are left alone).
- `omarchy-enterprise-windows --stop` (and start/resume) from a terminal failed with "An authentication agent already
  exists": from a terminal the password is now asked there by systemctl alone.

### Windows VM on demand (#4)

Suggested by @jdeal1725-sys in #4.

- **Windows starts by itself**: opening a Windows app (RemoteApp), *Open With Windows* or the Windows desktop starts
  the stopped VM or resumes the paused one, with the notification "Starting Windows…" ("Avvio di Windows…") or
  "Resuming Windows…"; the app opens as soon as Windows really answers Remote Desktop (an X.224 handshake, not just
  the open port), so no connection error while Windows boots.
- **Automatic pause** (on, 15 minutes by default): only when no RemoteApp, Windows desktop or noVNC viewer is
  connected; `docker pause` plus a notification; the next app resumes it at once.
- **Automatic shutdown** (off by default, 60 minutes): a clean Windows shutdown (`docker stop`, up to 300 s), never
  with a connection open (checked again just before) and never while Windows is busy (CPU above 25% for 30 s,
  usually Windows Update: postponed by 30 minutes).
- One check at a time (lock), nothing in the first 5 minutes after a start or resume (no start/pause loops), "in use"
  when connections cannot be counted, every decision in the journal. The idle check is now `omarchy-enterprise vm
  idle check` (`oe/vm_idle.py`); `omarchy-enterprise-windows-idle` calls it.
- New command `omarchy-enterprise vm status | idle on|off|status|timeout N | shutdown on|off|status|timeout N`;
  settings also in Control Center → Windows VM (*Automatic shutdown*, *Minutes before shutdown*). New
  `windows-vm.conf` keys `AUTO_PAUSE`, `AUTO_SHUTDOWN`, `SHUTDOWN_AFTER_MINUTES`, `SHUTDOWN_TIMEOUT`,
  `BUSY_CPU_PERCENT`; `SUSPEND_AFTER_MINUTES` keeps working as before.
- `omarchy-enterprise diagnostics` and `winapp doctor` show the VM state (running, paused, stopped) and the timers.

### Installation

- **Pre-install check**: `./install.sh --bootstrap` stops while an `omarchy update` is pending or the PC was not
  restarted after a kernel update: "Esegui omarchy update e riavvia, poi rilancia l'installazione" ("Run omarchy
  update and restart, then run the installation again"). `--force` installs anyway.

### Full GPU passthrough (experimental, #3)

GPU passthrough based on the work of Sławomir Andreasik (omacom/omarchy#3454), suggested by Dave (@emmybearretro) in #3

- Adapted to Omarchy 4.x (the pull request was written for Omarchy 3.1-3.2): kernel parameters in their own
  `omarchy-boot-cmdline` group (Limine and systemd-boot), VFIO modules in a mkinitcpio drop-in that also keeps
  Omarchy's NVIDIA modules out when the VM gets the NVIDIA card, boot images rebuilt with `omarchy-boot-rebuild`
  (Secure Boot signatures included), Hyprland Lua configuration; Omarchy's own boot files are not edited.
- The scripts of omacom/omarchy#3454 (MIT, commit `30257e2`) in `/usr/lib/omarchy-enterprise/gpu-passthrough/`,
  with their copyright kept, behind `omarchy-enterprise gpu diagnose | setup --experimental | setup --uninstall |
  mode none|vm|host | persistent | info | looking-glass install|launch`, and in Control Center → Windows VM →
  *Full GPU passthrough (experimental)*.
- Off by default; `setup --experimental` shows the risk of a black screen at the first restart and the TTY recovery
  steps and asks to type `YES`. A single GPU (or `iommu=off` on the kernel line) changes nothing.
- Changed from the original: no `sudoers` `NOPASSWD` (password prompts), no automatic AUR installs (Looking Glass
  only on request, after listing what it installs), no programs killed to free the GPU, the monitor check always
  runs; the GPU leaves Omarchy only when no program uses it and it drives no monitor (also for `winapp gpu enable`).
  Exact backup before the setup and complete restore with `setup --uninstall`. `diagnose` is read-only.
  `omarchy-windows-vm` is not included. See `docs/gpu-passthrough.md` and `gpu-passthrough/CHANGES.md`.

## Omarchy Enterprise 1.2.4

Package `omarchy-enterprise 1.2.4-1`. The Remote Desktop package does not change (`omarchy-enterprise-rdp 1.2.3-1`).

### Windows VM

- **Hardened automatic suspension**: `omarchy-enterprise-windows-idle` now fails closed if `ss` is missing or
  errors (never suspending an active session), validates boot timestamps, writes its idle state file atomically,
  logs state transitions, and also counts active browser sessions on the `dockur/windows` noVNC viewer port
  (`WEB_PORT=8006` by default, `0` to ignore). Outgoing RDP connections to other machines are never counted.
- **Control Center & CLI suspension controls**: automatic suspension (on/off, minutes before suspend, idle
  time, *Suspend now* / *Resume*) is now fully manageable from Control Center → Windows VM (via polkit, no
  terminal needed), alongside `omarchy-enterprise-windows --pause | --resume | --status`,
  `omarchy-enterprise winapp suspend status|set`, a resume guard on the
  RemoteApp enqueue path, and `winapp doctor` checks for `SUSPEND_AFTER_MINUTES`, `ss` availability, and
  current idle elapsed time.
- **Read-only GPU capability detection**: `omarchy-enterprise winapp doctor`, `winapp gpu status`, and the
  Control Center Windows VM page report IOMMU state, PCI display devices, SR-IOV `totalvfs`, and a one-line
  passthrough verdict from `/sys` (INFO-level only, no `lspci` dependency).
- **Opt-in experimental GPU passthrough (Control Center + CLI)**: new *GPU acceleration (experimental)*
  section in Control Center → Windows VM (mode selector, eligible device picker, confirmation dialog, inline
  refusal explanations, and *Disable and restore host driver*), backed by `omarchy-enterprise winapp gpu
  status|enable|disable` and `GPU_PASSTHROUGH=off|vfio|sriov` / `GPU_PCI` in `windows-vm.conf` (off by default;
  container configuration
  is unchanged when off). Includes strict safety guards (refuses when IOMMU is off without touching the
  bootloader, refuses to unbind `boot_vga=1` or the only GPU, never installs DKMS modules, and rolls back to
  the previous host driver on failure). **Experimental and untested on real hardware** (verified with offline
  sysfs and compose unit tests only).

### Security, Reliability & Packaging

- **Authenticode verification hardening**: `oe/authenticode.py` now enforces X.509 `BasicConstraints(ca=True)`,
  `path_length`, `KeyUsage`, `ExtendedKeyUsage`, and intermediate/root validity windows across the full chain;
  cryptographically verifies RFC 3161 timestamps (TSA signature, `timeStamping` EKU chain, and `messageImprint`
  against `encryptedDigest`) and ignores unverified timestamps; validates PE certificate table bounds
  (`address >= security + 8`), stream-hashes PE files in 1 MiB chunks instead of loading up to 4 GiB into RAM,
  and never reports SHA-1 signatures as `valid`.
- **LDAP Kerberos SASL sealing with safe fallback**: `oe/laps.py` and `oe/adadmin/directory.py` now attempt
  `client ldap sasl wrapping = seal` first over plain Kerberos `ldap://` (no LDAPS/StartTLS or certificates
  required) and transparently fall back to the previous default (`sign`) with a warning if the domain controller
  rejects sealing. `workstation_setup.render_smb()` includes `client ldap sasl wrapping = seal` for new setups
  only; existing `/etc/samba/smb.conf` files are never modified on upgrade. Group Policy and AD diagnostics report
  an `INFO` line for LDAP SASL wrapping state.
- **Service, authorization & CUPS hardening**: `services_apply._write()` creates backups atomically with `O_EXCL`
  at the target mode (`0600` for secrets) and unique temp files; `apply_ldap()` removes secret `.bak-*` files
  after `sssctl config-check` and `systemctl restart sssd` succeed; `admin_auth` drops `preexec_fn` in
  multi-threaded GTK processes; `cups/oe-smb` always unlinks its temporary spool file in `finally`.
- **Windows VM, scripts, AD Admin & PKGBUILD fixes**: avoided `pipefail` + `grep -q` SIGPIPE races in
  `omarchy-enterprise-windows` and `omarchy-enterprise-certificates`; preserved simultaneously queued `.req`
  files on VM launcher relaunch; hardened `winapps-agent.ps1` trailing `\..` check; stripped quotes from
  `LANG=` in `greeter/greeter` and read it from any line of `/etc/locale.conf`; prevented VMware `.desktop` slug collisions; fixed `B008`/`B023` in
  `oe/adadmin/app.py`; added `backup=()` for the autostart `.desktop` file, deduplicated `smbclient`, and added
  `jq` to `optdepends` in `packaging/PKGBUILD`.

### Fixes after the live tests

- **Enterprise Guard after an upgrade**: files that are exactly as the installed `omarchy-enterprise` package delivered
  them (content, mode and owner, from pacman's record) are shown as `[PACKAGE]` and refresh the baseline by themselves,
  so the Pacman hook no longer ends with an error after every upgrade. Any other change is still reported as
  `[CHANGED]`; the previous baseline is kept.
- **SMB bookmarks at every sign-in**: also with network drives off, a user service tells the user's systemd and D-Bus
  where SSSD keeps the Kerberos ticket (`/tmp/krb5cc_<uid>_<random>`), so GVfs mounts the bookmarks without asking for a
  password. It runs at the start of every desktop session, at the screen and over Remote Desktop, also when the user's
  systemd manager was still running from an earlier sign-in. A GVfs that still uses another ticket cache is restarted, and
  its network shares are mounted again.
- **Windows 11 menus in the Windows apps**: the starter in the VM turns off the transparency effects of the Windows
  account at each connection, if they are on. Known limitation: modern Windows 11 (Store/WinUI/XAML) app menus,
  such as the new Notepad, can still appear empty in RemoteApp because the RDP client does not reposition the
  popup; use the classic app version as a workaround (for Notepad, remove the Store Notepad so `System32\notepad.exe`
  opens the classic one).
- **`omarchy-enterprise kerberos-smb-check`** finds that ticket too, and no longer passes `--no-pass` to `smbclient`,
  which made Samba ignore the ticket: it failed even when Kerberos worked.
  *Kerberos session cache* in the AD diagnostics finds it as well, instead of reporting `NO_VALID_CACHE`.
- **Option *Incoming Remote Desktop (RDP)*** (Control Center → Remote Desktop, *Configure this PC*, bootstrap
  `--rdp-package`, `services-apply incoming-rdp enable|disable`): on when `omarchy-enterprise-rdp` is installed. When it is
  on nothing is changed. Turning it off removes the package after a clear warning: Remote Desktop connections to the PC
  stop working, the Windows apps of the VM do not; the settings stay. It is refused while a Remote Desktop session is open.
- **`hyprland`, `aquamarine` and `hyprutils` hold scheduled updates back only when `omarchy-enterprise-rdp` is installed.**
- *Configure this PC* no longer overwrites Remote Desktop settings that the PC already has, and Group Policy no longer fails on
  the Remote Desktop settings of a PC without the package: `gpupdate` says that they are not applied.

### Enterprise Policies, CI & Documentation

All new enterprise policy features below are **off by default** (an upgraded installation behaves identically to
1.2.3 until an administrator enables them), manageable from the GTK4 Control Center (EN/IT) and from
`OmarchyEnterprise.admx` Group Policy, and verified with offline unit tests (**not yet verified on a real AD
domain or physical workstation**):

- **Browser Kerberos SSO** (`oe/browser_sso.py`, Control Center → Active Directory, ADMX `BrowserSSO`):
  configures SPNEGO/Negotiate allowlists for Firefox (safely merging only OE keys into
  `/etc/firefox/policies/policies.json` without clobbering existing admin policies) and Chromium/Chrome
  (OE-specific drop-in `omarchy-enterprise-sso.json` under `policies/managed/`). Disabling cleanly removes only
  OE's files/keys.
- **Domain password expiry notice & change** (`oe/password_expiry.py`, Control Center → Active Directory, ADMX
  `PasswordExpiry`): opt-in systemd user timer that reads `msDS-UserPasswordExpiryTimeComputed` over LDAP using
  the user's Kerberos ticket (`KRB5CCNAME`, the default cache or the one SSSD keeps in `/tmp`), notifies *N* days
  before expiry, and opens interactive `kpasswd` from the desktop. Needs `ldapsearch`; without a ticket or directory
  data the reason is in the journal.
- **Screen lock / idle timeout & legal login banner** (`oe/screen_lock.py`, Control Center → Sign-in & SSH, ADMX
  `ScreenLock`): opt-in managed `hypridle`/`hyprlock` policy for local console sessions only (explicitly
  excluding `oe-rdp` sessions and never overwriting user `~/.config/hypr/hypridle.conf`); shown as not available,
  never as active, when `hypridle` or `hyprlock` is not installed. Plus an optional legal notice rendered by the Enterprise greetd login screen.
- **Network drives at login per AD group** (`oe/network_drives.py`, Control Center → File Servers, ADMX
  `NetworkDrives`): opt-in asynchronous systemd user oneshot service after login (no PAM modifications) mounting
  eligible SMB shares per AD group via GVFS (`gio mount`) or `mount.cifs` (`sec=krb5`) with bounded timeouts
  so slow or failed shares never block sign-in. Group names may contain spaces (`domain users`); the ticket is
  found as for the password notice and passed on to GVFS, and a missing ticket is logged. Existing managed Nautilus bookmarks are unchanged.
- **Scheduled update policy** (`oe/update_policy.py`, Control Center → Updates & Recovery, ADMX `UpdatePolicy`):
  opt-in maintenance window with notify-only or unattended apply modes, mandatory `snapper` pre-update snapshot
  before applying (aborts if snapshot fails), and **never auto-reboots**. No partial upgrades: a full upgrade, the
  kernel included, or nothing. `hyprland`, `aquamarine` and `hyprutils` (the Remote Desktop engine is tied to their
  versions), `samba`, `sssd`, `krb5`, `omarchy` and `omarchy-settings` (their migrations only run with `omarchy
  update`) hold the whole update back, unless explicitly allowed: users are told that the computer must be updated
  by hand and Remote Desktop checked afterwards. After a kernel update users see *Restart to use the new kernel*.
  The databases are synchronised once and what was checked is what is installed; when nothing is installed they are
  put back as they were, so that installing a program later is not a partial upgrade. pacman has no time limit, and
  shutdown, restart and suspend are refused while it installs (`systemd-inhibit`). If pacman is busy, or they cannot
  be blocked, nothing is installed and users are told that the next run tries again. Nothing is installed while a Remote Desktop
  session is open (tried again at the next hourly run; the Control Center warns when this has gone on for more than 7
  days), nor by two runs at once. When the check, the snapshot or the update fails users are told, with
  the number of the snapshot to go back to. The notices are in the user's language, are shown once to each user
  (also to those who sign in after the window) and stay in the Control Center while they apply.
- **CI, test coverage & Italian guides**: added `.github/workflows/ci.yml` (unit tests, `ruff` bug checks,
  `shellcheck` at warning severity), added unit tests for `oe/enrollment.py` and `oe/ad_diagnostics.py`, and
  translated the 10 remaining English guides into `docs/it/`.

## Omarchy Enterprise 1.2.3

Packages `omarchy-enterprise 1.2.3-1` and `omarchy-enterprise-rdp 1.2.3-1`. Tested on Omarchy 4.6.1. Fixes only.

### Remote Desktop

- **Back into the workstation session**: with the workstation shown at the client's resolution (the default since
  1.2.0) the agent of the physical session never started ("output layout not initialized"), so every mstsc
  connection got a separate remote session. Its keyboard and pointer now wait on the physical monitor and move to the
  virtual screen when a client connects.
- **Exit during a connection**: logging out of the workstation session from RDP no longer leaves the physical monitor
  switched off; the login screen also switches the monitors on.
- The workstation agent no longer retries every two seconds for users with no session at the screen.
- No "started without start-hyprland" banner in separate remote sessions.

## Omarchy Enterprise 1.2.2

Packages `omarchy-enterprise 1.2.2-19` and `omarchy-enterprise-rdp 1.2.2-7`. Tested on Omarchy 4.6.1.

### Remote Desktop

- **The client's microphone**: with mstsc *Remote audio → Record from this computer*, the microphone of the Windows
  PC becomes the audio source *RDP client microphone* of the session while connected (MS-RDPEAI, 16-bit PCM, PipeWire),
  preferred over the PC's own microphones unless the user chose another one: Teams and other calls work from an RDP
  session. Control Center: *Client microphone*; `microphone_redirection` in `oe-rdp.toml`.
- **Printers of the Windows client**: with mstsc *Local Resources → Printers*, the printers installed on the Windows
  PC become print queues of the Omarchy session (only for the connected user, removed at disconnection; the client's
  default printer is the default). Jobs travel as PostScript, PCL or PDF through a generic driver chosen by the
  administrator; virtual printers are skipped. Control Center: *Client printers* and *Print format*; Group Policy:
  the same two settings in *Remote Desktop*. Needs `cups`, `cups-filters` and `ghostscript`.
- **Client printers: color PostScript on office printers.** PostScript and PDF jobs start with the PJL language switch,
  so printers set to PCL emulation no longer print the PostScript source as text (package `omarchy-enterprise-rdp`).
- **Log out closes a remote session**: Omarchy's *Log out* runs `uwsm stop`, which in a separate RDP session hung on
  "logging out" (and could reach the uwsm session of the physical screen). In a remote session it now ends that
  session's Hyprland: the session closes and the next connection starts a new one.
- **Remote sessions in the Omarchy language**: a remote session reads the same environment files as a normal login
  (`~/.config/uwsm/env.d`, including Omarchy's language), so the shell and the apps (Chrome too) follow it.
- **Normal size for X11 apps in a remote session**: Omarchy's `GDK_SCALE=2` (for high-density screens) made X11/XWayland
  apps such as VMware Remote Console twice as large on the remote screen, which is at scale 1; remote sessions use 1.
- **A Hyprland reload no longer changes the remote screen**: after `hyprctl reload` or an automatic reload (a changed
  file in `~/.config/hypr`), the size of the RDP screen, and the physical monitors switched off for a workstation
  session, are applied again.
- **A lock screen that died is put back by itself**: when the workstation's session stays locked but the Omarchy lock
  screen is gone (Hyprland: "you locked screen but the lockscreen app died", no password field), the new user service
  `oe-rdp-lock-guard` restarts the Omarchy shell within about 40 seconds and the lock screen comes back. It only looks
  at the Hyprland of the physical screen, never unlocks, and acts at most 3 times in 10 minutes (log tag
  `oe-rdp-lock-guard`).
- **The administrator password is asked in the Control Center window**, also when the Control Center runs in a
  Remote Desktop session. Before, the polkit prompt could appear on the session at the physical screen (dark during
  RDP) and *Apply* seemed to hang. The Control Center registers polkit's text agent (`pkttyagent`) for its own process
  only; the password goes straight to polkit and is never stored.

### Windows apps

- **Edge no longer cut after moving or resizing it**: a long window title (page, profile and browser name) reached
  Omarchy cut by RemoteApp, so Windows never got Edge's new size; the window is now recognized by the start of its
  title. Windows on a workspace that is not shown are no longer moved in Windows during a workspace switch.
- **No empty tile next to Windows apps**: helper windows of the RemoteApp session (rdpinit, ShellAppRuntime), 0x0 in
  Windows, took a tile in Omarchy; they now go to a hidden workspace. Windows of apps opened with a long title get
  their app's window class too.
- **Windows apps: one-click catalog.** 7-Zip, PuTTY, Notepad++, WinMerge and Sumatra PDF install in one click: from
  the administrator's shared folder when it holds them, otherwise from the maker's official site over HTTPS (version,
  size and SHA-256 fixed in Omarchy Enterprise; a file that differs is deleted unused). Group Policy *Programs of the
  catalog may be downloaded from their official sites* turns downloads off. Command line: `winapp add-catalog ID`.
- **Windows apps: automatic fallback to the Windows VM.** When Wine cannot install a program of the catalog, or it
  closes with an error within 30 seconds at its first start, the app moves to the Windows VM (remembered) and its
  installer opens there at the next start. A Group Policy rule that imposes Wine is never overridden.
- **"Open With Windows" in the file manager.** Right-click a Windows program, installer or PowerShell script
  (`.exe`, `.msi`, `.ps1`) in Files (Folio) → *Open With Windows*. Programs and installers run with Wine on this PC
  first and in the Windows VM when Wine cannot run them or Group Policy does not allow it; the user is not told
  which. PowerShell scripts always run in the VM (Wine has no PowerShell), in a PowerShell window that stays open;
  Windows' execution policy decides whether they may run. Documents are left to the apps of this PC, and `.bat`/`.cmd`
  files are not offered (they cannot be signed). Other file managers find *Windows* among the apps of *Open with*.
- **Confirmation before a Windows program starts**: a window shows the file's name and folder, its SHA-256 and its
  Authenticode signature (signer, issuer, root authority, time of signing). A program changed after it was signed, or
  that is not a Windows program, is never opened. The signature is checked on Omarchy against the root authorities of
  the PC; administrators can add code-signing roots (which Mozilla's list leaves out, e.g. GlobalSign Code Signing
  Root R45) in `/etc/omarchy-enterprise/code-signing-roots/`. `.msi` signatures are not checked; the signature of a
  `.ps1` script is checked by Windows when it runs.
- **Every opening is logged**: the system journal records each file opened with Windows, each cancelled or blocked
  file, with user, file, SHA-256, signature, signer and where it ran (`journalctl -t omarchy-enterprise-open`).
- **Microsoft Teams as a web app**: the Teams profile of Windows apps now offers *Add to the menu*, which adds the
  Teams web app to the Omarchy menu (`omarchy-webapp-install`, `https://teams.cloud.microsoft/`): calls with
  microphone, camera and screen sharing, without Wine or the VM. Command line: `winapp add-web teams`.
- **The Windows VM launcher asks for authorization in a window too** (start, resume, shut down from a Remote Desktop
  session, where polkit wants an administrator password). Scripts use the new internal command
  `omarchy-enterprise authorize -- COMMAND`. The VM start at login never asks.

### Migration from Windows

- **Migration from Windows in one step**: Control Center → *Domain administration* → *Migration from Windows* (or
  `services-apply migrate`). A technician names the old PC and the user; the old PC is read with the technician's
  Kerberos ticket (C$ signed, WinRM encrypted) and the user's folders (also when moved into OneDrive), Edge/Chrome/
  Firefox bookmarks, mapped drives (file manager bookmarks) and shared printers (new CUPS backend `oe-smb`, which
  prints with the Kerberos ticket of whoever prints) arrive on Omarchy, written as the user; no file is replaced.
  Browser passwords are not moved (Windows encrypts them with the user's sign-in): the report explains export/import.
  The preview shows folder sizes; Outlook data files (.pst/.ost) are skipped unless asked; the Control Center shows
  the current step. Tested live: 39,580 files (12.9 GB) and Firefox bookmarks from a Windows PC without WinRM.
  A report lists every program of the old PC with where it runs on Omarchy. Journal: `omarchy-enterprise-migrate`.

### VMware

- **VMware page** in the Control Center: Horizon connection servers and vCenter servers become menu entries for every
  account (Horizon client on that server; vSphere Client as a web app); the Horizon client is installed from the AUR
  (`omarchy-pkg-aur-add omnissa-horizon-client`, in a terminal), VMware Remote Console from the administrator's
  `.bundle` of the Broadcom portal (named `<version>.<build>` or `<version>-<build>`; a file other users can change
  is refused). Command: `services-apply vmware set|install-vmrc|status`.
- **VMware Remote Console installs on Arch**: the VMware installer asked where service scripts go (Arch has no
  `/etc/init.d`) and stopped; an empty `/etc/init.d` is now created first. An installer that stops shows its last lines
  instead of only "exit 1".

### Login screen

- **No error bar after an update**: when a package update replaced the login screen's configuration while it was
  shown, Hyprland reloaded it in between and showed "cannot open …/greeter.lua" in a red bar until the next restart.
  The login screen no longer reloads its configuration.

## Omarchy Enterprise 1.2.1

Packages `omarchy-enterprise 1.2.1-7` and `omarchy-enterprise-rdp 1.2.1-12`. Live-tested on Omarchy 4.6.1
(Hyprland 0.57, aquamarine 0.16) on a workstation joined to an Active Directory domain, with Windows Remote Desktop
Connection (mstsc, two Full HD monitors) as the client and a Windows 11 VM for the Windows apps.

### Windows apps of the VM

- **Suspension instead of cold start**: the VM is suspended (`docker pause`, memory and open programs kept) after
  `SUSPEND_AFTER_MINUTES` (default 15) without connections from this PC, and resumed in under a second by the next
  app. New units `omarchy-enterprise-windows-pause.service`, `omarchy-enterprise-windows-idle.timer`.
- **Start at login** in the background for users with Windows apps of the VM (`PRESTART=apps|all|no`).
- **A window class per app** (`oe-winapp-<app id>`) on the one shared connection.
- **Open Omarchy files in the right Windows app**: the home folder is shared as `\\tsclient\home` and the path is
  translated; menu entries take a file and list the file types of the program (Open with).
- **Automatic reconnection** after a network break, a PC suspend or a VM resume.
- **`omarchy-enterprise winapp doctor`**: VM stopped or suspended, RemoteApp not allowed, an open Windows desktop
  session, a refused logon, a session left open; also in the Control Center.
- **HiDPI**: Windows draws the apps at the Omarchy monitor's scale; window placement works at any uniform scale.
- The list of the VM's programs is **refreshed by itself** at each apps connection.
- **Fallback to `sdl-freerdp3`** (Windows desktop) without XWayland or `xfreerdp3`.
- VM preparation: a third line keeps the Windows clock right after a resume.
- Windows apps opened inside a Remote Desktop session get a desktop as large as its monitors (1.2.1-6: it was
  1024x768 and Edge was cut).

### Remote Desktop

- **Client drives**: drives shared in mstsc (*Local Resources → Drives*) appear in `~/tsclient/<letter>` during the
  connection. Control Center switch *Client drives*, key `drive_redirection` in `oe-rdp.toml` (on by default).
- **Several monitors**: with mstsc *Use all my monitors*, each client monitor becomes a Hyprland monitor placed as on
  the client, with its own workspaces (remote sessions and the session at the screen on a virtual output). They travel
  as one image of at most 3840×2160 in total, which mstsc shows as one wide monitor (like `mstsc /span`): each screen
  shows its own part at full resolution, also after mstsc is minimized and restored. While mstsc is minimized no
  picture is sent; when it is restored the whole picture is sent again as a key frame.
- **Higher picture quality** on the LAN: 60 frames per second, 20 Mbit/s, H.264 quality 18 (was 30, 10 and 23), still
  encoded by the GPU.
- Fixes found live: files of the client drives open and copy in both directions (the open request asked mstsc for
  undefined share modes); mstsc with several monitors no longer reconnects when restored from the taskbar.
- Printers and smart cards of the client are not redirected yet (only drives); printers are planned for the next version.

### Windows apps with Wine (fixes)

- *Other program* with a single `.exe` that installs nothing (for example a viewer that runs as it is) is kept as a
  program without installation instead of failing with "program not found"; if the installer added exactly one
  program, that one is used.
- The size of a folder to copy is checked before a Wine prefix is created; menu entries are readable (0644).

### Language

- The Control Center and the domain administration tools speak the language chosen in Omarchy (Setup > Region >
  Language, `~/.config/omarchy/language`), also when the session's `LANG` is still English (Omarchy sets `LANG` only
  for apps started after the next sign-in). Without that choice the session's `LANGUAGE`/`LANG` decide, as before.

### Windows apps with Wine

- *Add a Windows app with Wine* (Control Center → Windows VM): programs that work with Wine run on Omarchy itself,
  without the VM, each in a Wine prefix of its own. Runtime: the system `wine` package (default; signed, nothing
  downloaded) or, when Group Policy chooses it, umu-launcher with a Proton build pinned at install time (it needs
  `repo.steampowered.com`, which firewalls often block as the application Steam). Each install writes a log
  (`~/.local/state/omarchy-enterprise/wine/<app>.log`) named in the error message. Ready profiles: 7-Zip and PuTTY (tested), WinSCP, Notepad++, KeePass 2, IrfanView, WinMerge, Sumatra PDF (reported working, to be tried), older .NET Framework 4.x programs; programs without installation (.exe, also with their folder) are copied into their own prefix. Installers come from a
  file or from a shared folder named by Group Policy (Kerberos); nothing is downloaded from the internet.
- Each app opens with *Automatic*, *Wine* or *Windows VM*. The page says honestly what works with Wine and what
  needs the VM (Microsoft 365, Teams, Adobe Acrobat, anti-cheat, DRM, kernel drivers, USB license keys, smart card
  signing, device drivers), and which profiles were tested on Omarchy Enterprise.
- Group Policy *Windows apps: Wine or Windows VM* (ADMX): default engine, rules per app, whether users may change
  it, Wine runtime, shared folder of the installers; written by `gpupdate` to `/etc/omarchy-enterprise/windows-apps-policy.json`.
- `omarchy-enterprise winapp profiles | add-wine | installers | engine`.

## Omarchy Enterprise 1.2.0

Packages `omarchy-enterprise 1.2.0-8` and `omarchy-enterprise-rdp 1.2.0-1`. Live-tested on Omarchy 4.6.1
(Hyprland 0.57, aquamarine 0.16) on a workstation joined to a real Active Directory domain, with Windows
Remote Desktop Connection (mstsc) as the client. An independent security review is still recommended
before wide production use (see the availability matrix).

### Windows apps on Omarchy

- Programs installed in the Windows VM (Office, Edge, Notepad…) open as their own Omarchy windows with a menu
  icon (RemoteApp): Omarchy title bar and buttons, every window mode (tiling, scrolling, floating, full
  screen, workspaces). The Windows desktop is never shown and nothing is installed on Omarchy.
- *Find the apps installed in the VM* lists the Start menu programs with their own icons, also while apps
  are open; `omarchy-enterprise winapp list | add | remove | run | presets | scan`.
- All apps of a user share one connection and one Windows session: a hidden PowerShell in the VM (run through
  `conhost --headless`, no console window) starts each program from a private queue. Windows that Windows
  maximizes (Edge) are restored so they follow the Omarchy size; the RemoteApp desktop spans the Omarchy
  monitors, so tiled or large apps are drawn whole. The session stays ready 2 minutes after the last app
  closes, then it is logged off.
- `1.2.0-2`: the in-VM starter is loaded by a small bootstrap. In `1.2.0-1` it no longer fitted in the RemoteApp
  arguments (16000 bytes of UTF-16), so Windows never ran it: apps and the search waited without an answer.
  A connection opened by a search is also reused by the apps opened next.
- `1.2.0-3`: after a search the common programs (Notepad, Office, Edge…) stay in the list after the ones found:
  Windows 11 Store programs such as Notepad have no program path in the Start menu and were no longer offered.
  The first window of a newly opened app joins Omarchy's tiling (RemoteApp windows arrived floating and large);
  its dialogs keep floating, and Super+T floats the app again (also when two apps are opened a moment apart).
- `1.2.0-5`: after leaving Omarchy with Windows apps open, the next app opened nothing (the connection went back to
  the old Windows session, which showed no window): that session is now logged off and the app opens in a new one.
- `1.2.0-6`: Windows apps follow the size Omarchy gives their window (tiled, floating, resized): FreeRDP did not
  pass it to Windows, so Edge kept its own size and looked cut. With every monitor at scale 1.
- `1.2.0-7`: a floating Windows app no longer drifts to the right (invisible Windows border); when the apps
  connection goes back to a Windows session still open, the starter left there hands over to the new one.
- Known issue: Edge is drawn whole when it opens, but after the window is moved (swapped tiles, dragged) part of
  it can look cut; closing and reopening Edge shows it whole again. Notepad and the other programs tried are not
  affected.

### Active Directory and Group Policy

- **Configure this PC**: a Control Center wizard (and `omarchy-enterprise workstation`) joins the domain and
  applies the settings of a reference workstation from an exported profile (no passwords): Samba member with
  TERMSRV service names, SSSD, AD PAM, administrators (sudo, polkit), login screen, Remote Desktop, SSH, proxy.
  A PC already in the domain keeps its trust.
- **Group Policy**: OmarchyEnterprise.admx/.adml (en-US, it-IT) for the domain's Central Store;
  `omarchy-enterprise gpupdate` (also `--dry-run`) reads the GPOs that apply to the computer and their
  Registry.pol from SYSVOL with the machine account, and applies Remote Desktop, SSH, proxy, firewall
  networks, administrators and login screen, only where they differ; `gpresult`; refresh every 90 minutes;
  Control Center page.
- **LAPS**: the domain's Microsoft LAPS GPO rotates the root password at each Group Policy refresh and stores
  it in Active Directory (ms-Mcs-AdmPwd: AD first, then chpasswd), readable with the usual LAPS tools;
  "Change the password now" in the Control Center (`gpupdate --laps-reset`).
- AD console: **Workstation fleet** dashboard (Omarchy and Windows workstations with system, version, last
  logon, LAPS state, RDP/SSH reachability, tiles for what needs attention); Omarchy PCs publish
  "Omarchy Enterprise <version>" in operatingSystem/operatingSystemVersion.
- AD console: **PowerShell** on any Windows computer of the domain via WinRM with Kerberos (commands and .ps1
  scripts, ready-made read-only commands, nothing typed is stored).
- AD console: select several objects (enable, disable, unlock, must change password, membership, move,
  delete); CSV export; user import from CSV with preview (no password → created disabled); LAPS password of a
  computer on request; operations log of every change (no values, no passwords).

### Remote Desktop

- The session open at the screen now uses the **client's resolution**: a virtual output at the size of the
  mstsc window is created when the connection starts, the physical monitors are switched off inside Hyprland
  (their workspaces move to it) and come back, with the same layout, when it ends. Control Center → Remote
  Desktop → *Workstation session resolution* (`seat_resolution = "client"`, the default, or `"monitor"`).
- **Connections by IP address**: mstsc sends NTLMv2, which a domain controller verifies through winbind
  (`ntlm_auth`, the computer account's secure channel), as a Windows domain member does; the service never
  sees the password, NTLMv1 is never accepted, connections by name still use Kerberos only
  (`allow_ip_logon`, Control Center *Allow connections by IP address*, on by default).
- **Sound and files**: sound plays on the client; files can be copied and pasted in both directions.
  Remote desktops can use sudo, polkit prompts and mounts.
- Remote desktops after Omarchy 4.6.1: Hyprland of a new remote session starts through
  `/usr/lib/oe-rdp/hyprland-remote` (the user's configuration without `misc.startup_hold_layer`, which made it
  abort); remote sessions no longer ask for an administrator password for network or drive control (polkit,
  as Windows does).
- **Update self-test**: after Omarchy, Hyprland, aquamarine, mesa and related updates, `oe-rdp-compat` starts
  a short real remote session and reports "remote desktops do not start" if it fails (Updates & Recovery,
  "Test a remote session").
- mstsc shows Windows status codes for failed logons (wrong credentials, clock difference); the machine
  Kerberos ticket is requested in the background at start; `oe-rdp-setup` listens on the LAN address by
  default (`0.0.0.0` only as a last resort).
- Login screen: a user who signs in at the screen while a separate remote desktop of the same account is still
  open gets the desktop: that remote session is logged off first and the environment it left in the user's
  systemd manager is cleared (the local Hyprland crashed with it).

### Control Center and system

- **Firewall** page: ufw rules read without a password; allow Remote Desktop, SSH or a port from an address
  or network, delete a rule, turn the firewall on and off (`services-apply firewall`).
- Windows VM guide: how to let domain users who are not administrators in (Remote Desktop Users).

## Omarchy Enterprise 1.0.0

Packages `omarchy-enterprise 1.0.0-3` and `omarchy-enterprise-rdp 1.0.0-1`. First stable
version number: Active Directory administration from Omarchy, a login screen for Omarchy 4.6,
SSH for domain groups, all managed from the Control Center. Live-tested on Omarchy 4.6
(Hyprland 0.57, aquamarine 0.16) on a workstation joined to a real Active Directory domain,
with Windows Remote Desktop Connection (mstsc) as the client; Omarchy 4.5 remains supported.
An independent security review is still recommended before wide production use (see the
availability matrix).

### Control Center

- New page **Domain Administration**: opens each Active Directory tool directly and shows
  whether its components are installed (Samba Python for the directory, WinRM with Kerberos
  for the Windows servers).
- New page **Sign-in & SSH**: which login screen is in use, switch between the Enterprise
  login screen and SDDM; SSH for domain accounts with the allowed AD groups and Kerberos
  tickets, applied with administrator authorization.
- New page **Proxy**: one HTTP proxy for every account, local and domain
  (browsers, `pacman`, curl, Python), with exceptions for the domain and the
  internal networks (suggested automatically). It writes a marked block in
  `/etc/environment` and a sudo drop-in checked with `visudo -c` (rolled back if
  rejected); it applies from the next sign-in. Command:
  `omarchy-enterprise services-apply proxy enable|disable|status`.
- Enterprise Guard also watches the login screen, SSH and Remote Desktop settings
  (`/etc/greetd/config.toml`, `/etc/pam.d/omarchy-enterprise-login`, `/etc/pam.d/sshd`,
  the sshd drop-in, the SSSD login drop-in, `login-screen.conf`, `nsswitch-ad.lines`,
  `/etc/oe-rdp/oe-rdp.toml`, and the proxy: `/etc/environment`,
  `/etc/sudoers.d/50-omarchy-enterprise-proxy`). After the upgrade, run `sudo omarchy-enterprise-guard backup`
  once to record them in the baseline.
- Windows VM launcher: the VM counts as running only when its unit is active, not when
  something answers on `127.0.0.1:3389`. Before, a Remote Desktop service listening on
  `0.0.0.0:3389` made the launcher skip the start and connect to that service instead of
  Windows; now the VM is started and, if the port is taken, a notification says so.
  The Remote Desktop and Windows VM pages show the listening address and report this conflict.

### Active Directory administration (`omarchy-enterprise-ad`)

- New `omarchy-enterprise-ad`: native Active Directory administration in the
  spirit of Windows RSAT, with a sidebar of tools: Users and computers, DNS,
  DHCP, Group Policy, Sites and Services, Domains and Trusts, Administrative
  Center (AD Recycle Bin, password settings objects), ADSI Edit,
  Certification Authority, DFS Management and Shared Folders.
- It signs in with the administrator's Kerberos ticket (or `kinit` into a
  private cache that is removed at exit); no password is stored, and Active
  Directory decides what each account may change.
- Directory, DNS records/zones and Group Policy talk to the domain controller
  directly (LDAP with sealing, the DNS server RPC, `samba-tool gpo`). DHCP, DNS
  server settings, the certification authority, DFS and file shares use WinRM
  with Kerberos and encrypted messages, running fixed PowerShell scripts whose
  values travel as data only; WinRM (port 5985) must be enabled on those
  servers. Optional dependencies: `python-pywinrm` and `python-pykerberos` (pywinrm's
  Kerberos support needs the `kerberos` module, not `python-requests-kerberos`).
- Not covered (use Windows): creating trusts, transferring FSMO roles, Group
  Policy security settings, scripts and preferences, writing GPO security
  filtering.
- WinRM: a missing `python-pykerberos` is reported clearly instead of pywinrm's
  technical error.

### Omarchy 4.6 compatibility, login screen and SSH

- Omarchy 4.6 copies its own `/etc/nsswitch.conf` over the system one at every
  update, which removes the directory (SSSD) sources: domain users disappear,
  and neither the login screen nor Remote Desktop accepts them. A pacman hook
  now puts them back after every Omarchy update (`/etc/omarchy-enterprise/nsswitch-ad.lines`
  if present, otherwise `sss` on the passwd and group lines when SSSD is configured).
- Login screen for Omarchy 4.6: Omarchy replaced SDDM with greetd and a
  screen that signs in one preconfigured local user. Omarchy Enterprise now
  ships its own greetd login screen, drawn with Omarchy's components (same
  look, keys and keyboard layouts): it asks for the user name (local,
  `user@domain` or `DOMAIN\user`), then the password, through the PAM service
  `omarchy-enterprise-login` (Active Directory stack when joined; SSSD GPO
  access control maps it as an interactive logon). No autologin.
  `sudo omarchy-enterprise services-apply login-screen enable` (or `disable`
  to go back to SDDM, `status`), effective at the next boot. Omarchy's update
  migration switches to its own screen only while SDDM is enabled, so it no
  longer undoes this.
- Login screen: on a domain-joined workstation the screen chooses where a plain
  name signs in, the domain (default) or this computer, with the button in
  the top-left corner or Tab on the name; a local name never resolves to a
  domain account or the other way round. Names written in full are used as
  written. `login-screen enable` takes the domain from Samba and SSSD and
  writes it to `/etc/omarchy-enterprise/login-screen.conf`.
- SSH for domain accounts in chosen Active Directory groups:
  `sudo omarchy-enterprise services-apply ssh enable --group "domain admins@example.com"`
  (repeatable; `disable`, `status`, `--no-kerberos`). sshd's PAM service moves to
  the Active Directory stack; local accounts sign in as before, a domain account
  only when it belongs to one of the groups, with its password or its Kerberos
  ticket (GSSAPI; SSSD's localauth plugin maps the principal). Checked with
  `sshd -t` and rolled back if sshd rejects it.
- Remote Desktop: the service listens on its address even before the network
  has assigned it at boot (no more failed starts), and the workstation agent
  no longer starts for the login screen's system account.
- Multi-session after an aquamarine update: run `sudo oe-rdp-compat rebuild`
  (Control Center → Updates → Remote Desktop compatibility).
- Windows VM: the VM unit now stays active while Windows runs. When the host
  shuts down or reboots, Windows gets an orderly shutdown (up to 120 s) before
  Docker stops. Before, a host reboot could cut the VM off.

## Omarchy Enterprise 0.6.0

Remote Desktop with Active Directory login. Laboratory release: live-tested
with Windows 10 Remote Desktop Connection (mstsc) against an Active Directory
domain; an independent security review is required before production use.

New package `omarchy-enterprise-rdp` (the Remote Desktop service, `oe-rdp`):

- Native mstsc with mandatory TLS and NLA. Kerberos only, with the
  workstation's computer account (no service account, no stored password);
  Kerberos user-to-user, which mstsc requests, is answered with the computer
  account's TGT. NTLM is refused, so connecting by IP address is rejected.
- Authorization by Active Directory groups through SSSD (any of several
  groups); SSSD can apply the AD right "Allow log on through Remote Desktop
  Services" (`oe-rdp-setup --sssd-gpo`).
- Privilege separation: a hardened root service holds TLS, Kerberos keys and
  authorization; the desktop is served by an agent in the user's session that
  never sees keys, tickets or the delegated password.
- Workstation mode (like Windows 11 Pro) and multisession mode (like Windows
  Server RDS): one headless Hyprland desktop per user on the GPU, one session
  per user by default, take-over of an existing connection, disconnected
  timeout, idle (no input) timeout, per-session memory/CPU/process limits, `oe-rdp-sessions`
  list/disconnect/close.
- Console privacy: while the workstation's own session is used remotely its
  monitor is turned off (DDC/CI) and local keyboards and mice are disabled
  (only real kernel input devices: the Remote Desktop keyboard and pointer, which
  Hyprland may name `unknown-device`, are never touched);
  on disconnect the session is locked. Vanished clients are detected within
  about a minute.
- Reproducible offline build from one source bundle: pinned revisions,
  `Cargo.lock`, vendored crates, no developer paths; third-party license
  inventory included.

Control Center:

- Remote Desktop page shows and edits the live service (start at boot, mode,
  allowed groups, limits) and lists, disconnects or logs off sessions;
  changes are applied with administrator authorization (`pkexec`) by
  `omarchy-enterprise services-apply`, with backups and verification.
- LDAP directory (any LDAP server) for sign-in through SSSD and as the
  company address book.
- Contacts & Calendars: Thunderbird preconfigured with CardDAV, CalDAV and
  the LDAP address book; vCard (.vcf) import.
- Complete Italian translation of the new pages.

Updates: `oe-rdp-compat` and a pacman hook check, after every Hyprland or
aquamarine upgrade, that the remote-session patch still matches; the Control
Center (Updates & Recovery) and `sudo oe-rdp-compat rebuild` rebuild it from the
official aquamarine source of the installed version.

Also: application icon and status colours in the Control Center; Omarchy menu
and terminal console show the Remote Desktop service (`omarchy-enterprise
rdp-status`); the installer accepts AD group names with spaces (Domain Users).

Windows VM launcher (`omarchy-enterprise-windows`, menu entry "Windows"): starts the
Windows virtual machine container when it is off, for any user seated at the
workstation (polkit allows only starting and stopping that VM), asks each user
once for the password (kept in the user's keyring); domain users sign in to
the VM with the same account they use on Omarchy (`user@domain`, any domain).
Configured in `/etc/omarchy-enterprise/windows-vm.conf`.

Omarchy integration: every `omarchy-enterprise-*` command now describes itself to
Omarchy's own CLI and menus (`omarchy enterprise windows`, `omarchy enterprise
guard`, ...); internal commands are hidden there. The Overview counts only real
checks: optional installer steps, services that are not enabled (for example `smb`
on a workstation that shares no folders) and root-only files no longer appear as
"to check"; Active Directory and Guard show what a normal user can verify, and the
Windows start policy reflects the launcher ("Starts on demand").

License: MIT for both packages; the Remote Desktop package uses the IronRDP
and sspi forks under their MIT option and ships aquamarine (BSD-3-Clause).

Known limitations: no audio, drive, printer
or smart-card redirection; DDC/CI is needed to turn the monitor off. An
independent security review is required before production use.

## Omarchy Enterprise 0.5.0

First public release, tagged `v0.5.0`. This early release is not
production-ready; see the [availability matrix](docs/availability.md).

- Native GTK4 and Libadwaita Control Center and standalone staging workflows.
- AD configuration review, Guard, managed SMB bookmarks and printer drafts
  with scoped planning and recovery tools.
- Optional Windows workspace planning with manual startup.
- Signed pacman repository and signed package, installed and removed cleanly
  in a clean Arch environment.
- Features exercised on a real reference Omarchy workstation during
  development; clean Omarchy installation acceptance is pending (see the
  [availability matrix](docs/availability.md)).
- Uniform MIT licensing with SPDX identifiers for original sources.
- Control Center: the Windows page reports the FreeRDP client as UNAVAILABLE
  when FreeRDP is not installed instead of failing.
- Inbound RDP remains unavailable. See the [roadmap](ROADMAP.md).

The Arch package version is `0.5.0-1`. It upgrades earlier laboratory builds
such as `0.5.0lab15-2`.
