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
sudo pacman -U omarchy-enterprise-rdp-1.3.0-2-x86_64.pkg.tar.zst
sudo oe-rdp-setup --allowed-group "domain users@example.com" --mode workstation --sssd-gpo
```

`oe-rdp-setup` detects the realm and host name, writes `/etc/oe-rdp/oe-rdp.env` and (first time)
`/etc/oe-rdp/oe-rdp.toml`, installs `/etc/pam.d/oe-rdp`, enables the session agent for every user
and starts the service. `--sssd-gpo` adds `ad_gpo_map_remote_interactive = +oe-rdp` to the domain
section of `/etc/sssd/sssd.conf` when SSSD enforces GPO access control: SSSD then applies the AD
right *Allow log on through Remote Desktop Services*, exactly like Windows (backup kept; the change is
rolled back if `sssctl config-check` fails).

### The option *Incoming Remote Desktop (RDP)*

It is on when `omarchy-enterprise-rdp` is installed. Control Center → **Remote Desktop**, step *Remote Desktop* of
**Configure this PC**, `./install.sh --bootstrap … --rdp-package ARCHIVE`, or:

```sh
sudo omarchy-enterprise services-apply incoming-rdp enable --package omarchy-enterprise-rdp-1.3.0-2-x86_64.pkg.tar.zst
sudo omarchy-enterprise services-apply incoming-rdp disable
```

- **On** (already installed): nothing is touched, and *Configure this PC* keeps the settings in `/etc/oe-rdp`.
- **Turning it off** removes the package: **Remote Desktop connections to this PC stop working**. The Windows VM and its
  apps keep working, and `hyprland`, `aquamarine` and `hyprutils` no longer hold scheduled updates back. The settings
  and the firewall rules stay, for when it is turned on again. It is refused while a Remote Desktop session is open or
  disconnected: close it first, and turn the option off at the PC itself.
- **Turning it on again** installs the package and starts the service with the previous settings. The first time
  `oe-rdp-setup` is still needed (*Configure this PC* runs it). Without `--package`, a configured pacman repository is
  used.

Users get the agent at their next graphical login. Afterwards manage everything from the
**Omarchy Enterprise Control Center → Remote Desktop** (mode, groups, limits, sessions).

`oe-rdp-setup` listens on the workstation's LAN address (the one its DNS name resolves to, else
the one of the default route) and keeps the configured address when run again. To change it:
`oe-rdp-setup --bind 192.0.2.10:3389`, or `OE_RDP_BIND` in `/etc/oe-rdp/oe-rdp.env` and
`systemctl restart oe-rdp`. With a DHCP address, run it again if the address changes. Avoid
`0.0.0.0:3389` with the Windows VM on this workstation: it also holds `127.0.0.1:3389`, the VM
cannot start and the Control Center reports the conflict.

Open the firewall only towards your client networks, for example:

```sh
sudo ufw allow from 10.0.0.0/8 to any port 3389 proto tcp
```

## Connecting

On the Windows PC (domain-joined, signed in as a domain user):

```
mstsc /v:ws01.example.com
```

Sign in as `EXAMPLE\user` (or `user@example.com`). By **host name** Windows uses Kerberos. By **IP
address** (`mstsc /v:192.0.2.10`) Windows cannot use Kerberos and sends NTLMv2: the service has a
domain controller verify it through winbind (the computer account's secure channel), as a Windows
domain member does, and never sees the password. NTLMv1 is never accepted. To allow connections by
name only, set `allow_ip_logon = false` (Control Center: *Allow connections by IP address*).

**Drives.** In mstsc, *Local Resources → More… → Drives*: the drives chosen there appear on Omarchy in
`~/tsclient/<letter>` (for example `~/tsclient/C`) for the length of the connection. Turn it off for every
user with `drive_redirection = false` (Control Center: *Client drives*).

**Several monitors.** In mstsc, *Display → Use all my monitors for the remote session*: each monitor of
the client becomes a monitor in Hyprland, placed as on the client, with its own workspaces. All of them
travel as one video image of at most 3840×2160 in total, which mstsc shows as one wide monitor (like
`mstsc /span`): each screen shows its own part at full resolution. Two Full HD monitors side by side fit, two
QHD monitors do not and become one monitor in Hyprland too. Changing the client's monitors during a connection
takes effect at the next connection. A session shown on the physical monitor (`seat_resolution = "monitor"`)
stays on one monitor.

**Printers.** In mstsc, *Local Resources → Printers*: each printer of the client becomes a print queue on
Omarchy, named after the printer and the client computer (for example `HP_LaserJet_PC01`), that only the
connected user sees; the client's default printer is the default while connected. Print from any Omarchy app:
the job goes to the printer installed on Windows. The queue uses a generic driver, PostScript by default
(`printer_format = "pcl"` or `"pdf"` for printers that need it, Control Center: *Print format*), so the printer
must understand that language: most office printers take PostScript or PCL. PostScript and PDF jobs start with
the PJL command that switches the printer to that language, as Windows drivers do, so printers set to PCL
emulation print them instead of their source text. The generic PCL driver prints in black and white; PostScript
and PDF keep the colors. Virtual printers (Microsoft Print to
PDF, XPS, OneNote, fax) are skipped. The queues go away when the user disconnects. Needs `cups`, `cups-filters`
and `ghostscript`. Turn it off with `printer_redirection = false` (Control Center: *Client printers*, or Group
Policy). Smart cards of the client are not available.

**Microphone.** With mstsc *Local Resources → Remote audio settings → Record from this computer*, the client's
microphone becomes the source *RDP client microphone* of the session (PipeWire) while connected: calls in the
browser (Teams, Meet…) and other apps use it, and it is preferred over the PC's own microphones unless the user chose
another one. 16-bit PCM, about 20 ms per packet; nothing is recorded or logged. Turn it off with
`microphone_redirection = false` (Control Center: *Client microphone*).

**Quality.** 60 frames per second, 20 Mbit/s, H.264 quality 18, encoded by the GPU: meant for the LAN.

## Settings (`/etc/oe-rdp/oe-rdp.toml`)

| Key | Default | Meaning |
|---|---|---|
| `session_mode` | `workstation` | `workstation` or `multisession` |
| `allowed_groups` | — | AD groups (as SSSD names them, e.g. `domain users@example.com`); membership in any authorizes |
| `single_session_per_user` | `true` | reconnect a user to their existing session (physical or remote) |
| `max_sessions` | `10` | multisession: concurrent remote desktops |
| `disconnected_timeout_minutes` | `120` | multisession: log off remote desktops without a connection (0 = never) |
| `session_memory_max`, `session_tasks_max`, `session_cpu_quota` | `25%`, `4096`, `200%` | per remote session limits |
| `drive_redirection` | `true` | the client's drives in `~/tsclient`; `false` here cannot be turned back on by a user |
| `printer_redirection`, `printer_format` | `true`, `postscript` | the client's printers as print queues of the session, and the language they receive |
| `microphone_redirection` | `true` | the client's microphone as a microphone of the session; `false` here cannot be turned back on by a user |
| `seat_resolution` | `client` | session open at the screen: `client` = virtual output at the client's resolution, physical monitors off during the connection; `monitor` = the physical monitor's resolution |

The file must belong to root and must not be writable by others. Command-line flags of
`oe-rdp.service` take precedence.

## Sessions

```sh
sudo oe-rdp-sessions list
sudo oe-rdp-sessions disconnect user@example.com   # the desktop keeps running
sudo oe-rdp-sessions close user@example.com        # log off a remote desktop
```

Seat (physical) sessions are never closed by these commands.

Closing mstsc with the X only disconnects: a separate remote desktop keeps running (with its apps) until
`disconnected_timeout_minutes` (Control Center → Remote Desktop → Disconnected timeout; 1 = closed about a
minute after the window, 0 = never). If the same user signs in at the screen meanwhile, the remote desktop is
logged off first, so the local desktop can start (the two cannot run at once for one account).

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
| `logons by IP address disabled` at service start | no `workgroup` in `/etc/samba/smb.conf`: connect by name, or start the service with `--netbios-domain` |
| `the domain refused an NTLM logon` | wrong password, locked or disabled account (reason in the log) |
| `remote session failed to start … 224 (PAM …)` | SSSD GPO access control refuses `oe-rdp`: run `oe-rdp-setup --sssd-gpo` or grant *Allow log on through Remote Desktop Services* in the GPO |
| `account is not the owner of the Hyprland session` | workstation mode: only the signed-in user can connect |
| `no RDP agent is running in the account's session` | the user is not signed in graphically, or the agent is stopped (`systemctl --user status oe-rdp-agent`) |
| letters in the wrong case | Caps Lock follows the client: the indicator on the Windows PC is the state. From 1.3.0 this also holds for characters sent as Unicode (touch keyboard, apps for macOS, iOS and Android). Clicking another window and back on the remote one realigns the lock keys |
| new remote sessions do not start on a PC with two GPUs | `oe-rdp-render-node` prints the render node they use (the boot display's GPU); `OE_RDP_RENDER_NODE` in a drop-in of `oe-rdp-session@.service` chooses another |
| monitor stays off after disconnect | the monitor does not accept DDC/CI wake-up: press its power button; the session is locked |
| Hyprland: "you locked screen but the lockscreen app died" | the Omarchy lock screen closed while the session was locked: `oe-rdp-lock-guard` brings it back within about 40 s (`journalctl --user -t oe-rdp-lock-guard`); by hand, from a text console as that user: `omarchy-restart-shell` with the Hyprland of the screen |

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
- Sound plays on the client (*Play on this computer*), the client's microphone records in the session, files
  can be copied and pasted in both directions, and the client's drives and printers are available. Smart-card
  redirection is not available yet.
- Remote sessions use a patched libaquamarine (`/usr/lib/oe-rdp/aquamarine`, loaded only by them).

## Licenses

MIT (Omarchy Enterprise, hypr-rdp), MIT OR Apache-2.0 (IronRDP, sspi), BSD-3-Clause (aquamarine).
Third-party crates: `THIRD_PARTY_LICENSES.md`.
