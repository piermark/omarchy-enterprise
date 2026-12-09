# Changelog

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
