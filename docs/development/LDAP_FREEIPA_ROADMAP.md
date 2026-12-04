# LDAP and FreeIPA roadmap

| Provider | Proposed SSSD integration | Identity and trust |
| --- | --- | --- |
| Generic LDAP | LDAP identity provider, explicit search bases and supported schema. Separate authentication and access policy selection. | Stable POSIX UID/GID and selected group membership semantics, strict CA and hostname validation. |
| OpenLDAP | LDAP provider with RFC2307 or RFC2307bis selected by profile and fixture. | POSIX mapping, group/member DN behavior and ACL-tested minimal lookup rights. |
| FreeIPA | IPA provider with host enrollment managed separately. Qualify HBAC, Kerberos, SSH keys and sudo policy individually. | IPA-backed POSIX identity, approved CA chain and renewal lifecycle. |
| Active Directory | Preserve existing AD profile and enroll/diagnose paths. | Existing SID-to-POSIX mapping, account/GPO policy. Test RFC2307 attributes separately if desired. |

A future profile owns provider, endpoints and discovery policy, identity/group schema, login mapping, access policy, CA anchor references and enrollment state. Validate LDAP certificate chains and endpoint names with system or approved private trust. Qualify fail-closed LDAPS or mandatory StartTLS independently, fail over only to trusted hosts, and test expiry, revocation policy and nested groups. Document UID/GID collisions across directories and reject ambiguous login names. Keep lookup bind and enrollment credentials in separately managed provider scopes.

The offline `directory_profile` validator accepts exactly `provider`, `endpoint`, `ca_reference`, and `mapping`. Example fixture `{"provider":"ipa","endpoint":"ldaps://ipa.example.test","ca_reference":"synthetic-ca","mapping":"posix"}`. Other supported fixture provider names are `ldap`, `openldap`, and `ad` with `sid` mapping selected for AD. This fixture exercises shape validation. Certificate verification and directory enrollment require later qualification. [SSSD project documentation](https://sssd.io/docs/) · [FreeIPA documentation](https://www.freeipa.org/page/Documentation)
