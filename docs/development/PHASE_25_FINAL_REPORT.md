# Phase 25 — Microsoft Remote Desktop connectivity

**Lab and production are BLOCKED.** The prior Windows attempt reached TCP and entered the server's CredSSP exchange, which ended at `UnexpectedEof`. A later request offered SSL only and the NLA gate rejected it. The prior client message does not establish a credential decision. The presented leaf identity, Windows trust, credential validation, RDP activation and desktop activation are **NOT_TESTED**. Correlate Windows events with server time, leaf SHA-256, HYBRID or HYBRID_EX selection and a typed authentication result. [Phase 24 evidence](PHASE_24_EVIDENCE.json)

**PASS_OFFLINE** — The deployment plan supplies the Phase 24 private PEM bundle through the published `cert` and `key` fields. The preflight tests SANs, key consistency, expiry, renewal and reuse, optional enterprise PKI, and an explicit trust-anchor check bound to the approved leaf fingerprint. Windows peer trust remains **OPERATOR_REQUIRED**, including after renewal. Preflight checks the exact v0.1.9 checkout and executable, fixed lab port, approved bind/source, owned seat sockets, configured NLA, synthetic credential file and termination plan. [TLS configuration](https://raw.githubusercontent.com/MuNeNiCK/hypr-rdp/v0.1.9/README.md) · [Pinned PEM loader](https://github.com/Devolutions/IronRDP/blob/bc64e60220bf0479e91fa24e3d4e1e9521d84182/crates/ironrdp-server/src/helper.rs)

**Upstream BLOCKED.** The latest hypr-rdp release reviewed was v0.1.9. Its configured credentials select NLA using `bc64e602`; its PAM option uses TLS only. The published IronRDP acceptor 0.12.0 and server 0.13.0 tags precede PR #2272. The merge supports wrapped NTLM on Linux and enforces the v5 floor in its Windows backend. Linux still needs a supported acceptor policy that rejects peers below CredSSP v5 before delegation. Production also needs a verified TLS-bound AD/Kerberos principal for authorization and demonstrated same-desktop handover. Stock v0.1.9 always registers text/image clipboard, so the lab also needs server-side disablement or explicit channel qualification. The merge's effect on the recorded EOF remains unverified. [hypr-rdp release](https://github.com/MuNeNiCK/hypr-rdp/releases/tag/v0.1.9) · [IronRDP PR #2272](https://github.com/Devolutions/IronRDP/pull/2272) · [Published acceptor source](https://github.com/Devolutions/IronRDP/blob/ironrdp-acceptor-v0.12.0/crates/ironrdp-acceptor/src/credssp.rs) · [Prior qualification](PHASE_19K_FINAL_REPORT.md)

**Verification.** Existing reference **PASS_BUILD**, with source and executable identity reverified. **PASS_OFFLINE** for 294 Enterprise Python tests, including eight focused cases, and 148 permitted native Python tests. **PASS_SYNTHETIC** for the seat-owner check and workstation lifecycle. The command guard rejected the standalone Rust check because of its cleanup trap, so this run is **NOT_TESTED**. [Machine-readable evidence](PHASE_25_EVIDENCE.json)

## OPERATOR_REQUIRED — one supervised lab procedure

Use a private `oe_policy` JSON with `version: 2`, `mode: "strict"`, `backend: "hypr-rdp"`, `port: 13389`, approved private `listen`, one approved host CIDR in `sources`, and `workstation.tls.fqdn`. Optional `hostname`, approved `ip_sans` and `mode: "enterprise-pki"` go under `workstation.tls`. Set the persistent private `oe_tls` directory and `oe_ref` checkout. Use `oe_anchors` for a certificate-only PEM of existing Windows trust anchors. Set `oe_leaf_sha256` from preflight after verifying that exact leaf under the client's existing policy. Set the other approval variables after verifying the dedicated seat, existing source restriction and two supervisors. Leave optional inputs unset to see missing prerequisites.

```bash
(
  umask 077
  if [[ ! -d "$oe_tls" ]]; then mkdir -m 700 -- "$oe_tls" || exit 1; fi
  oe_trial=$(mktemp -d) || exit 1
  trap 'if [[ -f "$oe_trial/password" ]]; then rm -- "$oe_trial/password"; fi; rmdir -- "$oe_trial"' EXIT
  openssl rand -hex 32 > "$oe_trial/password" || exit 1
  oe_args=()
  [[ -z ${oe_chain:-} ]] || oe_args+=(--certificate "$oe_chain" --key "$oe_key")
  [[ -z ${oe_anchors:-} ]] || oe_args+=(--trust-anchors "$oe_anchors")
  [[ -z ${oe_leaf_sha256:-} ]] || oe_args+=(--client-trust-leaf-sha256 "$oe_leaf_sha256")
  [[ -z ${oe_bind:-} ]] || oe_args+=(--approve-listener "$oe_bind" --client-ip "$oe_client" --confirm-source-isolation)
  [[ -z ${oe_seat:-} ]] || oe_args+=(--seat-runtime "$oe_runtime" --seat-instance "$oe_seat" --wayland-display "$oe_wayland" --confirm-dedicated-seat)
  [[ ${oe_supervised:-} != YES ]] || oe_args+=(--confirm-supervision)
  env -u SSLKEYLOGFILE -u RUST_LOG python3 -B -m oe.rdp_acceptance --prepare-tls \
    --policy "$oe_policy" --tls-directory "$oe_tls" --reference-source "$oe_ref" \
    --executable "$oe_ref/target/release/hypr-rdp" --password-file "$oe_trial/password" "${oe_args[@]}"
)
```

Stop on `BLOCKED`. Once a supported provider clears the gates, serialize TLS renewal and startup and supervise one foreground trial for at most 120 seconds on the independent seat. Verify the FQDN resolves to the approved address. On Windows, require server authentication under existing trust, disable redirection and use one display. Connect with `mstsc.exe /v:<approved-fqdn>:13389 /public /prompt` using only the trial `oe-lab` credential. Cancel on a trust warning or unverifiable peer. Record TLS trust, NLA, authentication, RDP activation, frames, input and disconnect. After termination, `ss -H -ltn 'sport = :13389'` should return no listener. [Microsoft mstsc](https://learn.microsoft.com/en-us/windows-server/administration/windows-commands/mstsc)

For an existing attempt, set `$oeAttemptStart` to its Windows timestamp and collect these records locally. Redact hostnames, usernames and addresses before sharing. [Microsoft Get-WinEvent](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.diagnostics/get-winevent)

```powershell
Get-WinEvent -FilterHashtable @{LogName='Microsoft-Windows-TerminalServices-RDPClient/Operational'; StartTime=$oeAttemptStart.AddMinutes(-1); EndTime=$oeAttemptStart.AddMinutes(5)} -MaxEvents 40 | Select-Object TimeCreated, Id, LevelDisplayName, Message
```
