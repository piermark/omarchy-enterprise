# Introduction

Omarchy Enterprise brings enterprise workstation capabilities to Omarchy Linux. It is an unofficial,
independent MIT-licensed project; it is not affiliated with or endorsed by Omarchy. A native GTK4 and
Libadwaita **Control Center** (English and Italian) shows the live state of the workstation and applies
changes with administrator authorization, a backup of every file and a check before activation.

## What Omarchy Enterprise 1.3.0 does

- **Windows on demand:** the Windows VM starts or resumes when a Windows app is opened, pauses when nobody uses
  it and can shut down cleanly after a longer idle time (suggested by @jdeal1725-sys in #4).
- **Check before installing:** the installer stops when an Omarchy update is pending or a restart is needed.
- **GPU passthrough (experimental, off by default):** a second graphics card for the Windows VM, with a full undo.
  GPU passthrough based on the work of Sławomir Andreasik (omacom/omarchy#3454), suggested by Dave (@EmmyBearAI)
  in #3.
- **Remote Desktop fixes:** `mstsc` enters the session of the user at the workstation again (1.2.0–1.2.2 always
  opened a separate session), and *Log out* during a connection no longer leaves the physical monitor switched off.
- **The client's printers and microphone over Remote Desktop:** connect with `mstsc`, print from Omarchy on the
  printers of the Windows PC and use its microphone in calls.
- **Windows apps catalog:** 7-Zip, PuTTY, Notepad++, WinMerge and Sumatra PDF in one click from the official sites
  with a fixed SHA-256, automatic fallback from Wine to the Windows VM, *Open With Windows* in the file manager with
  a signature check before a program starts, and Microsoft Teams as a web app.
- **Migration from Windows:** a technician moves a user's folders, bookmarks, mapped drives and shared printers from
  the old Windows PC in one step.
- **VMware:** Horizon and vCenter servers in the menu, VMware Remote Console from the administrator's file.
- **Windows apps on Omarchy:** programs installed in the Windows VM (Office, Edge, Notepad…) open as their
  own Omarchy windows with a menu icon, without showing the Windows desktop.
- **Group Policy and LAPS:** ADMX templates for the domain's Central Store, `gpupdate` and `gpresult` on the
  workstation, and the root password rotated by the domain's Microsoft LAPS policy and stored in Active
  Directory.
- **Configure this PC:** a wizard that joins the domain and applies the settings of a reference workstation.
- **Workstation fleet, PowerShell and bulk actions** in the Active Directory tools.
- **Firewall** page in the Control Center.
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

- An x86_64 workstation running Omarchy 4.6 or 4.5 (Arch Linux based). Version 1.2.4 was tested on
  Omarchy 4.6.1 (Hyprland 0.57); the additions of 1.3.0 are tested offline.
- Bash and Python. The Control Center needs PyGObject, GTK 4.8 or later and Libadwaita 1.4 or later.
- For the directory features, a workstation joined to an Active Directory domain with working DNS and
  synchronized time. Remote Desktop multisession mode needs a GPU with a DRM render node.

## Packages

| Package | Version | Contents |
| --- | --- | --- |
| `omarchy-enterprise` (any) | 1.3.0-2 | Control Center, command-line tools, Enterprise Guard, Active Directory tools, login screen, Windows VM launcher |
| `omarchy-enterprise-rdp` (x86_64, optional) | 1.3.0-1 | Remote Desktop service, session agent, aquamarine update check |

Both packages are signed with the project key and served by a signed pacman repository.

## How this guide is organized

The guide starts with installation and a first evaluation, then covers the Control Center, Active
Directory, domain administration, the login screen and SSH, the proxy, Remote Desktop, the Windows
VM, the migration from Windows and VMware. It ends with security, recovery, troubleshooting and the feature availability matrix.

> **Tested, and what is not yet verified.** 1.2.4 (the base of 1.3.0) was tested on Omarchy 4.6.1 on a workstation joined to a
> real Active Directory domain. Several features have not yet been verified live; they are listed
> plainly in the last chapters. Evaluate on a disposable workstation first and keep a local
> administrator account and a tested backup.
