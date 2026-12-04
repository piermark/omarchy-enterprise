# Phase 24 — Workstation RDP

**Production readiness is BLOCKED.** The workstation model, certificate lifecycle and AVC420 agent run offline. Live AD admission, selective physical-console protection and the broker-to-user-agent runtime remain blocked.

| Status | Evidence |
| --- | --- |
| PASS_OFFLINE | TLS creates and rotates a private atomic PEM bundle, checks identity, key consistency and expiry, and accepts provisioned PKI. In-memory handshakes verified DNS/IP SANs and the distinction between certificate creation and client trust. |
| PASS_SYNTHETIC | One desktop owner and one remote lease. Same-seat reattachment reruns SID/group authorization. Different owners are denied, vacant seats return a startup plan, and disconnect, idle/retention deadlines and interrupted cleanup preserve the desktop for authenticated local resume. |
| PASS_BUILD | The OpenH264 adapter and existing native probes compiled. The existing hypr-rdp executable matched the supplied SHA-256. |
| PASS_OFFLINE | 286 Enterprise Python tests, including 36 Phase 24 tests, 148 permitted native Python tests and three standalone Rust frame tests. Three independent 320×240 OpenH264 frames decoded as YUV420p. Previously denied socketpair and namespace checks were excluded. |
| BLOCKED | Stock Hyprland headless outputs and DPMS supply output control. Wayland session lock covers all outputs and normal input. A supported selective protection mechanism and independent physical display/input evidence are required before handover. [Hyprland output controls](https://wiki.hypr.land/configuring/core/advanced-configuration/using-hyprctl/) · [Wayland session-lock protocol](https://raw.githubusercontent.com/wayland-mirror/wayland-protocols/main/staging/ext-session-lock/ext-session-lock-v1.xml) |

The Windows reference attempt reached CredSSP and stopped with `UnexpectedEof`. The next offer contained SSL only and was rejected by the mandatory NLA gate. Certificate identity and Windows trust were unverified. Credential validation, RDP activation and graphics activation were **NOT_TESTED**. IronRDP #2272 adds wrapped NTLM handling to the Rust backend. The existing Linux qualification still lacks the CredSSP v5 floor, AD identity binding and direct Windows NLA evidence. The Enterprise pin remains `bc64e602`. [Upstream PR](https://github.com/Devolutions/IronRDP/pull/2272) · [Prior qualification](PHASE_19K_FINAL_REPORT.md)

Sanitized upstream issue material — Linux hypr-rdp v0.1.9 at `952870d4`, configured NLA and stock mstsc, observes CredSSP EOF followed by an SSL-only offer. Please identify supported Linux diagnostics for the negotiation stage and an API to enforce the peer version floor and expose the authenticated principal with verified TLS binding.

The dry-run policy and Control Center show enablement intent, mandatory NLA, the single owner, timeouts, disabled channels, TLS policy and scoped firewall planning. Live capture, resize, VA-API and console protection await qualification. The [evidence record](PHASE_24_EVIDENCE.json) lists changed files and current and prior test counts.

## OPERATOR_REQUIRED — dedicated test seat

Set `oe_policy` to an absolute, private version 2 strict hypr-rdp policy with `port: 13389` and `workstation.tls.fqdn` set to the approved lab name. Set `oe_seat` to the exact dedicated Hyprland instance signature. From this checkout run:

```bash
oe_tls=$(mktemp -d /tmp/oe-phase24-tls.XXXXXX)
python3 -B -m unittest discover -s tests -p 'test_rdp_*.py'
python3 -B -m oe.rdp_tls prepare --policy "$oe_policy" --directory "$oe_tls"
python3 -B -m oe remote-desktop --policy "$oe_policy" --tls-directory "$oe_tls" --deployment-plan
python3 -B tools/rdp-workstation-seat.py --instance "$oe_seat" --confirm-dedicated-seat YES
```

For `enterprise-pki`, append `--certificate "$oe_chain" --key "$oe_key"` to TLS preparation. After the AD and console gates clear, use `mstsc.exe /v:<approved-fqdn>:13389 /public` under existing Windows trust policy. Record TLS trust, NLA, activation, visible frames, input, console isolation, disconnect, authenticated local resume and same-desktop reconnect.
