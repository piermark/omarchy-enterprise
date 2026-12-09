# Introduction

Omarchy Enterprise brings enterprise workstation capabilities to Omarchy Linux. It is an unofficial,
independent MIT-licensed project; it is not affiliated with or endorsed by Omarchy. A native GTK4 and
Libadwaita **Control Center** (English and Italian) shows the live state of the workstation and applies
changes with administrator authorization, a backup of every file and a check before activation.

## What Omarchy Enterprise 1.0.0 does

- **Active Directory sign-in:** Samba ADS machine trust, SSSD and Kerberos, with domain home directories
  created on first login and group names with spaces supported.
- **Domain administration:** native tools in the spirit of Windows RSAT (users and computers, DNS, DHCP,
  Group Policy, sites, trusts, Administrative Center, ADSI Edit, certification authority, DFS and shared
  folders), signed in with your own Kerberos ticket.
- **Login screen for Omarchy 4.6:** an Enterprise greetd screen with Omarchy's look that signs in domain
  and local accounts, and domain users that survive Omarchy updates.
- **SSH for domain accounts** in the Active Directory groups you choose.
- **Proxy** for every account, from the Control Center.
- **Remote Desktop:** Windows Remote Desktop Connection (`mstsc`) to the workstation with TLS, NLA and
  Kerberos (optional package `omarchy-enterprise-rdp`).
- **Windows VM launcher** that signs in with the same domain account, **file servers**, **printers**,
  **Contacts & Calendars** for Thunderbird, **LDAP sign-in**, **Enterprise Guard** (baseline checks,
  backup and recovery).

## Requirements

- An x86_64 workstation running Omarchy 4.6 or 4.5 (Arch Linux based). Version 1.0.0 was tested on
  Omarchy 4.6 (Hyprland 0.57).
- Bash and Python. The Control Center needs PyGObject, GTK 4.8 or later and Libadwaita 1.4 or later.
- For the directory features, a workstation joined to an Active Directory domain with working DNS and
  synchronized time. Remote Desktop multisession mode needs a GPU with a DRM render node.

## Packages

| Package | Version | Contents |
| --- | --- | --- |
| `omarchy-enterprise` (any) | 1.0.0-3 | Control Center, command-line tools, Enterprise Guard, Active Directory tools, login screen, Windows VM launcher |
| `omarchy-enterprise-rdp` (x86_64, optional) | 1.0.0-1 | Remote Desktop service, session agent, aquamarine update check |

Both packages are signed with the project key and served by a signed pacman repository.

## How this guide is organized

The guide starts with installation and a first evaluation, then covers the Control Center, Active
Directory, domain administration, the login screen and SSH, the proxy, Remote Desktop and the Windows
VM. It ends with security, recovery, troubleshooting and the feature availability matrix.

> **Tested, and what is not yet verified.** 1.0.0 was tested on Omarchy 4.6 on a workstation joined to a
> real Active Directory domain. Several features have not yet been verified live; they are listed
> plainly in the last chapters. Evaluate on a disposable workstation first and keep a local
> administrator account and a tested backup.
