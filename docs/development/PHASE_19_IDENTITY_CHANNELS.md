# Phase 19 identity and virtual channels

## Authentication and authorization

The deployed provider must prove the peer and CredSSP mechanism and bind the resulting identity to the TLS session before any Linux user allocation. The one-time laboratory NTLM credential is a separate synthetic account. PAM account and session processing are a separate step. PAM, NSS and SSSD do not supply a server-side CredSSP Negotiate provider through the currently used IronRDP interface.

| Path | Prepared behavior | Remaining work |
| --- | --- | --- |
| Local Linux | An opt-in synthetic adapter accepts local account evidence, requires a fresh NLA and TLS binding plus an enabled account and successful PAM account check, then checks a separate configured local group and unique UID binding. Synthetic local users cannot obtain directory administrator roles. | Integrate a reviewed Linux OS-backed NLA provider with PAM account/session and NSS UID resolution. Recheck account state at reconnect. |
| Active Directory | Existing qualified-name policy accepts NetBIOS-qualified and UPN forms for a configured realm. The strict synthetic broker requires Kerberos evidence, positive channel binding, enabled account, stable SID to UID mapping, and independent login, inspection and termination groups. | Qualify a server-side Linux Kerberos provider and the operating-system identity/account adapter. Either supported strict Remote Credential Guard or reviewed Kerberos-only compatibility must satisfy the full existing release gates. |
| Session records | Creation and reconnect perform independent policy decisions. Retained sessions cannot attach to a different owner. Audit entries use stable synthetic identifiers, operation and outcome. | Bind each real session and runtime socket to independently enforced UID and process boundaries. Specify admin audit retention and ownership. |

A compatibility deployment receiving delegated passwords requires separate administrator consent and lifecycle review of transient password ownership. PAM authentication alone cannot satisfy upstream NTLM NLA proof. Production AD, real credentials, directory configuration and multiuser acceptance remain blocked.

## Virtual channels and input

| Feature | Pinned upstream integration and application status |
| --- | --- |
| Clipboard text | `with_cliprdr_factory` creates a supported server backend. The synthetic broker gates direction, text MIME and encoded byte size against an active lease. The native worker registers no clipboard factory. |
| Drive redirection | `with_rdpdr_factory` can issue requests to client-announced devices. The synthetic model allows bounded reads from an owner-scoped fixture below a private directory. It rejects traversals, symbolic links, shared hard links, nonprivate or oversized files and stale leases. The native worker registers no device factory. |
| Audio output | `with_sound_factory` exposes an RDPSND server backend. Session-local audio access and opt-in are design requirements. |
| Audio input | The current laboratory build uses no microphone channel. Qualify an upstream server-side capture interface and permissions before exposing any control. |
| Keyboard | Private Wayland input supports configured Italian, English US and Polish XKB keymaps. Current protocol input normalizes scancodes and translates events into private input messages. Client layout auto-selection and live layout matching remain unqualified. |
| Pointer and wheel | Existing isolated virtual pointer implements absolute movement, buttons, and fractional wheel accumulation on both axes with bounded event deltas. Real mstsc pointer and vertical wheel response still need acceptance. Horizontal wheel delivery is BLOCKED at the pin because the input capability flag is missing. |

Clipboard and drives remain disabled by default. Audio and device channels require explicit policy and positive and negative supervised evidence. A wire adapter must create its queues only for a valid bound attachment, revoke them before detachment and confine file and audio access to that session. Clipboard payloads, drive filenames and content, audio and raw input stay out of deployment audit output.

[Pinned IronRDP builder](https://github.com/Devolutions/IronRDP/blob/bc64e60220bf0479e91fa24e3d4e1e9521d84182/crates/ironrdp-server/src/builder.rs) · [Existing authentication architecture](RDP_NATIVE_FIRST_CONNECTION.md)
