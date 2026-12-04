# Phase 20 acceptance

**Domain and standalone runtime acceptance are BLOCKED.** The reference-host
command assesses non-secret metadata and the provider decision. A separate
laboratory trial can exercise existing TCP 13389 under the Phase 19 gates.
TCP 3389 requires a qualified provider, a reviewed runtime and separate approval.

## Reference-host readiness

Prepare a private JSON file outside the checkout with the metadata below.
Use existing approved inventory for membership and computer identity. Confirm
the Linux hostname and directory `dNSHostName`, and check the short name and
FQDN from the intended client DNS view. Record the approved endpoint addresses
and the complete A/AAAA answers for each name. Review the existing time service
and whether the observed host/DC offset satisfies domain policy. Confirm KDC
DNS discovery and existing SSSD qualified name, UID/GID, groups and home mapping
using approved non-secret evidence. The RDP authorization policy review includes
the dedicated login group and the account/session provider policy. Use `null` or
omit a Boolean when unknown. Omit an unobserved name, address set or SPN result.

Review both `TERMSRV/<short-name>` and `TERMSRV/<fqdn>` as exact SPNs. In an
authorized directory administration session, existing records can be queried
with `setspn -F -Q TERMSRV/<short-name>` and `setspn -F -Q TERMSRV/<fqdn>`.
Check ownership against the approved service identity in the relevant forest
and review any trusted-forest conflicts where applicable. Use one opaque alias
per matching object, consistent across the two queries. An empty array records
a completed query with zero matches. For a missing or conflicting SPN, the
administrator should document the intended owner, aliases, conflict disposition,
service credential provisioning and a reversible change plan for separate
approval. The service credential source and its rotation must be reviewed against
the backend's exact acceptor API and existing domain trust. Keep queries and
approvals private. [Microsoft SPN query and ownership reference](https://learn.microsoft.com/en-us/windows-server/administration/windows-commands/setspn)

The following input uses synthetic DNS names, owner aliases and addresses.

```json
{
  "schema": 1,
  "domain_membership": true,
  "short_name": "workstation",
  "fqdn": "workstation.example.test",
  "directory_fqdn": "workstation.example.test",
  "endpoint_addresses": ["192.0.2.11"],
  "short_dns": ["192.0.2.11"],
  "fqdn_dns": ["192.0.2.11"],
  "expected_spn_owner": "approved-owner",
  "spn_owners": {
    "TERMSRV/workstation": ["approved-owner"],
    "TERMSRV/workstation.example.test": ["approved-owner"]
  },
  "time_synchronized": true,
  "kdc_discovery": true,
  "sssd_identity_mapping": true,
  "rdp_authorization_policy": true
}
```

```bash
tools/rdp-engineering.sh --mode reference --domain-readiness --domain-metadata-stdin < "$oe_domain_metadata"
```

The command verifies source manifests, runs focused synthetic regressions and
stores redacted metadata, backend and candidate review results in the printed
private checkpoint. Use the existing `--status` and `--report` with `--run-dir`
to inspect it. A consistent snapshot produces `domain_metadata PASS_OFFLINE`
in the JSON result. `domain-readiness` exits 1 with `BLOCKED` while production
providers are unqualified. Missing evidence is `OPERATOR_REQUIRED` within the
metadata assessment. A finding such as a DNS mismatch or duplicate SPN is
`FAIL`. To supply updated metadata for the same source, use `--resume` with
`--run-dir` and the same stdin option. The command accepts no credentials,
queries no directory or local authentication services and opens no RDP listener.

## TLS and delegation prerequisites

Use a server-authentication leaf with an exact DNS SAN for the FQDN, an
appropriate key and EKU, and a chain already trusted by the intended Windows
clients. Where the short name is offered, verify server identity for that
exact client target under existing policy. Existing enterprise PKI or another
already trusted, policy-approved issuer can supply the chain. For automatic
renewal, qualify an existing enterprise enrollment mechanism and an atomic
validated chain/key update with a backend-supported reload, expiry monitoring
and rollback to a still-valid previous identity. Keep standalone certificate
provisioning separate. Renewal and reload are **DESIGN_ONLY**. [Microsoft RDP certificate requirements](https://learn.microsoft.com/en-us/windows-server/remote/remote-desktop-services/remote-desktop-services-certificates)

Kerberos mutual authentication and CredSSP binding to the same TLS peer are
required for the domain design. A CA-independent deployment requires positive
proof that the supported server/client combination authenticates the intended
service under existing Windows policy and retains TLS and binding. Use a
trusted chain wherever Windows or the provider requires it. Ordinary CredSSP
may delegate a reusable credential under existing policy. Windows Credential
Guard can restrict saved credential use and SSO. Remote Credential Guard is a
distinct Kerberos-only flow requiring qualified server support. Keep the
existing Windows policy and trust decisions in force. [Windows CredSSP policy](https://learn.microsoft.com/en-us/windows/client-management/mdm/policy-csp-admx-credssp) · [Credential Guard](https://learn.microsoft.com/en-us/windows/security/identity-protection/credential-guard/considerations-known-issues) · [Remote Credential Guard](https://learn.microsoft.com/en-us/windows/security/identity-protection/remote-credential-guard)

## Separately authorized laboratory acceptance

Use an approved current-source baseline `PASS_BUILD` in `oe_run`. The saved
Phase 19 artifacts are historical evidence. A new lab trial on this checkout
requires the existing guarded baseline build described in the Phase 19 runbook.
The client needs existing support for the baseline bare-NTLM lab exchange and
must verify the exact peer before delegation. The candidate trial remains
blocked by candidate review. [Build, approved variable definitions and operator procedure](PHASE_19_WINDOWS_ACCEPTANCE.md)

```bash
tools/rdp-engineering.sh --mode supervised --supervised-trial --run-dir "$oe_run" \
  --bind-ip "$oe_bind" --client-ip "$oe_client" --credential-domain "$oe_computer" \
  --certificate-name "$oe_endpoint" --trusted-tls "$oe_chain" "$oe_key" "$oe_ca" \
  --private-library "$oe_aquamarine" --library-sha256 "$oe_library_sha256"
```

Type `START` only after both operators approve the one-shot lab connection.
Apply the Phase 19 peer and synthetic credential gates, then record the
visible frame, keyboard/pointer, bounded idle, disconnect and cleanup for that
attempt. The laboratory desktop ends on disconnect.

## Domain acceptance worksheet

Use after the backend and session runtime are qualified and the operator has
separately approved real AD authentication and host session activation.
Record redacted evidence for each check in the same trial window.

| Check | Evidence required |
| --- | --- |
| Endpoint and server identity | Unmodified `mstsc.exe` connects directly to the FQDN on the approved port. Windows verifies the exact service identity and applicable chain and revocation policy without end-user certificate provisioning. |
| Security | Peer-verified TLS, mandatory NLA with CredSSP v5 or later, Kerberos negotiated, intended `TERMSRV` service, same-peer binding and expected delegation policy. Refuse non-NLA, legacy CredSSP, wrong service/peer and disallowed fallback. Record SSO only if observed under existing policy. |
| Authorization | Positive authorized AD account. Negative results for unauthorized, disabled and expired accounts and mismatched delegated identity, where applicable, before graphics or input are attached. |
| Identity and desktop | Correct qualified identity, UID/GID/groups, home, PAM account and session processing, and an independent Hyprland desktop owned by that identity. Observe a visible frame, mouse and keyboard interaction and an idle interval followed by a response. |
| Retention and teardown | Clean disconnect, fresh authorization upon same-owner reconnect, cross-owner and stale attachment rejection, graceful logout, resource accounting and cleanup of PAM, input, compositor and per-session processes and sockets. |

Live domain acceptance, SSO and reconnection are **NOT_TESTED**. Record
**PASS_LIVE** only for observed authorized checks.
