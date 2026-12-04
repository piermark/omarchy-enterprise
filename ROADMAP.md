# Roadmap

## Release acceptance

Features already exercised on the reference workstation are listed in the
[availability matrix](docs/availability.md). Remaining acceptance:

- Full integration on a clean Omarchy installation with the released package,
  including the native desktop launch and login after a system upgrade.
- Live Kerberos SMB access through GVFS and login-time bookmark sync.
- CUPS queue mutations and their recovery.
- Windows guest loopback connection and network isolation.

## Inbound remote desktop

Delivered in 0.6.0 (`omarchy-enterprise-rdp`, laboratory release): `mstsc` with NLA and
Kerberos through the computer account, AD group authorization, GPO "Allow log on through
Remote Desktop Services" through SSSD, workstation and multisession modes with independent
Hyprland desktops, console privacy. See [Remote Desktop](docs/remote-desktop.md).

Next:

- Independent security review before production use.
- Live acceptance of unauthorized and disabled accounts, take-over and timeouts.
- Local-account (NTLMv2) remote desktop for standalone workstations.
- Client drive, printer, audio and smart-card redirection.
- Multiple client monitors.

## Distribution and optional integrations

- Signed pacman repository: done in 0.5.0 (clean Arch install test passed).
- Explore optional OCS Inventory integration.
- Explore optional Zabbix integration.

## Community development cycle 18A, 18B and 19A

The shipped version remains 0.5.0. This development cycle evaluates upstream
RDP components and tests offline lifecycle and graphics prototypes.

| Control Center area | Development status |
| --- | --- |
| Active Directory and LDAP | Preserve the existing Directory workflows. Generic LDAP, OpenLDAP and FreeIPA have a roadmap and a synthetic profile validator. |
| Remote Desktop | Research covers hypr-rdp, IronRDP, sspi-rs, WayShare, Waydesk and Samba. Inbound RDP, independent Hyprland, CredSSP/NLA and AD RDP have no user-facing controls. The session and graphics models use fixtures. |
| Updates & Recovery | Read-only Rollback Preview shows bookmark effects and indicates restricted system/CUPS access. The existing administrator terminal owns privileged review and approval. |
| Collaboration | CalDAV, CardDAV, Nextcloud and desktop application handoff are design work. |
| AI Agents | Dedicated identities and scoped policy are design work with an offline validator. |
| Cloud Identity and Compliance | Microsoft support review only. Current documented Linux Intune enrollment excludes Omarchy/Hyprland. |
| Inventory and Monitoring | Optional OCS Inventory and Zabbix integrations remain under evaluation. |

Retain the existing pages and manual-start Windows workspace. Add future sections
when their workflows are implemented and qualified. Record support status in
documentation until then.

OCS Inventory is aimed at periodic asset and software inventory reporting.
Zabbix agents provide metrics for health, capacity and availability. An optional
future integration could generate a minimal inventory or collect allowlisted
health signals, then forward data only to an approved endpoint after enrollment.
Security posture requires explicit definitions, source validation and policy
ownership. Pilot redacted synthetic payloads first, review TLS and agent
permissions, and specify retention and removal before deployment.
[OCS Unix agent documentation](https://wiki.ocsinventory-ng.org/03.Basic-documentation/Setting-up-the-UNIX-agent-manually-on-client-computers/) ·
[Zabbix agent documentation](https://www.zabbix.com/documentation/current/en/manual/concepts/agent)

See the [development report](docs/development/FINAL_DEVELOPMENT_REPORT.md) for
evidence, release blockers and qualification status.
