# Phase 18A upstream RDP review

Public repository metadata and documentation were inspected on 2026-11-30. Revisions below identify the referenced tag or inspected source. The IronRDP viewer and Devolutions.Sspi tags refer to specific products in their repositories. Default-branch documentation can describe capabilities beyond a release.

| Repository | Release or source marker | Commit | License |
| --- | --- | --- | --- |
| [hypr-rdp](https://github.com/MuNeNiCK/hypr-rdp) | v0.1.9 | `952870d42bd33d8da4b4a0497a36f18bb1e06f6b` | MIT |
| [IronRDP](https://github.com/Devolutions/IronRDP) | hypr-rdp v0.1.9 dependency pin | `bc64e60220bf0479e91fa24e3d4e1e9521d84182` | MIT OR Apache-2.0 |
| [IronRDP viewer](https://github.com/Devolutions/IronRDP/releases/tag/ironrdp-viewer-v0.1.0) | ironrdp-viewer-v0.1.0 | `11a0810cfbbabd8b8023875a05e3041216d4b01b` | MIT OR Apache-2.0 repository |
| [sspi-rs](https://github.com/Devolutions/sspi-rs) | v2026.10.01.0 (.NET release) | `b21f4581a880cfb5eb096d95c64d0dcea5229158` | MIT OR Apache-2.0 |
| [Waydesk](https://github.com/zhoorta/waydesk) | Cargo version 0.6.0 at reviewed HEAD, release tag unverified | `c7771778b99ffada47106d9cd07c057c3d4e9183` | AGPL-3.0-or-later per Cargo |
| [Hyprland](https://github.com/hyprwm/Hyprland) | v0.57.2 | `11cbc6c577b84ffb1edf4df3fc5b6128c3ae6947` | BSD-3-Clause |
| [Aquamarine](https://github.com/hyprwm/aquamarine) | v0.16.0 | `b77d67648336223a6c8fb88844ae316e7b72b574` | BSD-3-Clause |
| [Samba](https://github.com/samba-team/samba) | samba-4.25.1 | `02e8e3f93f4af787bcb3389cbff9e22e74567eb2` | GPL-3.0-or-later project, component terms vary |
| [WayShare](https://github.com/wesleygrimes/wayshare) | v0.4.0 | `257791a461fb1d30ab000a5ff6e5a64134216116` | Apache-2.0 |

hypr-rdp is the most direct candidate for compositor capture and input. It runs under the compositor owner and can select a real output or create a virtual output in that compositor. A virtual output shares the existing Unix identity, compositor, runtime directory, and home. Creating a separate session requires an authenticated broker plus an independent compositor and runtime lifecycle. The documented PAM mode authenticates the desktop user over TLS without NLA. Treat the configured-credentials NTLM route as a different security mode with different prerequisites. [Pinned hypr-rdp README](https://github.com/MuNeNiCK/hypr-rdp/blob/952870d42bd33d8da4b4a0497a36f18bb1e06f6b/README.md) · [Pinned dependency manifest](https://github.com/MuNeNiCK/hypr-rdp/blob/952870d42bd33d8da4b4a0497a36f18bb1e06f6b/Cargo.toml)

WayShare is an existing-session sharing alternative with Apple Screen Sharing and RDP. Its documentation describes one sharing credential, monitor selection, a certificate trust step, H.264 and Planar, and client-specific behavior. Its setup can start services and offer firewall changes. Scope evaluation to its pinned documentation and client matrix. Waydesk is the stronger comparison for per-account session orchestration. Its AGPL terms matter independently of IronRDP's license. [WayShare source](https://github.com/wesleygrimes/wayshare/tree/257791a461fb1d30ab000a5ff6e5a64134216116) · [Waydesk source](https://github.com/zhoorta/waydesk/tree/c7771778b99ffada47106d9cd07c057c3d4e9183)

Contribute capture, damage, display resizing, channels and client compatibility tests through hypr-rdp and IronRDP. Keep CredSSP provider interfaces and protocol conformance upstream in IronRDP/sspi-rs. Bring allocator or headless backend bugs to Hyprland/Aquamarine. Omarchy Enterprise should own orchestration policy and approval UX after qualification. Require versioned, redirection-aware mstsc interoperability tests, explicit channel policies, and complete dependency license review before distributing any integration.

The workspace shell could not resolve GitHub. Public browsing and the GitHub connector supplied the evidence above without cloning upstream repositories. For repeatable offline review, supply the listed revisions, license files, Cargo.lock files, enabled feature sets, and client test matrices. No binaries were fetched or run.
