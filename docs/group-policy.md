# Group Policy

Omarchy PCs in the domain take their Omarchy Enterprise settings from Group Policy, like Windows PCs.

## In the domain (once)

1. Copy `/usr/share/omarchy-enterprise/group-policy/OmarchyEnterprise.admx` to the Central Store,
   `\\example.com\SYSVOL\example.com\Policies\PolicyDefinitions`, and the two `OmarchyEnterprise.adml`
   files to its `en-US` and `it-IT` folders.
2. In the Group Policy Management console, create or edit a GPO linked to the OU of the Omarchy PCs:
   **Computer Configuration > Policies > Administrative Templates > Omarchy Enterprise**.

| Policy | Effect on the Omarchy PC |
|---|---|
| Remote Desktop | on/off; allowed AD groups; separate desktop per user; maximum sessions; timeouts; logons by IP |
| SSH for domain accounts | on/off; allowed AD groups; Kerberos tickets |
| Proxy server | on/off; host, port, exceptions (every account, from the next sign-in) |
| Firewall: networks allowed to use Remote Desktop | ufw rules for 3389/tcp from these networks |
| Administrators of the PC | AD groups that use sudo and administrator prompts |
| Use the Enterprise login screen | Enterprise login screen or SDDM, from the next restart |

*Not configured* leaves the PC's own setting (Control Center). A group name without `@` belongs to the
PC's domain.

## On the PC

- `sudo omarchy-enterprise gpupdate` applies now; `--dry-run` shows what would change.
- `omarchy-enterprise gpresult` shows the GPOs and the settings applied at the last refresh.
- **Control Center → Group Policy**: the same, plus automatic refresh every 90 minutes (a systemd
  timer, `omarchy-enterprise-gpupdate.timer`).

The PC reads the list of GPOs with its machine account (site, domain and OU links, enforced links,
blocked inheritance, security filtering) and copies them from SYSVOL with SMB signing. Each setting is
applied only when it differs from the PC's, so a refresh does not restart services for nothing. A
policy that is no longer configured leaves the last value in place, except the firewall rules created
by Group Policy, which are removed. User Configuration and other Windows policies are ignored.
