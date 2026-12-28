# Feature availability

Omarchy Enterprise was developed on a real, physical Omarchy workstation (the
*reference workstation*) joined to a real Active Directory domain, not only
with offline tests or simulated environments. Version 1.2.4 was tested on
**Omarchy 4.6** (Hyprland 0.57, aquamarine 0.16) on that workstation; the
additions of 1.3.0 (Windows on demand, check before installing, experimental GPU
passthrough) are covered by the offline tests only. This matrix separates what was
exercised there from what still needs acceptance for the 1.3.0 packages
(`omarchy-enterprise 1.3.0-14`, `omarchy-enterprise-rdp 1.3.0-2`).

| Status | Meaning |
| --- | --- |
| `IMPLEMENTED` | The feature is present in 1.3.0. |
| `OFFLINE_TESTED` | The regression tests (872 for the Control Center and tools, 898 for the Remote Desktop service) cover the stated scope with fixtures and adapters. |
| `REFERENCE_HOST_TESTED` | Functionally exercised on the reference workstation during development, within the stated scope. |
| `PENDING_RELEASE_ACCEPTANCE` | Still to be accepted for the released package, for example on a clean Omarchy installation, or only partially exercised so far. |
| `ROADMAP` | Future work; not available in 1.3.0. |

| Workflow | Status | Scope already tested | Remaining acceptance (`PENDING_RELEASE_ACCEPTANCE`) |
| --- | --- | --- | --- |
| Standalone deployment, rollback and packaging | `IMPLEMENTED`, `OFFLINE_TESTED`, `REFERENCE_HOST_TESTED` | Reference workstation: Standalone deployment and rollback, package upgrades. Clean Arch environment: the signed `0.5.0-1` package installed from the signed pacman repository with database and package signatures verified, 0 altered files, clean removal. Offline: staging, dry run and package verification. | Full installation on a clean Omarchy 4.6 workstation. |
| GTK4 Control Center | `IMPLEMENTED`, `OFFLINE_TESTED`, `REFERENCE_HOST_TESTED` | Reference workstation: native GTK4/Libadwaita launch and navigation. Offline: UI models and translations. | Launch from the released package on a clean Omarchy installation. |
| Active Directory, Samba, SSSD and Kerberos | `IMPLEMENTED`, `OFFLINE_TESTED`, `REFERENCE_HOST_TESTED` | Reference workstation: domain enrollment with Samba ADS, machine trust and Winbind verification, SSSD configuration with NSS and PAM integration, Kerberos authentication and ticket acquisition. Offline: configuration review and diagnostics. | Repeat enrollment with the released package on a clean Omarchy installation. |
| Graphical login and multi-user | `IMPLEMENTED`, `OFFLINE_TESTED`, `REFERENCE_HOST_TESTED` | Reference workstation, Omarchy 4.6: Enterprise greetd login screen with the domain / this computer selector (domain and local accounts), directory sources restored after Omarchy updates; earlier, SDDM graphical login with domain and local accounts, domain home directory provisioning, administrative permissions and multi-user integration. Offline: review and opt-in staging. | Clean-install integration, including login after a system upgrade. |
| File servers (SMB, Nautilus/GVFS) | `IMPLEMENTED`, `OFFLINE_TESTED`, `REFERENCE_HOST_TESTED` (partial) | Reference workstation: SMB file server access and Nautilus/GVFS integration exercised during development. Offline: policy, managed bookmarks and recovery. | Live Kerberos SMB authentication through GVFS and login-time bookmark sync. |
| Printers (CUPS) | `IMPLEMENTED`, `OFFLINE_TESTED`, `REFERENCE_HOST_TESTED` (partial) | Reference workstation: CUPS printer discovery and queue inspection. Offline: discovery adapters and IPP/IPPS queue plans. | Queue mutations (creation, endpoint updates, undo) and their recovery. |
| Enterprise Guard, backup and recovery | `IMPLEMENTED`, `OFFLINE_TESTED`, `REFERENCE_HOST_TESTED` | Reference workstation: Guard baseline checks and its Pacman hook, configuration backup and recovery. Offline: policy and scoped recovery. | Clean-install acceptance and site-specific hook review. |
| Optional Windows workspace | `IMPLEMENTED`, `OFFLINE_TESTED`, `REFERENCE_HOST_TESTED` | Reference workstation: Windows virtual machines with Dockur, Docker and QEMU, VM storage configuration and the manual startup policy. Offline: planning and adapter behavior. | Loopback FreeRDP connection path and network isolation of the guest on a clean installation; licensed media remain the user's responsibility. |
| Windows on demand, check before installing (1.3.0) | `IMPLEMENTED`, `OFFLINE_TESTED` | Offline: start and resume from the launcher, idle pause and clean shutdown, postponement with open sessions or a busy Windows, pre-install check. | Everything on a real Windows VM and a real installation. |
| GPU passthrough (1.3.0, experimental) | `IMPLEMENTED`, `OFFLINE_TESTED` | Offline: read-only check, refusal on a PC with one GPU, backup and full restore, Omarchy 4.x boot files with simulated tools. Reference workstation: the check only (one GPU, nothing changed). | Setup, modes and undo on a real PC with two GPUs. |
| Remote Desktop with Active Directory login (`omarchy-enterprise-rdp`) | `IMPLEMENTED`, `OFFLINE_TESTED`, `REFERENCE_HOST_TESTED` | Reference workstation, Windows 10 `mstsc` against a real AD domain: TLS and NLA with Kerberos through the computer account (user-to-user), authorization by AD groups, refusal of NTLM by name, workstation takeover, multisession with independent Hyprland desktops for two AD users and for the same user, one session per user, console privacy (monitor off, local input disabled, lock on disconnect), installed from the package. Offline: 839 tests (service) and 325 (Control Center). | Connections by IP address (NTLMv2 verified by the domain through winbind), rejection of a user outside the allowed groups and of a disabled account (not tested: no test accounts), live test of the take-over, disconnected and idle timeouts, clean-install acceptance, independent security review. |
| Remote Desktop management in the Control Center, terminal menu and update compatibility | `IMPLEMENTED`, `OFFLINE_TESTED`, `REFERENCE_HOST_TESTED` | Reference workstation: live service status, settings, sessions, compatibility check after updates, icon and Italian translation. Offline: rebuild of the remote-session patch from the official aquamarine 0.15.1 source (also applies to 0.16.0). | Live rebuild after an aquamarine upgrade. |
| LDAP directory, contacts and calendars (Thunderbird, CardDAV, CalDAV, vCard) | `IMPLEMENTED`, `OFFLINE_TESTED` | Offline: SSSD LDAP domain, Thunderbird AutoConfig and vCard validation, apply with rollback. | Live test against an LDAP server and a CardDAV/CalDAV server. |
| Active Directory administration (`omarchy-enterprise-ad`, Domain Administration page) | `IMPLEMENTED`, `OFFLINE_TESTED`, `REFERENCE_HOST_TESTED` (reading) | Reference workstation, Omarchy 4.6, real AD domain: all 11 tools opened and listed live data as a domain administrator (directory, DNS, Group Policy, sites, trusts, Recycle Bin, ADSI, and over WinRM DHCP, DNS server settings, certification authority, DFS, shares). Offline: directory operations on a local LDB database, scripts and validation. | Changes to AD made from the tools (create, edit, delete) on the real domain. |
| System-wide HTTP proxy (Control Center → Proxy) | `IMPLEMENTED`, `OFFLINE_TESTED` | Offline: `/etc/environment` block, sudo drop-in checked with `visudo -c`, rollback, invalid values refused. | Browsers, `sudo pacman` and the Active Directory tools observed live behind a real proxy. |
| SSH for domain accounts in chosen AD groups | `IMPLEMENTED`, `OFFLINE_TESTED`, `REFERENCE_HOST_TESTED` | Reference workstation, Omarchy 4.6: SSH sign-in of a domain administrator, local accounts unchanged; refusal of a domain user outside the groups verified with SSSD's PAM check. | A refused SSH connection observed live; Kerberos (GSSAPI) sign-in observed live. |
| OCS Inventory, Zabbix | `ROADMAP` | None. | See the [roadmap](../ROADMAP.md). |

Results marked `REFERENCE_HOST_TESTED` come from development builds on the
reference workstation. The remaining clean Omarchy installation acceptance
repeats them with the released package; it does not invalidate them. Rows
marked *partial* were exercised but are not fully qualified. No organization,
domain, account or network details of the reference environment are published.
Evaluate on a disposable workstation, with a local administrator account and a
tested backup, before production use.
