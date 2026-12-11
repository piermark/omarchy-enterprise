# LAPS

Omarchy PCs in the domain use the domain's **Microsoft LAPS** policy, like the Windows PCs: the password
of the local administrator (`root`) is changed regularly and kept in Active Directory, in the computer
object's `ms-Mcs-AdmPwd` attribute.

- **Settings**: the same LAPS GPO as Windows (Computer Configuration > Administrative Templates > LAPS):
  *Enable local admin password management*, *Password Settings* (complexity, length, age),
  *Do not allow password expiration time longer than required by policy*, *Name of administrator
  account to manage* (used if that account exists on the PC, otherwise `root`).
- **When**: at every Group Policy refresh (`omarchy-enterprise gpupdate`, every 90 minutes with the
  automatic refresh). The password changes when it expires, when an administrator resets the expiration
  (LAPS UI, `Reset-AdmPwdPassword`) or with **Control Center → Group Policy → Change the password now**
  (`sudo omarchy-enterprise gpupdate --laps-reset`).
- **Order**: the new password is written to Active Directory first (LDAP sealed with Kerberos, machine
  account), then set on the PC with `chpasswd`. If the local change fails, the expiration in AD is set to
  now and the next refresh tries again. The password is never logged, shown or written to disk on the PC.
- **Reading it**: with the usual tools (LAPS UI, `Get-AdmPwdPassword`, the LAPS tab of Active Directory
  Users and Computers) or Omarchy's AD console, by whoever the domain allows.
- **Requirement**: the computer must be allowed to write its own password: its OU needs
  `Set-AdmPwdComputerSelfPermission -OrgUnit "<OU>"` (already done on the OUs of the Windows PCs that use
  LAPS). Computers left in the default `CN=Computers` container usually do not have it: move them.
  Until then LAPS shows *Waiting for the domain's permission* and changes nothing.

SSH with a password for `root` stays off (sshd's default): the LAPS password is for the console.
Windows LAPS (the newer one, `msLAPS-*` attributes) is not supported yet.
