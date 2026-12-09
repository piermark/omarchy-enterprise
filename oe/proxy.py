# SPDX-License-Identifier: MIT
"""System-wide HTTP proxy for every account (local and domain).

On Omarchy (Hyprland) there is no desktop proxy setting: browsers (Chrome, Chromium), curl, pacman,
Python and most command-line tools read the http_proxy/https_proxy/no_proxy variables. `enable` writes
them in a marked block of /etc/environment, which pam_env loads for every login (login screen, SSH,
su), and keeps them through sudo with a sudoers drop-in, so `sudo pacman` also uses the proxy. The
drop-in is checked with `visudo -c` and everything is rolled back if the check fails. New values apply
from the next sign-in. `disable` removes the block and the drop-in.

The exceptions (no_proxy) always contain the loopback addresses: the Windows VM and local services
must never go through the proxy. Add the Active Directory domain (".example.com") and the internal
networks: the Active Directory tools speak HTTP to the Windows servers (WinRM) and must reach them
directly. No proxy password is supported (it would be readable by every process of every user).
"""
from __future__ import annotations

import re

ENVIRONMENT = "/etc/environment"
SUDOERS = "/etc/sudoers.d/50-omarchy-enterprise-proxy"
BEGIN = "# BEGIN omarchy-enterprise proxy"
END = "# END omarchy-enterprise proxy"
VARIABLES = ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "no_proxy", "NO_PROXY")
LOOPBACK = ("localhost", "127.0.0.1", "::1")
DEFAULT_EXCEPTIONS = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")

HOST = re.compile(r"(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*")
EXCEPTION = re.compile(r"[A-Za-z0-9*.:\[\]/-]{1,253}")


def check(host, port, exceptions):
    """Returns (host, port, exceptions) cleaned, or raises ValueError."""
    host = (host or "").strip()
    if not HOST.fullmatch(host):
        raise ValueError(f"unexpected proxy host: {host!r}")
    try:
        port = int(str(port).strip())
    except ValueError:
        raise ValueError(f"unexpected proxy port: {port!r}") from None
    if not 1 <= port <= 65535:
        raise ValueError(f"unexpected proxy port: {port}")
    clean = list(LOOPBACK)
    for item in exceptions:
        item = item.strip()
        if not item:
            continue
        if not EXCEPTION.fullmatch(item):
            raise ValueError(f"unexpected exception: {item!r}")
        if item not in clean:
            clean.append(item)
    return host, port, clean


def block(host, port, exceptions):
    host, port, exceptions = check(host, port, exceptions)
    url = f"http://{host}:{port}"
    bypass = ",".join(exceptions)
    lines = [BEGIN, "# Written by `omarchy-enterprise services-apply proxy`; applies from the next sign-in."]
    lines += [f"{name}={url}" for name in VARIABLES[:4]]
    lines += [f"{name}={bypass}" for name in VARIABLES[4:]]
    return "\n".join(lines + [END]) + "\n"


def without_block(text):
    text = re.sub(rf"\n?{re.escape(BEGIN)}\n.*?{re.escape(END)}\n?", "\n", text, flags=re.S)
    return text.rstrip("\n") + "\n" if text.strip() else ""


def with_block(text, host, port, exceptions):
    base = without_block(text)
    defined = [name for name in VARIABLES if re.search(rf"^\s*{name}\s*=", base, flags=re.M)]
    if defined:
        raise ValueError(f"{ENVIRONMENT} already sets {', '.join(defined)}: remove those lines by hand first")
    return (base + "\n" if base else "") + block(host, port, exceptions)


def render_sudoers():
    return ("# Omarchy Enterprise: keep the proxy settings through sudo (pacman, curl). Written by\n"
            "# `omarchy-enterprise services-apply proxy enable`; removed by `... proxy disable`.\n"
            f'Defaults env_keep += "{" ".join(VARIABLES)}"\n')


def parse(text):
    match = re.search(rf"{re.escape(BEGIN)}\n(.*?){re.escape(END)}", text, flags=re.S)
    if not match:
        return None
    values = dict(re.findall(r"^(\w+)=(.*)$", match.group(1), flags=re.M))
    url = re.fullmatch(r"http://([^:/]+):(\d+)", values.get("http_proxy", ""))
    if not url:
        return None
    return {"host": url.group(1), "port": int(url.group(2)),
            "exceptions": [item for item in values.get("no_proxy", "").split(",") if item]}


LOGIN_SCREEN_CONF = "/etc/omarchy-enterprise/login-screen.conf"


def suggested_exceptions(host):
    """Loopback, private networks and, when known, the Active Directory domain."""
    items = list(LOOPBACK)
    conf = host.path(LOGIN_SCREEN_CONF)
    if conf.exists():
        match = re.search(r"^domain_suffix=([A-Za-z0-9.-]+)$", conf.read_text(encoding="utf-8"), flags=re.M)
        if match:
            items.append("." + match.group(1))
    return items + list(DEFAULT_EXCEPTIONS)


def status(host):
    environment = host.path(ENVIRONMENT)
    text = environment.read_text(encoding="utf-8") if environment.exists() else ""
    current = parse(text)
    return {"enabled": current is not None, "sudo": host.path(SUDOERS).exists(),
            **(current or {"host": "", "port": 3128, "exceptions": suggested_exceptions(host)})}


def _apply(host, write, restore, ok, changes):
    done, lines = [], []
    try:
        for path, content, mode in changes:
            target = host.path(path)
            if content is None:
                if target.exists():
                    saved = target.read_bytes()
                    target.unlink()
                    done.append((path, (saved, mode)))
                    lines.append(f"removed {path}")
                continue
            done.append((path, write(host, path, content, mode)))
            lines.append(f"wrote {path}")
        result = host.run("visudo", "-c")
        if not ok(result):
            raise RuntimeError(f"visudo -c rejected the sudoers files: {(result.stderr or result.stdout or '').strip()[:300]}")
        lines.append("visudo -c: ok")
    except Exception:
        for path, backup in reversed(done):
            if isinstance(backup, tuple):
                host.path(path).write_bytes(backup[0])
                host.path(path).chmod(backup[1])
            else:
                restore(host, path, backup)
        raise
    return lines


def enable(host, write, restore, ok, proxy_host, port, exceptions):
    proxy_host, port, exceptions = check(proxy_host, port, exceptions)
    environment = host.path(ENVIRONMENT)
    current = environment.read_text(encoding="utf-8") if environment.exists() else ""
    changes = [(ENVIRONMENT, with_block(current, proxy_host, port, exceptions), 0o644),
               (SUDOERS, render_sudoers(), 0o440)]
    lines = _apply(host, write, restore, ok, changes)
    lines.append(f"proxy http://{proxy_host}:{port} for every account from the next sign-in; "
                 f"direct: {', '.join(exceptions)}")
    return lines


def disable(host, write, restore, ok):
    environment = host.path(ENVIRONMENT)
    changes = []
    if environment.exists() and BEGIN in environment.read_text(encoding="utf-8"):
        changes.append((ENVIRONMENT, without_block(environment.read_text(encoding="utf-8")), 0o644))
    changes.append((SUDOERS, None, 0o440))
    lines = _apply(host, write, restore, ok, changes)
    lines.append("no proxy from the next sign-in")
    return lines
