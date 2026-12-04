# Phase 32 Control Center and Arch packaging

Remote Desktop in Enterprise Control Center includes a review editor with workstation and multiuser settings, a standalone or AD plan, the network listener plan, display policy, capabilities, channel policy, session limits and TLS identity. It saves a private `rdp-review.json` in the existing user state directory. Enabled requests stay in the review policy. The service and routing gates remain closed. The status view distinguishes unavailable session enumeration, resource observations and redirection from saved settings. English and Italian are available.

## Install on an isolated Arch system

Build the Enterprise package from `packaging/PKGBUILD` using `makepkg`. The application package is architecture-independent. Build the optional x86-64 native engine separately from `packaging/hypr-rdp/PKGBUILD`. The engine recipe pins the upstream commit, verifies the restored Cargo files, and applies the checksummed local patches. It uses Cargo's frozen release build. Use Rust 1.94.1 for the recorded reference toolchain and the normal Arch build prerequisites. Arch declares basic library dependencies, and VA-API drivers are optional for supported Intel and AMD systems. The engine includes the OpenH264 codec. Review machine capabilities with the Remote Desktop diagnostics and verify hardware acceleration separately with an operator.

An administrator can install reviewed artifacts with `pacman -U` on the isolated test system. The Enterprise review CLI and examples work without the engine. Service templates live under `/usr/share/omarchy-enterprise/examples` and have no installation target. The separate engine installs its own executable name and leaves a stock or rollback binary in place. The lab example requires an explicit certificate, key and fresh lab password file. The production example always exits without starting a service.

Use the workstation, AD and multiuser example JSON documents as review inputs. TLS material can be generated, renewed or imported separately with the existing certificate tool. Its atomic private bundle and fingerprint support a personal lab CA or approved enterprise PKI. Verify the served identity from mstsc against approved trust. [Operator acceptance](RDP_OPERATOR_ACCEPTANCE.md)

## Upgrade and uninstall

Back up the review policy and any approved TLS material in their protected locations. Stop an isolated lab instance before upgrading it. Compare the package manifest and rerun offline policy review before the lab test. To revert use the prior package or the immutable binary in a separate lab slot. To remove the lab build, stop the test instance and remove the two reviewed packages with the standard package manager. Review user-owned lab files for removal separately. The package does not enroll AD or alter Windows VM storage, integration or manual-start policy. [Rollback](RDP_ROLLBACK.md) · [Dependency and license inventory](RDP_DEPENDENCY_INVENTORY.json)
