# Phase 20 progress

| Priority | Result | Evidence |
| --- | --- | --- |
| P1. Supported backend | **BLOCKED** | IronRDP's pinned managed Linux Hybrid provider requires a preloaded user identity. The reviewed FreeRDP server API leaves the CredSSP version and authenticated principal gates unqualified. [Backend decision](PHASE_20_BACKEND_DECISION.md) |
| P2. Candidate security and licenses | **PASS_OFFLINE / BLOCKED** | Reverified the private guarded build and resolved declarations. Native/bundled notice reconciliation, the v5 floor and direct Linux CredSSP evidence remain required. [Final report](PHASE_20_FINAL_REPORT.md) |
| P3. Authentication integration | **BLOCKED** | The engineering entry point runs provider review and checks operator-supplied domain metadata offline. Production authentication requires the supported upstream provider boundary. |
| P4. Authorization and sessions | **PASS_SYNTHETIC / DESIGN_ONLY** | Re-exercised the existing SID-to-UID broker, group and account denial, session ownership, reconnect and resource policy fixtures. The OS account and session handoff requires a verified provider principal. |
| P5. Compile and regressions | **PASS_OFFLINE / PASS_SYNTHETIC / NOT_TESTED** | Source integrity, Python and Bash syntax, FreeRDP peer header compilation, and focused readiness and broker regressions passed. The guarded integrated results in Phase 19 apply to their saved source. A new integrated build remains untested. |
| P6. Application defects | **PASS_OFFLINE** | Verified fail-closed behavior for malformed and duplicate metadata, inconsistent DNS, missing or conflicting SPNs, stale evidence and workflow separation. |
| P7. Supervised acceptance | **OPERATOR_REQUIRED / BLOCKED** | The existing approved lab trial is documented separately. The production domain trial awaits a qualified provider and an authorized operator. [Acceptance](PHASE_20_ACCEPTANCE.md) |

`--domain-readiness` uses the existing checkpoint, `--resume`, `--status` and
`--report` paths. It has a dedicated workflow so its checkpoint cannot be used
as lab build evidence. It checks matching host and directory FQDNs, observed
DNS against approved endpoints, exact `TERMSRV` ownership, and explicit
membership, time, KDC discovery, SSSD and authorization attestations. Only
result states and generic findings reach the checkpoint. Live service ticket
acceptance is reported separately as **NOT_TESTED**.

## Linux handoff to qualify after provider acceptance

1. Require the upstream provider's TLS-bound authenticated principal and
   mechanism. Require explicit delegated-identity binding where applicable.
   Treat wire credential fields and Client Info identity as input from the
   peer. Keep reusable credentials out of configuration, logs and storage.
2. Resolve a qualified domain name through existing SSSD/NSS and bind its
   stable directory identity to the local UID, primary/supplemental groups and
   home. The current model handles explicit domain/workgroup qualification.
   Qualify UPN aliases and trusted realms before allowing them. Reject ambiguous
   or privileged mappings and validate the dedicated RDP login group from the
   current account result. [Existing RDP policy](../../oe/remote_desktop.py)
3. Use a reviewed RDP PAM service for account and session processing. Confirm
   the host's SSSD access provider and whether it enforces the intended account
   status and logon rights. The generated simple access provider checks its
   configured allow groups. For AD GPO enforcement, review the AD access provider
   and the RDP PAM service's remote-interactive mapping. Require fresh evidence
   for disabled, expired and offline or unknown accounts and deny on an
   unresolved decision. Qualify `pam_acct_mgmt`, account-specific session
   opening, credentials as required by the approved PAM stack, and paired
   cleanup. [SSSD access provider](https://github.com/SSSD/sssd.github.io/blob/master/docs/users/troubleshooting.md) · [SSSD AD mapping](https://github.com/SSSD/sssd/blob/master/src/man/sssd-ad.5.xml) · [Linux-PAM API](https://github.com/linux-pam/linux-pam/blob/master/libpam/include/security/pam_appl.h)
4. Start the existing independent headless Hyprland path in the authenticated
   user's OS session. Reuse its capture and input bridges only after the
   ownership decision, with user-specific home/config/runtime and enforced
   resource limits. Use the existing per-owner lease model as the contract
   for retaining the desktop while retiring the old attachment, reauthorizing
   reconnect and cleaning up on logout or expiry. Kernel accounting and the
   user-session supervisor require live qualification. [Existing lifecycle model](../../oe/remote_session_model.py)
