# SPDX-License-Identifier: MIT
"""The confirmation shown before a Windows program or installer opens from a file, and the system log of what
was opened with Windows.

The window shows the file's name and folder, its SHA-256 and its Authenticode signature; it never says whether
Wine or the Windows VM will run it. A program changed after it was signed is not opened at all.
The log goes to the system journal (identifier omarchy-enterprise-open; journald adds the user's uid itself, which
a program cannot forge): what was opened, by whom, its SHA-256, its signature, the user's answer and where it ran.
"""
from __future__ import annotations

import os
import syslog
from getpass import getuser

LOG_IDENT = "omarchy-enterprise-open"


def _quote(value):
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ") + '"'


def log(event, path, *, digest="", signature=None, **fields):
    """One line in the system journal: event=… user=… file=… sha256=… signature=… signer=… and fields."""
    parts = [f"event={event}", f"user={_quote(getuser())}", f"file={_quote(path)}"]
    if digest:
        parts.append(f"sha256={digest}")
    if signature is not None:
        parts.append(f"signature={signature.get('status', '')}")
        if signature.get("signer"):
            parts.append(f"signer={_quote(signature['signer'])}")
    parts += [f"{key}={_quote(value)}" for key, value in fields.items() if value not in (None, "")]
    syslog.openlog(LOG_IDENT, syslog.LOG_PID, syslog.LOG_USER)
    syslog.syslog(syslog.LOG_NOTICE, " ".join(parts))
    syslog.closelog()


def describe(signature):
    """(level, headline, details) of a signature for people: level is ok, warning or error."""
    from .control_center.localization import _
    status = signature.get("status")
    when = signature.get("signed_at")
    when = when.astimezone().strftime("%d/%m/%Y %H:%M") if when else ""
    details = []
    if signature.get("signer"):
        details.append(_("Signed by: %s") % signature["signer"])
    if signature.get("issuer"):
        details.append(_("Certificate issued by: %s") % signature["issuer"])
    if signature.get("root"):
        details.append(_("Root authority: %s") % signature["root"])
    if when:
        details.append(_("Signed on: %s") % when)
    if status == "valid":
        return "ok", _("Valid digital signature"), details
    if status == "untrusted":
        return "warning", _("Intact signature from an authority this PC does not know"), details
    if status == "unsigned":
        return "warning", _("The program has no digital signature"), details
    if status == "invalid":
        reason = signature.get("reason") or ""
        if "not a Windows program" in reason:
            return "error", _("The file is not a valid Windows program: it will not be opened"), details
        if "changed after" in reason:
            return "error", _("The program was changed after it was signed: it will not be opened"), details
        return "error", _("The digital signature is not valid: it will not be opened"), details
    if "PowerShell" in (signature.get("reason") or ""):
        return "warning", _("Windows checks the script's signature when it runs (execution policy)"), details
    return "warning", _("The signature of this kind of file is not checked"), details


def blocked(signature):
    return signature is not None and signature.get("status") == "invalid"


def ask(path, digest, signature):
    """Shows the confirmation window and waits for the answer: True to open. Without a display: False."""
    if not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
        return False
    try:
        import gi
        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Adw, GLib, Gtk
        Adw.init()
    except (ImportError, ValueError, RuntimeError):
        return False
    from .control_center.localization import _

    level, headline, details = describe(signature)
    answer = {"open": False}
    loop = GLib.MainLoop()

    def label(text, *classes, select=False):
        widget = Gtk.Label(label=text, xalign=0, wrap=True, selectable=select)
        widget.set_wrap_mode(2)  # Pango.WrapMode.WORD_CHAR: a SHA-256 wraps anywhere
        for name in classes:
            widget.add_css_class(name)
        return widget

    def show():
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.append(label(_("Folder: %s") % str(path.parent), "dim-label", select=True))
        box.append(label("SHA-256", "heading"))
        box.append(label(digest, "monospace", select=True))
        box.append(label(_("Signature"), "heading"))
        icon = {"ok": "emblem-ok-symbolic", "warning": "dialog-warning-symbolic", "error": "dialog-error-symbolic"}[level]
        row = Gtk.Box(spacing=8)
        image = Gtk.Image.new_from_icon_name(icon)
        image.add_css_class({"ok": "success", "warning": "warning", "error": "error"}[level])
        row.append(image)
        row.append(label(headline, {"ok": "success", "warning": "warning", "error": "error"}[level]))
        box.append(row)
        for line in details:
            box.append(label(line, select=True))
        script = path.suffix.lower() == ".ps1"
        dialog = Adw.MessageDialog(modal=True, heading=_("Open %s?") % path.name,
                                   body=_("A PowerShell script is about to run in Windows. Open it only if you trust "
                                          "where it comes from.") if script else
                                   _("A Windows program is about to start. Open it only if you trust where it "
                                     "comes from."))
        dialog.set_extra_child(box)
        if blocked(signature):
            dialog.set_body(_("This program cannot be opened."))
            dialog.add_response("cancel", _("Close"))
        else:
            dialog.add_response("cancel", _("Cancel"))
            dialog.add_response("open", _("Open"))
            dialog.set_response_appearance("open", Adw.ResponseAppearance.SUGGESTED if level == "ok"
                                           else Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")  # Enter alone does not start a program
        dialog.set_close_response("cancel")

        def respond(_dialog, response):
            answer["open"] = response == "open"
            loop.quit()

        dialog.connect("response", respond)
        dialog.present()
        return False

    GLib.idle_add(show)
    loop.run()
    return answer["open"]
