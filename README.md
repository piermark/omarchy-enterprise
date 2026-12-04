# Omarchy Enterprise

![Omarchy Enterprise, bringing enterprise workstation capabilities to Omarchy Linux](assets/banner.png)

**Bringing enterprise workstation capabilities to Omarchy Linux.**

Created by **[Marco Porro](https://www.marcoporro.it)** ([x.com/MarcoPorro](https://x.com/MarcoPorro) · [www.marcoporro.it](https://www.marcoporro.it))

Repository: **[github.com/piermark/omarchy-enterprise](https://github.com/piermark/omarchy-enterprise)** · Version **0.6.0** (tag `v0.6.0`, packages `omarchy-enterprise 0.6.0-5` and `omarchy-enterprise-rdp 0.6.0-5`) · License **[MIT](LICENSE)**

**New in 0.6.0**

- **Remote Desktop with Active Directory login:** connect from Windows with the built-in Remote Desktop
  Connection (`mstsc`) and sign in with your domain account (TLS, NLA, Kerberos), in workstation or
  multisession mode, with console privacy, session limits and timeouts, managed from the Control Center.
- **Windows VM launcher:** one click starts the Windows virtual machine and signs you in with the same
  domain account you use on Omarchy, for every user of the workstation.
- **Contacts and calendars:** Thunderbird preconfigured with **CardDAV** (contacts), **CalDAV** (calendars)
  and the **LDAP** company address book, plus vCard (`.vcf`) import.
- **LDAP directory:** sign in with accounts from any LDAP server through SSSD.
- **Update safety:** a pacman hook and the Control Center check, after every Omarchy, Hyprland or
  aquamarine update, that Remote Desktop still matches the system, and rebuild its patch when needed.

See [Remote Desktop](docs/remote-desktop.md), [Windows VM](docs/windows-vm.md) and the [changelog](CHANGELOG.md).

![Remote Desktop page of the Control Center](assets/screenshots/control-center-remote-desktop.png)

[![License: MIT](assets/license-mit.svg)](LICENSE)

Omarchy Enterprise is an unofficial, independent workstation extension designed
specifically for Omarchy Linux. A native GTK4 and Libadwaita Control Center helps
desktop users review configuration, workstation resources and recovery options.
A separate administrative CLI reviews plans and applies scoped changes only with
explicit approval.

**Early release, not production-ready:** see the [availability matrix](docs/availability.md).

## Install

One-time setup: trust the release key and add the signed Omarchy Enterprise
pacman repository.

```sh
curl -fsSLO https://piermark.github.io/omarchy-enterprise/omarchy-enterprise-signing-key.asc
gpg --show-keys --with-fingerprint omarchy-enterprise-signing-key.asc
# must show: CDBB 05E0 13F4 F1E8 BBE8  F000 6E3D 9649 B45A DEC7
sudo pacman-key --add omarchy-enterprise-signing-key.asc
sudo pacman-key --lsign-key CDBB05E013F4F1E8BBE8F0006E3D9649B45ADEC7
printf '\n[omarchy-enterprise]\nSigLevel = Required DatabaseRequired\nServer = https://piermark.github.io/omarchy-enterprise/$arch\n' \
  | sudo tee -a /etc/pacman.conf
```

Then install:

```sh
sudo pacman -Syu omarchy-enterprise
```

Open **Omarchy Enterprise** from the Omarchy menu. Updates arrive with Omarchy's
system update or `sudo pacman -Syu`. The repository and the package are signed
with the release key; Pacman refuses unsigned or altered files. For a manually
verified install, see [Install the prebuilt package](#install-the-prebuilt-package)
or [Build the package from source](#build-the-package-from-source).

---

## Contents

- [Install](#install)
- [Feature overview](#feature-overview)
- [Remote Desktop: how it works](#remote-desktop-how-it-works)
- [Windows VM: how it works](#windows-vm-how-it-works)
- [Screenshots](#screenshots)
- [Architecture](#architecture)
- [Command-line tools](#command-line-tools)
- [Release downloads and verification](#release-downloads-and-verification)
- [Install the prebuilt package](#install-the-prebuilt-package)
- [Build the package from source](#build-the-package-from-source)
- [Evaluate from source (no installation)](#evaluate-from-source-no-installation)
- [Feature availability and limitations](#feature-availability-and-limitations)
- [Documentation](#documentation)
- [Roadmap](#roadmap)
- [Security and contributions](#security-and-contributions)
- [License and acknowledgments](#license-and-acknowledgments)

## Feature overview

### Control Center (GTK4 and Libadwaita)

The desktop application for the regular user session, in English and Italian. It opens on an
**Overview** with a summary of what is fine, what to check and what has problems, then offers pages for
**Active Directory** (and LDAP), **File Servers**, **Printers**, **Windows VM**, **Remote Desktop**,
**Contacts & Calendars**, **Security**, **Inventory**, **Updates & Recovery** and the **Installer**.
Pages show the live state with coloured status badges. Changes to system services (Remote Desktop,
LDAP, Thunderbird) are applied with administrator authorization (`pkexec`), with a backup of every file
and a check before activation. A Zenity fallback is used when GTK4 or Libadwaita are unavailable. The
Omarchy menu and the terminal console (`omarchy-enterprise-view`) show the same information.
See [Control Center](docs/control-center.md).

### Standalone profile

Offline profile staging in a private, user-owned directory (mode 0700), with a journal for recovery
and rollback. It installs no packages, starts no services and does not enroll the machine in a domain.
It is the recommended first step. See [quick start](docs/quick-start.md).

### Active Directory: Samba ADS, SSSD and Kerberos

Generates and reviews Samba ADS, SSSD and Kerberos configuration before any change approval. Samba
maintains the machine trust, SSSD resolves directory users and groups and handles PAM login, Kerberos
supplies tickets. Domain users sign in at the graphical login (SDDM) with their home directory created
on first login. Local diagnostics cover DNS SRV discovery, time synchronization, machine trust and SSSD
resolution. Group names with spaces (for example `domain users`) are supported.
See [Active Directory](docs/active-directory.md).

### LDAP directory (any LDAP server)

For sites without Active Directory: an SSSD domain for an LDAP server (OpenLDAP, 389 Directory Server,
FreeIPA and others) lets directory accounts sign in, limited to the groups you choose. Login requires an encrypted
connection (`ldaps://` servers or the site CA certificate). The same directory can be used as the
company address book in Thunderbird. Configured from **Active Directory → LDAP directory**.

### Contacts & Calendars (Thunderbird, CardDAV, CalDAV, LDAP, vCard)

One page configures Thunderbird for every user of the workstation, through system-wide AutoConfig:

- **CardDAV** address book (contacts synchronized with Nextcloud, SOGo, Radicale, iCloud and others);
- **CalDAV** calendar;
- **LDAP** company address book (read-only);
- **vCard import**: `.vcf` files are checked and opened in Thunderbird.

URLs use `{user}` for the user's name, so one setting serves everyone; each user enters only their own
password the first time. Thunderbird can be installed from the same page.

### File servers (SMB) and Nautilus bookmarks

A policy describes friendly names, shares or servers and optional AD groups. After an administrator
deploys it, the desktop user previews eligible Nautilus bookmarks and confirms the sync. Personal
bookmarks are preserved, and each sync keeps a private checkpoint for recovery. Kerberos access uses the
desktop GVFS SMB backend. See [file servers](docs/file-servers.md).

### Printers (CUPS)

Discovers local CUPS queues and drafts driverless IPP or IPPS queue plans with names beginning with
`oe-` and at most one default. Queue changes check ownership, endpoints and pending jobs first, and every
change has a receipt for recovery. SNMP printer monitoring is available from the terminal.
See [printers](docs/printers.md).

### Windows VM

A Windows virtual machine in a Docker container ([dockur/windows](https://github.com/dockur/windows)),
opened from the **Windows** menu entry or the Control Center: started on demand, signed in with the same
domain account, available to every user of the workstation. See
[Windows VM: how it works](#windows-vm-how-it-works) and [Windows workspace](docs/windows-workspace.md)
for planning a new guest.

### Remote Desktop (package `omarchy-enterprise-rdp`)

Connect from any Windows PC with the built-in Remote Desktop Connection and sign in with your Active
Directory account, as you would to a Windows PC. See
[Remote Desktop: how it works](#remote-desktop-how-it-works).

### Enterprise Guard, updates, backup and recovery

Guard compares managed configuration (SSSD, Samba, Kerberos, NSS, PAM and more) against a saved
baseline and reports drift. Update checks, package integrity, snapshot readiness and offline image
rollback are in **Updates & Recovery**, together with the **Remote Desktop compatibility** check (see
below). Interrupted operations are recovered from their journals, receipts or bookmark checkpoints with
a fresh, scoped approval. Inventory, compliance, audit and certificate tools are available from the
terminal. See [security](docs/security.md) and [recovery](docs/recovery.md).

## Remote Desktop: how it works

![How a Remote Desktop connection works](assets/remote-desktop-flow.png)

**What you get**

- The original Windows client: `mstsc /v:ws01.example.com`, user `EXAMPLE\user1`. No client software.
- **TLS and NLA are mandatory.** Authentication is **Kerberos only**, with the workstation's computer
  account (the keytab Samba already maintains): no service account and no stored password. Windows'
  Kerberos user-to-user requests are answered with the computer account's ticket. NTLM is refused, so
  connecting by IP address is rejected: use the workstation's name.
- **Authorization by AD groups** (one or more, for example `domain users@example.com`). With
  `--sssd-gpo`, SSSD also applies the AD right *Allow log on through Remote Desktop Services*.
- **Graphics and input:** H.264 (AVC420) hardware encoding through VA-API, the client's screen size,
  keyboard layout and mouse. Audio, drive and printer redirection are not available yet.

**Two modes**

| Mode | Like | What the user gets |
| --- | --- | --- |
| `workstation` | Windows 11 Pro | The user's own desktop at the workstation. Only the user signed in at the workstation can connect. |
| `multisession` | Windows Server RDS | A separate desktop for each user, started on demand on the GPU (headless Hyprland), several users at the same time. |

In both modes there is **one session per user** by default: a user who is already signed in at the
workstation gets that desktop back, and a new connection takes over the previous one.

**Console privacy (workstation desktop):** while the workstation's own session is used remotely, its
monitor is turned off (DDC/CI) and the local keyboard and mouse are disabled, so nobody at the desk can
see or use the session. On disconnect the session is locked and must be unlocked with the password.

**Privilege separation:** a hardened root service (`oe-rdp`) holds TLS, the Kerberos keys and the
authorization. The desktop is served by an agent that runs as the user inside the user's session; it
receives the already-authenticated connection over a Unix socket and never sees keys, tickets or the
password.

**Limits and timeouts** (Control Center → Remote Desktop, or `/etc/oe-rdp/oe-rdp.toml`):

| Setting | Default | Effect |
| --- | --- | --- |
| `max_sessions` | 10 | Maximum remote desktops at the same time |
| `single_session_per_user` | true | Reconnect users to their existing desktop |
| `idle_timeout_minutes` | 0 (never) | Disconnect after this many minutes without keyboard or mouse input |
| `disconnected_timeout_minutes` | 120 | Log off remote desktops left disconnected |
| `session_memory_max`, `session_tasks_max`, `session_cpu_quota` | 25%, 4096, 200% | Per-session resource limits |

Vanished clients (network lost, laptop closed) are detected within about a minute (TCP keepalive).

**Administration:** `sudo oe-rdp-sessions list | disconnect USER | close USER` (sessions at the
workstation are never closed); `rdp-status --sessions` in the Omarchy menu and terminal console.

**Setup** on a workstation joined to AD:

```sh
sudo pacman -U omarchy-enterprise-rdp-0.6.0-5-x86_64.pkg.tar.zst
sudo net ads dns register -P                  # the workstation name must resolve
sudo net ads setspn add TERMSRV/ws01.example.com -P
sudo net ads setspn add TERMSRV/WS01 -P
sudo net ads keytab create -P
sudo oe-rdp-setup --allowed-group "domain users@example.com" --sssd-gpo
```

Then open port 3389 only to the client networks. Everything else is in the Control Center.

**After Omarchy updates:** workstation mode does not depend on the Hyprland version. Multisession uses a
small patch of the aquamarine library: a pacman hook checks it after every Hyprland or aquamarine
update, and **Updates & Recovery → Remote Desktop compatibility** (or `sudo oe-rdp-compat rebuild`)
rebuilds it from the official source of the installed version.

Full guide: [Remote Desktop](docs/remote-desktop.md) · [Desktop remoto (italiano)](docs/it/remote-desktop.md).

## Windows VM: how it works

1. The user clicks **Windows** in the menu (or **Open Windows** in the Control Center).
2. If the VM is off, the launcher starts it (`omarchy-enterprise-windows-start.service`) and waits until Windows
   accepts connections. A polkit rule lets **any user seated at the workstation**, local or domain,
   start or shut down **only that VM**: no Docker group membership and no other privileges.
3. **Domain users sign in to Windows with the same account they use on Omarchy** (`user@domain`, any
   domain; the VM must be joined to the domain). Local users choose their Windows account the first time.
4. The password is asked **once** and kept in the user's own keyring (libsecret). It is never written
   to a file or put on a command line.
5. FreeRDP connects to the VM on `127.0.0.1` with sound, microphone, clipboard, dynamic resolution and
   the display scale of the monitor; the VM's certificate is pinned when its fingerprint is configured.

| Command | Effect |
| --- | --- |
| `omarchy-enterprise-windows` | Start the VM if needed and connect |
| `omarchy-enterprise-windows --stop` | Shut the VM down |
| `omarchy-enterprise-windows --forget-password` | Forget this user's Windows account and password |

Configuration: `/etc/omarchy-enterprise/windows-vm.conf` (container name, certificate fingerprint,
domain sign-in), from `/usr/share/omarchy-enterprise/windows-vm.conf.example`. Windows 11 allows one
interactive remote session: when a second user connects, the first is disconnected.
See [Windows VM](docs/windows-vm.md).

## Screenshots

Control Center pages, shown with example data:

| | |
| --- | --- |
| ![Remote Desktop](assets/screenshots/control-center-remote-desktop.png) | ![Windows VM](assets/screenshots/control-center-windows-vm.png) |
| **Remote Desktop:** service, mode, allowed groups, limits, sessions | **Windows VM:** open, shut down, status |
| ![Contacts & Calendars](assets/screenshots/control-center-contacts-calendars.png) | ![Updates & Recovery](assets/screenshots/control-center-updates-recovery.png) |
| **Contacts & Calendars:** CardDAV, CalDAV, LDAP address book, vCard | **Updates & Recovery:** Remote Desktop compatibility after updates |
| ![Active Directory](assets/screenshots/control-center-active-directory.png) | |
| **Active Directory:** services, configuration and login evidence | |

## Architecture

![The Control Center and the CLI connect to managed policy, recovery and Guard. Integrations cover directory identity (Active Directory and LDAP), workstation resources (file servers, printers, contacts and calendars), the Windows VM and the Remote Desktop service.](assets/architecture.png)

## Command-line tools

| Command | Purpose |
| --- | --- |
| `omarchy-enterprise` | Desktop-user CLI: `desktop`, `install`, `doctor`, `ad-diagnostics`, `file-servers`, `windows-plan`, `windows-connect`, `rdp-capabilities`, `migration`, `recover` and more (`--help` lists all). |
| `omarchy-enterprise-admin` | Administrator CLI for scoped `operational` deploy, rollback, recover and abort with short-lived approval tokens, plus `diagnose`. |
| `omarchy-enterprise rdp-status [--sessions]` | Remote Desktop service state and sessions (also in the Omarchy menu) |
| `omarchy-enterprise services-apply` | Applies Remote Desktop, LDAP and Thunderbird settings (used by the Control Center through `pkexec`) |
| `omarchy-enterprise-windows` | Windows VM launcher (`--stop`, `--forget-password`) |

The Remote Desktop package adds:

| Command | Purpose |
| --- | --- |
| `oe-rdp-setup` | First setup: allowed groups, bind address, PAM, SSSD logon right, service at boot |
| `oe-rdp-sessions` | `list`, `disconnect USER`, `close USER` |
| `oe-rdp-compat` | `check`, `pending`, `rebuild`: Remote Desktop compatibility after system updates |

The package also installs 13 workstation commands, originally developed as
reference-host command imports and adapted for packaging:

| Command | Purpose |
| --- | --- |
| `omarchy-enterprise-doctor` | Workstation health checks |
| `omarchy-enterprise-guard` | Guard baseline: `check`, `list`, `backup` |
| `omarchy-enterprise-view` | Terminal management console |
| `omarchy-enterprise-inventory` | Hardware, software and network inventory (`--json`, `--export`) |
| `omarchy-enterprise-compliance` | Compliance report (`--export`) |
| `omarchy-enterprise-audit` | Audit status, rules and queries |
| `omarchy-enterprise-updates` | Update checks, preflight, snapshot and postflight |
| `omarchy-enterprise-printers` | CUPS queue status, discovery and IPP/socket queues |
| `omarchy-enterprise-printer-monitor` | SNMP printer monitoring for a host |
| `omarchy-enterprise-certificates` | List, inspect, install and remove trusted certificates |
| `omarchy-enterprise-provision-user` | Desktop provisioning for directory users |
| `omarchy-enterprise-policy` | Validate, plan and apply workstation policy |
| `omarchy-enterprise-ad-testjoin` | Machine trust check (administrator) |

Administrative commands require an authorized administrator session (for example `sudo`).

## Release downloads and verification

Download from **[Releases](https://github.com/piermark/omarchy-enterprise/releases)**:

| Asset | Description |
| --- | --- |
| `omarchy-enterprise-0.6.0-release.tar` | **All-in-one release:** both packages, `install-0.6.0.sh`, `SHA256SUMS`, changelog and guides |
| `omarchy-enterprise-0.6.0-source.tar.gz` | Source archive of Omarchy Enterprise with `SOURCE-SHA256SUMS` |
| `omarchy-enterprise-rdp-0.6.0.tar.zst` | Source bundle of the Remote Desktop service (hypr-rdp, IronRDP and sspi forks, patched aquamarine, vendored crates, `REVISIONS`) |
| `Omarchy-Enterprise-User-Guide.pdf` | Illustrated user guide (9 pages, English) |
| `SHA256SUMS` / `SHA256SUMS.asc` | Checksums and their detached OpenPGP signature |
| `omarchy-enterprise-signing-key.asc` / `release-keyring.gpg` | Public release signing key (armored / binary keyring for `gpgv`) |
| `omarchy-enterprise-0.6.0-5-any.pkg.tar.zst` (+ `.sig`) | Signed prebuilt package, served by the [signed pacman repository](#install) |
| `omarchy-enterprise-rdp-0.6.0-5-x86_64.pkg.tar.zst` (+ `.sig`) | Signed Remote Desktop service package (optional) |

Release signing key: **Marco Porro (Omarchy Enterprise) &lt;piermark@gmail.com&gt;**, Ed25519,
fingerprint **`CDBB 05E0 13F4 F1E8 BBE8  F000 6E3D 9649 B45A DEC7`** (`CDBB05E013F4F1E8BBE8F0006E3D9649B45ADEC7`). Confirm it through an independent channel (for
example [www.marcoporro.it](https://www.marcoporro.it) or
[x.com/MarcoPorro](https://x.com/MarcoPorro)) before trusting it:

```sh
gpg --import omarchy-enterprise-signing-key.asc
gpg --fingerprint CDBB05E013F4F1E8BBE8F0006E3D9649B45ADEC7   # must show CDBB 05E0 13F4 F1E8 BBE8  F000 6E3D 9649 B45A DEC7
gpg --verify SHA256SUMS.asc SHA256SUMS                    # must report a good signature
sha256sum -c --ignore-missing SHA256SUMS                  # every downloaded file must be OK
```

## Install the prebuilt package

> The signed package is available from the [signed pacman repository](https://piermark.github.io/omarchy-enterprise/x86_64/).
> Requires x86_64 Omarchy 4.5 (4.5 or 4.5.0). Keep Pacman signature verification enabled.

1. Download `omarchy-enterprise-0.6.0-5-any.pkg.tar.zst` (and, for Remote Desktop,
   `omarchy-enterprise-rdp-0.6.0-5-x86_64.pkg.tar.zst`), their `.sig`, `SHA256SUMS`,
   `SHA256SUMS.asc` and the public key, then verify them as shown above.
2. Trust the release key in Pacman's keyring and install:

   ```sh
   sudo pacman-key --add omarchy-enterprise-signing-key.asc
   sudo pacman-key --lsign-key CDBB05E013F4F1E8BBE8F0006E3D9649B45ADEC7
   sudo pacman -U omarchy-enterprise-0.6.0-5-any.pkg.tar.zst
   # optional, on a domain-joined workstation:
   sudo pacman -U omarchy-enterprise-rdp-0.6.0-5-x86_64.pkg.tar.zst
   sudo oe-rdp-setup --allowed-group "domain users@example.com" --sssd-gpo
   ```

   Pacman checks the adjacent `.sig` and resolves `bash` and `python`. For the
   Control Center also install `python-gobject`, `gtk4` and `libadwaita`; other
   optional dependencies (samba, sssd, krb5, cups, gvfs-smb, freerdp, …) are listed by
   `pacman -Qi omarchy-enterprise`.

   Alternatively, the project's bootstrap reviews compatibility, the digest and the
   signer before handing off to Pacman:
   `./install.sh --bootstrap --package ARCHIVE --keyring ./release-keyring.gpg --fingerprint CDBB05E013F4F1E8BBE8F0006E3D9649B45ADEC7`.
3. **First launch:** as the regular desktop user, open **Omarchy Enterprise** from the
   menu (or run `omarchy-enterprise desktop`), start with Overview, then open
   **Omarchy Enterprise Installer** (`omarchy-enterprise provision-wizard`) to stage and
   review the Standalone profile. Check `omarchy-enterprise --version` reports `v0.6.0`.
4. **Uninstall:** `sudo pacman -Rns omarchy-enterprise`. Review and roll back any
   deployed policy with `omarchy-enterprise-admin operational rollback` first.
   `0.6.0-5` upgrades `0.5.0-1` and earlier laboratory builds (for example
   `0.5.0lab15-2`). Remove Remote Desktop with `sudo pacman -Rns omarchy-enterprise-rdp`.

## Build the package from source

On Omarchy (Arch Linux based) with `base-devel` and `gettext` installed, as a
regular user:

```sh
tar -xzf omarchy-enterprise-0.6.0-source.tar.gz
cd omarchy-enterprise
sha256sum -c SOURCE-SHA256SUMS
cd packaging && makepkg --syncdeps      # runs the tests in check()
sudo pacman -U omarchy-enterprise-0.6.0-5-any.pkg.tar.zst
```

The Remote Desktop package builds offline from its source bundle (Rust 1.94 or later,
`cmake`, `hyprwayland-scanner`): extract `omarchy-enterprise-rdp-0.6.0.tar.zst` next to its
`PKGBUILD` and run `makepkg`; `check()` runs the service tests.

For a byte-reproducible build matching the release, use
`SOURCE_DATE_EPOCH=1795737600 tools/build-beta-package.sh ARCHIVE OUTPUT_DIRECTORY`.

## Evaluate from source (no installation)

```sh
sha256sum -c SOURCE-SHA256SUMS
stage=$(mktemp -d)
./install.sh --root "$stage" --profile standalone --dry-run
```

Source evaluation requires Bash and Python; the full offline suite also requires
Gettext's `msgfmt` (`python -B -m unittest discover -s tests -v`). Replace
`--dry-run` with `--yes` to stage, and review removal with
`./uninstall.sh --root "$stage"`.

## Feature availability and limitations

| Capability | 0.6.0 scope |
| --- | --- |
| Standalone | Deployment and rollback tested on the reference workstation; signed package installed from the signed pacman repository in a clean Arch environment |
| Control Center | Native GTK4/Libadwaita interface in English and Italian, launched and navigated on the reference workstation |
| Active Directory | Samba ADS enrollment, machine trust and Winbind, SSSD with NSS/PAM and Kerberos tickets tested on the reference workstation |
| Graphical domain login | SDDM login with domain and local accounts, home directory provisioning and multi-user tested on the reference workstation |
| File servers | Managed Nautilus bookmarks; SMB and GVFS exercised during development. Live Kerberos SMB acceptance pending |
| Printers | CUPS discovery and queue inspection tested; IPP/IPPS queue plans. Live queue changes pending |
| Enterprise Guard | Baseline checks, backup and recovery tested on the reference workstation |
| Windows workspace | Dockur/Docker/QEMU guests with dedicated storage and manual startup tested on the reference workstation. Guest isolation acceptance pending |
| Windows VM launcher | On-demand start for every seated user tested on the reference workstation; sign-in with the domain account requires a domain-joined VM (acceptance pending) |
| Remote Desktop (`mstsc`, AD Kerberos login, workstation and multisession) | Laboratory release, live-tested on the reference workstation with Windows 10 against a real AD domain; independent security review pending ([details](docs/remote-desktop.md)) |
| LDAP directory, contacts and calendars (Thunderbird) | Implemented and offline-tested; live acceptance pending |
| OCS Inventory, Zabbix | Roadmap |

Development used a real physical Omarchy workstation joined to a real Active
Directory domain. Full acceptance on a clean Omarchy installation is still
pending; see the [availability matrix](docs/availability.md) for the tested
scope and the remaining acceptance by workflow.

## Documentation

| Start here | Integration and operations |
| --- | --- |
| [Quick start](docs/quick-start.md) | [Active Directory](docs/active-directory.md) |
| [Installation and verification](docs/installation.md) | [File servers](docs/file-servers.md) |
| [Control Center](docs/control-center.md) | [Printers](docs/printers.md) |
| [Administration](docs/administration.md) | [Windows workspace](docs/windows-workspace.md) |
| [Troubleshooting](docs/troubleshooting.md) | [Security](docs/security.md) and [recovery](docs/recovery.md) |
| [Remote Desktop](docs/remote-desktop.md) | [Desktop remoto (italiano)](docs/it/remote-desktop.md) |
| [Windows VM](docs/windows-vm.md) | [VM Windows (italiano)](docs/it/windows-vm.md) |
| [Avvio rapido](docs/it/quick-start.md) | [Installazione](docs/it/installation.md) |

See the [changelog](CHANGELOG.md) for release scope.

## Roadmap

Remote Desktop security review and device redirection (drives, printers, audio),
local-account remote desktop, and optional OCS Inventory and Zabbix integrations.
See the [roadmap](ROADMAP.md).

## Security and contributions

Evaluate on disposable systems with synthetic settings and retain independently
recoverable local access. Review approval plans and rollback scope before
changing policy. Keep graphical domain login disabled during source evaluation.
Use the [security policy](SECURITY.md) for private vulnerability reports and
the [contribution guide](CONTRIBUTING.md) for documentation fixes and synthetic
test cases.

## License and acknowledgments

Omarchy Enterprise is licensed under the [MIT License](LICENSE).
Copyright (c) 2026 Marco Porro ([www.marcoporro.it](https://www.marcoporro.it)).
See the [third-party notices](THIRD_PARTY_NOTICES.md) for separately supplied
components, which keep their own licenses.

The Remote Desktop package `omarchy-enterprise-rdp` is also MIT: it contains hypr-rdp (MIT) and the IronRDP
and sspi forks, used under the MIT option of their MIT/Apache-2.0 dual license. The patched aquamarine
library it ships for remote sessions keeps its BSD-3-Clause license. Vendored Rust crates are listed with
their licenses in the package's `THIRD_PARTY_LICENSES.md`.

Development and release preparation used AI assistance from ChatGPT, Codex and Claude (Anthropic).

Omarchy Enterprise is an unofficial, independent project. It is not affiliated
with or endorsed by Omarchy.
