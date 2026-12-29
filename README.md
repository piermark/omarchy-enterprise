# Omarchy Enterprise

**Bringing enterprise workstation capabilities to Omarchy Linux.** Join an Active Directory domain, administer it, run Windows apps as Omarchy windows and connect to the workstation with Remote Desktop, all from one Control Center.

Omarchy Enterprise is an **unofficial, independent project built on [Omarchy](https://omarchy.org)** by David Heinemeier Hansson ([@dhh](https://x.com/dhh)). It is not affiliated with or endorsed by Omarchy.

<img src="assets/screenshots/readme-hero.jpg" alt="Omarchy Enterprise: Windows apps, Active Directory administration, Windows VM on demand and Remote Desktop" width="100%">

Current release: **[1.3.0](https://github.com/piermark/omarchy-enterprise/releases/latest)** · [Changelog](CHANGELOG.md) · [Releases](https://github.com/piermark/omarchy-enterprise/releases) · [User guide](docs/guide/README.md) · [Italiano](docs/it/quick-start.md) · [Repository](https://github.com/piermark/omarchy-enterprise)

[![License: MIT](assets/license-mit.svg)](LICENSE)

Created by **[Marco Porro](https://www.marcoporro.it)** ([x.com/MarcoPorro](https://x.com/MarcoPorro) · [www.marcoporro.it](https://www.marcoporro.it))

> [!WARNING]
> **Evaluate before wide production use.** Tested on Omarchy 4.6.1 (Hyprland 0.57) on a physical workstation joined to a real Active Directory domain. Some features are experimental or have only been tested offline; an independent security review is recommended. See [tested features and limitations](#tested-features-and-limitations).

**Contents:** [Install](#quick-install) · [Features](#features) · [Requirements](#requirements) · [Configuration](#configuration) · [GPU passthrough](#gpu-passthrough-experimental) · [Uninstall](#uninstall) · [Security](#security) · [Contributing](#contributing) · [Credits](#credits-and-third-party-notices) · [License](#license)

<a id="install"></a>

## Quick install

Update Omarchy and restart first if an update is pending. Then, once, trust the release key and add the signed Omarchy Enterprise pacman repository. **Run these commands one at a time**: confirm the fingerprint (see [Security](#security)) before trusting the key.

```sh
curl -fsSLO https://piermark.github.io/omarchy-enterprise/omarchy-enterprise-signing-key.asc
gpg --show-keys --with-fingerprint omarchy-enterprise-signing-key.asc
# must show: CDBB 05E0 13F4 F1E8 BBE8  F000 6E3D 9649 B45A DEC7
sudo pacman-key --add omarchy-enterprise-signing-key.asc
sudo pacman-key --lsign-key CDBB05E013F4F1E8BBE8F0006E3D9649B45ADEC7
printf '\n[omarchy-enterprise]\nSigLevel = Required DatabaseRequired\nServer = https://piermark.github.io/omarchy-enterprise/$arch\n' \
  | sudo tee -a /etc/pacman.conf
```

Then install the main package:

```sh
sudo pacman -Syu omarchy-enterprise
```

| Package | What it provides |
| --- | --- |
| `omarchy-enterprise` | The console package: Control Center, terminal console and command-line tools, directory integration, Windows VM launcher and Windows apps, policies and recovery |
| `omarchy-enterprise-rdp` | Optional Remote Desktop service for receiving connections from Windows clients on a domain-joined workstation |

Both packages are in the signed repository. Incoming Remote Desktop is off until you turn it on in **Control Center → Remote Desktop** (*Incoming Remote Desktop (RDP)*), which installs `omarchy-enterprise-rdp`. See [Remote Desktop](#remote-desktop-into-omarchy).

Open **Omarchy Enterprise** from the Omarchy menu as your regular user. Start with **Overview**, then open **Omarchy Enterprise Installer** (`omarchy-enterprise provision-wizard`) to stage and review the **Standalone profile**. This offline profile installs no packages, starts no services and does not join a domain.

Only if the workstation will join an Active Directory domain or use the domain tools, install the additional packages:

```sh
sudo pacman -S --needed samba sssd krb5 smbclient
```

Add `bind` for Active Directory DNS diagnostics. Details: [Active Directory packages](docs/installation.md#active-directory-packages-optional) · [Installation guide](docs/installation.md).

Updates arrive with Omarchy's system update or `sudo pacman -Syu`. Pacman refuses unsigned or altered files. For other installation methods, see [Other ways to install](#other-ways-to-install).

## Features

### Control Center

The native GTK4 and Libadwaita application follows the language chosen in Omarchy (English and Italian). Its **Overview** shows what is fine, what to check and what has problems. The other pages cover the features below, plus inventory and the installer.

Changes to system services ask for administrator authorization (`pkexec`), back up every file and check the configuration before activating it. A Zenity fallback is used when GTK4 or Libadwaita are unavailable. The Omarchy menu and the terminal console (`omarchy-enterprise-view`) show the same information. See [Control Center](docs/control-center.md).

### Windows apps as Omarchy windows

Programs installed in the Windows VM, such as Office or a company application, open as separate Omarchy windows through **RemoteApp over RDP**, each with its own icon in the menu. Find the programs installed in the VM with one click, choose a common one or enter the path of any program.

![Windows apps page of the Control Center](assets/screenshots/readme-windows-apps.jpg)

- **One or more monitors**, tiled, scrolling, floating or full screen, across workspaces. These windows follow Omarchy's theme colours and title bars; dialogs keep their size, and menus and popups stay where Windows opens them.
- **Files:** open a file from your home folder in the matching Windows app. HiDPI scaling is supported.
- **Reconnection:** after a short interruption or a VM resume, the apps reconnect to the same Windows session.
- **Diagnostics:** `omarchy-enterprise winapp doctor`.

**Without the VM, with Wine.** Compatible programs run directly on Omarchy, each in its own Wine prefix, using system Wine or a Proton runtime through umu-launcher. A one-click catalog installs 7-Zip, PuTTY, Notepad++, WinMerge and Sumatra PDF from an administrator's shared folder or from the official sites, checking a fixed SHA-256. If a catalog app fails under Wine, it moves to the Windows VM. Group Policy chooses Wine or the VM per app. Microsoft Teams can be added as a web app.

**Open With Windows.** In the file manager, open a `.exe`, `.msi` or `.ps1` file after a confirmation that shows its SHA-256 and signature. A program changed after signing is never opened, and every decision is logged.

Menus of some modern Windows 11 Store/WinUI apps can still appear empty in RemoteApp; use the classic version of the app. An app opens only when the same account has no full Windows desktop session open. See [Windows VM and Windows apps](docs/windows-vm.md).

### Windows VM

The Windows VM runs in a Docker container ([dockur/windows](https://github.com/dockur/windows)) and also opens as a full desktop from the **Windows** menu entry.

![Windows VM launcher with automatic suspension and shutdown](assets/screenshots/readme-windows-vm.jpg)

*The screenshot shows the optional automatic shutdown turned on; it is off by default.*

- **Starts on demand:** opening a Windows app, *Open With Windows* or the Windows desktop starts or resumes the VM and waits until Windows answers ("Starting Windows…"). It can also start in the background at login.
- **Pauses when idle:** after **15 minutes** without connections (RDP or web viewer) from any user, the VM is paused, keeping its memory and open programs. Pause is on by default and is turned off while a GPU is passed through.
- **Optional clean shutdown, off by default:** turn it on to shut Windows down cleanly after **60 minutes** without connections. It never happens while a session is open or while Windows is busy, for example installing updates.
- **Same account:** domain users sign in to a domain-joined VM with the account they use on Omarchy. The password is asked once and kept in the user's keyring.
- **Shared workstation:** any user seated at the PC can start or shut down only this VM, without Docker membership. The VM is reachable only on localhost.

FreeRDP carries sound, microphone and clipboard, and follows the monitor's resolution and scale. Windows 11 allows one interactive remote session: when a second user connects, the first is disconnected. See [Windows VM](docs/windows-vm.md) and [planning a Windows guest](docs/windows-workspace.md).

### Active Directory, sign-in and SSH

**Configure this PC** is a wizard that joins the domain and sets administrators, login screen, Remote Desktop, SSH and proxy. Export a profile from a reference workstation, without passwords, and apply it to other PCs.

Samba ADS maintains the machine trust, SSSD resolves users and groups, and Kerberos provides tickets. Diagnostics check DNS, time synchronization, machine trust and directory resolution. You can review the generated configuration before approving changes.

![Active Directory status](assets/screenshots/readme-active-directory.jpg)

*Active Directory: services, configuration and login status.*

- **Login screen:** the Enterprise login screen for Omarchy 4.6 (greetd), or SDDM, signs in domain and local accounts and creates the home directory at first login. A pacman hook restores the directory sources in `/etc/nsswitch.conf` after Omarchy updates.
- **SSH:** allow domain accounts over SSH only for the AD groups you choose, with a password or a Kerberos ticket.
- **Other LDAP directories:** without Active Directory, sign in with OpenLDAP, 389 Directory Server, FreeIPA or another LDAP server over an encrypted connection, limited to chosen groups.

See [Active Directory](docs/active-directory.md), [Configure this PC](docs/configure-this-pc.md) and [Sign-in and SSH](docs/sign-in-and-ssh.md).

### Group Policy and LAPS

Manage Omarchy PCs from the domain's Group Policy Management console using the included **ADMX templates** (English and Italian): Remote Desktop, SSH, proxy, firewall, administrators, login screen, Windows apps and the optional policies below. Apply them with `sudo omarchy-enterprise gpupdate`, see the result with `omarchy-enterprise gpresult`, or refresh automatically every 90 minutes.

![Group Policy in the Active Directory tools](assets/screenshots/readme-ad-group-policy.jpg)

**Microsoft LAPS** rotates the local root password and stores it in Active Directory, using the domain's existing LAPS policy (`ms-Mcs-AdmPwd`). The newer Windows LAPS cannot be used to rotate the password on Omarchy PCs, but the AD console can read clear-text Windows LAPS passwords of other computers when permitted.

These additional policies are **off by default** and have been tested offline only:

- Browser single sign-on with Kerberos in Firefox and Chromium.
- Domain password expiry notice, with a desktop launcher to change the password.
- Local screen lock and a legal banner on the login screen.
- Network drives at login, based on AD groups.
- Scheduled updates, notify-only or applied after a `snapper` snapshot, never with an automatic reboot.

See [Group Policy](docs/group-policy.md), [LAPS](docs/laps.md) and [optional policies](docs/control-center.md#optional-enterprise-policies-off-by-default).

### Active Directory administration

`omarchy-enterprise-ad` administers the domain from Omarchy, like Windows RSAT. It uses your Kerberos ticket or asks for your password once; no password is stored, and Active Directory decides what your account may change.

![Users and computers in the Active Directory tools](assets/screenshots/readme-ad-users.jpg)

| Tool | What it does |
| --- | --- |
| Users and computers | OUs, users, groups, computers; passwords, enable/disable, unlock, membership, move, rename, delete; account options, attribute editor, Security tab |
| DNS | Forward and reverse zones, records, dynamic updates, aging; forwarders, conditional forwarders, scavenging, cache |
| DHCP | Scopes, leases, reservations, exclusions, options, failover, statistics |
| Group Policy | Create, delete, rename, link, enforce, disable links, block inheritance, registry-based settings |
| Sites and Services | Sites, subnets, site links, move a domain controller |
| Domains and Trusts | Functional levels, operations masters, trusts (view), UPN suffixes |
| Administrative Center | AD Recycle Bin, password policy (view), fine-grained password settings |
| ADSI Edit | Every naming context, attributes, permissions |
| Certification Authority | Issued, pending and revoked requests; issue and revoke certificates, publish CRL; templates |
| DFS Management | Namespace folders and targets, online/offline, replication (view) |
| Shared Folders | Shares, permissions, sessions, open files |

The console also offers **bulk actions**, **CSV import and export**, **LAPS passwords**, the **workstation fleet** dashboard, **PowerShell** on Windows computers through WinRM and Kerberos, and a private **operations log**.

![Workstation fleet dashboard](assets/screenshots/readme-workstation-fleet.jpg)

Use Windows for creating trusts, transferring operations masters, Group Policy security settings, scripts and preferences, and writing GPO security filtering. See [Domain Administration](docs/domain-administration.md) · [italiano](docs/it/domain-administration.md).

### Remote Desktop into Omarchy

With the optional `omarchy-enterprise-rdp` package, connect from Windows with the built-in Remote Desktop Connection (`mstsc /v:ws01.example.com`) and sign in with your domain account, for example `CORP\user1`. Incoming Remote Desktop is optional.

![Remote Desktop page of the Control Center](assets/screenshots/readme-remote-desktop.jpg)

| Mode | Like | What the user gets |
| --- | --- | --- |
| `workstation` | Windows 11 Pro | The user's own desktop. Only the user signed in at the workstation can connect. |
| `multisession` | Windows Server RDS | A separate desktop for each user, started on demand, several users at the same time. |

- **Authentication:** TLS and NLA are mandatory, and access is limited to the AD groups you choose. Connections by host name use Kerberos with the workstation's computer account. Connections by IP address use NTLMv2 verified by a domain controller, and can be turned off. NTLMv1 is never accepted.
- **Picture and input:** H.264 hardware encoding through VA-API, true colours (BT.709 full range), the client's screen size or several monitors, correct keyboard input including Caps Lock. Separate remote sessions use the GPU of the screen, never one given to the Windows VM.
- **Redirection:** sound, microphone, client drives, client printers, and copy and paste of text, images and files in both directions. Smart cards are not redirected.
- **Console privacy:** while your own desktop is used remotely, its monitor is turned off (DDC/CI) and its keyboard and mouse are disabled. On disconnect the session is locked.
- **Limits:** maximum sessions, idle and disconnected timeouts, and per-session resource limits in `/etc/oe-rdp/oe-rdp.toml`.

Remote Desktop is not yet independently security-reviewed; review it before production use. See [Remote Desktop](docs/remote-desktop.md) · [italiano](docs/it/remote-desktop.md).

### File servers, printers and network

- **File servers (SMB):** an administrator defines shares, optionally per AD group; users preview and sync them as Nautilus bookmarks, keeping their personal bookmarks. The Kerberos ticket is made available at every desktop sign-in. See [file servers](docs/file-servers.md).
- **Printers (CUPS):** discover local queues, plan driverless IPP or IPPS queues, use Windows print servers, and monitor printers with SNMP.
- **Printers that print code:** a button adds a PJL header to a network printer with the generic PostScript driver, and another removes it. See [printers](docs/printers.md).
- **Screens:** **Sign-in & SSH → Test the monitors** finds monitors that keep waking the lock screen and keeps them connected from the next restart. The change can be reverted.
- **Proxy:** one HTTP proxy for every account (browsers, pacman, curl, Python), with direct access to the domain and internal networks. See [proxy](docs/proxy.md).
- **Firewall:** view ufw rules and allow Remote Desktop, SSH or other ports from a given address or network. See [firewall](docs/firewall.md).

![Screens and printers settings](assets/screenshots/readme-screens-printers.jpg)

![Proxy settings in the Control Center](assets/screenshots/readme-proxy.jpg)

### Contacts, calendars, migration and VMware

**Contacts & Calendars** configures Thunderbird for every user of the workstation: CardDAV contacts, CalDAV calendars, a read-only LDAP company address book and vCard import. URLs can contain `{user}`; each user enters only their own password.

![Contacts and calendars settings](assets/screenshots/readme-contacts-calendars.jpg)

- **Migration from Windows:** a technician previews and moves a user's folders, browser bookmarks, mapped drives and shared printers from the old Windows PC, and gets a report on where each installed program can run. Nothing is installed on the old PC. See [migration](docs/migration-from-windows.md).
- **VMware:** add Horizon and vCenter servers to the menu for every account, install the Horizon client from the AUR, or install VMware Remote Console from the vendor's file. These clients are not included. See [VMware](docs/vmware.md).

### Updates, monitoring and recovery

**Enterprise Guard** compares managed configuration (SSSD, Samba, Kerberos, NSS, PAM, login screen, SSH, Remote Desktop and more) with a saved baseline and reports drift. On upgrade, unchanged package files are recorded automatically.

**Updates & Recovery** covers update checks, package integrity, snapshots, offline image rollback and **Remote Desktop compatibility** after Hyprland or aquamarine updates. Interrupted operations are recovered from journals, receipts or checkpoints with a new approval. Terminal tools provide inventory, compliance, audit and trusted certificate management. See [security](docs/security.md) and [recovery](docs/recovery.md).

## Requirements

- An **x86_64** workstation running **Omarchy 4.6 or 4.5** (Arch Linux based). The Enterprise login screen is for Omarchy 4.6.
- For the graphical Control Center: `python-gobject`, `gtk4` (4.8 or later) and `libadwaita` (1.4 or later).
- For Active Directory: the optional packages listed in [Quick install](#quick-install), a working domain DNS and a synchronized clock. AD tools that use WinRM also need `python-pywinrm`, `python-pykerberos` and WinRM enabled on the Windows servers.
- For the Windows VM: Docker, KVM, a configured Windows guest with properly licensed media, and FreeRDP. Windows apps need `xfreerdp3`; two or more monitors need `xorg-xrandr`.
- For Remote Desktop: a workstation joined to Active Directory and a GPU with a DRM render node.

List all optional dependencies with `pacman -Qi omarchy-enterprise`.

## Configuration

Most settings are in the Control Center or can be managed centrally with Group Policy. Keep an independent local administrator account and a tested backup before changing sign-in or directory settings.

| What | Where |
| --- | --- |
| Domain join and a whole workstation | **Control Center → Configure this PC**, or an exported workstation profile |
| Windows VM and Windows apps | **Control Center → Windows VM**, `/etc/omarchy-enterprise/windows-vm.conf` (example: `/usr/share/omarchy-enterprise/windows-vm.conf.example`) |
| Incoming Remote Desktop | **Control Center → Remote Desktop**, `/etc/oe-rdp/oe-rdp.toml` |
| Managed settings for many PCs | [Group Policy](docs/group-policy.md) |
| Offline evaluation | [Standalone profile](docs/quick-start.md), in a private user-owned directory |

Default Windows VM settings:

```sh
AUTO_PAUSE=yes
SUSPEND_AFTER_MINUTES=15
AUTO_SHUTDOWN=no
SHUTDOWN_AFTER_MINUTES=60
GPU_PASSTHROUGH=off
```

Set up the Windows VM launcher and its timers:

```sh
sudo install -Dm644 /usr/share/omarchy-enterprise/windows-vm.conf.example /etc/omarchy-enterprise/windows-vm.conf
sudoedit /etc/omarchy-enterprise/windows-vm.conf     # container name, certificate fingerprint

omarchy-enterprise vm status
omarchy-enterprise vm shutdown on --timeout 60      # optional automatic shutdown
```

Set up **incoming Remote Desktop** on a workstation joined to Active Directory:

```sh
sudo pacman -U omarchy-enterprise-rdp-1.3.0-2-x86_64.pkg.tar.zst
sudo net ads dns register -P                  # the workstation name must resolve
sudo net ads setspn add TERMSRV/ws01.example.com -P
sudo net ads setspn add TERMSRV/WS01 -P
sudo net ads keytab create -P
sudo oe-rdp-setup --allowed-group "domain users@example.com" --sssd-gpo
```

The first line uses a [downloaded and verified](#security) package; the Control Center option can install it from the repository instead. Then open port 3389 only to the client networks. Replace the example host and domain with your own.

### Command-line tools

| Command | Purpose |
| --- | --- |
| `omarchy-enterprise` | Desktop-user CLI: `desktop`, `install`, `doctor`, `ad-diagnostics`, `file-servers`, `windows-plan`, `windows-connect`, `rdp-capabilities`, `migration`, `recover`, `winapp`, `vm`, `gpu` and more (`--help` lists all) |
| `omarchy-enterprise-admin` | Administrator CLI for scoped `operational` deploy, rollback, recover and abort with short-lived approval tokens, plus `diagnose` |
| `omarchy-enterprise gpupdate` / `gpresult` | Apply Group Policy / show the applied policies |
| `omarchy-enterprise rdp-status [--sessions]` | Remote Desktop service state and sessions (also in the Omarchy menu) |
| `omarchy-enterprise services-apply` | Applies service settings (used by the Control Center through `pkexec`) |
| `omarchy-enterprise-ad` | Active Directory tools (`--page users\|dns\|dhcp\|gpo\|sites\|trusts\|admincenter\|adsi\|pki\|dfs\|shares`) |
| `omarchy-enterprise-windows` | Windows VM launcher (`--stop`, `--pause`, `--resume`, `--status`, `--forget-password`) |
| `oe-rdp-setup`, `oe-rdp-sessions`, `oe-rdp-compat` | Remote Desktop package: first setup; list, disconnect or close sessions; check or rebuild compatibility after updates |

The main package also includes `omarchy-enterprise-doctor`, `omarchy-enterprise-guard` (configuration baseline), `omarchy-enterprise-view` (terminal management console), `omarchy-enterprise-inventory`, `omarchy-enterprise-compliance`, `omarchy-enterprise-audit`, `omarchy-enterprise-updates`, `omarchy-enterprise-printers`, `omarchy-enterprise-printer-monitor`, `omarchy-enterprise-certificates`, `omarchy-enterprise-provision-user`, `omarchy-enterprise-policy` and `omarchy-enterprise-ad-testjoin`.

Administrative commands require an authorized administrator session (for example `sudo`). See the [administrator guide](docs/administration.md).

## GPU passthrough (experimental)

> [!WARNING]
> **Off by default and not yet tried by Omarchy Enterprise on a real PC with two GPUs.** The setup changes boot configuration. The screen may stay black at the first restart if Omarchy starts on the GPU given to Windows. Back up your system and read the [recovery steps](docs/gpu-passthrough.md#recovery-from-a-black-screen) before starting.

Give a **second** graphics card to the Windows VM through VFIO, for applications such as CAD or graphics viewers. **Looking Glass** shows the Windows desktop in an Omarchy window with low latency. By default the VM uses software rendering, which is enough for office work.

![Full GPU passthrough settings](assets/screenshots/readme-gpu-passthrough.jpg)

1. Check the hardware without changing anything: `omarchy-enterprise gpu diagnose`. A PC with a single GPU cannot use this feature.
2. Set the firmware's primary display to the integrated GPU and connect the Omarchy monitors to the motherboard.
3. Run `omarchy-enterprise gpu setup --experimental` as your own user and type `YES`, then restart. The setup backs up every file it can change and uses Omarchy's boot tools for kernel parameters and VFIO.
4. Save your work and press **Use the GPU in the VM** in **Control Center → Windows VM** (or run `omarchy-enterprise gpu use-in-vm`). It offers to install Looking Glass, recreates the VM container with the GPU without touching the Windows disk, and adds **Windows (GPU)** to the menu. The first time, install the graphics driver and the Looking Glass host in Windows; the card needs a monitor or a dummy plug.

**Give the GPU back to Omarchy…** (`omarchy-enterprise gpu stop-using-in-vm`) returns the card. `omarchy-enterprise gpu setup --uninstall` restores the files saved before setup. The GPU is not taken from Omarchy while a program uses it or it drives a monitor. While the VM has the GPU, automatic suspension is off. Looking Glass is installed from the AUR only after you confirm.

If the screen is black, press **Ctrl+Alt+F2**, log in and run `omarchy-enterprise gpu setup --uninstall`, then `sudo reboot`.

There are also manual experimental options for VFIO and Intel SR-IOV with `omarchy-enterprise winapp gpu`; see [GPU acceleration](docs/windows-vm.md#gpu-acceleration-experimental). Full guide: [GPU passthrough](docs/gpu-passthrough.md).

Based on the work of Sławomir Andreasik ([omacom/omarchy#3454](https://github.com/omacom/omarchy/pull/3454)), used under the MIT License.

## Uninstall

First undo experimental GPU passthrough if you set it up, and review and roll back any deployed policy with `omarchy-enterprise-admin operational rollback`. Keep a working local administrator login.

```sh
sudo pacman -Rns omarchy-enterprise-rdp     # if installed
sudo pacman -Rns omarchy-enterprise
```

To stop receiving updates from this project, remove the `[omarchy-enterprise]` section from `/etc/pacman.conf`. See [recovery](docs/recovery.md).

## Security

The pacman repository databases and both packages are **signed with GPG**. `SigLevel = Required DatabaseRequired` makes Pacman require signatures for packages and repository databases. Keep signature verification enabled.

Release signing key: **Marco Porro (Omarchy Enterprise) &lt;piermark@gmail.com&gt;**, Ed25519, fingerprint:

`CDBB 05E0 13F4 F1E8 BBE8  F000 6E3D 9649 B45A DEC7`

Confirm it through an independent channel (for example [www.marcoporro.it](https://www.marcoporro.it) or [x.com/MarcoPorro](https://x.com/MarcoPorro)) before trusting it.

### Release downloads and verification

Download from **[Releases](https://github.com/piermark/omarchy-enterprise/releases)**: both packages with their `.sig` files, an all-in-one release archive, source archives, the Group Policy ADMX templates, the illustrated user guide (PDF), `SHA256SUMS` and its detached signature, and the public release key.

After confirming the key fingerprint:

```sh
gpg --import omarchy-enterprise-signing-key.asc
gpg --fingerprint CDBB05E013F4F1E8BBE8F0006E3D9649B45ADEC7   # must show CDBB 05E0 13F4 F1E8 BBE8  F000 6E3D 9649 B45A DEC7
gpg --verify SHA256SUMS.asc SHA256SUMS                    # must report a good signature
sha256sum -c --ignore-missing SHA256SUMS                  # every downloaded file must be OK
```

### Workstation safeguards

- The Remote Desktop service keeps TLS and Kerberos keys in a hardened root service; the desktop agent runs as the user and never sees keys, tickets or the password.
- Administrative changes require explicit approval, and backups and journals allow recovery.
- Evaluate on disposable systems with synthetic settings. Keep graphical domain login disabled during source evaluation.

Report vulnerabilities privately as described in the [security policy](SECURITY.md).

## Other ways to install

### Install the prebuilt package

1. Download and verify the package, its `.sig` file and the other verification files as shown in [Security](#security).
2. Trust the release key in Pacman's keyring and install:

   ```sh
   sudo pacman-key --add omarchy-enterprise-signing-key.asc
   sudo pacman-key --lsign-key CDBB05E013F4F1E8BBE8F0006E3D9649B45ADEC7
   sudo pacman -U omarchy-enterprise-1.3.0-15-any.pkg.tar.zst
   # optional, on a domain-joined workstation:
   sudo pacman -U omarchy-enterprise-rdp-1.3.0-2-x86_64.pkg.tar.zst
   sudo oe-rdp-setup --allowed-group "domain users@example.com" --sssd-gpo
   ```

   Pacman checks the adjacent `.sig`. Install the optional dependencies you need.
3. Alternatively, the project's bootstrap checks compatibility, the digest and the signer before handing off to Pacman:

   ```sh
   ./install.sh --bootstrap --package ARCHIVE --keyring ./release-keyring.gpg --fingerprint CDBB05E013F4F1E8BBE8F0006E3D9649B45ADEC7
   ```

   Add `--rdp-package ARCHIVE` to turn on *Incoming Remote Desktop (RDP)*. It stops if an Omarchy update is pending or the PC must restart after a kernel update. Run `omarchy update`, restart and try again; `--force` skips this check and is not recommended.

The signed packages are also listed in the [signed pacman repository](https://piermark.github.io/omarchy-enterprise/).

### Build the package from source

On Omarchy with `base-devel` and `gettext` installed, as a regular user:

```sh
tar -xzf omarchy-enterprise-1.3.0-source.tar.gz
cd omarchy-enterprise
sha256sum -c SOURCE-SHA256SUMS
cd packaging && makepkg --syncdeps      # runs the tests in check()
sudo pacman -U omarchy-enterprise-1.3.0-15-any.pkg.tar.zst
```

The Remote Desktop package builds offline from its source bundle (Rust 1.94 or later,
`cmake`, `hyprwayland-scanner`): extract `omarchy-enterprise-rdp-1.3.0.tar.zst` next to its
`PKGBUILD` and run `makepkg`; `check()` runs the service tests.

For a byte-reproducible build matching the release, use
`SOURCE_DATE_EPOCH=1795737600 tools/build-beta-package.sh ARCHIVE OUTPUT_DIRECTORY`.

### Evaluate from source (no installation)

```sh
sha256sum -c SOURCE-SHA256SUMS
stage=$(mktemp -d)
./install.sh --root "$stage" --profile standalone --dry-run
```

Requires Bash and Python; the full offline test suite also needs Gettext's `msgfmt` (`python -B -m unittest discover -s tests -v`). Replace `--dry-run` with `--yes` to stage, and review removal with `./uninstall.sh --root "$stage"`.

## Tested features and limitations

| Area | Status |
| --- | --- |
| Control Center, Standalone profile, Active Directory enrollment, domain login, SSH, Enterprise Guard | Tested on the reference workstation |
| Windows apps and Windows VM | Tried on the reference workstation, including apps on two monitors and VM suspension; guest isolation acceptance is pending |
| Remote Desktop | Tested live with Windows Remote Desktop Connection; independent security review pending |
| Active Directory administration | Reading tested live on a real domain; changes to Active Directory tested offline only |
| File servers, printers, proxy | Partially tested; live Kerberos SMB access, live printer queue changes and live use behind a proxy still need acceptance |
| LDAP directory, contacts and calendars, optional enterprise policies | Tested offline only |
| GPU passthrough | Experimental; checked only offline and with simulated files by Omarchy Enterprise |

Full acceptance on a clean Omarchy installation is still pending. See the [availability matrix](docs/availability.md), [known limits](docs/guide/99-limits.md) and [troubleshooting](docs/troubleshooting.md).

## Documentation

| Start here | Integration and operations |
| --- | --- |
| [Quick start](docs/quick-start.md) · [italiano](docs/it/quick-start.md) | [Active Directory](docs/active-directory.md) · [italiano](docs/it/active-directory.md) |
| [Installation and verification](docs/installation.md) · [italiano](docs/it/installation.md) | [Domain Administration](docs/domain-administration.md) · [italiano](docs/it/domain-administration.md) |
| [Control Center](docs/control-center.md) · [italiano](docs/it/control-center.md) | [Group Policy](docs/group-policy.md) · [LAPS](docs/laps.md) |
| [Administration](docs/administration.md) | [Sign-in and SSH](docs/sign-in-and-ssh.md) · [italiano](docs/it/sign-in-and-ssh.md) |
| [Windows VM](docs/windows-vm.md) · [italiano](docs/it/windows-vm.md) | [File servers](docs/file-servers.md) · [Printers](docs/printers.md) · [Proxy](docs/proxy.md) |
| [Remote Desktop](docs/remote-desktop.md) · [italiano](docs/it/remote-desktop.md) | [Security](docs/security.md) · [Recovery](docs/recovery.md) |
| [Troubleshooting](docs/troubleshooting.md) | [Proxy (italiano)](docs/it/proxy.md) · [Windows workspace](docs/windows-workspace.md) |

All screenshots in this README show example data. Planned work, including local-account Remote Desktop and optional OCS Inventory and Zabbix integrations, is listed in the [roadmap](ROADMAP.md). For changes between versions, see the [changelog](CHANGELOG.md) and [releases](https://github.com/piermark/omarchy-enterprise/releases).

## Contributing

Found a bug or have an idea? **[Open a GitHub issue](https://github.com/piermark/omarchy-enterprise/issues)** with your Omarchy version, the output of `omarchy-enterprise --version` and the steps to reproduce the problem. Remove domains, user names, host names, IP addresses and any other private data before posting logs or screenshots.

For documentation fixes, synthetic test cases and code changes, read the [contribution guide](CONTRIBUTING.md).

## Credits and third-party notices

- **[Omarchy](https://omarchy.org)**, created by David Heinemeier Hansson (DHH), is the foundation of this unofficial project. The login screen is derived from Omarchy's login screen (MIT).
- **Sławomir Andreasik** ([slawomir-andreasik](https://github.com/slawomir-andreasik)): the GPU passthrough scripts come from [omacom/omarchy#3454](https://github.com/omacom/omarchy/pull/3454) under the **MIT License**, and were adapted for Omarchy Enterprise ([changes](gpu-passthrough/CHANGES.md)). The upstream pull request was closed without being merged.
- **Dave ([@emmybearretro](https://github.com/emmybearretro))** suggested GPU passthrough in [#3](https://github.com/piermark/omarchy-enterprise/issues/3), and **[@jdeal1725-sys](https://github.com/jdeal1725-sys)** suggested Windows on demand in [#4](https://github.com/piermark/omarchy-enterprise/issues/4).
- The Remote Desktop package `omarchy-enterprise-rdp` contains [hypr-rdp](https://github.com/MuNeNiCK/hypr-rdp) (MIT), the IronRDP and sspi forks (used under the MIT option of their MIT/Apache-2.0 dual license) and a patched aquamarine library (BSD-3-Clause). Vendored Rust crates and their licenses are listed in the package's `THIRD_PARTY_LICENSES.md`.
- Docker, dockur/windows, FreeRDP, Wine, Looking Glass, Samba, SSSD and the other external components are separate projects with their own licenses. Windows is a trademark of Microsoft.

See the full [third-party notices](THIRD_PARTY_NOTICES.md). Development and release preparation used AI assistance from ChatGPT, Codex and Claude (Anthropic).

## License

Omarchy Enterprise is licensed under the [MIT License](LICENSE).
Copyright (c) 2026 Marco Porro ([www.marcoporro.it](https://www.marcoporro.it)).

Omarchy Enterprise is an unofficial, independent project built on [Omarchy](https://omarchy.org). It is not affiliated
with or endorsed by Omarchy. Third-party components keep their own licenses.
