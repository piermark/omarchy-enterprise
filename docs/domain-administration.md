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

## Many objects, CSV, LAPS, operations log

- **Select several objects** (toolbar check button): tick objects, then *Actions on the selection*: enable,
  disable, unlock, must change password, add to / remove from a group, move, delete. One failure does
  not stop the others; a summary lists each result.
- **Export the list to CSV** (*More* menu): the objects shown (folder or search) with name, type,
  account, description, state and DN. Cells starting with `= + - @` are prefixed with `'` so a
  spreadsheet does not run them as formulas.
- **Import users from CSV**: *Save a CSV template* gives the columns (`account, given_name, surname,
  display_name, password, upn_suffix, description, must_change, disabled, groups` — groups separated by
  `;`, comma or semicolon files). A preview shows what will be created in the current folder. A row
  without a password gets a random one and is created **disabled**: reset its password, then enable it.
  Keep CSV files with passwords out of shared folders and delete them afterwards.
- **LAPS password** (computer menu): shows the password the domain keeps for the computer
  (Microsoft LAPS `ms-Mcs-AdmPwd`, or Windows LAPS clear-text `msLAPS-Password`), hidden until you press
  the eye, if your account may read it; and *Ask the computer for a new password at its next refresh*
  (expiration set to now, as LAPS UI does). Encrypted Windows LAPS passwords are read on Windows.
- **Operations log** (*More* menu): every change made from this console — time, account, domain
  controller, operation, object, result — in `~/.local/state/omarchy-enterprise/ad-operations.log`
  (mode 0600). It never records values or passwords.

## Workstation fleet

**Workstation fleet** shows every workstation of the domain (Omarchy and Windows; servers and domain
controllers are left out) from Active Directory: operating system and version, OU, last logon
(`lastLogonTimestamp`, updated by AD every 9-14 days), LAPS password state and whether it answers on
RDP (3389) or SSH (22) now — a one-second connection from your PC, nothing is sent. The tiles count
Omarchy and Windows PCs, reachable ones, PCs not seen for 30 days, without a valid LAPS password and
Omarchy PCs older than the newest version in the fleet; a click filters the list. From each row:
LAPS password, properties, copy the host name.

Omarchy Enterprise PCs publish their version: the join writes `operatingSystem` = "Omarchy Enterprise"
and `operatingSystemVersion` = "<version> (Omarchy <version>)", and each Group Policy refresh updates it
when it changes, if the computer may write those attributes on its own object (otherwise nothing
happens and the line in gpupdate says so).

## PowerShell

The **PowerShell** tool runs commands and scripts on a Windows computer of the domain (domain
controller, server or PC, chosen in *Run on*) through WinRM with your Kerberos ticket — no password.
On a domain controller the ActiveDirectory, GroupPolicy, DnsServer and DHCP modules are there, so the
usual domain scripts work (`Get-ADUser`, `New-ADUser`, `Set-ADAccountPassword`, `Get-GPO`, …).

- Type a command or a whole script, or open a `.ps1` file; **Run** (Ctrl+Enter). Output in the lower
  pane, errors in red; save the script or the output.
- *Ready-made commands*: domain controllers, replication, dcdiag, FSMO, locked-out and inactive
  accounts, expiring passwords, computers by OS, GPOs, DHCP scopes, stopped services, disk space, last
  restart (all read-only).
- Each run is a new session: variables do not carry over between runs; put related lines in one script.
- Rights are those of your account on that computer. WinRM must be enabled there (`Enable-PSRemoting`;
  on by default on Windows Server). To act on a third computer from a server
  (`Invoke-Command -ComputerName`) Kerberos needs delegation: choose that computer directly in *Run on*.
- What you type is not saved; the operations log records only "powershell", the computer and the result.
- Omarchy PCs are not PowerShell targets: they are managed with Group Policy, this console and SSH.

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

Migration of a user from an old Windows PC (files, bookmarks, drives, printers, programs): see
[Migration from Windows](migration-from-windows.md).
