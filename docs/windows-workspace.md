# Optional Windows workspace

Use the Windows workspace form to review a digest-pinned guest image,
edition, disk capacity and dedicated storage. A live evaluation requires
properly licensed media and separately approved runtime and network settings.
Check KVM, TUN and filesystem support before approving a plan.

Manual startup is the default and networking is disabled by default. Keep
guest disk backups separate from workstation snapshots. Consider Btrfs for
dedicated guest storage and review the I/O settings during qualification.
Windows guests with Dockur, Docker and QEMU, dedicated storage and manual startup
were exercised on the reference workstation. The loopback connection path and
guest network isolation still need acceptance.
Inbound Remote Desktop to the Omarchy workstation is provided by the
optional `omarchy-enterprise-rdp` package ([Remote Desktop](remote-desktop.md)).
See [Windows workspace administration](administration.md#windows-workspace).

## Inbound connections to Omarchy

The optional `omarchy-enterprise-rdp` service accepts standard Microsoft
Remote Desktop Connection (`mstsc`) with TLS, NLA and Kerberos, in workstation
or multisession mode, on port 3389. It has been tested live on the reference
workstation; an independent security review is still recommended. See
[Remote Desktop](remote-desktop.md).
