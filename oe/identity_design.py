# SPDX-License-Identifier: MIT
"""Offline validators for synthetic architecture examples. No configuration renderer."""
from datetime import date
import re


def directory_profile(document):
    required = {"provider", "endpoint", "ca_reference", "mapping"}
    if not isinstance(document, dict) or document.keys() != required:
        raise ValueError("Expected a directory profile without credentials")
    provider = document["provider"]
    endpoint = document["endpoint"]
    mapping = document["mapping"]
    if provider not in ("ldap", "openldap", "ipa", "ad"):
        raise ValueError("Unknown provider")
    if not isinstance(endpoint, str) or not re.fullmatch(
            r"ldaps://[a-z0-9-]{1,63}\.example\.test(?::636)?", endpoint):
        raise ValueError("Expected an LDAPS fixture endpoint")
    if document["ca_reference"] != "synthetic-ca":
        raise ValueError("A fixture trust anchor reference is required")
    if mapping != ("sid" if provider == "ad" else "posix"):
        raise ValueError("Unexpected mapping strategy")
    return provider, mapping


def agent_policy(document, *, today):
    required = {"agent", "owner", "expires", "revoked", "grants"}
    if not isinstance(document, dict) or document.keys() != required:
        raise ValueError("Expected a synthetic agent policy")
    for key, kind in (("agent", "agent"), ("owner", "human")):
        if not isinstance(document[key], str) or not re.fullmatch(
                rf"synthetic-{kind}-[a-z0-9-]{{1,32}}", document[key]):
            raise ValueError("Expected separate synthetic identities")
    if type(document["revoked"]) is not bool or type(today) is not date:
        raise ValueError("Invalid revocation or evaluation date")
    expiry = document["expires"]
    if not isinstance(expiry, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", expiry):
        raise ValueError("Expected an ISO expiry date")
    expiry = date.fromisoformat(expiry)
    grants = document["grants"]
    if not isinstance(grants, list) or not 1 <= len(grants) <= 16:
        raise ValueError("Expected explicit resource grants")
    resources = set()
    for grant in grants:
        if not isinstance(grant, dict) or grant.keys() != {"resource", "action", "approval"}:
            raise ValueError("Invalid resource grant")
        resource, action, approval = (grant[key] for key in ("resource", "action", "approval"))
        if (not isinstance(resource, str) or not re.fullmatch(r"fixture/[a-z0-9-]{1,32}", resource)
                or action not in ("read", "write") or approval != ("human" if action == "write" else "none")
                or (resource, action) in resources):
            raise ValueError("Invalid scope or approval boundary")
        resources.add((resource, action))
    return ("inactive" if document["revoked"] or expiry <= today else "reviewable")
