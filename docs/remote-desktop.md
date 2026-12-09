# Omarchy Enterprise Remote Desktop (oe-rdp)

Connect from Windows with the built-in **Remote Desktop Connection (mstsc)** to an Omarchy (Hyprland)
workstation joined to Active Directory, and sign in with a domain account — like a Windows PC.

- TLS and **NLA are mandatory**; authentication is **Kerberos only**, using the workstation's
  **computer account** (no service account, no password stored anywhere).
- Authorization by **AD groups** through SSSD.
- **Workstation mode** (like Windows 11 Pro): you take over your own desktop.
- **Multisession mode** (like Windows Server RDS): every authorized user gets their own desktop.
- **One session per user** (default): a user who is already signed in gets the same session back.
- **Console privacy**: while you are connected to the workstation's own session, its monitor is off and
  its keyboard and mouse are disabled; when you disconnect the session is locked and needs a password.

> Status: laboratory release. It has passed live tests with Windows 10 mstsc against an Active Directory
> domain (see `CHANGELOG.md`). An independent security review is required before production use.

## Requirements

- Omarchy (Arch Linux, Hyprland) joined to Active Directory with Samba (`net ads join`) and SSSD.
- The workstation's DNS name registered in AD DNS (`net ads dns register -P`).
- `TERMSRV` service principal names on the computer account, in `/etc/krb5.keytab`:

  ```sh
  sudo net ads setspn add TERMSRV/ws01.example.com -P
  sudo net ads setspn add TERMSRV/WS01 -P
  sudo net ads keytab create -P
  ```

  With `sync machine password to keytab = ...:sync_spns` in `smb.conf` (the Samba 4.21+
  recommended setup), the keys follow machine-password rotation automatically.
- A GPU with a DRM render node (`/dev/dri/renderD128`) for remote sessions and H.264 encoding (VA-API).
- Optional, for console privacy: a monitor that supports DDC/CI (`ddcutil detect`).

## Install and configure

```sh
sudo pacman -U omarchy-enterprise-rdp-1.0.0-1-x86_64.pkg.tar.zst
sudo oe-rdp-setup --allowed-group "domain users@example.com" --mode workstation --sssd-gpo
```

`oe-rdp-setup` detects the realm and host name, writes `/etc/oe-rdp/oe-rdp.env` and (first time)
`/etc/oe-rdp/oe-rdp.toml`, installs `/etc/pam.d/oe-rdp`, enables the session agent for every user
and starts the service. `--sssd-gpo` adds `ad_gpo_map_remote_interactive = +oe-rdp` to the domain
section of `/etc/sssd/sssd.conf` when SSSD enforces GPO access control: SSSD then applies the AD
right *Allow log on through Remote Desktop Services*, exactly like Windows (backup kept; the change is
rolled back if `sssctl config-check` fails).

Users get the agent at their next graphical login. Afterwards manage everything from the
**Omarchy Enterprise Control Center → Remote Desktop** (mode, groups, limits, sessions).

With the Windows VM on this workstation (it publishes `127.0.0.1:3389`), make the service listen
on the LAN address only: `oe-rdp-setup --bind 192.0.2.10:3389`, or `OE_RDP_BIND` in
`/etc/oe-rdp/oe-rdp.env` and `systemctl restart oe-rdp`. The default `0.0.0.0:3389` also holds
`127.0.0.1:3389`: the VM cannot start and the Control Center reports the conflict.

Open the firewall only towards your client networks, for example:

```sh
sudo ufw allow from 10.0.0.0/8 to any port 3389 proto tcp
```

## Connecting

On the Windows PC (domain-joined, signed in as a domain user):

```
mstsc /v:ws01.example.com
```

Use the **host name**, not the IP address: by IP Windows cannot use Kerberos and falls back to NTLM,
which the service refuses. Sign in as `EXAMPLE\user` (or `user@example.com`).

## Settings (`/etc/oe-rdp/oe-rdp.toml`)

| Key | Default | Meaning |
|---|---|---|
| `session_mode` | `workstation` | `workstation` or `multisession` |
| `allowed_groups` | — | AD groups (as SSSD names them, e.g. `domain users@example.com`); membership in any authorizes |
| `single_session_per_user` | `true` | reconnect a user to their existing session (physical or remote) |
| `max_sessions` | `10` | multisession: concurrent remote desktops |
| `disconnected_timeout_minutes` | `120` | multisession: log off remote desktops without a connection (0 = never) |
| `idle_timeout_minutes` | `0` | disconnect a connection after this many minutes without keyboard or mouse input; the session stays (0 = never) |
| `session_memory_max`, `session_tasks_max`, `session_cpu_quota` | `25%`, `4096`, `200%` | per remote session limits |

The file must belong to root and must not be writable by others. Command-line flags of
`oe-rdp.service` take precedence.

## Sessions

```sh
sudo oe-rdp-sessions list
sudo oe-rdp-sessions disconnect user@example.com   # the desktop keeps running
sudo oe-rdp-sessions close user@example.com        # log off a remote desktop
```

Seat (physical) sessions are never closed by these commands.

## How it works

```
mstsc ──TLS+CredSSP(Kerberos)──▶ oe-rdp.service (root, hardened)
                                  │  /etc/krb5.keytab (TERMSRV keys), SSSD, groups
                                  │  hands the decrypted connection over a Unix socket
                                  ▼
            agent in the user's session (hypr-rdp, user privileges, no keys)
            ├─ workstation session: captures the physical monitor
            └─ remote session: oe-rdp-session@<uid> — headless Hyprland on the GPU
```

- mstsc asks for Kerberos *user-to-user*; the service answers with the computer account's TGT,
  obtained with `kinit -k` from the machine keytab into `/run/oe-rdp` (root only).
- The agent re-checks the authorization; it never sees keys, tickets or the delegated password
  (the delegated password mstsc always sends is wiped immediately and never used).
- Clients that vanish without closing the connection are detected in about a minute (TCP keepalive),
  so the console is locked anyway.

## Troubleshooting

`journalctl -u oe-rdp` shows, for every connection, the mechanism, principal, SSSD user, decision and
hand-over. Typical cases:

| Symptom | Cause |
|---|---|
| mstsc: "authentication error … oplock …" | mstsc's text for an NLA failure; read the service log |
| `no live … TERMSRV` / Kerberos `InvalidToken` by IP | connected by IP address: use the host name |
| `remote session failed to start … 224 (PAM …)` | SSSD GPO access control refuses `oe-rdp`: run `oe-rdp-setup --sssd-gpo` or grant *Allow log on through Remote Desktop Services* in the GPO |
| `account is not the owner of the Hyprland session` | workstation mode: only the signed-in user can connect |
| `no RDP agent is running in the account's session` | the user is not signed in graphically, or the agent is stopped (`systemctl --user status oe-rdp-agent`) |
| monitor stays off after disconnect | the monitor does not accept DDC/CI wake-up: press its power button; the session is locked |

## System updates (Omarchy, Hyprland, aquamarine)

Workstation mode depends only on stable system libraries and standard Wayland protocols.
Multisession remote desktops use a patched libaquamarine (headless rendering without a seat), which
must match the installed aquamarine version:

```sh
oe-rdp-compat pending        # before updating: pending updates that affect Remote Desktop
oe-rdp-compat check          # after updating: is the remote-session patch still compatible?
sudo oe-rdp-compat rebuild   # if not: download the official aquamarine source of the installed
                             # version, apply the patch, build as an unprivileged user, verify, install
```

A pacman hook runs the check after every Hyprland or aquamarine upgrade and prints what to do.
The Control Center shows the same under **Updates & Recovery → Remote Desktop compatibility**, with a
button for the rebuild. The rebuilt library goes to `/var/lib/oe-rdp/aquamarine` (the previous copy is
kept as `.previous`); package files are not modified. If the patch no longer applies to a new aquamarine
release, an updated `omarchy-enterprise-rdp` package is needed. Omarchy's automatic snapshots let you boot
the previous system from the boot menu if an update breaks something.

## Limitations

- A user with both a physical and a remote session shares one systemd user manager; with
  *one session per user* (default) this does not happen.
- Audio, drive, printer and smart-card redirection are not available.
- Remote sessions use a patched libaquamarine (`/usr/lib/oe-rdp/aquamarine`, loaded only by them).

## Licenses

MIT (Omarchy Enterprise, hypr-rdp), MIT OR Apache-2.0 (IronRDP, sspi), BSD-3-Clause (aquamarine).
Third-party crates: `THIRD_PARTY_LICENSES.md`.
