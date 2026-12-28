# What is tested and what is not yet verified

**Tested on Omarchy 4.6.1** (Hyprland 0.57, aquamarine 0.16) on a workstation joined to an Active Directory domain, with
Windows Remote Desktop Connection (`mstsc`) as the client. Omarchy 4.5 remains supported.

## Not yet verified live

- Joining a new PC to the domain with *Configure this PC* (the wizard was run on a PC already joined).
- LAPS password rotation (the domain's LAPS policy is read).
- A Group Policy object with the Omarchy templates applied to a PC.
- Write operations of the Active Directory tools (reading was verified).
- PowerShell on a server, sudo inside a remote desktop and reconnection after a network change.
- Remote Desktop idle timeout, connection take-over, disconnected timeout and TCP keepalive.
- LDAP, CardDAV and CalDAV against real servers.
- Refusal of users outside the allowed groups, or disabled users.
- 1.3.0: Windows on demand (start, resume, pause and clean shutdown) on a real Windows VM, and the check before
  installing on a real installation.
- 1.3.0: GPU passthrough on a real PC with two GPUs (setup, modes, Looking Glass and undo). The reference
  workstation has one GPU: only the read-only check was run there.

## Still pending acceptance

- A full installation on a clean Omarchy 4.6 workstation, including the desktop launch and the login
  after a system upgrade.
- Live Kerberos SMB access through GVFS and login-time bookmark synchronization.
- CUPS queue creation, endpoint updates and undo.
- Windows guest loopback connection and network isolation.
- The proxy observed live behind a real proxy (browsers, `sudo pacman`, the Active Directory tools).
- A refused SSH connection and Kerberos (GSSAPI) sign-in observed live.
- A live rebuild of the Remote Desktop session library after an aquamarine upgrade.

An independent security review is recommended before wide production use. The availability matrix in the
previous chapter gives the scope already tested for every workflow.

## License and credits

Omarchy Enterprise is licensed under the MIT License. Copyright (c) 2026 Marco Porro. Separately supplied
components keep their own licenses; the Remote Desktop package contains hypr-rdp (MIT), the IronRDP and
sspi forks (MIT option of MIT/Apache-2.0) and a patched aquamarine (BSD-3-Clause). Omarchy Enterprise is an
unofficial, independent project and is not affiliated with or endorsed by Omarchy.

GPU passthrough based on the work of Sławomir Andreasik (omacom/omarchy#3454), suggested by Dave (@emmybearretro) in
#3; the scripts keep their MIT license and copyright (see THIRD_PARTY_NOTICES.md). Windows on demand was suggested by
@jdeal1725-sys in #4.

Development and release preparation used AI assistance from ChatGPT, Codex and Claude (Anthropic).

Report a bug or an idea by opening an issue on GitHub:
[github.com/piermark/omarchy-enterprise](https://github.com/piermark/omarchy-enterprise). Use the private
vulnerability reporting described in the security policy for security problems.
