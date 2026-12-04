# Release blockers and security limits

| Gate | State | Evidence needed |
| --- | --- | --- |
| AD NLA provider | BLOCKED | Supported accepted-connection callback carrying verified Kerberos principal, account SID and TLS binding, with pre-attachment rejection and authorized routing. |
| AD directory authority | BLOCKED | Current enabled/disabled and SID-to-UID decision from an authoritative service. Verify group membership against the configured realm and reject an unavailable directory. |
| Authenticated standalone owner | BLOCKED | Production owner mapping and routing after NLA. The configured NTLMv2 lab account is limited to the isolated lab. |
| Workstation console and physical-seat startup | BLOCKED | Supported selective protection with independent physical display and input checks, authorized local recovery and startup. Screen blanking provides no security proof. |
| Multiuser supervisor and isolation | BLOCKED | Supported per-user OS session supervision, quota enforcement and observed isolation across two concurrently connected users. |
| Current native engine distribution | BLOCKED | Repeatable builds from reviewed source pins, sanitized compiler paths and a package license and contents audit for that exact build. |
| Client and OS lifecycle | OPERATOR_REQUIRED | Unmodified mstsc with the exact engine, certificate trust, positive and negative admission and clean package installation, upgrade, removal and rollback in an isolated environment. |

TLS and NLA are mandatory. NTLMv1 is excluded. Production listener, workstation attachment and multiuser activation remain blocked. Review settings and package discovery are independent of activation. The release includes no qualified production channel enforcement or live session administrator. Standard port 3389 is a policy default. The operator owns explicit source-restricted firewall approval for isolated live acceptance. [Acceptance matrix](ACCEPTANCE_MATRIX.json)
