# Windows VM launcher

`omarchy-enterprise-windows` opens a Windows virtual machine that runs in a Docker container
([dockur/windows](https://github.com/dockur/windows)) with its RDP port published on localhost.

- If the VM is off, the launcher starts it (`omarchy-enterprise-windows-start.service`) and waits for it.
  The unit stays active while Windows runs: when the workstation shuts down or reboots, Windows receives an
  orderly shutdown and has up to 120 s to close before Docker stops.
  A polkit rule lets **any user seated at the workstation** (local or domain account) start or shut down
  that VM; it grants nothing else (no Docker group, no other units).
- **Domain users** sign in to the VM with the **same account** they use on Omarchy (`user@domain`, for any
  domain; `DOMAIN_NETBIOS` switches to `NETBIOS\user`), as on a domain-joined Windows PC; the VM must be joined
  to the domain (`DOMAIN_LOGIN=yes`, the default).
- The first time, each user is asked for the password (local users also for the Windows account; the Linux
  user name is suggested). The password is kept in the user's keyring (libsecret) and is never put on a command line.
- Problems are reported with desktop notifications.

## Setup

```sh
sudo install -Dm644 /usr/share/omarchy-enterprise/windows-vm.conf.example /etc/omarchy-enterprise/windows-vm.conf
sudoedit /etc/omarchy-enterprise/windows-vm.conf     # container name, certificate fingerprint
```

Keep the VM's RDP port bound to `127.0.0.1`. Set `CERT_FINGERPRINT` to the SHA-256 fingerprint of the VM's
RDP certificate; when it is empty FreeRDP trusts the certificate on first use.

### Domain users who are not administrators

Windows lets into Remote Desktop only administrators and members of its local group *Remote Desktop
Users*. For every domain user of this PC, run once in the VM, in PowerShell as an administrator
(the SID works whatever the language of Windows):

```powershell
Add-LocalGroupMember -SID S-1-5-32-555 -Member "EXAMPLE\Domain Users"
Get-LocalGroupMember -SID S-1-5-32-555
```

The VM listens on `127.0.0.1` only: it is reachable by the users signed in to this PC, not from the network.

## Use

| Command | Effect |
|---|---|
| `omarchy-enterprise-windows` (menu entry **Windows**) | start the VM if needed and connect |
| `omarchy-enterprise-windows --stop` | shut the VM down |
| `omarchy-enterprise-windows --forget-password` | forget this user's Windows account and password |

Windows 11 allows one interactive remote session: when a second user connects, the first is disconnected.


## Windows apps on Omarchy (RemoteApp)

Programs installed in the VM (Office, a management program, anything with an .exe) can open as their own
windows on Omarchy, with an icon in the menu, without showing the Windows desktop and without installing
anything on Omarchy. The VM starts by itself in the background when an app is opened.

1. **Once, in the VM** (Windows 10/11 Pro or Enterprise): Command Prompt as administrator:

   ```
   reg add "HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Terminal Server\TSAppAllowList" /v fDisabledAllowList /t REG_DWORD /d 1 /f
   reg add "HKLM\SOFTWARE\Policies\Microsoft\Windows NT\Terminal Services" /v fAllowUnlistedRemotePrograms /t REG_DWORD /d 1 /f
   ```
2. **Control Center → Windows VM → Windows apps on Omarchy**: *Find the apps installed in the VM* (the hidden
   PowerShell of the apps connection lists the Start menu programs of the VM, with their icons; open apps stay
   open), or choose a common one (Word, Excel, PowerPoint,
   Outlook…), or type the path of any program; **Add to the menu**.
3. Open the app from the Omarchy menu like any other.

Command line: `omarchy-enterprise winapp list | add NAME PATH | remove ID | run ID | presets | scan`.

Notes: an app opens only when no full Windows desktop session of the same account is open (close the
Windows window first). Each user has their own list (~/.config/omarchy-enterprise/windows-apps.json).
Windows sees the same account and password as the Windows icon.
Several apps (also several copies of the same one) can be open together: they share one connection and
one Windows session; a small hidden PowerShell in the VM starts each program you open. After the last app is closed the Windows session stays ready for 2 minutes, so an app opened again soon starts at once; then it is logged off. The app windows have
the Omarchy title bar and buttons like every other app and follow every Omarchy window mode (tiling,
scrolling, floating, full screen, workspaces); Windows still draws the app's own header inside. A newly opened
app joins the tiling (its dialogs float); Super+T floats it.
The Windows window follows the size Omarchy gives it (tiled, floating, resized) when every monitor is at scale 1.
Known issue (1.2.0): after Edge's window is moved, part of it can look cut; closing and reopening Edge shows it
whole again.
