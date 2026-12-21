# Control Center

The native desktop interface uses GTK4, Libadwaita and PyGObject. On an installed
workstation, open **Omarchy Enterprise** from the desktop menu
or use `omarchy-enterprise desktop` as a regular user.

Version 1.2.0 was tested on Omarchy 4.6.1. Start with the overview to identify which
configuration needs attention.
Use the Active Directory, File Servers, Printers and Windows pages to review
or save drafts. Review Security and Recovery before approving a change.
Run scoped administrative actions separately using an authorized terminal.
Keep private handoffs out of source trees and issue reports.

The installer has a separate desktop entry. Start with Standalone, review
its proposed files and use a private target directory for source evaluation.
Consult [installation](installation.md) for prerequisites and
[availability](availability.md) for the tested scope.

## Domain Administration

The **Domain Administration** page opens the native Active Directory tools
(`omarchy-enterprise-ad`): Users and computers, DNS, DHCP, Group Policy, Sites and
Services, Domains and Trusts, Administrative Center, ADSI Edit, Certification
Authority, DFS Management and Shared Folders. Each row opens that tool. The page
also shows whether the components are installed: Samba's Python modules for the
directory, `python-pywinrm` and `python-pykerberos` for the Windows servers reached
over WinRM. See [Domain Administration](domain-administration.md).

## Sign-in & SSH

The **Sign-in & SSH** page shows which login screen is in use and switches between
the Enterprise login screen (Omarchy 4.6, domain and local accounts) and SDDM, from
the next restart. Its second section turns on SSH for domain accounts in the AD
groups you list, with or without Kerberos tickets; local accounts are not affected.
Both ask for administrator authorization. See [Sign-in and SSH](sign-in-and-ssh.md).

## Proxy

The **Proxy** page sets one HTTP proxy for every account, local and domain: browsers,
updates (`pacman`, also through `sudo`), curl and Python tools use it from the next
sign-in. Exceptions are reached directly; the page suggests the loopback addresses,
the Active Directory domain and the private networks. Keep the domain there: the
Active Directory tools speak HTTP (WinRM) to the Windows servers. See [Proxy](proxy.md).

## Remote Desktop

With the `omarchy-enterprise-rdp` package installed and configured once with
`sudo oe-rdp-setup --allowed-group "domain users@example.com"`, the
**Remote Desktop** page shows the live service: whether it runs and starts with
the computer, Kerberos authentication, the session mode, the authorized AD
groups, the multisession limits and console privacy.

Edit the settings and choose **Apply settings**. The Control Center asks for
administrator authorization, writes `/etc/oe-rdp/oe-rdp.toml` (keeping a
backup) and restarts the service; open RDP connections are closed.

- **Workstation** (like Windows 11 Pro): the signed-in user takes over their
  own desktop. **Multisession** (like Windows Server RDS): every authorized
  user gets their own desktop.
- **One session per user**: a user who is already signed in, at the
  workstation or remotely, gets that session back.
- **Sessions**: *Show sessions*, *Disconnect* (the desktop keeps running) and
  *Log off* (closes a remote desktop; the physical session is never closed).

Display, redirection and certificate review settings remain in the advanced
section of the page. Clients connect with `mstsc /v:<host name>`; see the
`omarchy-enterprise-rdp` README for requirements and troubleshooting.

## LDAP directory

The **Active Directory** page includes an **LDAP directory** section for any
LDAP server (OpenLDAP, FreeIPA, or Active Directory over LDAP):

- *Use for sign-in* adds an SSSD domain (TLS is required: `ldaps://`, or
  `ldap://` with a CA certificate for STARTTLS) and allows the listed groups.
- *Use as company address book* adds the directory to Thunderbird.

The reader account password is sent to the privileged helper on standard input
and is never stored by the Control Center. If SSSD rejects the settings, the
previous configuration is restored.

## Contacts & Calendars

The **Contacts & Calendars** page preconfigures Thunderbird for every user:
a CardDAV address book and a CalDAV calendar (use `{user}` in the URL where the
user's name goes) and the LDAP company address book. Each user enters only
their own password the first time. Thunderbird can be installed from the same
page. **Import a vCard file** checks a `.vcf` file and opens Thunderbird's
address book import.

## Optional enterprise policies (off by default)

- **Active Directory**: includes **Browser Kerberos SSO** (Firefox/Chromium SPNEGO allowlist) and
  **Password expiry notice** (periodic AD expiry warning and desktop `kpasswd` launcher).
- **Sign-in & SSH**: includes **Screen lock & legal login banner** (managed `hypridle`/`hyprlock` policy for
  local sessions only, excluding `oe-rdp`; not available until both programs are installed, plus an optional legal banner on the Enterprise login screen).
- **File Servers**: includes **Network drives at login** (asynchronous post-login SMB mounts per AD group via
  systemd user service, without modifying PAM).
- **Updates & Recovery**: includes **Update policy** (scheduled notify-only or apply window with `snapper`
  pre-update snapshot and no auto-reboot; the whole system is updated, the kernel included, and after a kernel
  update users see *Restart to use the new kernel*). When `samba`, `sssd`, `krb5`, `omarchy` or `omarchy-settings` are waiting, nothing is installed and users are
  told: update by hand with `omarchy update`. With *Incoming Remote Desktop (RDP)* on, `hyprland`, `aquamarine` and
  `hyprutils` hold the updates back too: after updating by hand check Remote Desktop (`oe-rdp-compat check` and a
  real connection).
  Nothing is installed while a Remote Desktop session is open, a disconnected one included: the next hourly run in
  the window tries again. After more than 7 days of this the page shows a warning; nothing is closed or installed by
  force. While packages are being installed the computer refuses to shut down, restart or suspend; if this
  cannot be ensured, or another program is installing packages, nothing is installed, users are told and the next run
  tries again. If the check, the
  snapshot or the update fails, users are told and the page shows why and the number of the snapshot to go back to
  (`omarchy snapshot restore`).
