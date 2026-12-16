# VMware: Horizon and vSphere

Control Center → **VMware**.

## Servers

Write the Horizon connection servers and the vCenter servers (`name=host`, the name is optional, comma-separated)
and press **Save servers** (administrator authorization). Each server becomes an entry of the Omarchy menu for every
account of the PC (`/usr/local/share/applications/omarchy-enterprise-vmware-*.desktop`, settings in
`/etc/omarchy-enterprise/vmware.json`):

- **Horizon – name**: opens the Horizon client on that server (`horizon-client --serverURL=host`); shown only when
  the client is installed.
- **vSphere – name**: opens the vSphere Client (`https://host/ui`) as an Omarchy web app. Only https addresses.

Command line: `sudo omarchy-enterprise services-apply vmware set --horizon Office=horizon.example.com --vsphere vcenter.example.com`.

## Clients

Omarchy Enterprise does not ship them (vendors' licence):

- **Omnissa Horizon Client**: **Install** opens a terminal that runs `omarchy-pkg-aur-add omnissa-horizon-client`,
  the way Omarchy installs AUR software: the package is built from Omnissa's own download and pacman asks for your
  password. The AUR is a community repository: the package is not official.
- **VMware Remote Console** (VMRC, the console of the virtual machines from the vSphere Client): download the Linux
  file `VMware-Remote-Console-<version>.<build>.x86_64.bundle` from the Broadcom support portal (12.x for everyone with
  an account; 13.x with a vSphere Foundation or VMware Cloud Foundation entitlement), compare its SHA-256 with the one
  the portal shows (`sha256sum FILE`), then **Install from file…**. The installer runs as administrator from a
  private copy of the file, with the licence accepted (`--console --required --eulas-agreed`). A file other users can
  change (for example one left in `/tmp`) is refused: keep it in your own folder. Arch has no `/etc/init.d`, which the
  installer requires: an empty one is created first.

The vSphere Client itself needs nothing: it works in the browser, and its *Web Console* too.

## Not verified yet

Single sign-on with the Kerberos ticket of the session (Horizon may ask for the domain password), Horizon and VMRC on
Hyprland (through XWayland), the `vmrc://` links of the vSphere Client.
