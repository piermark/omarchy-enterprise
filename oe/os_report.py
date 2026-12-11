# SPDX-License-Identifier: MIT
"""The PC tells Active Directory what it runs, as Windows PCs do: operatingSystem "Omarchy Enterprise" and
operatingSystemVersion "<console version> (Omarchy <version>)" on its own computer object, so the fleet
dashboard and ADUC show it. Written at each Group Policy refresh only when different and only if the
computer may write those attributes (machine account; otherwise nothing happens).
"""
from __future__ import annotations

OS_NAME = "Omarchy Enterprise"


def versions(host):
    out = {}
    result = host.run("pacman", "-Q", "omarchy-enterprise", "omarchy")
    for line in (result.stdout or "").splitlines():
        parts = line.split()
        if len(parts) == 2:
            out[parts[0]] = parts[1]
    return out


def version_text(host):
    found = versions(host)
    text = found.get("omarchy-enterprise", "unknown")
    if found.get("omarchy"):
        text += f" (Omarchy {found['omarchy'].split('-')[0]})"
    return text[:64]


def publish(host, directory):
    """Returns a line for gpupdate."""
    wanted = {"operatingSystem": OS_NAME, "operatingSystemVersion": version_text(host)}
    if all(directory.os.get(k) == v for k, v in wanted.items()):
        return f"Inventory: {OS_NAME} {wanted['operatingSystemVersion']} (unchanged)"
    if not directory.can_write(*wanted):
        return "Inventory: this computer may not update its operating system attributes in Active Directory (skipped)"
    directory.set_attributes(wanted)
    directory.os.update(wanted)
    return f"Inventory: {OS_NAME} {wanted['operatingSystemVersion']} published to Active Directory"
