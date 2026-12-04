# SPDX-License-Identifier: MIT
"""Read-only, redacted projections of existing recovery records."""
from collections import Counter
from dataclasses import dataclass
import json
import os
from pathlib import Path

from . import bookmarks, deployment, operational, operational_cups, pilot_session, state


@dataclass(frozen=True)
class FileChange:
    name: str
    current: bool | None
    restored: bool | None
    action: str


@dataclass(frozen=True)
class Preview:
    status: str
    administrator: bool
    files: tuple = ()
    current: int | None = None
    restored: int | None = None
    removed: int | None = None
    added: int | None = None
    external: bool | None = None
    ownership: bool | None = None
    default_changes: bool = False


def configuration(store):
    """Inspect an accessible operational transaction store without taking its write lock."""
    try:
        store.validate_directory()
        history = store.history()
        pending = store.read_record(store.journal)
        current = store.snapshot()
        # A change while reading makes this sample unsuitable for comparison.
        if (history != store.history() or pending != store.read_record(store.journal)
                or current != store.snapshot()):
            return Preview("changed", True)
        checkpoint = store.rollback_checkpoint(history)
    except (OSError, ValueError, RecursionError):
        return Preview("restricted", True)

    expected = history["after"] if history else store.empty
    external = current != expected
    if pending is not None:
        try:
            store.recovery_state(pending)
            external = False
        except (OSError, ValueError, RecursionError):
            external = True
    target = checkpoint["before"] if checkpoint else None
    files = tuple(FileChange(
        name, current[name] is not None, None if target is None else target[name] is not None,
        "unknown" if target is None else "unchanged" if current[name] == target[name]
        else "remove" if target[name] is None else "restore",
    ) for name in sorted(store.names))
    status = "pending" if pending is not None else "available" if checkpoint else "missing"
    return Preview(status, True, files=files, external=external)


def _bookmark_sample(config, operational_bookmarks):
    book, ledger = bookmarks.locations(config, operational=operational_bookmarks)
    if os.path.lexists(state.Store(ledger).journal):
        return Preview("pending", False), None
    raw = state.read(ledger / pilot_session.BACKUP, private=True, limit=4194304)
    current = bookmarks.snapshot(book, ledger, limit=1048576)
    if raw is None:
        return Preview("missing", False, current=len(current[1])), current
    checkpoint = json.loads(raw)
    for key in ("expected", "owned_before", "restore", "rollback_target"):
        if key != "rollback_target" or key in checkpoint:
            bookmarks.validate_managed(checkpoint[key])
    original, managed = current
    if len(managed) > 256 or len(checkpoint['restore']) > 256:
        raise ValueError("Bookmark comparison exceeds its limit")
    lines = Counter(original.splitlines(keepends=True))
    external = (original != checkpoint["bookmarks_before"] if managed == checkpoint["owned_before"]
                and managed != checkpoint["expected"] else
                any(lines[line] != 1 for line in managed))
    try:
        no_change, resources = pilot_session.bookmark_rollback_target(checkpoint, current)
    except pilot_session.BookmarkOwnershipConflict:
        return Preview("conflict", False, current=len(managed), external=external, ownership=True), current
    try:
        bookmarks.peer_ownership(book, ledger, managed, limit=1048576)
        _, desired = current if no_change else bookmarks.planned_merge(
            book, ledger, current, resources, limit=1048576)
    except ValueError:
        return Preview("conflict", False, current=len(managed), external=external, ownership=True), current
    return Preview("available", False, current=len(managed), restored=len(desired),
                   removed=len(set(managed) - set(desired)), added=len(set(desired) - set(managed)),
                   external=external, ownership=False), (raw, current, desired)


def managed_bookmarks(config=None, *, operational_bookmarks=False):
    try:
        first = _bookmark_sample(config, operational_bookmarks)
        second = _bookmark_sample(config, operational_bookmarks)
        return first[0] if first == second else Preview("changed", False)
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return Preview("restricted", False)


def cups(journal, adapter):
    """Project an accessible CUPS receipt and existing read-only plans."""
    try:
        receipt = journal.read()
        if receipt is None or receipt == {"status": "complete", "operation": "rollback"}:
            return Preview("missing", True)
        if receipt.get("status") != "complete":
            return Preview("pending", True)
        transition = receipt.get("last_update")
        if transition is not None:
            adapter.update_plan(receipt, transition["queue"], transition["after"], transition["before"], undo=True)
            result = Preview("available", True, restored=1)
        else:
            plan = adapter.rollback_plan(receipt)
            options = [command[-2] for command in plan["commands"]]
            result = Preview("available", True, removed=options.count("-x"),
                             default_changes="-d" in options)
        return result if receipt == journal.read() else Preview("changed", True)
    except (OSError, KeyError, TypeError, RecursionError):
        return Preview("restricted", True)
    except ValueError:
        return Preview("review", True)


def desktop(config=None):
    # System receipts are administrator-owned. The desktop does not request elevation.
    return {
        "configuration": Preview("restricted", True, files=tuple(
            FileChange(name, None, None, "unknown") for name in sorted(operational.Deployment.names))),
        "bookmarks": managed_bookmarks(config, operational_bookmarks=True),
        "legacy_bookmarks": managed_bookmarks(config),
        "cups": Preview("restricted", True),
    }


def system():
    """Trusted administrator review of system-owned state."""
    operational.administrator()
    try:
        files = configuration(operational.Deployment())
    except (OSError, ValueError):
        files = Preview("restricted", True)
    try:
        directory = deployment.safe_path(Path("/"), f"{operational.LEDGER}/external", directory=True)
        journal = operational.ExternalJournal(directory, "cups")
        queues = cups(journal, operational_cups.Cups())
    except (OSError, ValueError):
        queues = Preview("restricted", True)
    return {"configuration": files, "cups": queues}
