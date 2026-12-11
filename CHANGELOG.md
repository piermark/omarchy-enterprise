# Changelog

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
