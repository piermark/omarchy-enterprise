# Phase 18C.6.4 · Microsoft RDP client compatibility

Live mstsc acceptance is **PENDING**. The Linux server at the current pin has a confirmed authentication compatibility limit. The initiating failure in the reported Windows attempt remains undetermined. This phase corrects local certificate validation and improves connection diagnostics. A current-source integrated rebuild is required before the next supervised test.

## Reference evidence

The Phase 18C.6.3 bundle reached hardware rendering, the isolated Hyprland desktop and Foot, the first local Wayland snapshot, capture and input readiness, and one approved TCP admission on port 13389. The protocol worker reported `INCOMPLETE,BEFORE_AUTHENTICATION_DECISION,CONNECTOR`. No application decision, activation or first RDP frame was observed. Capture reported `CHANNEL_CLOSED`, input released, and the supervisor reaped the workers and removed the secrets. Clean capture shutdown is consistent with the server releasing its producer channel after an incomplete connection. [Phase 18C.6.3 connection fix](PHASE_18C63_CONNECTION_FIX.md)

The reported connection ended shortly after admission. The old `DIRECT_TRANSPORT` and `DESKTOP_PROTOCOL_EXIT` elapsed fields start at different checkpoints. Their 119 ms numerical difference does not measure TCP admission to protocol exit.

Windows 10 Pro x64 22H2 build 19045 with mstsc 10.0.19041.4522 reported SSL support (1028), front-auth failure (226 and disconnect 8199), and an SSL handshake continuation failure (226 with `0x80004005` and disconnect 519). Later timeouts included `0x80004004` and disconnect 516. These can be different TCP attempts. The host closes the listener after the approved attachment, so subsequent timeouts can occur without a new server session.

The read-only Windows evidence gives no correlated Schannel or NTLM events and no usable output from cipher enumeration. It leaves the effective cipher overlap, selected authentication mechanism, peer certificate result, and credential delegation decision unknown. The reported NTLM registry values, absent policy values and VBS status do not determine what this connection negotiated. The generic `CONNECTOR` category alone cannot establish that the credential was rejected or that the client sent SPNEGO.

## Protocol and pinned interfaces

IronRDP `bc64e60220bf0479e91fa24e3d4e1e9521d84182` contains `ironrdp-server` 0.13.0 and locks `sspi` 0.23.0, rustls 0.23.41 and tokio-rustls 0.26.6. The direct application passes an inherited private transport to `RdpServer::run_connection`. Its source-filtered relay closes host admission after the one authorized TCP attachment. [Pinned dependency lock](https://github.com/Devolutions/IronRDP/blob/bc64e60220bf0479e91fa24e3d4e1e9521d84182/Cargo.lock) · [Pinned server](https://github.com/Devolutions/IronRDP/blob/bc64e60220bf0479e91fa24e3d4e1e9521d84182/crates/ironrdp-server/src/server.rs)

| Layer | Requirement and behavior at this pin |
| --- | --- |
| RDP security negotiation | MS-RDPBCGR specifies X.224/RDP security negotiation followed by the selected external security protocol. Direct mode uses `with_hybrid(TlsAcceptor, public_key)`. It advertises HYBRID and HYBRID_EX and requires a CredSSP offer. HYBRID_EX adds the early user authorization result. The private FreeRDP qualification path uses TLS with ClientInfo, so a change in its result does not establish direct NLA interoperability. [MS-RDPBCGR negotiation request](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-rdpbcgr/902b090b-9cb3-4efc-92bf-ee13373371e3) · [Connection sequence](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-rdpbcgr/49e2791f-72d0-4229-92b7-8f32c48a7206) |
| TLS | The pinned server performs the managed TLS upgrade. The app supplies an AWS-LC rustls configuration with the default TLS 1.2 and 1.3 protocol set, a server leaf and key. The pinned helper extracts the leaf subject public-key BIT STRING for CredSSP. TLS client certificate authentication is disabled because CredSSP authenticates the synthetic user. The client must verify the server peer before credential submission. A managed TLS-accept error is logged internally and can return `Ok(())` from the server API. [Pinned TLS helper](https://github.com/Devolutions/IronRDP/blob/bc64e60220bf0479e91fa24e3d4e1e9521d84182/crates/ironrdp-server/src/helper.rs) · [Pinned managed TLS path](https://github.com/Devolutions/IronRDP/blob/bc64e60220bf0479e91fa24e3d4e1e9521d84182/crates/ironrdp-server/src/server.rs) |
| CredSSP | MS-CSSP specifies TLS, security mechanism authentication, a binding to the TLS server public key, then protected password delegation. The app preloads exactly one synthetic username, workgroup field and one-time password via `set_credentials`. The pinned high-level server invokes the acceptor with no Kerberos configuration. Its Rust acceptor therefore uses bare NTLM for this connection. The lower-level acceptor has a Kerberos-configured Negotiate branch. The high-level server at this pin offers no provider selection for the Linux app. [MS-CSSP sequencing](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-cssp/385a7489-d46b-464c-b224-f7340e308a5c) · [Pinned CredSSP acceptor](https://github.com/Devolutions/IronRDP/blob/bc64e60220bf0479e91fa24e3d4e1e9521d84182/crates/ironrdp-acceptor/src/credssp.rs) |
| SPNEGO and providers | MS-SPNG defines mechanism negotiation and carries mechanism tokens. Windows Negotiate normally prefers Kerberos and can select NTLM. The Linux pin's bare-NTLM branch cannot perform SPNEGO mechanism negotiation for an mstsc client sending wrapped tokens. The pinned commit reports a successful upstream workgroup mstsc trial after passing the configured computer-name domain through to the NTLMv2 proof. That establishes one upstream case and leaves this client's token mode unknown. Kerberos, Remote Credential Guard and other credential types are outside the configured laboratory flow. [MS-SPNG](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-spng/b16309d8-4a93-4fa6-9ee2-7d84b2451c84) · [Windows CredSSP behavior](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-cssp/0b458a93-de59-44af-82f1-ebedb585f5c6) · [Pinned workgroup fix](https://github.com/Devolutions/IronRDP/commit/bc64e60220bf0479e91fa24e3d4e1e9521d84182) |
| Application authorization | The pinned acceptor calls `validate_received` after CredSSP credential delegation. Direct mode requires `CredentialOrigin::CredSspDelegated`, the exact lab user and password, and the configured domain matched case-insensitively. The validator cannot supply a missing SPNEGO provider or establish TLS. The binder checks identity and geometry and transfers the session-owned capture and input channels only after authorization. [Pinned credential handling](https://github.com/Devolutions/IronRDP/blob/bc64e60220bf0479e91fa24e3d4e1e9521d84182/crates/ironrdp-acceptor/src/lib.rs) |
| RDP activation | RDP channel setup and finalization follow the security exchange. Binding happens before the display update path marks the server active. A first local Wayland snapshot is capture readiness. The first server frame write and mstsc's first displayed frame are separate acceptance checks. [MS-RDPBCGR connection sequence](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-rdpbcgr/49e2791f-72d0-4229-92b7-8f32c48a7206) · [First connection runbook](RDP_NATIVE_FIRST_CONNECTION.md) |

## Certificate and application changes

- The direct launcher generates a one-day RSA-2048/SHA-256 self-signed leaf with the exact bind IPv4 address in the IP SAN, server-authentication EKU, digital-signature and key-encipherment usage, and a critical `CA:FALSE` constraint. Preparation, inspection and startup verify the private artifacts and key match, validity, server purpose, IP, and self-signature. The previous PEM conversion could output a fingerprint of bytes other than the leaf when given multiple PEM entries. A synthetic duplicate-leaf check reproduced this. Validation now requires a single certificate and confines OpenSSL verification to that leaf with the system CA path and store excluded.
- The Rust server uses the pinned helper to read the identity and extract its CredSSP public key. It builds the rustls acceptor with the same provider and protocol defaults and leaves session-key logging disabled, including when `SSLKEYLOGFILE` is set outside the worker. The upstream convenience acceptor enables an environment-driven key logger. The production worker already clears the inherited environment. The direct identity, source filtering, admission limits, NLA, TLS and application authorization retain their existing requirements. [Pinned TLS helper](https://github.com/Devolutions/IronRDP/blob/bc64e60220bf0479e91fa24e3d4e1e9521d84182/crates/ironrdp-server/src/helper.rs)
- For mstsc, local verification and the out-of-band SHA-256 fingerprint establish the expected identity. The Windows operator must verify the leaf presented on the same connection under the existing policy before submitting the password. Record **BLOCKED** if mstsc cannot do so, prompts for credentials first, could submit saved or sign-in credentials automatically, or requires a certificate warning override or trust-store change. Public mode alone is insufficient to establish this gate. [Microsoft CredSSP security considerations](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-cssp/57c0f867-a053-4c11-b47f-dff91c647405) · [Windows CredSSP behavior](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-cssp/0b458a93-de59-44af-82f1-ebedb585f5c6)
- A Windows policy requiring a trusted certificate chain will block the freshly generated self-signed leaf unless the existing environment can validate it. If that is the blocker, separately evaluate a short-lived leaf for the approved endpoint issued by an already trusted laboratory CA. That would require a reviewed certificate-provisioning and verification path. The IronRDP authentication candidate does not address this gate.

## Diagnostic records

Each elapsed field uses the monotonic clock of its reporting stage. Use `DIRECT_TRANSPORT_EXIT` for the duration of the attached relay. Use the UTC trial window and the admission record to correlate Windows events with the host. The server tracks its local configuration, credential decision, session binding, activation and frame separately.

| Record | Interpretation |
| --- | --- |
| `DESKTOP_PROTOCOL_SETUP=<category>,<ms>` | `AUTHENTICATION_CONFIGURATION` means the token or required workgroup configuration failed local validation. `TLS_IDENTITY` means the helper could not load or parse the TLS identity. `TLS_CONFIGURATION` means the Rust TLS provider or certificate/key configuration failed. These return `DISCONNECT_STATUS=NOT_STARTED`. Other setup failures can still report `SETUP`. |
| `DIRECT_PROTOCOL=CONFIGURED_FOR_TLS_AND_CREDSSP`, `DIRECT_TRANSPORT=ACCEPTED,<ms>` | Local protocol configuration and approved TCP admission. |
| `DESKTOP_PROTOCOL_EXIT=<outcome>,<stage>,<category>,<ms>`, `SERVER_ERROR_CATEGORY=<category>` | `RDP_NEGOTIATION` covers the outer accept-begin operation. `CREDSSP_EXCHANGE` covers the managed CredSSP operation, which can fail on I/O, protocol processing or authorization. `CREDSSP_LOGON_DENIED` requires the typed SSPI logon-denied error. `ACCESS_DENIED` requires the connector's typed access-denied result. `RDP_FINALIZATION` covers the later RDP setup operation. Unrecognized connector failures retain `CONNECTOR`. |
| `INCOMPLETE,BEFORE_AUTHENTICATION_DECISION,INCOMPLETE_CONNECTION,<ms>` | The server API returned without a frame or a structured error. The pinned API can absorb TLS-accept errors. There is no supported managed-TLS success or failure signal for this case. The result cannot resolve a TLS version, cipher, certificate status, or reason for the peer closing. |
| `AUTHENTICATION_STATUS=DECISION_REACHED`, `LAB_IDENTITY_STATUS=REJECTED` or `CREDSSP_REQUIRED` | Direct observations from the application validator. Some proof failures occur in SSPI before this callback. `LAB_IDENTITY_STATUS=ACCEPTED` and `DESKTOP_SESSION=BOUND` come from successful binding. |
| `DIRECT_TRANSPORT_EXIT=<status>,<ms>` | `DRAINED`, `FAILED`, `TIMEOUT` or `STOPPED` from the attachment relay. Drained output is possible after an incomplete protocol exchange. Final session success still requires a frame, normal TLS shutdown and clean worker exits. |
| `DESKTOP_PROTOCOL_CHANNELS=SHUTDOWN_REQUESTED`, `DESKTOP_CAPTURE_EXIT=CHANNEL_CLOSED,<ms>`, `DESKTOP_INPUT=RELEASED`, `DIRECT_WORKERS=REAPED`, `DIRECT_SECRETS=REMOVED`, `DIRECT_STATE=<state>` | Shutdown and cleanup evidence. Expect `FAILED` after an incomplete session and `STOPPED` after operator cancellation. |

The app maps documented error types and the fixed outer error contexts in the pin. It does not enable upstream tracing or export error chains, tokens, packet contents, authentication messages, credentials, hashes, session keys or desktop contents. The qualification harness continues to require exact client and server evidence for mandatory negative cases.

## Upstream change to evaluate

Evaluate [IronRDP commit `a6ed971711d392f3446d7bae2b634e24577c2c12` (#2272)](https://github.com/Devolutions/IronRDP/commit/a6ed971711d392f3446d7bae2b634e24577c2c12) in a separate dependency review. It is 66 commits ahead of the current pin and includes the workgroup domain fix. Its Linux Rust backend selects Negotiate for SPNEGO-wrapped NTLM and recognizes bare NTLM for existing clients. Its separate Windows-only backend uses Windows Negotiate with OS account authentication. That provider does not fit the Linux synthetic identity model. The candidate uses `sspi` 0.23.1 and rustls 0.23.46. The preceding SSPI server-side SPNEGO/NTLM fix preserves the mechanism-list integrity exchange and completes it before CredSSP public-key binding. Updating SSPI alone does not make the current pin select Negotiate on Linux. [Dependency comparison](https://github.com/Devolutions/IronRDP/compare/bc64e60220bf0479e91fa24e3d4e1e9521d84182...a6ed971711d392f3446d7bae2b634e24577c2c12) · [Candidate lockfile](https://github.com/Devolutions/IronRDP/blob/a6ed971711d392f3446d7bae2b634e24577c2c12/Cargo.lock) · [SSPI server-side fix](https://github.com/Devolutions/sspi-rs/pull/689)

The dependency change would add SPNEGO parsing and mechanism negotiation to the direct trust boundary. Before adoption, review the entire lockfile and relevant server API changes. Qualify SPNEGO/NTLMv2 in memory with a synthetic identity, including mechanism-list integrity, TLS public-key binding, CredSSP version 5 or later, session integrity and confidentiality, wrong identity and password, and application rejection. Establish the backend's version and mechanism policies from code and tests. Keep the approved source, isolation and pre-delegation certificate checks in the live test. The candidate remains unbuilt and unqualified here. The current pin remains in use.

## Verification

| Check | Result |
| --- | --- |
| General Python | **PASS_OFFLINE** · 235 passed. |
| Native RDP Python | **PASS_OFFLINE** · 133 passed. **BLOCKED** · One real Unix socketpair test and the socketpair class setup were skipped after `EPERM`. Eight test methods in that class did not run. Unittest reports 134 tests with two skip entries. The direct tests cover memory-BIO TLS verification, TLS 1.2, wrong IP, untrusted peer, certificate bundle and key mismatch, bounded relay results, admission and cleanup. The qualification tests check that the new categories preserve the required wrong-pin and wrong-identity evidence. |
| C builds and tests | **PASS_OFFLINE** · Capture and its credit/EOF test, input and its self-test, FreeRDP client and its self-test. The render-node fixture compiled and linked. |
| Rust | **PASS_OFFLINE** · Three standalone frame module tests. **BLOCKED** · The official integrated build stopped at Bubblewrap's network-namespace preflight with `NETLINK_ROUTE: Operation not permitted`. No current-source integrated server or Rust example test results were produced. The Rust examples cover required Hybrid negotiation, opaque TLS EOF, connector classification, application identity/provenance checks and incomplete-connection handling. The prior 16 passing example tests apply to the Phase 18C.6.3 bundle. |
| Static and source integrity | **PASS_OFFLINE** · 95 Python files checked for syntax and indentation, 10 Bash files and 10 runbook Bash blocks checked for syntax, whitespace checked, and both SHA-256 manifests verified with 195 release entries and 31 native RDP entries. |
| Live graphics and mstsc | **NOT_TESTED** for this checkout. The latest graphics startup and TCP admission were observed on the Phase 18C.6.3 build. A successful authenticated mstsc session remains **PENDING**. |

## Next supervised test

On the approved reference host use a fresh current-source integrated bundle. Run the exact checkout, manifest, regression and toolchain commands in [Step 1](RDP_NATIVE_FIRST_CONNECTION.md#1-verify-the-checkout-and-select-the-integrated-build), and populate `oe_direct` through the passive checks in [Step 2](RDP_NATIVE_FIRST_CONNECTION.md#2-confirm-both-endpoints-and-validate-the-profile). Stop at a failed build or a blocked client prerequisite. Laboratory TCP is 13389. Production TCP 3389 is outside this trial.

```bash
set -euo pipefail
umask 077
oe_session=$(mktemp -d /tmp/oe-native-session.XXXXXXXX)
python3 -IB experiments/native-rdp/direct.py prepare "$oe_session" "${oe_direct[@]}"
python3 -IB experiments/native-rdp/direct.py inspect "$oe_session"
openssl verify -check_ss_sig -purpose sslserver -verify_ip "$oe_bind" \
  -no-CApath -no-CAstore -CAfile "$oe_session/server.pem" "$oe_session/server.pem"
openssl x509 -in "$oe_session/server.pem" -noout -dates -ext subjectAltName -fingerprint -sha256
```

With the certificate and credential gate established with the Windows operator, start the foreground launcher. Open `mstsc.exe /public` on Windows with the runbook settings. Connect once after `DIRECT_LISTENER=OPEN`, using the actual approved IPv4 endpoint, for example `192.0.2.2:13389`. Follow the same-connection peer verification gate before entering the one-time password.

```bash
date -u +%FT%TZ
python3 -IB experiments/native-rdp/direct.py start "$oe_session" --authorize-direct-rdp
```

Collect the bounded Windows events and host status for this attempt. Finish with the cleanup checks and compare the scratch inventory. Any retry requires a fresh preparation and one approved attachment. [Windows diagnostics](RDP_NATIVE_FIRST_CONNECTION.md#windows-diagnostic-records) · [Cleanup verification](RDP_NATIVE_FIRST_CONNECTION.md#7-stop-and-verify-cleanup)

```bash
python3 -IB experiments/native-rdp/direct.py stop "$oe_session"
python3 -IB experiments/native-rdp/direct.py inspect "$oe_session"
test -z "$(ss -H -ltn 'sport = :13389')"
for oe_file in token server.pem server.key.pem; do
  test ! -e "$oe_session/$oe_file"
done
```
