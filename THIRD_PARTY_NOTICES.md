# Licensing and third-party notices

Omarchy Enterprise is distributed under the [MIT License](LICENSE).
Copyright (c) 2026 Marco Porro. Original source files carry the
`SPDX-License-Identifier: MIT` tag.

## Reference-host command imports

The 13 commands in [reference-import](reference-import) were originally
developed as reference-host command imports. They are distributed under the
MIT License by the project owner, Marco Porro, together with their packaged
adaptations in the [Arch packaging adapter](packaging/build-reference.py).

## hypr-rdp

[rdp_graphics.py](oe/rdp_graphics.py) adapts presentation geometry and pointer
mapping from [hypr-rdp v0.1.9](https://github.com/munenick/hypr-rdp/blob/952870d42bd33d8da4b4a0497a36f18bb1e06f6b/src/display/geometry.rs).

MIT License

Copyright (c) 2026 munenick

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

## GPU passthrough scripts (omacom/omarchy#3454)

The scripts in [gpu-passthrough](gpu-passthrough), installed in `/usr/lib/omarchy-enterprise/gpu-passthrough/`,
are taken from [omacom/omarchy pull request #3454](https://github.com/omacom/omarchy/pull/3454) by Sławomir
Andreasik (GitHub `slawomir-andreasik`), commit `30257e2162dc97f07183194e354569b39b45a1b0`, and adapted for Omarchy
Enterprise ([UPSTREAM.md](gpu-passthrough/UPSTREAM.md), [CHANGES.md](gpu-passthrough/CHANGES.md)). The pull request
was submitted to the Omarchy repository, which is distributed under the MIT License below; it was closed without
being merged. Each file keeps its copyright notice. GPU passthrough based on the work of Sławomir Andreasik
(omacom/omarchy#3454), suggested by Dave (@emmybearretro) in #3.

MIT License

Copyright (c) David Heinemeier Hansson
Copyright (c) Sławomir Andreasik and the Omarchy contributors (pull request #3454)

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

## Separately supplied components

The optional Enterprise lab engine uses hypr-rdp, IronRDP (MIT or Apache-2.0)
and the Cisco OpenH264 codec (BSD-2-Clause). The native package carries the
upstream license texts for these components. The
[pinned dependency inventory](docs/development/rdp-enterprise/RDP_DEPENDENCY_INVENTORY.json)
records Cargo license declarations and lock entries, including dependencies for
other targets and tests.

The login screen for Omarchy 4.6 (`greeter/`) is derived from Omarchy's
`default/splash/greeter`, `greeter.lua` and `ui/greeter.qml` (MIT License,
copyright the Omarchy authors) and loads Omarchy's own screen components from
`/usr/share/omarchy/default/splash/ui` at run time; they are not copied.

Omarchy, GTK, Libadwaita, PyGObject, Samba, SSSD, Kerberos, CUPS, GVFS,
Docker, FreeRDP, OpenSSL, OpenH264 and FFmpeg carry their own licenses. CI fetches the GitHub checkout
action separately. Dockur images and Windows installation media are supplied
separately under their respective terms. Omarchy Enterprise is not affiliated
with or endorsed by Omarchy.
