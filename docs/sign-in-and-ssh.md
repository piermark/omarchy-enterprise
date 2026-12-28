# Sign-in and SSH

Tested on Omarchy 4.6 with a workstation joined to a real Active Directory domain.

## Login screen (Omarchy 4.6)

Omarchy 4.6 replaced SDDM with greetd and a login screen that signs in one preconfigured local
user. Omarchy Enterprise ships its own greetd login screen, drawn with Omarchy's components (same
look, keys and keyboard layouts):

1. Type the user name, then the password.
2. On a domain-joined workstation the button in the top-left corner (or Tab on the name) chooses
   where a plain name signs in: **the domain** (default) or **this computer**. Names written in
   full (`user@example.com`, `EXAMPLE\user`) are used as written; a local name never resolves to a
   domain account or the other way round.
3. Sign-in goes through the PAM service `omarchy-enterprise-login` (Active Directory stack when
   joined). SSSD applies the AD logon rights as for an interactive logon. No autologin.

Choose it in **Control Center → Sign-in & SSH → Use the Enterprise login screen**, or:

```sh
sudo omarchy-enterprise services-apply login-screen enable    # from the next restart
sudo omarchy-enterprise services-apply login-screen disable   # back to SDDM
omarchy-enterprise services-apply login-screen status
```

If the screen ever fails: switch to a text console (Ctrl+Alt+F2), sign in with a local
administrator, run `sudo omarchy-enterprise services-apply login-screen disable` and restart.

### After Omarchy updates

Omarchy 4.6 copies its own `/etc/nsswitch.conf` at every update, which removes the directory
sources: domain users would disappear. A pacman hook installed by Omarchy Enterprise puts them
back after every update (`/etc/omarchy-enterprise/nsswitch-ad.lines`). Omarchy's migration to its
own login screen acts only while SDDM is enabled, so it does not undo the Enterprise screen.

## SSH for domain accounts

Local accounts sign in over SSH as before. Domain accounts are accepted only when they belong to
one of the chosen AD groups, with their password or a Kerberos ticket (single sign-on from domain
computers, for example `ssh -K` or PuTTY with GSSAPI).

**Control Center → Sign-in & SSH → SSH for domain accounts**: list the groups as SSSD names them
(for example `domain admins@example.com`), choose whether Kerberos tickets are accepted, then
**Apply SSH access**. Or:

```sh
sudo omarchy-enterprise services-apply ssh enable --group "domain admins@example.com"
sudo omarchy-enterprise services-apply ssh enable --group "linux admins@example.com" --no-kerberos
sudo omarchy-enterprise services-apply ssh disable
omarchy-enterprise services-apply ssh status
```

What it changes (each file is backed up and checked; if `sshd -t` fails, everything is rolled back):

- `/etc/pam.d/sshd`: the Active Directory stack; local users skip the group rule, a domain user
  needs one of the groups.
- `/etc/ssh/sshd_config.d/50-omarchy-enterprise.conf`: GSSAPI authentication.
- `/etc/krb5.conf`: SSSD's localauth plugin maps Kerberos principals to accounts.

sshd is reloaded: open SSH sessions stay.

## Screens that light up again on the lock screen

Some monitors, often on HDMI, disconnect a few seconds after the screen is switched off and come back
switched on. On the lock screen, which switches the screens off after a few seconds, they then go dark
and light up again in a loop. In Sign-in & SSH → *Screens that light up again on the lock screen*,
*Test the monitors* switches the screens off for about 20 seconds (do not touch mouse or keyboard) and
shows which monitors disconnected; *Keep connected* adds `video=<connector>:e` to the kernel command
line through Omarchy (`omarchy-boot-cmdline`), so the monitor in standby is no longer seen as unplugged.
Restart the PC to use it; *Release* takes it away. From a terminal:

```
omarchy-enterprise monitors test
sudo omarchy-enterprise monitors hold HDMI-A-1
sudo omarchy-enterprise monitors release HDMI-A-1
```

A connector kept connected stays a screen for Omarchy even when its monitor is unplugged: release it
before moving the PC to a desk without that monitor.

## Enterprise Guard

Guard watches these files (and the Remote Desktop settings) and reports any change:
`/etc/greetd/config.toml`, `/etc/pam.d/omarchy-enterprise-login`, `/etc/pam.d/sshd`, the sshd
drop-in, `/etc/sssd/conf.d/50-omarchy-enterprise-login.conf`,
`/etc/omarchy-enterprise/login-screen.conf`, `/etc/omarchy-enterprise/nsswitch-ad.lines` and
`/etc/oe-rdp/oe-rdp.toml`. After an intended change, record it with
`sudo omarchy-enterprise-guard backup`. Upgrades of `omarchy-enterprise` need nothing: files that are exactly as the
installed package delivered them are shown as `[PACKAGE]` and recorded automatically (the previous baseline is kept).
