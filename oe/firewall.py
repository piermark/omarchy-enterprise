# SPDX-License-Identifier: MIT
"""Firewall (ufw) for the Control Center: list, allow, delete, turn on and off.

The state is read from ufw's own files (/etc/ufw/ufw.conf, /etc/default/ufw, user.rules and user6.rules),
which are readable without privileges, so the page shows the rules without asking for a password.
Changes go through the `ufw` command as root (services-apply firewall, via pkexec): `allow` adds one
rule for a service (Remote Desktop 3389/tcp, SSH 22/tcp) or a port, from one address or network to
this PC; `delete` removes a rule given by its exact specification (never by number, which shifts).
Every value is checked before it reaches ufw. Rules added here carry the comment
"omarchy-enterprise: <service>".
"""
from __future__ import annotations

import ipaddress
import re

UFW_CONF = "/etc/ufw/ufw.conf"
DEFAULTS = "/etc/default/ufw"
RULE_FILES = ("/etc/ufw/user.rules", "/etc/ufw/user6.rules")
SERVICES = {"rdp": ("tcp", "3389"), "ssh": ("tcp", "22")}
ACTIONS = ("allow", "deny", "reject", "limit")
PROTOCOLS = ("tcp", "udp", "any")
ANY = ("0.0.0.0/0", "::/0", "any")
PORT = re.compile(r"[0-9]{1,5}(?::[0-9]{1,5})?")
COMMENT_PREFIX = "omarchy-enterprise: "


def _read(host, path):
    try:
        return host.path(path).read_text(encoding="utf-8")
    except OSError:
        return None


def _setting(text, name):
    for line in (text or "").splitlines():
        key, _, value = line.partition("=")
        if key.strip() == name:
            return value.strip().strip('"')
    return ""


def check_port(port):
    port = str(port).strip()
    if not PORT.fullmatch(port):
        raise ValueError(f"unexpected port: {port!r}")
    numbers = [int(part) for part in port.split(":")]
    if not all(1 <= number <= 65535 for number in numbers) or (len(numbers) == 2 and numbers[0] >= numbers[1]):
        raise ValueError(f"unexpected port: {port!r}")
    return port


def check_address(address):
    """'any', an IPv4/IPv6 address or a network; returns it normalised."""
    address = (address or "").strip()
    if address.lower() in ("", "any"):
        return "any"
    try:
        network = ipaddress.ip_network(address, strict=False)
    except ValueError:
        raise ValueError(f"unexpected address: {address!r}") from None
    if network.prefixlen == 0:
        return "any"
    return str(network.network_address) if network.num_addresses == 1 else str(network)


def _parse(line):
    """One '### tuple ###' line of user.rules: action proto dport dst sport src direction [comment=hex]."""
    fields = line.split()[3:]
    comment = ""
    if fields and fields[-1].startswith("comment="):
        try:
            comment = bytes.fromhex(fields.pop()[8:]).decode("utf-8", "replace")
        except ValueError:
            comment = ""
    if len(fields) != 7 or fields[0] not in ACTIONS or fields[1] not in PROTOCOLS:
        # Application profiles and other forms: shown, not editable here.
        return {"text": " ".join(fields), "comment": comment, "editable": False}
    action, proto, dport, dst, sport, src, direction = fields
    normal = lambda value: "any" if value in ANY else value
    return {"action": action, "proto": proto, "port": dport, "to": normal(dst), "from_port": sport,
            "from": normal(src), "direction": direction, "comment": comment,
            "editable": direction == "in" and sport == "any" and dport != "any",
            "managed": comment.startswith(COMMENT_PREFIX)}


def status(host):
    conf, defaults = _read(host, UFW_CONF), _read(host, DEFAULTS)
    rules, seen = [], set()
    for path in RULE_FILES:
        for line in (_read(host, path) or "").splitlines():
            if line.startswith("### tuple ###"):
                rule = _parse(line)
                key = tuple(sorted((k, str(v)) for k, v in rule.items()))
                if key not in seen:  # ufw writes "any to any" rules once per address family
                    seen.add(key)
                    rules.append(rule)
    return {"installed": conf is not None, "enabled": _setting(conf, "ENABLED") == "yes",
            "default_input": (_setting(defaults, "DEFAULT_INPUT_POLICY") or "unknown").lower(), "rules": rules}


def _spec(proto, source, destination, port):
    args = []
    if proto != "any":
        args += ["proto", proto]
    return args + ["from", source, "to", destination, "port", port]


def allow(host, ok, *, service=None, port=None, proto="tcp", source="any", destination="any", label=None):
    if service:
        if service not in SERVICES:
            raise ValueError(f"unknown service: {service!r}")
        proto, port = SERVICES[service]
        default_label = service
    else:
        if proto not in PROTOCOLS:
            raise ValueError(f"unexpected protocol: {proto!r}")
        port = check_port(port)
        default_label = f"port {port}"
        if ":" in port and proto == "any":
            raise ValueError("a port range needs tcp or udp")
    label = label or default_label
    source, destination = check_address(source), check_address(destination)
    result = host.run("ufw", "allow", *_spec(proto, source, destination, port), "comment", COMMENT_PREFIX + label)
    if not ok(result):
        raise RuntimeError(f"ufw refused the rule: {(result.stderr or result.stdout).strip()[-300:]}")
    return [f"allowed {label} ({proto} {port}) from {source} to {destination}: {(result.stdout or '').strip()}"]


def delete(host, ok, *, action, proto, port, source, destination):
    if action not in ACTIONS or proto not in PROTOCOLS:
        raise ValueError("unexpected rule")
    port = check_port(port)
    source, destination = check_address(source), check_address(destination)
    result = host.run("ufw", "--force", "delete", action, *_spec(proto, source, destination, port))
    if not ok(result):
        raise RuntimeError(f"ufw could not delete the rule: {(result.stderr or result.stdout).strip()[-300:]}")
    return [f"deleted {action} {proto} {port} from {source} to {destination}: {(result.stdout or '').strip()}"]


def turn(host, ok, on):
    result = host.run("ufw", "--force", "enable") if on else host.run("ufw", "disable")
    if not ok(result):
        raise RuntimeError(f"ufw: {(result.stderr or result.stdout).strip()[-300:]}")
    return [(result.stdout or "").strip() or ("firewall on" if on else "firewall off")]
