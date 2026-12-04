# Phase 19 production deployment design

The current binary is a one-client laboratory worker. The production gateway, OS account broker and administrative interface remain design work. The proposed unit is `omarchy-enterprise-rdp.service`. TCP 3389 is the production default. TCP 13389 belongs to the one-shot lab.

The [service template](../../experiments/native-rdp/deployment/omarchy-enterprise-rdp.service) has no install target and requires an administrator approval marker and a reviewed executable. The future gateway account needs TCP and a private authorization socket. It has no GPU or home access. A separate bounded per-user worker must create its Wayland socket, render sandbox and state directory after authenticated ownership and resource checks. Validate all policy before accepting admissions, and keep service logs to bounded status events. The template assumes a future config validator and gateway; its two executable paths remain operational blockers.

Use the existing `remote-desktop --deployment-plan` command for configuration review. `--check-port` optionally reads TCP listening status and returns AVAILABLE, CONFLICT or BLOCKED without binding or printing existing socket owners. Confirm the port and review the plan immediately before future activation. The [example policy](../../experiments/native-rdp/deployment/rdp.example.json) uses documentation-only names and networks, and keeps channels disabled. Validate it through an owned, non-group-writable path.

Apply the same scoped source/destination, TCP port and address family to the host's existing firewall model after separate authorization. For UFW the plan corresponds to one restricted inbound rule per source, for the explicit destination. For Firewalld select the existing ingress zone and use equivalent source-and-destination rich rules in that zone. For a managed nftables policy hand the structured tuple to the existing owner and review precedence and rollback with that owner. Preserve every unrelated rule and existing SSH, Docker and VM access. The plan makes no firewall changes.

Future administrator actions use the installed trusted helper and verified service identity. Protocol clients have no management access. Read-only status can observe systemd unit state. Listing and termination require distinct authorization against the broker, with actor and decision audited. Start/restart must revalidate certificate, policy, listener and resource prerequisites. Stop/restart withdraw admissions before handling active leases. The gateway must verify that workers, sockets, credentials and transient state are removed or securely retained under an explicit retention policy.

Package the gateway and unit only after runtime approval, license review and isolated upgrade/removal tests. The package plan places the root-owned immutable gateway under `/usr/lib/omarchy-enterprise/rdp/`, its unit under `/usr/lib/systemd/system/`, operator configuration under `/etc/omarchy-enterprise/rdp/` and ephemeral gateway state under `/run/omarchy-enterprise-rdp/`. Keep PKI material outside package payloads and preserve operator-owned policy. On rollback stop admissions, account for every session, restore the prior approved package/config and verify its signatures and readiness. Revert only firewall rules and service files recorded by the failed deployment. Keep installed packages and the public export on their current manifest until the production artifacts meet release gates.

[systemd resource controls](https://www.freedesktop.org/software/systemd/man/latest/systemd.resource-control.html)

A future worker should use a per-session cgroup with memory and process
limits and CPU accounting. Choose a bounded disk allocation with a supported
filesystem quota. The current broker's deadline and sample checks validate
decisions in fixtures. Enforcement must happen in the worker's OS boundary,
including cleanup after a failed start. This is separate from the gateway's
systemd accounting.
