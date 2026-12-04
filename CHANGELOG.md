# Changelog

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
