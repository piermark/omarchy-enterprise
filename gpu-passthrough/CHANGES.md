# Changes made for Omarchy Enterprise

The scripts in this folder come from omacom/omarchy#3454 by Sławomir Andreasik (see UPSTREAM.md). The first commit
that adds them keeps them exactly as published; the changes below are in the next commit, so that
`git diff` between the two shows each of them.

Rules of Omarchy Enterprise that the changes follow: no sudoers NOPASSWD rule, nothing installed without showing it
and asking, programs using the GPU never closed or killed, every change reversible, nothing done on a PC with one GPU.

All files
- Copyright and license header (MIT, Sławomir Andreasik and the Omarchy contributors, link to #3454).
- The commands shown to the user are `omarchy-enterprise gpu …` (`omarchy-gpu-passthrough …` is not in PATH: the
  scripts are in /usr/lib/omarchy-enterprise/gpu-passthrough). The scripts still call each other by file name.

omarchy-gpu-passthrough-setup
- `configure_sudoers_gpu_passthrough` is not called: no /etc/sudoers.d/omarchy-gpu-passthrough (30 NOPASSWD lines).
- `configure_pci_binding_permissions` is not called: no udev rule that lets the kvm group bind and unbind PCI
  devices without a password (it is the same as a NOPASSWD rule).
- Texts about `omarchy-windows-vm` point to the Windows VM of Omarchy Enterprise.
- The uninstall functions are unchanged (they also remove what an earlier upstream setup may have installed).

omarchy-gpu-passthrough-bind
- The monitor check (`check_display_safety`) always runs; upstream ran it only with WAYLAND_DISPLAY or
  XDG_SESSION_TYPE set, which sudo removes.
- Programs that use the GPU are never closed: no `fuser -k -HUP` on idle NVIDIA handles, no "Kill all GPU
  processes" with `pkill -9`. The mode change stops and lists the programs.
- `sudo -n` is unchanged: `omarchy-enterprise gpu mode` runs this script as root after asking for the password.

omarchy-gpu-passthrough-utils
- Optional diagnostic tools (nvtop, intel-gpu-tools, …) are suggested, no longer installed with
  `pacman --noconfirm` (that also ran from `info`).

omarchy-looking-glass-install
- `create_sudoers_config` is not called (no /etc/sudoers.d/omarchy-looking-glass).
- The packages are listed first (kernel headers from the official repository; looking-glass and
  looking-glass-module-dkms from the AUR) and installed only after "Install them?"; yay runs in the foreground
  without --noconfirm, so it shows its own questions and the PKGBUILD review.
- `sudo -n` → `sudo` (asks for the password).
- The desktop launcher runs `omarchy-enterprise gpu looking-glass launch`.

omarchy-looking-glass-launch
- Container and compose file of the Windows VM of Omarchy Enterprise (OE_WINDOWS_CONTAINER, OE_WINDOWS_COMPOSE,
  set by `omarchy-enterprise gpu looking-glass launch` from windows-vm.conf); `sudo -n` → `sudo`.

Not imported: omarchy-windows-vm (Omarchy ships its own /usr/bin/omarchy-windows-vm).

Around the scripts (oe/gpu_passthrough.py)
- `gpu diagnose`: read-only check written in Python (sysfs and /proc only).
- `gpu setup --experimental`: refuses a PC with one GPU before anything else, shows the warning and the recovery
  steps, asks for a typed confirmation, copies every file the scripts may write (system files, the user's uwsm and
  Hyprland files, the kvm and video group memberships), then runs the upstream wizard; if the wizard fails, every
  file is put back.
- `gpu setup --uninstall`: upstream uninstall, then every file back exactly as it was (content, permissions,
  owner, links), the user out of the groups added, the *.backup.* copies left by the scripts removed, the initramfs
  rebuilt if a boot file had changed.
- `gpu mode vm|none`: refused while a monitor is connected to the GPU, programs use it or it is the only GPU.
