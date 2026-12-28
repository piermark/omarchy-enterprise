# Full GPU passthrough (experimental)

GPU passthrough based on the work of Sławomir Andreasik (omacom/omarchy#3454), suggested by Dave (@emmybearretro) in #3

The scripts of [omacom/omarchy#3454](https://github.com/omacom/omarchy/pull/3454) (MIT, commit `30257e2`) give a
**second** graphics card to the Windows VM: Windows then draws with a real GPU (CAD, graphics viewers, hardware video)
and, with Looking Glass, its desktop is shown on Omarchy with very little latency. Omarchy Enterprise ships them in
`/usr/lib/omarchy-enterprise/gpu-passthrough/`, with the changes listed in
`/usr/share/doc/omarchy-enterprise/gpu-passthrough/CHANGES.md`, behind one command: `omarchy-enterprise gpu`.

> **Normal Windows apps do not need any of this.** Word, Excel, Edge, management consoles and almost every office
> program stay on RemoteApp (see the [Windows VM guide](windows-vm.md)). Passthrough and Looking Glass are only for the
> full Windows desktop on a dedicated GPU.

## Experimental

- **Off by default.** Nothing is changed until you run `omarchy-enterprise gpu setup --experimental` and type `YES`.
- **Risk: black screen at the first restart** if Omarchy starts on the GPU given to Windows. Set the firmware
  (BIOS/UEFI) *Primary display* to the integrated GPU (IGD) and connect the monitors to the motherboard before
  starting, and read the recovery steps below **before** the setup.
- **A single GPU is not possible**: Omarchy needs it for its own screen. The command says so and changes nothing.
- Tested by the upstream author on NVIDIA and AMD dedicated GPUs with Omarchy 3.1-3.2. Omarchy Enterprise adapted
  it to Omarchy 4.x (see below) and checked it with simulated files; it has not been tried on a real PC with two
  GPUs yet.

## Check first (read-only)

```sh
omarchy-enterprise gpu diagnose
```

It changes nothing (no root needed). It shows the CPU virtualization, IOMMU and its kernel parameters, the
bootloader, every GPU with its driver, monitors, the programs that have it open and its IOMMU group, and a verdict:
*not possible* (single GPU, virtualization off in the firmware, IOMMU turned off on purpose with `iommu=off`, every
GPU in use), *possible after setup* or *possible*. Also in Control Center → Windows VM → *Full GPU passthrough
(experimental)* → *Check*.

## Setup

```sh
omarchy-enterprise gpu setup --experimental
```

Run it as your own user (not with `sudo`). It shows the diagnosis and the risks, asks for `YES`, then:

1. **Backup**: `sudo` asks for your password once and saves an exact copy (content, permissions, owner) of every
   file the setup can change: kernel command line, initramfs configuration, `/etc/modprobe.d`, udev rules,
   `/etc/environment`, your `~/.config/uwsm/env*`, and your groups.
2. **The upstream wizard** asks before each change; the changes to the bootloader, the kernel parameters and the
   initramfs are made only after you confirm them.
3. If the wizard stops or fails, every file is put back from the backup.
4. **Restart.** Then `omarchy-enterprise gpu info verify`.

**On Omarchy 4.x** (boot managed by Omarchy, Limine or systemd-boot) the setup follows Omarchy's own way and
leaves Omarchy's files alone: the kernel parameters (`intel_iommu=on` or `amd_iommu=on`, `iommu=pt`) go into their
own group with `omarchy-boot-cmdline set gpu-passthrough …`, the VFIO modules into
`/etc/mkinitcpio.conf.d/zz-omarchy-gpu-passthrough.conf` (which also keeps Omarchy's NVIDIA modules out of the
initramfs when the GPU for Windows is an NVIDIA card), and the boot images are rebuilt with `omarchy-boot-rebuild`
(Secure Boot signatures included). `iommu=off` on the kernel command line stops the setup. On GRUB the original
behaviour of #3454 is kept.

What is different from #3454: no `sudoers` rule with `NOPASSWD` (every privileged step asks for the password), no
automatic AUR installs, no programs killed to free the GPU (it stops and names them), the monitor check always runs,
and the scripts are not in `PATH`. `omarchy-windows-vm` is not included: Omarchy ships its own, and Omarchy Enterprise
uses its own Windows VM.

## Using the GPU

| Command | |
|---|---|
| `omarchy-enterprise gpu status` | setup done or not, current mode |
| `omarchy-enterprise gpu mode vm` | GPU to the Windows VM (`vfio-pci`) |
| `omarchy-enterprise gpu mode host` | GPU back to Omarchy (`nvidia` / `amdgpu`) |
| `omarchy-enterprise gpu mode none` | no driver (power saving) |
| `omarchy-enterprise gpu persistent on\|off` | GPUs with the AMD reset bug: on `vfio-pci` from boot |
| `omarchy-enterprise gpu info status\|verify\|detect\|report\|diagnose` | reports of #3454 |

Before the GPU leaves Omarchy (`vm`, `none`) it is checked that **no program has it open** and that **it drives no
monitor**; otherwise it stops and explains which program or monitor. The boot display and the only GPU never
leave the host. The same buttons are in the Control Center (*GPU to the VM*, *GPU to the host*, *No driver*): each
asks for confirmation and opens a terminal, where `sudo` asks for the password.

### With Remote Desktop (`omarchy-enterprise-rdp`)

Separate remote sessions (multisession mode) draw on the render node of the boot display's GPU, never on a GPU
bound to `vfio-pci` (`omarchy-enterprise-rdp` 1.3.0 or later; 1.2.3 always used `/dev/dri/renderD128`). Check it with:

```bash
/usr/lib/oe-rdp/oe-rdp-render-node    # the render node remote sessions use
```

Keep the monitor on the GPU that stays with Omarchy (boot display). `gpu mode vm` refuses while any program,
a remote session included, uses the GPU for Windows. Connections to the workstation session (the user at the PC) are not affected. The GPU
variables the setup writes to `~/.config/uwsm/env*` are also read by remote sessions; this has not been tried on a
PC with two GPUs.

## Use the GPU in the Windows VM (one button)

After the setup and the restart, **Control Center → Windows VM → Use the GPU in the VM** (or
`omarchy-enterprise gpu use-in-vm` in a terminal) does everything in one terminal; sudo asks for the password:

1. checks that the setup is done and installs Looking Glass if it is missing (it lists the packages and asks first);
2. shuts the Windows VM down (save your work first), gives the GPU to the VM (`gpu mode vm`, with its checks: no
   monitor, no program on the GPU) and adds `/etc/omarchy-enterprise/windows-gpu-compose.yml` to the VM's own
   docker compose files: the GPU and its audio function, the Looking Glass shared memory and SPICE (keyboard, mouse,
   sound, clipboard). The container is made again with it; **the Windows disk is not touched**: the change is refused
   if the compose files would give the container any other folder than it has now. The automatic suspension of the
   VM is turned off (it does not work with a passed-through GPU) and its previous value is kept;
3. starts Windows and Looking Glass. **Windows (GPU)** is added to the menu: it opens the same steps (the VM and
   Looking Glass) next time.

The first time, in Windows: install the driver of the graphics card (NVIDIA or AMD) and the Looking Glass host
program, and connect a monitor or a dummy plug (HDMI/DisplayPort) to the card: Looking Glass shows what that output
shows. Games and 3D programs run on the full Windows desktop in Looking Glass. Windows apps from the menu keep working
(RemoteApp) and draw on the GPU, also Edge and Chrome (their hardware acceleration is no longer turned off); their
picture still travels over Remote Desktop, so games are better in Looking Glass. Games with anti-cheat often refuse
to run in a virtual machine.

**Give the GPU back to Omarchy…** (`omarchy-enterprise gpu stop-using-in-vm`) undoes it: the VM is made again from its
own compose files (same disk), the suspension is set as before, the GPU goes back to the host and the menu entry is
removed. The button needs a Windows VM made by docker compose (the VM of Omarchy and of Omarchy Enterprise are); for
another container it explains why and changes nothing. Not yet tried on a real PC with two GPUs.

**After a restart** the GPU is back with Omarchy (`gpu mode vm` lasts until the restart; `omarchy-enterprise gpu
persistent on` keeps it on vfio-pci from boot). **Windows (GPU)** in the menu, or the button, gives it to the VM again
(password) before starting Windows; a Windows app opened meanwhile says so instead of failing. While the GPU is in the
VM the automatic suspension stays off, and **Undo the setup** takes the GPU out of the VM first.

## Looking Glass (optional)

Looking Glass shows the Windows desktop of the passed-through GPU in an Omarchy window. It needs a monitor or a
dummy plug on that GPU.

```sh
omarchy-enterprise gpu looking-glass install   # lists what it installs and asks before installing
omarchy-enterprise gpu looking-glass launch
```

It installs the kernel headers (official repository) and `looking-glass` + `looking-glass-module-dkms` from the
AUR, **only after showing the list and asking**; the AUR helper runs in front of you, never with `--noconfirm`.
The Windows VM container needs the IVSHMEM device for Looking Glass (in its `ARGUMENTS`: `-device
ivshmem-plain,id=shmem0,memdev=looking-glass -object
memory-backend-file,id=looking-glass,mem-path=/dev/kvmfr0,size=<MB>M,share=yes` and the device `/dev/kvmfr0`).
The launcher uses the container and compose file of `/etc/omarchy-enterprise/windows-vm.conf`.

## Undo

```sh
omarchy-enterprise gpu setup --uninstall
```

It runs the upstream uninstall, then puts back **every** file saved before the setup (content, permissions,
owner), removes the backup copies made in the meantime, removes you from the groups added (`kvm`, `video`) and
rebuilds the initramfs and the boot entries only if a boot file had changed. Restart afterwards. Also from the
Control Center (*Undo the setup…*).

## Recovery from a black screen

1. Press **Ctrl+Alt+F2** and log in with your user.
2. Run `omarchy-enterprise gpu setup --uninstall` (or `omarchy-enterprise gpu setup --experimental` to configure
   again).
3. `sudo reboot`.

By hand, as an administrator: `sudo omarchy-boot-cmdline unset gpu-passthrough`,
`sudo rm /etc/mkinitcpio.conf.d/zz-omarchy-gpu-passthrough.conf`, `sudo omarchy-boot-rebuild`, then restart.

If the PC does not get as far as a text login: in the boot menu (Limine: press `E` on the entry; systemd-boot: `e`; GRUB: `e`) remove
`intel_iommu=on`, `amd_iommu=on`, `iommu=pt` and `vfio-pci.ids=…` from the kernel line, start, then do steps 1–3.
Prevention: *Primary display = IGD* in the firmware and monitors on the motherboard.

## Credits and license

- Scripts by Sławomir Andreasik (GitHub `slawomir-andreasik`), from omacom/omarchy pull request #3454, MIT License,
  Copyright (c) David Heinemeier Hansson and the Omarchy contributors; the copyright notice is kept in every file.
  The pull request was closed upstream without being merged; Omarchy Enterprise takes its last commit
  (`30257e2`) under the MIT License of the Omarchy repository. See [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md).
- Suggested by Dave (@emmybearretro) in issue #3.
