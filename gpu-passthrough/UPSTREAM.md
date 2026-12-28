# GPU passthrough scripts — upstream

Source: omacom/omarchy pull request #3454 ("GPU passthrough") by Sławomir Andreasik,
https://github.com/omacom/omarchy/pull/3454, commit 30257e2 (head of the pull request when imported).
License: MIT (the license of the Omarchy repository, Copyright (c) David Heinemeier Hansson);
see THIRD_PARTY_NOTICES.md.

Imported files (bin/ in the pull request): omarchy-gpu-passthrough, omarchy-gpu-passthrough-bind,
omarchy-gpu-passthrough-info, omarchy-gpu-passthrough-setup, omarchy-gpu-passthrough-utils,
omarchy-looking-glass-install, omarchy-looking-glass-launch.

Not imported: bin/omarchy-windows-vm (Omarchy ships its own /usr/bin/omarchy-windows-vm; Omarchy Enterprise
runs the Windows VM with omarchy-enterprise-windows).

Installed in /usr/lib/omarchy-enterprise/gpu-passthrough/ and run only through `omarchy-enterprise gpu`.
The changes made for Omarchy Enterprise are listed in CHANGES.md.
