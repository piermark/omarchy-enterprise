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

## Use

| Command | Effect |
|---|---|
| `omarchy-enterprise-windows` (menu entry **Windows**) | start the VM if needed and connect |
| `omarchy-enterprise-windows --stop` | shut the VM down |
| `omarchy-enterprise-windows --forget-password` | forget this user's Windows account and password |

Windows 11 allows one interactive remote session: when a second user connects, the first is disconnected.
