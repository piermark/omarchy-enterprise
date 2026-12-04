# AI agent identity architecture

Assign each agent a dedicated non-human principal with a named human owner. Resource plus action scopes, expiry, revocation, and a documented owner succession process govern grants. Prefer short-lived, audience-bound workload credentials from an approved issuer after workload verification. Keep these credentials outside employee sessions, homes, device identity and human tokens.

Run each workload with a dedicated process identity, separate runtime, scoped storage and controlled egress. Broker checks combine identity, expiry/revocation, narrow resource grants, and explicit human confirmation for operations that cross approval boundaries. Approval is single-destination, time-bounded and tied to the reviewed action. Record grant/deny/revoke events with agent, owner, target resource and policy decision. Exclude payloads and tokens. Future revocation should block new actions and invalidate outstanding approvals or credentials within a measured window.

The offline schema uses `agent`, `owner`, `expires`, `revoked`, and `grants`. Example fixture follows.

```json
{
  "agent": "synthetic-agent-reviewer",
  "owner": "synthetic-human-owner",
  "expires": "2030-01-02",
  "revoked": false,
  "grants": [{"resource":"fixture/docs","action":"read","approval":"none"}]
}
```

The validator rejects wildcard and duplicate grants, extra properties, shared identities, and write grants without a human approval requirement. It reports inactive on or after expiry or on revocation. A reviewable result has no authorization effect. No policy enforcement, enrollment or credential issuance is wired up.
