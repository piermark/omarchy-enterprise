# Phase 19 engineering plan

The release target is native mstsc over TCP 3389 with peer-verified TLS, NLA and isolated Hyprland sessions. The existing one-shot TCP 13389 laboratory remains the live reference. Qualification uses synthetic identities and preserves the Phase 18 boundaries and regression suite.

| Milestone | Work and acceptance |
| --- | --- |
| 19A | Compare both exact IronRDP revisions, record the pin decision and verify a separately supplied laboratory certificate against explicit trust in memory. Migration requires locked builds and synthetic authentication/provenance checks. |
| 19B | Consolidate nondeploying validation, dated private evidence, resumability and a gated reference build and supervised trial. |
| 19C | Extend the existing single-writer synthetic broker with bounded lifecycle and resource policy. Require independently enforced resources and authenticated attachment for any future live backend. |
| 19D | Record frame/storage budgets and use the existing sustained benchmark on an authorized reference host. Preserve graphics isolation and limits. |
| 19E | Separate authentication evidence from policy, qualify claim handling synthetically and document the PAM/SSSD provider gap. |
| 19F | Review pinned channel APIs. Exercise session-owned policy fixtures with channels defaulting to disabled. |
| 19G | Provide a nondeploying service and firewall plan with explicit readiness and conflict checks. |
| 19H | Extend the existing Control Center and optional guided installer review. Qualify offline model and dry-run behavior. |
| 19I | Verify source and export parity, document rollback and complete the acceptance matrix. |

The machine-readable checkpoint records each milestone in order. Runtime evidence resides in an owned private directory outside the checkout. The reference build must succeed before a fresh supervised trial. Production activation and real directory integration require separate approval and acceptance.
