# Collaboration roadmap

| Capability | Planned workflow | Acceptance |
| --- | --- | --- |
| CalDAV | Discover calendar collections and hand verified metadata to a qualified desktop client. | Recurrence, timezone, ETags, conflicts, offline sync. |
| CardDAV | Discover address books and configure a client that supports contacts. | vCard formats, update conflicts, deletion and read-only books. |
| Nextcloud | Support standard DAV discovery and approved endpoint paths. | Confirm supported auth modes, client compatibility and redirects across supported server versions. |
| Shared calendars | Honor server collection ACLs and sharing roles. | Verify owner, delegated editor and read-only behavior, removal and reconnect. |
| Account profiles | Save display label, approved HTTPS origin, collection IDs and application preference. | Minimal metadata with per-user access and removal. |
| Credentials | Use the desktop application's credential storage or Secret Service in the user's session. | No credentials in profile files, logs, previews or child command arguments. |
| Certificate validation | Verify hostname and chain, honor approved organizational trust, reject cross-origin credential forwarding. | Negative tests for expired/untrusted certificates, wrong hosts and discovery redirects. |

Elevate only administrator-owned policy and trust anchor management. The user remains in control of account sign-in and per-application authorization. Consider Evolution and KDE Kontact first, and qualify more clients independently. Plan fixture-based capability tests before endpoint contact. [Nextcloud Groupware user documentation](https://docs.nextcloud.com/server/stable/user_manual/en/groupware/index.html) · [Nextcloud CardDAV](https://docs.nextcloud.com/server/stable/admin_manual/groupware/contacts.html)
