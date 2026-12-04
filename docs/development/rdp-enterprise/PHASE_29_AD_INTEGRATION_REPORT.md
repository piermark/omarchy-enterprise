# Phase 29 identity and Active Directory

Enterprise admission accepts claims from a trusted server-side provider callback. It requires a verified Kerberos peer, a completed NLA exchange, a verified TLS binding and an account SID. It normalizes domain-qualified names and UPNs to the configured realm, resolves the canonical NSS account, requires an authoritative SID-to-UID account status decision and checks membership in at least one configured AD group. The result carries an SID for stable session ownership and a UID for Unix isolation. Denial codes distinguish unavailable provider, unverified exchange, foreign identity, invalid mapping, unavailable directory, inactive account and missing membership. No credential material enters this interface.

The NSS adapter reads the existing NSS/SSSD account and group mapping. NSS membership alone cannot establish current account status or the binding from the authenticated SID to the mapped account. The provider and account-status authority remain required integrations. Production standalone mode also remains blocked pending policy qualification and authenticated OS ownership. NTLMv2 configured credentials are available for the isolated laboratory. NTLMv1 is unavailable.

The pinned backend has no supported integration that supplies a verified Kerberos NLA principal, SID, authoritative account decision and authorized connection routing to the Enterprise broker. Returning a client-supplied name from a hook, completing an OS domain join or trusting localhost cannot fill this gap. Production readiness remains `BLOCKED`.

## Isolated lab design

Use a separate Samba AD domain controller, Windows workstation and Omarchy instance on a private laboratory segment. Use the synthetic `lab.example` domain, a dedicated `remote-desktop-users@lab.example` group, a group member, a nonmember and a disabled user. Match time and DNS, and use an approved lab certificate for `rdp.lab.example`. Qualify ordinary directory lookups and group mapping independently.

When a supported provider is available, validate wrong-realm refusal, no TLS bypass, fresh Kerberos NLA on reconnect, positive and negative group admission and stable owner mapping. Keep production disconnected from this lab. Do not retain tokens, responses, key material, password values or authentication traces in the acceptance evidence.
