# SPDX-License-Identifier: MIT
"""Active Directory administration from Omarchy (an RSAT counterpart).

Users and computers, DNS, DHCP and a read-only view of Group Policy, managed with the signed-in
administrator's Kerberos ticket: Samba's Python bindings speak LDAP (sealed) and the DNS server RPC
to the domain controllers, and Windows DHCP servers are reached through WinRM with Kerberos. Nothing
is stored: no password, no ticket outside the user's own credential cache. Active Directory decides
what the account may change, as it does for RSAT.
"""


class AdminError(Exception):
    """A message meant for the administrator (no secrets)."""
