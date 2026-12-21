# Configure this PC

**Control Center → Configure this PC** joins a PC to the Active Directory domain and makes it like
your reference workstation, in eight steps: profile, domain, administrators, login screen, Remote
Desktop, SSH, proxy, summary. One administrator authorization applies everything.

## Workstation profile

On the reference workstation, *Export this workstation's profile* saves
`~/omarchy-enterprise-workstation.toml`: domain, preferred controllers, administrator groups, login
screen, Remote Desktop, SSH and proxy settings. It holds no password and nothing specific to one
computer (name, address). On the new PC, *Import a workstation profile* fills in every step.

From a terminal:

```
sudo omarchy-enterprise workstation export --output ws.toml     # reference workstation
sudo omarchy-enterprise workstation apply --profile ws.toml --account admin.user   # new PC
omarchy-enterprise workstation status
```

## Joining

- Needs: packages samba, sssd, krb5; the clock synchronised; DNS that finds the domain controllers.
- The account must be allowed to join computers. Its password is asked once, used by `kinit` for a
  private Kerberos ticket and never saved; the ticket is deleted after the join.
- Samba joins as a member (`net ads join`, optional OU), adds the Remote Desktop service names
  (`TERMSRV/name`), registers the PC in DNS and writes `/etc/krb5.keytab`; then SSSD, the AD PAM
  stacks and nsswitch. If the join fails, the domain files written for it are restored.
- A PC already in the domain keeps its trust: the join is skipped and the other steps are applied.
- *Incoming Remote Desktop (RDP)* installs `omarchy-enterprise-rdp` when it is missing. A PC that already has Remote
  Desktop settings keeps them, also when a profile is applied again; turning it off removes the package
  ([details](remote-desktop.md#the-option-incoming-remote-desktop-rdp)).
- Who may sign in is decided by Group Policy (SSSD GPO access control), as on Windows.
