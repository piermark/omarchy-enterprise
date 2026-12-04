# Phase 20 backend decision

**BLOCKED for production.** Retain IronRDP `bc64e60220bf0479e91fa24e3d4e1e9521d84182`
for the isolated lab. Candidate `a6ed971711d392f3446d7bae2b634e24577c2c12`
adds wrapped NTLM. The reviewed Linux server interfaces leave the required
domain authentication and CredSSP version gates open. FreeRDP is the strongest
alternative reviewed for server-side Kerberos. Its public peer API leaves
the required policy and identity handoff unqualified.

## IronRDP authentication boundaries

| Layer | Evidence and scope |
| --- | --- |
| Client-side authentication | The connector supports initiating CredSSP with Kerberos or NTLM. Experimental Remote Credential Guard connector/channel code concerns the client, and the channel codec supplies framing. [IronRDP architecture](https://github.com/Devolutions/IronRDP/blob/master/ARCHITECTURE.md) |
| Linux server-side NLA | Managed Hybrid runs TLS and CredSSP with a configured `AuthIdentity`. Its Linux call supplies no Kerberos config. The low-level acceptor accepts an optional `KerberosServerConfig` and still initializes a `CredentialsProxy` from the supplied user identity. The Windows OS Negotiate implementation is platform-specific. [Pinned managed server](https://github.com/Devolutions/IronRDP/blob/a6ed971711d392f3446d7bae2b634e24577c2c12/crates/ironrdp-server/src/server.rs) · [Pinned acceptor](https://github.com/Devolutions/IronRDP/blob/a6ed971711d392f3446d7bae2b634e24577c2c12/crates/ironrdp-acceptor/src/credssp.rs) |
| Synthetic NTLM | At the candidate pin, the first client token selects bare or SPNEGO-wrapped NTLM when the Kerberos config is absent. The upstream positives and wrong-credential negatives exercise a synthetic account. The application transport fixture uses TLS-only. [Pinned acceptor tests](https://github.com/Devolutions/IronRDP/blob/a6ed971711d392f3446d7bae2b634e24577c2c12/crates/ironrdp-testsuite-core/tests/server/acceptor.rs) · [Saved evidence](PHASE_19K_FINAL_REPORT.md) |
| Domain Kerberos | `sspi` has lower-level Kerberos and SASL/GSSAPI acceptor capabilities. The reviewed managed Linux Hybrid API lacks a supported service-identity-backed acceptor contract for arbitrary users that reports the negotiated mechanism and authenticated principal. A maintained implementation must bind the exchange to the intended `TERMSRV` service. [SSPI changelog](https://github.com/Devolutions/sspi-rs/blob/master/CHANGELOG.md) · [MIT Kerberos GSSAPI acceptor API](https://web.mit.edu/kerberos/krb5-latest/doc/appdev/gssapi.html) |
| Application authorization | The candidate exposes delegated credential origin and post-authentication validation/binding hooks. Credential origin identifies where data came from. A domain authorization decision also needs the authenticated principal, its stable directory identity and a verified association with anything delegated. The TLS Client Info validator cannot provide mandatory NLA. [Upstream server credential discussion](https://github.com/Devolutions/IronRDP/issues/1357) · [Pinned managed server](https://github.com/Devolutions/IronRDP/blob/a6ed971711d392f3446d7bae2b634e24577c2c12/crates/ironrdp-server/src/server.rs) |
| Linux session | SSSD/NSS and PAM provide identity, account policy and session setup. The capture/input binder is independent of these decisions. The current lab binder targets the synthetic account and an isolated desktop launched by the lab supervisor. Production needs an owner-bound OS session supervisor. [Existing identity and session models](PHASE_19_IDENTITY_CHANNELS.md) |

## Alternatives reviewed

| Backend | mstsc, security and identity | Hyprland, lifecycle and deployment |
| --- | --- | --- |
| IronRDP managed Hybrid | Native protocol, TLS and mandatory NLA. Baseline bare NTLM and candidate wrapped NTLM use fixture credentials. Live mstsc and domain Kerberos are unqualified. [Pinned server](https://github.com/Devolutions/IronRDP/blob/a6ed971711d392f3446d7bae2b634e24577c2c12/crates/ironrdp-server/src/server.rs) | Existing capture, input and independent compositor integration gives the smallest application change once upstream supplies the provider. Retained reconnect is synthetic. Maintained Rust crates, MIT or Apache-2.0. [Compatibility review](PHASE_19_COMPATIBILITY.md) |
| FreeRDP 3.32.2 server and WinPR | Native peer API supports TLS and an NLA-only negotiation policy. Unix WinPR implements inbound Kerberos using system Kerberos and an acceptor keytab. The reviewed NLA path supports legacy binding below v5 and the peer `Logon` callback receives a copy of the delegated identity. A supported v5 floor, service-principal restriction and authoritative Kerberos principal and mechanism handoff still need evidence. [Negotiation](https://github.com/FreeRDP/FreeRDP/blob/3.32.2/libfreerdp/core/connection.c) · [WinPR acceptor](https://github.com/FreeRDP/FreeRDP/blob/3.32.2/winpr/libwinpr/sspi/Kerberos/kerberos.c) · [CredSSP](https://github.com/FreeRDP/FreeRDP/blob/3.32.2/libfreerdp/core/nla.c) · [Peer logon](https://github.com/FreeRDP/FreeRDP/blob/3.32.2/libfreerdp/core/peer.c) | Maintained Apache-2.0 library. It would require a new RDP peer adapter for the existing frames and input, plus the same OS session owner and reconnect integration. Shadow server behavior does not establish independent Hyprland sessions. [FreeRDP license](https://github.com/FreeRDP/FreeRDP/blob/3.32.2/LICENSE) |
| xrdp | mstsc and TLS, with PAM login through sesman. Documented security layers are `tls`, `rdp` and `negotiate`. There is no documented mandatory CredSSP NLA with inbound Kerberos for arbitrary AD accounts. [Security options](https://github.com/neutrinolabs/xrdp/blob/devel/docs/man/xrdp.ini.5.in) | Maintained Apache-2.0 server provides reconnect with its Xorg/Xvnc backends. Its supported paths leave independent Hyprland and the existing frame/input integration unqualified. [Project and backends](https://github.com/neutrinolabs/xrdp) · [License](https://github.com/neutrinolabs/xrdp/blob/v0.10.6.1/COPYING) |
| GNOME Remote Desktop | Native RDP and TLS. The documented multiuser flow uses a first-stage system-wide secret and then a user-specific GDM login. This adds a separate identity gate. [GNOME configuration](https://github.com/GNOME/gnome-remote-desktop/blob/main/docs/configuration.md) | Maintained GPL project with a GDM handover for GNOME sessions. Reusing the Omarchy Hyprland, input and reconnect architecture would require a different session integration. [GNOME license](https://github.com/GNOME/gnome-remote-desktop/blob/main/COPYING) |

The smallest supported path is an upstream Linux Hybrid provider interface
that enforces CredSSP v5 or later, uses an approved service-only Kerberos
identity, and exposes the verified mechanism and peer principal on the same
TLS-bound connection before desktop attachment. It must enforce the selected
delegation policy and define how delegated identity is bound to the peer. Keep
IronRDP and the existing display/input binder preferred if upstream provides
that contract. Reconsider FreeRDP if a supported release exposes the same
guarantees through its server API. Qualify those interfaces before integrating
PAM or allocating any host session. [Microsoft CredSSP security requirements](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-cssp/57c0f867-a053-4c11-b47f-dff91c647405)

Standalone separately needs a maintained mandatory-NLA provider for local
accounts using supported OS authentication without a preloaded password or
hash inventory, followed by PAM account/session policy and the same isolated
session lifecycle. Both production modes are **BLOCKED**.
