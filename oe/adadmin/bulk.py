# SPDX-License-Identifier: MIT
"""Bulk work for Users and computers: CSV export/import, operations on many objects, the operations log.

The operations log records who changed what (time, signed-in principal, domain controller, operation,
object, result) in the administrator's own state folder, file mode 0600. It never records values: no
passwords, no attribute contents.
"""
from __future__ import annotations

import csv
import io
import json
import os
import secrets
import time
from pathlib import Path

from . import AdminError
from ..control_center.localization import _

EXPORT_COLUMNS = ("name", "type", "account", "description", "disabled", "locked", "dn")
IMPORT_COLUMNS = ("account", "given_name", "surname", "display_name", "password", "upn_suffix", "description",
                  "must_change", "disabled", "groups")
MAX_IMPORT = 2000
TRUE = {"1", "yes", "true", "si", "sì", "y", "x"}


def export_csv(entries):
    """The listed objects as CSV text (no secrets: the list has none)."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(EXPORT_COLUMNS)
    for e in entries:
        writer.writerow([_cell(e.get("name", "")), e.get("kind", ""), _cell(e.get("account", "")),
                         _cell(e.get("description", "")), "yes" if e.get("disabled") else "",
                         "yes" if e.get("locked") else "", _cell(e.get("dn", ""))])
    return out.getvalue()


def _cell(value):
    """Spreadsheet formula injection: a cell starting with = + - @ is quoted with an apostrophe."""
    value = str(value)
    return "'" + value if value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


def import_template():
    return ",".join(IMPORT_COLUMNS) + "\n" + "jdoe,John,Doe,,,example.com,Sales,yes,,Sales Team;VPN Users\n"


def parse_users(text):
    """Rows for new users. Returns (rows, problems); problems are (line, message). Nothing is created here."""
    if text.startswith("﻿"):
        text = text[1:]
    sample = text[:2048]
    delimiter = ";" if sample.count(";") > sample.count(",") and "account;" in sample.replace(" ", "") else ","
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    header = [h.strip().lower() for h in (reader.fieldnames or [])]
    if "account" not in header:
        raise AdminError(_("The CSV file needs an “account” column (see the template)"))
    unknown = sorted(set(header) - set(IMPORT_COLUMNS))
    rows, problems, seen = [], [], set()
    for number, raw in enumerate(reader, start=2):
        if number - 1 > MAX_IMPORT:
            raise AdminError(_("At most %d users per file") % MAX_IMPORT)
        row = {k.strip().lower(): (v or "").strip() for k, v in raw.items() if k}
        if not any(row.values()):
            continue
        account = row.get("account", "")
        if not account:
            problems.append((number, _("the account is empty")))
            continue
        if account.lower() in seen:
            problems.append((number, _("%s appears twice") % account))
            continue
        seen.add(account.lower())
        rows.append({"line": number, "account": account, "given": row.get("given_name", ""),
                     "surname": row.get("surname", ""), "display": row.get("display_name", ""),
                     "password": row.get("password", ""), "upn_suffix": row.get("upn_suffix", ""),
                     "description": row.get("description", ""),
                     "must_change": row.get("must_change", "yes").lower() in TRUE or not row.get("must_change"),
                     "disabled": row.get("disabled", "").lower() in TRUE,
                     "groups": [g.strip() for g in row.get("groups", "").split(";") if g.strip()]})
    return rows, problems + ([(1, _("ignored columns: %s") % ", ".join(unknown))] if unknown else [])


def create_users(directory, parent_dn, rows, progress=None):
    """Creates the users one by one; one failure does not stop the others.

    A row without a password gets a random one and is created DISABLED: an administrator resets the
    password before enabling it (the random password is never shown or stored).
    Returns [(account, ok, message)].
    """
    results = []
    groups_cache = {}
    for index, row in enumerate(rows):
        if progress:
            progress(index, len(rows))
        password, disabled, note = row["password"], row["disabled"], ""
        if not password:
            password, disabled = _random_password(), True
            note = _("no password in the file: created disabled, reset the password to enable it")
        try:
            dn = directory.create_user(parent_dn, row["account"], password, given=row["given"], surname=row["surname"],
                                       display=row["display"], upn_suffix=row["upn_suffix"],
                                       must_change=row["must_change"], disabled=disabled)
            if row["description"]:
                directory.modify(dn, {"description": row["description"]})
            missing = []
            for name in row["groups"]:
                group = groups_cache.get(name.lower()) or _find_group(directory, name)
                if group is None:
                    missing.append(name)
                    continue
                groups_cache[name.lower()] = group
                directory.set_membership(group, dn, True)
            if missing:
                note = "; ".join(filter(None, [note, _("groups not found: %s") % ", ".join(missing)]))
            results.append((row["account"], True, note or _("created")))
        except AdminError as error:
            results.append((row["account"], False, str(error)))
        finally:
            del password
    return results


def _find_group(directory, name):
    try:
        found = [e for e in directory.search(name) if e["kind"] == "group"]
    except AdminError:
        return None
    exact = [e for e in found if name.lower() in (e["name"].lower(), e.get("account", "").lower())]
    return exact[0]["dn"] if len(exact) == 1 else None


def _random_password():
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789!#%+-.,;@_=?*"
    while True:
        value = "".join(secrets.choice(alphabet) for _ in range(24))
        if any(c.isupper() for c in value) and any(c.islower() for c in value) and any(c.isdigit() for c in value):
            return value


# Operations on many objects: (key, label, kinds it applies to)
OPERATIONS = {
    "enable": ("user", "computer"), "disable": ("user", "computer"), "unlock": ("user",),
    "must_change": ("user",), "move": None, "add_to_group": ("user", "computer", "group", "contact"),
    "remove_from_group": ("user", "computer", "group", "contact"), "delete": None,
}


def apply_many(directory, entries, operation, target=None):
    """Runs one operation on every selected object; returns [(name, ok, message)]."""
    if operation not in OPERATIONS:
        raise AdminError(_("Unknown operation"))
    kinds = OPERATIONS[operation]
    results = []
    for entry in entries:
        if kinds and entry["kind"] not in kinds:
            results.append((entry["name"], False, _("not possible for this kind of object")))
            continue
        if target and operation in ("add_to_group", "remove_from_group") and entry["dn"].lower() == target.lower():
            results.append((entry["name"], False, _("a group cannot be a member of itself")))
            continue
        try:
            dn = entry["dn"]
            if operation in ("enable", "disable"):
                directory.set_enabled(dn, operation == "enable")
            elif operation == "unlock":
                directory.unlock(dn)
            elif operation == "must_change":
                directory.set_account_options(dn, {"must_change": True})
            elif operation == "move":
                directory.move(dn, target)
            elif operation in ("add_to_group", "remove_from_group"):
                directory.set_membership(target, dn, operation == "add_to_group")
            elif operation == "delete":
                directory.delete(dn)
            results.append((entry["name"], True, _("done")))
        except AdminError as error:
            results.append((entry["name"], False, str(error)))
    return results


class OperationsLog:
    """JSON lines in ~/.local/state/omarchy-enterprise/ad-operations.log (0600), newest last."""

    def __init__(self, path=None, principal="", dc=""):
        base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
        self.path = Path(path) if path else base / "omarchy-enterprise" / "ad-operations.log"
        self.principal, self.dc = principal, dc

    def record(self, operation, target, ok, message=""):
        entry = {"time": int(time.time()), "principal": self.principal, "dc": self.dc, "operation": operation,
                 "target": str(target)[:512], "ok": bool(ok)}
        if not ok:
            entry["error"] = str(message)[:300]
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            descriptor = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with os.fdopen(descriptor, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            pass  # the log must never stop an administrator's change

    def entries(self, limit=500):
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()[-limit:]
        except OSError:
            return []
        out = []
        for line in reversed(lines):
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out


# Directory methods that change AD, and which argument names the object
LOGGED = {"modify": 0, "create_user": 1, "reset_password": 0, "set_enabled": 0, "unlock": 0, "create_group": 1,
          "set_membership": 0, "create_computer": 1, "create_ou": 1, "move": 0, "rename": 0, "delete": 0,
          "set_account_options": 0, "laps_reset": 0, "set_attribute": 0, "add_access": 0, "remove_access": 0}


def attach_log(directory, log):
    """Wraps the directory's changing methods so each call is recorded (operation, object, result)."""
    for name, position in LOGGED.items():
        method = getattr(directory, name, None)
        if method is None or getattr(method, "_logged", False):
            continue

        def wrapper(*args, _method=method, _name=name, _position=position, **kwargs):
            target = args[_position] if len(args) > _position else ""
            if _name == "set_membership" and len(args) > 1:
                target = f"{args[1]} → {args[0]} ({'add' if (args[2] if len(args) > 2 else kwargs.get('add', True)) else 'remove'})"
            elif _position == 1 and args:
                target = f"{args[1] if len(args) > 1 else ''} in {args[0]}"
            try:
                result = _method(*args, **kwargs)
            except Exception as error:
                log.record(_name, target, False, error)
                raise
            log.record(_name, target, True)
            return result

        wrapper._logged = True
        setattr(directory, name, wrapper)
    return directory
