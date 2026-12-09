# Active Directory

Use the [Control Center](control-center.md) Active Directory page to review
draft configuration. For a synthetic review use DNS domain `ad.example.com`,
Kerberos realm `AD.EXAMPLE.COM`, and a fictional workstation. Compare the
generated Samba, SSSD and Kerberos settings with the intended design.

- Samba ADS handles the machine account and trust relationship.
- SSSD resolves directory accounts and groups through NSS and can participate
  in authentication and access control through PAM.
- Kerberos provides tickets for compatible services. A live evaluation needs
  working AD DNS discovery, synchronized time, matching realms and valid
  credentials. A ticket by itself does not establish that an SMB client uses it.

Domain users sign in at the Enterprise login screen (Omarchy 4.6, greetd) or SDDM;
see [Sign-in and SSH](sign-in-and-ssh.md), which also covers SSH for domain groups.
To administer the domain itself (users, DNS, DHCP, Group Policy and more) use
[Domain Administration](domain-administration.md). Tested on Omarchy 4.6.

Review the login screen separately. Keep domain login disabled during source evaluation
and retain a working local administrator login. Enrollment, machine trust,
identity resolution, PAM, Kerberos tickets and graphical login were exercised
on the reference workstation against a real AD domain; repeat them on a
disposable workstation before production use. Review
[administration](administration.md#active-directory-sssd-and-graphical-login)
for diagnostics and ownership checks.
