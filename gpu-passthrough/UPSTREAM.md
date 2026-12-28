# GPU passthrough scripts — upstream

Source: omacom/omarchy pull request #3454 ("GPU passthrough") by Sławomir Andreasik,
https://github.com/omacom/omarchy/pull/3454, commit 30257e2 (head of the pull request when imported).
License: MIT (the license of the Omarchy repository, Copyright (c) David Heinemeier Hansson);
see THIRD_PARTY_NOTICES.md.

Imported files (bin/ in the pull request): omarchy-gpu-passthrough, omarchy-gpu-passthrough-bind,
omarchy-gpu-passthrough-info, omarchy-gpu-passthrough-setup, omarchy-gpu-passthrough-utils,
omarchy-looking-glass-install, omarchy-looking-glass-launch.

The pull request was closed upstream on 20 February 2026 without being merged (the maintainer suggested a
separate AUR package); 30257e2 is its last commit. It was written and tested for Omarchy 3.1-3.2: the changes for
Omarchy 4.x are in CHANGES.md.

Issue #3 of Omarchy Enterprise (suggested by Dave) attached omarchy-gpu-backup.tar.gz: its six files
omarchy-gpu-passthrough, -bind, -info, -setup, -utils and omarchy-looking-glass-install are byte for byte the
files of 30257e2; omarchy-looking-glass-launch differs in one line (SPICE socket mode 666 instead of 660: the
660 of the pull request is kept). Its other scripts (omarchy-vms, omarchy-windows-vm-lg, windows-gpu,
windows-gpu-stop, a modified omarchy-windows-vm) are not part of the pull request and were not imported.

Not imported: bin/omarchy-windows-vm (Omarchy ships its own /usr/bin/omarchy-windows-vm; Omarchy Enterprise
runs the Windows VM with omarchy-enterprise-windows).

Installed in /usr/lib/omarchy-enterprise/gpu-passthrough/ and run only through `omarchy-enterprise gpu`.
The changes made for Omarchy Enterprise are listed in CHANGES.md.
