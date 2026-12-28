# Installation and evaluation

The supported target is an x86_64 workstation running Omarchy 4.6 or 4.5,
which is based on Arch Linux. Version 1.3.0 is based on 1.2.4, which was tested on Omarchy 4.6.1 (Hyprland
0.57) on a real reference workstation joined to a real Active Directory domain;
earlier versions were exercised on Omarchy 4.5, and the signed package was
installed from the signed pacman repository in a clean Arch environment.
Acceptance on a clean Omarchy installation is still pending, so evaluate on a
disposable workstation first. Keep independent local administrator and recovery access.
Start with the Standalone profile before evaluating directory integration.

## Offline evaluation from source

Download and extract the tagged source archive. Review the files and verify
their byte integrity from the extracted repository root. A checksum manifest
does not establish publisher identity.

```sh
sha256sum -c SOURCE-SHA256SUMS
stage=$(mktemp -d)
./install.sh --root "$stage" --profile standalone --dry-run
```

Run as a regular user with Bash and Python available. Use a private,
user-owned directory with mode 0700. After reviewing the dry run, staging in
that same directory with `--yes` writes the profile and its journal there.
The offline workflow does not install packages, start services or enroll AD.
Use `./uninstall.sh --root "$stage"` to review removal of the staged profile.

## Install from the signed pacman repository

The simplest method on Omarchy is the signed `[omarchy-enterprise]` pacman
repository. Add the release key `CDBB05E013F4F1E8BBE8F0006E3D9649B45ADEC7` to Pacman's keyring with
`pacman-key --add` and `pacman-key --lsign-key`, append

```ini
[omarchy-enterprise]
SigLevel = Required DatabaseRequired
Server = https://piermark.github.io/omarchy-enterprise/$arch
```

to `/etc/pacman.conf`, then run `sudo pacman -Syu omarchy-enterprise`. Updates
arrive with `sudo pacman -Syu`. The [availability matrix](availability.md)
lists the acceptance still pending; evaluate on a disposable system first.

## Active Directory packages (optional)

`samba`, `sssd`, `krb5` and `smbclient` are optional dependencies, not installed
with `omarchy-enterprise`. The **Standalone profile does not need them**: install
them only on a workstation that will join an Active Directory domain or use the
domain tools. Before joining, the domain setup checks for the commands `net` and
`testparm` (Samba), `kinit` (krb5), `sssctl` (SSSD) and `visudo` (sudo, normally
already present); Group Policy and SMB checks also use `smbclient`. Install them
with:

```sh
sudo pacman -S --needed samba sssd krb5 smbclient
```

For Active Directory DNS diagnostics, also install `bind` (`dig`, `nslookup`).
The other optional dependencies are listed by `pacman -Qi omarchy-enterprise`.
See [Active Directory](active-directory.md) for the domain setup.

## Manually verified package installation

The Arch package `omarchy-enterprise-0.5.0-1-any.pkg.tar.zst` (Pacman version
`0.5.0-1`) is signed with the release key and served by the signed pacman
repository. To verify and install the package file by hand, follow these steps.

1. Use a regular desktop session for the graphical workflow. The native
   interface needs PyGObject, GTK 4.8 or later and Libadwaita 1.4 or later.
   The bootstrap checks writable Btrfs, ext4, XFS or ZFS mounts with at
   least 128 MiB free for both `/usr` and `/var`. Pacman determines actual
   dependency transaction space requirements.
2. Obtain the package, detached signature and OpenPGP release keyring.
   Confirm the full primary fingerprint `CDBB05E013F4F1E8BBE8F0006E3D9649B45ADEC7` through an independent
   trusted channel. Verify the checksum list signature with
   `gpgv --keyring ./release-keyring.gpg SHA256SUMS.asc SHA256SUMS`,
   then run `sha256sum -c SHA256SUMS` with the complete matching asset set.
   Verify the package signature with
   `gpgv --keyring ./release-keyring.gpg ARCHIVE.sig ARCHIVE`.
   Review the package digest and prerequisites using
   `./install.sh --bootstrap --package ARCHIVE --keyring KEYRING --fingerprint FINGERPRINT`.
   The bootstrap first checks that the workstation is up to date: it stops if an `omarchy update` is pending
   or the PC was not restarted after a kernel update, with "Run omarchy update and restart, then run the
   installation again" (in Italian on an Italian desktop). Do that, then run it again. `--force` installs
   anyway (not recommended: the packages would meet a system that changes at the next update or restart).
3. Resolve dependencies through trusted package repositories. For any
   authorized installation, use an administrator-controlled package and
   signature location, recheck the digest and signing identity, and
   require a trusted signature through Pacman's `LocalFileSigLevel`.
4. Check the desktop launch as the regular desktop user. Use
   `./install.sh --bootstrap --launch` with the matching installed
   Omarchy Enterprise package or open **Omarchy Enterprise Installer**. Stage the
   Standalone profile and review it before separately approving a policy
   deployment. See the [administrator guide](administration.md).

Before attempting upgrades, inspect package ownership and pending recovery
state. Keep an independently recoverable backup and the trusted previous
package. If Pacman is interrupted, review its transaction and package database
before retrying. Consult the [availability matrix](availability.md) for the
acceptance still required.

## Filesystems and recovery

Consider Btrfs for local snapshots and rollback. Before changing a workstation,
confirm which subvolumes the snapshot covers, test restoration and keep an
independent backup. Include home data and any separately mounted volumes in
the backup plan. Back up Windows guest disks separately and review threaded I/O
with writeback for a dedicated Btrfs guest storage path.

## Remote Desktop (optional package)

Install `omarchy-enterprise-rdp` on a workstation joined to Active Directory, then
configure it once:

```sh
sudo pacman -U omarchy-enterprise-rdp-1.3.0-2-x86_64.pkg.tar.zst
sudo oe-rdp-setup --allowed-group "domain users@example.com" --sssd-gpo
```

Requirements (TERMSRV service principal names, DNS), settings, sessions and
troubleshooting: [Remote Desktop](remote-desktop.md). Afterwards manage the service
from the Control Center (**Remote Desktop**). The earlier Remote Desktop review
policy of the guided installer remains available for display and redirection review.
