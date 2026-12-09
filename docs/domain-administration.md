# Domain Administration (Active Directory tools)

`omarchy-enterprise-ad` brings Active Directory administration to Omarchy, in the spirit of
Windows RSAT. Open it from **Control Center → Domain Administration**, from the menu entry
**Active Directory**, or with `omarchy-enterprise-ad --page users|dns|dhcp|gpo|sites|trusts|admincenter|adsi|pki|dfs|shares`.

Tested on Omarchy 4.6 against a real Active Directory domain (Windows Server domain
controllers, Windows DHCP server, certification authority and file servers).

## Signing in

The tools use the Kerberos ticket of the signed-in domain user. Without a ticket they ask
for the domain password once and keep the ticket in a private cache (mode 0600 in
`$XDG_RUNTIME_DIR`), removed when the window closes. No password is stored. Active Directory
decides what each account may change: a domain user can read, an administrator can change.

## Tools

| Tool | What it does | How it talks to the domain |
| --- | --- | --- |
| Users and computers | Organizational units, users, groups, computers: create, rename, move, delete, reset passwords, enable/disable, unlock, group membership; account options (expiry, password never expires, smart card, delegation), attribute editor, Security tab (add and remove permissions) | LDAP with Kerberos sealing |
| DNS | Forward and reverse zones, records (A, AAAA, CNAME, PTR, MX, TXT, SRV, NS), dynamic updates, aging; forwarders, conditional forwarders, scavenging, clear cache | DNS server RPC; server settings over WinRM |
| DHCP | Scopes (create, edit, delete, activate), leases, reservations, exclusions, scope and server options, failover, statistics | WinRM |
| Group Policy | Create, delete, rename GPOs; link, unlink, enforce, disable links; GPO status; block inheritance; registry-based settings (Administrative Templates); security filtering (view) | LDAP and `samba-tool gpo` |
| Sites and Services | Sites, subnets, site links (cost, interval), move a domain controller to another site | LDAP |
| Domains and Trusts | Functional levels, operations masters, trusts (view), alternative UPN suffixes | LDAP |
| Administrative Center | Active Directory Recycle Bin (find, restore, restore to another place, enable), domain password policy (view), fine-grained password settings | LDAP |
| ADSI Edit | Every naming context (domain, configuration, schema), text attributes, permissions | LDAP |
| Certification Authority | Issued, pending, revoked and failed requests; revoke, unrevoke (certificate hold), issue, deny, publish the CRL; templates to issue | WinRM (`certutil`) and LDAP |
| DFS Management | Domain-based namespaces: folders, folder targets, online/offline; replication groups (view) | WinRM |
| Shared Folders | Shares, share permissions, sessions, open files | WinRM |

## Windows servers over WinRM

DHCP, DNS server settings, the certification authority, DFS and file shares are managed with
Windows Remote Management, as Windows' own consoles do through PowerShell:

- WinRM must be enabled on those servers (`Enable-PSRemoting`, port 5985; enabled by default on
  recent Windows Server versions) and reachable from the workstation.
- Authentication is Kerberos with encrypted messages; the workstation runs fixed PowerShell
  scripts and passes values as data only (no command text is built from your input).
- Install `python-pywinrm` and `python-pykerberos` (pywinrm's Kerberos support needs the
  `kerberos` module; `python-requests-kerberos` alone is not enough).

Directory, DNS records and zones and Group Policy need Samba's Python modules (`samba`).

## Not covered (use Windows)

Creating trusts, transferring operations masters, Group Policy security settings, scripts and
preferences, changing GPO security filtering (it must also match SYSVOL permissions), Hyper-V and
other server roles.

## Care

- Enabling the Active Directory Recycle Bin affects the whole forest and cannot be undone; it
  needs Enterprise Admins.
- ADSI Edit writes without the checks of the other tools.
- Try changes on test objects first; every change is made with your own account and is
  recorded by the domain controllers like a change from Windows.
