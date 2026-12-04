# Omarchy Enterprise community development cycle

The starting worktree commit was `30eb8aec8b78cd8ec4307fb196531e2475c4f8b8`. The public [0.5.0 tag](https://github.com/piermark/omarchy-enterprise/releases/tag/v0.5.0) resolves to `7562c51a1f946e90dc70f72c04d502d94dfd9dd7`. The local baseline verified all 144 manifest entries. Comparing its manifest to the published tag found 15 documentation differences and identical hashes for the remaining entries, including application and packaging sources. The baseline suite passed 163 tests.

| Status item | Evidence and state |
| --- | --- |
| RDP_PROTOCOL_STATUS | RESEARCH_ONLY. Candidate providers, pins, license review and capability gaps documented. |
| CREDSSP_NLA_STATUS | RESEARCH_ONLY. Server primitives exist upstream, enterprise Linux Kerberos acceptance and delegation modes remain unqualified. |
| AD_INTEGRATION_STATUS | RESEARCH_ONLY for RDP. Interface responsibilities and lab requirements documented. |
| HEADLESS_HYPRLAND_STATUS | BLOCKED. Sandbox isolation attempt refused, no compositor rendered. Exact additional Tim Sonner experiment URLs remain unverified. |
| SESSION_MANAGER_STATUS | PROTOTYPE_ONLY. Synthetic lifecycle and isolation tested. |
| GRAPHICS_OPTIMIZATION_STATUS | PROTOTYPE_ONLY. Offline damage and cache model tested. |
| ROLLBACK_PREVIEW_STATUS | IMPLEMENTED_AND_TESTED for the offline projections and approval boundary. Native display and live privileged paths are NOT_TESTED. |
| LDAP_STATUS | PROTOTYPE_ONLY. Offline profile validation tested, provider integration remains design work. |
| COLLABORATION_STATUS | RESEARCH_ONLY. DAV architecture and capability matrix documented. |
| AI_AGENT_IDENTITY_STATUS | PROTOTYPE_ONLY. Synthetic policy validation tested. |
| INTUNE_STATUS | RESEARCH_ONLY. Microsoft platform support reviewed, Omarchy deployment remains unsupported by the published enrollment matrix. |
| REGRESSION_TEST_STATUS | IMPLEMENTED_AND_TESTED under default fixture placement, with 176 passes. Workspace-only fixture placement failed the existing safe-path checks, so the exported suite was not run. See [test report](TEST_REPORT.md). |
| SECURITY_PRIVACY_STATUS | IMPLEMENTED_AND_TESTED for offline checks and preview boundaries. See [security review](SECURITY_PRIVACY_REVIEW.md) for the unverified crash-handler side effect. |

The immediate RDP decision is to evaluate an upstream Hyprland capture backend separately from the authenticated session broker. Qualify the pinned compositor and GPU/software renderer before broker integration. Enterprise admission requires an upstream CredSSP provider with supported Linux Kerberos acceptor semantics and synthetic tests for Windows client interoperability, reconnect policy and redirection isolation.

Start with the [upstream review](PHASE_18A_RDP_UPSTREAM_REVIEW.md), [capability matrix](PHASE_18A_RDP_FEASIBILITY_MATRIX.md), [CredSSP architecture](PHASE_18A_CREDSSP_AD_ARCHITECTURE.md), and [headless report](PHASE_18B_HEADLESS_HYPRLAND_REPORT.md). The [session model](PHASE_18B_SESSION_MANAGER_REPORT.md), [graphics prototype](PHASE_18B_GRAPHICS_OPTIMIZATION_REPORT.md), and [rollback report](PHASE_19A_ROLLBACK_PREVIEW_REPORT.md) describe delivered code. The [changed file inventory](CHANGED_FILES.md) records scope.

No deployment, signing, publication, push, package build or privileged acceptance took place.
