# SPDX-License-Identifier: MIT
"""Control Center: the real Remote Desktop service (oe-rdp), LDAP directory, contacts and calendars.

Settings are edited here, validated by oe.enterprise_services, and applied by
`omarchy-enterprise services-apply` through pkexec (administrator authentication). Non-secret
drafts are kept in ~/.config/omarchy-enterprise/services/; the LDAP bind password is passed to the
privileged command on standard input and never stored by the Control Center.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from gi.repository import Adw, Gio, GLib, Gtk

from .. import enterprise_services as es
from . import admin_auth
from .localization import _
from .widgets import button, dialog, label, scrolled_text

ADMIN_COMMAND = "/usr/bin/omarchy-enterprise"
PKEXEC = "/usr/bin/pkexec"


def drafts_dir():
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "omarchy-enterprise" / "services"


def load_draft(name):
    try:
        return json.loads((drafts_dir() / f"{name}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def save_draft(name, document):
    directory = drafts_dir()
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = directory / f"{name}.json"
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    os.chmod(path, 0o600)
    return path


def run_admin(args, *, stdin_text=None, timeout=900):
    """Runs services-apply as root through pkexec; returns (ok, output)."""
    try:
        result = admin_auth.run([ADMIN_COMMAND, "services-apply", *args], stdin_text=stdin_text, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as error:
        return False, str(error)
    output = (result.stdout + result.stderr).strip()
    if result.returncode in (126, 127):
        return False, _("Administrator authorization was cancelled or refused.")
    return result.returncode == 0, output


def read_status():
    """Current service state and settings; readable without privileges."""
    from .. import services_apply
    try:
        return services_apply.status(services_apply.Host())
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _section(box, title, description=None):
    rows = Adw.PreferencesGroup(title=title)
    if description:
        rows.set_description(description)
    box.append(rows)
    return rows


def _switch(rows, title, active, subtitle=None):
    row = Adw.SwitchRow(title=title, active=bool(active))
    if subtitle:
        row.set_subtitle(subtitle)
    rows.add(row)
    return row


def _text(rows, title, value=""):
    row = Adw.EntryRow(title=title, text=str(value or ""))
    rows.add(row)
    return row


def _spin(rows, title, value, low, high, subtitle=None):
    row = Adw.SpinRow.new_with_range(low, high, 1)
    row.set_title(title)
    row.set_value(value)
    if subtitle:
        row.set_subtitle(subtitle)
    rows.add(row)
    return row


def _items(text):
    return [item.strip() for item in text.split(",") if item.strip()]


def _result(center, title, ok, output):
    dialog(center.window, title if ok else _("Not applied"), "" if ok else _("Nothing was changed where the check failed."),
           child=scrolled_text(output or _("No output.")))


def _apply_document(center, title, kind, document, *, stdin_text=None, extra=()):
    """Writes the draft, then runs the privileged apply off the UI thread."""
    path = save_draft(kind, document)

    def operation(_token):
        return run_admin([kind, str(path), *extra], stdin_text=stdin_text)

    def done(value):
        ok, output = value
        _result(center, title, ok, output)
        center.refresh()

    center.work(operation, done, cancellable=False)


# ------------------------------------------------------------------------------ Remote Desktop

FIELD_NAMES = {
    "allowed_groups": _("Allowed AD groups"), "max_sessions": _("Maximum sessions"),
    "session_memory_max": _("Memory per session"), "session_cpu_quota": _("CPU per session"),
    "session_tasks_max": _("Processes per session"), "disconnected_timeout_minutes": _("Disconnected timeout"),
    "idle_timeout_minutes": _("Idle timeout"), "seat_resolution": _("Workstation session resolution"),
    "printer_format": _("Print format"),
}


RDP_OFF_WARNING = _("Remote Desktop connections to this computer will stop working: nobody will be able to reach it with mstsc. "
                    "The Windows apps of the VM keep working.")


def incoming_rdp_installed():
    from .. import update_policy
    return update_policy.rdp_installed()


def choose_rdp_package(center, chosen):
    """Asks for the package file of omarchy-enterprise-rdp; chosen(path), or chosen(None) when cancelled."""
    chooser = Gtk.FileDialog(title=_("Package omarchy-enterprise-rdp (.pkg.tar.zst)"))
    filters = Gio.ListStore.new(Gtk.FileFilter)
    packages = Gtk.FileFilter(name=_("Remote Desktop package"))
    packages.add_pattern("omarchy-enterprise-rdp-*.pkg.tar.zst")
    filters.append(packages)
    chooser.set_filters(filters)

    def done(widget, outcome):
        try:
            path = widget.open_finish(outcome).get_path()
        except GLib.Error:
            path = None
        chosen(path)
    chooser.open(center.window, None, done)


def incoming_rdp_option(center, installed):
    """The option itself: on when omarchy-enterprise-rdp is installed."""
    from .. import incoming_rdp, services_apply
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    rows = _section(box, _("Remote Desktop"))
    option = _switch(rows, _("Incoming Remote Desktop (RDP)"), installed,
                     _("On: this computer accepts connections from Windows Remote Desktop (mstsc)") if installed else
                     _("Off: the package omarchy-enterprise-rdp is not installed. The Windows apps of the VM work without it."))

    def confirm(heading, body, action, args, *, destructive=False):
        def answered(_widget, response):
            if response == "confirm":
                _admin_action(center, _("Incoming Remote Desktop (RDP)"), ["incoming-rdp", *args], timeout=1800)
            else:
                center.refresh()  # the switch goes back to the real state
        dialog(center.window, heading, body, action, destructive=destructive).connect("response", answered)

    def turn_on(package):
        confirm(_("Turn on incoming Remote Desktop?"),
                _("Installs omarchy-enterprise-rdp. Settings of a previous installation are kept. From then on hyprland, "
                  "aquamarine and hyprutils hold scheduled updates back.")
                + (("\n\n" + os.path.basename(package)) if package else ""),
                _("Turn on"), ["enable", *(["--package", package] if package else [])])

    def changed(*_args):
        if option.get_active() == installed:
            return
        if installed:
            confirm(_("Turn off incoming Remote Desktop?"),
                    RDP_OFF_WARNING + "\n\n" + _("The package omarchy-enterprise-rdp is removed; its settings are kept for when "
                                                 "it is turned on again. Updates of hyprland, aquamarine and hyprutils are no "
                                                 "longer held back."),
                    _("Turn off"), ["disable"], destructive=True)
            return
        center.work(lambda _token: incoming_rdp.in_repository(services_apply.Host()),
                    lambda found: turn_on(None) if found else choose_rdp_package(
                        center, lambda path: turn_on(path) if path else center.refresh()), cancellable=False)

    option.connect("notify::active", changed)
    return box


def rdp_service(center):
    """The live oe-rdp service: state, settings written to /etc/oe-rdp/oe-rdp.toml, sessions."""
    installed = incoming_rdp_installed()
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
    box.append(incoming_rdp_option(center, installed))
    if not installed:
        return box
    status = read_status() or {}
    current = status.get("document") or load_draft("rdp") or es.RDP_DEFAULTS
    rows = _section(box, _("Access"),
                    _("Windows clients connect with mstsc to this workstation's name (Kerberos, NLA) or to "
                      "its IP address (NTLMv2 verified by the domain, as on Windows). The computer account of "
                      "the domain authenticates the service."))
    enabled = _switch(rows, _("Start automatically"), current.get("enabled_at_boot", True),
                      _("The service starts with the computer"))
    modes = ("workstation", "multisession")
    mode = Adw.ComboRow(title=_("Session mode"),
                        model=Gtk.StringList.new([_("Workstation (like Windows 11 Pro)"),
                                                  _("Multisession (like Windows Server RDS)")]),
                        selected=modes.index(current.get("session_mode", "workstation")))
    rows.add(mode)
    groups = _text(rows, _("Allowed AD groups (comma-separated, e.g. domain users@example.com)"),
                   ", ".join(current.get("allowed_groups", [])))
    resolutions = ("client", "monitor")
    seat_resolution = Adw.ComboRow(
        title=_("Workstation session resolution"),
        subtitle=_("Connecting to the session open at the screen"),
        model=Gtk.StringList.new([_("Client's resolution (physical monitors off)"),
                                  _("Physical monitor's resolution")]),
        selected=resolutions.index(current.get("seat_resolution", "client")))
    rows.add(seat_resolution)
    single = _switch(rows, _("One session per user"), current.get("single_session_per_user", True),
                     _("A user who is already signed in gets the same session back"))
    by_ip = _switch(rows, _("Allow connections by IP address"), current.get("allow_ip_logon", True),
                    _("mstsc then uses NTLMv2, verified by a domain controller; NTLMv1 is never accepted"))
    drives = _switch(rows, _("Client drives"), current.get("drive_redirection", True),
                     _("Drives the user shares in mstsc appear in ~/tsclient"))
    printers = _switch(rows, _("Client printers"), current.get("printer_redirection", True),
                       _("Printers the user shares in mstsc can be used from Omarchy while connected"))
    printer_format = Adw.ComboRow(
        title=_("Print format"),
        subtitle=_("Generic driver: the client printer must understand it (virtual printers are skipped)"),
        model=Gtk.StringList.new([_("PostScript (most office printers)"), _("PCL"), _("PDF")]),
        selected=es.PRINTER_FORMATS.index(current.get("printer_format", "postscript")))
    rows.add(printer_format)
    microphone = _switch(rows, _("Client microphone"), current.get("microphone_redirection", True),
                         _("The microphone the user shares in mstsc (Remote audio > Record) is a microphone of the session"))
    idle = _spin(rows, _("Idle timeout (minutes, 0 = never)"), current.get("idle_timeout_minutes", 0), 0, 10080,
                 _("Disconnects a connection without keyboard or mouse input; the session keeps running"))

    rows = _section(box, _("Multisession limits"))
    sessions_max = _spin(rows, _("Maximum sessions"), current.get("max_sessions", 10), 1, 200)
    timeout = _spin(rows, _("Disconnected timeout (minutes, 0 = never)"),
                    current.get("disconnected_timeout_minutes", 120), 0, 10080)
    memory = _text(rows, _("Memory per session (e.g. 4G or 25%)"), current.get("session_memory_max", "25%"))
    cpu = _text(rows, _("CPU per session (e.g. 200% = 2 cores)"), current.get("session_cpu_quota", "200%"))
    tasks = _spin(rows, _("Processes per session"), current.get("session_tasks_max", 4096), 64, 1_000_000)

    error = label("", "error")
    box.append(error)

    def build():
        return es.rdp_validate({
            "enabled_at_boot": enabled.get_active(),
            "session_mode": modes[mode.get_selected()],
            "allowed_groups": _items(groups.get_text()),
            "single_session_per_user": single.get_active(),
            "max_sessions": int(sessions_max.get_value()),
            "disconnected_timeout_minutes": int(timeout.get_value()),
            "idle_timeout_minutes": int(idle.get_value()),
            "allow_ip_logon": by_ip.get_active(),
            "session_memory_max": memory.get_text().strip(),
            "session_cpu_quota": cpu.get_text().strip(),
            "session_tasks_max": int(tasks.get_value()),
            "seat_resolution": resolutions[seat_resolution.get_selected()],
            "drive_redirection": drives.get_active(),
            "printer_redirection": printers.get_active(),
            "printer_format": es.PRINTER_FORMATS[printer_format.get_selected()],
            "microphone_redirection": microphone.get_active(),
        })

    def apply():
        try:
            document = build()
        except es.Invalid as invalid:
            fields = [FIELD_NAMES.get(name.strip(), name.strip()) for name in str(invalid).split(",")]
            error.set_text(_("Check: ") + ", ".join(fields))
            return
        error.set_text("")
        dialog(center.window, _("Apply Remote Desktop settings?"),
               _("The service restarts: open RDP connections are closed. Administrator authorization is required."),
               _("Apply"), lambda: _apply_document(center, _("Remote Desktop settings applied"), "rdp", document))

    box.append(button(_("Apply settings"), apply, suggested=True))

    rows = _section(box, _("Sessions"), _("Disconnect keeps the desktop running; Log off closes a remote desktop."))
    user = _text(rows, _("User (e.g. user@example.com) for disconnect or log off"))

    def sessions(action):
        def operation(_token):
            args = ["sessions", action] + ([user.get_text().strip()] if action != "list" else [])
            return run_admin(args, timeout=60)

        center.work(operation, lambda value: _result(center, _("Sessions"), *value), cancellable=False)

    actions = Gtk.Box(spacing=8)
    actions.append(button(_("Show sessions"), lambda: sessions("list")))
    actions.append(button(_("Disconnect"), lambda: sessions("disconnect")))
    actions.append(button(_("Log off"), lambda: dialog(center.window, _("Log off this remote desktop?"),
                                                        _("Unsaved work in that session is lost."), _("Log off"),
                                                        lambda: sessions("close"), destructive=True)))
    box.append(actions)
    return box


# ------------------------------------------------------------------------------------- LDAP

def ldap_section(center):
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
    current = es.LDAP_DEFAULTS | (load_draft("ldap") or {})
    rows = _section(box, _("LDAP directory"),
                    _("Any LDAP server (OpenLDAP, FreeIPA, Active Directory over LDAP): sign-in through SSSD "
                      "and the company address book in Thunderbird."))
    servers = _text(rows, _("Servers (comma-separated, e.g. ldaps://ldap.example.com)"), ", ".join(current["servers"]))
    base = _text(rows, _("Search base (e.g. dc=example,dc=com)"), current["search_base"])
    ca = _text(rows, _("CA certificate file (needed for ldap:// with STARTTLS)"), current["ca_certificate"])
    bind = _text(rows, _("Reader account DN (blank = anonymous)"), current["bind_dn"])
    password = Adw.PasswordEntryRow(title=_("Reader account password (not stored by the Control Center)"))
    rows.add(password)
    login = _switch(rows, _("Use for sign-in"), current["use_for_login"])
    groups = _text(rows, _("Groups allowed to sign in (comma-separated)"), ", ".join(current["allowed_groups"]))
    book = _switch(rows, _("Use as company address book"), current["use_as_address_book"])
    name = _text(rows, _("Address book name"), current["address_book_name"])
    error = label("", "error")
    box.append(error)

    def build():
        return es.ldap_validate({
            "servers": _items(servers.get_text()), "search_base": base.get_text().strip(),
            "ca_certificate": ca.get_text().strip(), "bind_dn": bind.get_text().strip(),
            "allowed_groups": _items(groups.get_text()), "use_for_login": login.get_active(),
            "use_as_address_book": book.get_active(), "address_book_name": name.get_text().strip(),
        })

    def apply():
        try:
            document = build()
        except es.Invalid as invalid:
            error.set_text(_("Check: ") + str(invalid))
            return
        error.set_text("")
        secret = password.get_text()
        dialog(center.window, _("Apply LDAP directory?"),
               _("SSSD restarts; if it rejects the settings the previous configuration is restored. "
                 "Thunderbird's address book is updated from the Contacts page."),
               _("Apply"), lambda: _apply_document(center, _("LDAP directory applied"), "ldap", document,
                                                   stdin_text=secret + "\n"))

    box.append(button(_("Apply directory"), apply, suggested=True))
    return box


# --------------------------------------------------------------------- Contacts and calendars

def contacts_page(center):
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
    current = es.DAV_DEFAULTS | (load_draft("dav") or {})
    installed = Path(es.THUNDERBIRD_DIR).exists()
    rows = _section(box, _("Thunderbird"),
                    _("Mail, contacts (CardDAV), company address book (LDAP) and calendars (CalDAV) in one app. "
                      "Each user enters only their own password the first time."))
    rows.add(Adw.ActionRow(title=_("Application"), subtitle=_("Installed") if installed else _("Not installed")))
    install = _switch(rows, _("Install Thunderbird if missing"), not installed)

    rows = _section(box, _("Contacts and calendars server"),
                    _("Use {user} where the user's name goes, e.g. "
                      "https://cloud.example.com/remote.php/dav/addressbooks/users/{user}/contacts/"))
    card = _text(rows, _("CardDAV address book URL (contacts)"), current["carddav_url"])
    card_name = _text(rows, _("Address book name"), current["carddav_name"])
    cal = _text(rows, _("CalDAV calendar URL"), current["caldav_url"])
    cal_name = _text(rows, _("Calendar name"), current["caldav_name"])
    ldap = load_draft("ldap")
    rows.add(Adw.ActionRow(title=_("Company address book (LDAP)"),
                           subtitle=_("From the LDAP directory settings") if ldap and ldap.get("use_as_address_book")
                           else _("Not configured")))
    error = label("", "error")
    box.append(error)

    def apply():
        try:
            dav = es.dav_validate({"carddav_url": card.get_text(), "carddav_name": card_name.get_text(),
                                   "caldav_url": cal.get_text(), "caldav_name": cal_name.get_text()})
            ldap_doc = es.ldap_validate(ldap) if ldap else None
        except es.Invalid as invalid:
            error.set_text(_("Check: ") + str(invalid))
            return
        error.set_text("")
        dav_path = save_draft("dav", dav)
        extra = ["--dav", str(dav_path)]
        if ldap_doc:
            extra += ["--ldap", str(save_draft("ldap", ldap_doc))]
        if install.get_active():
            extra.append("--install")

        def operation(_token):
            return run_admin(["thunderbird", *extra])

        def done(value):
            _result(center, _("Thunderbird configured"), *value)
            center.refresh()

        center.work(operation, done, cancellable=False)

    box.append(button(_("Apply to Thunderbird"), apply, suggested=True))

    rows = _section(box, _("Import contacts (.vcf)"),
                    _("The file is checked and opened in Thunderbird's address book import."))
    box.append(button(_("Import a vCard file…"), lambda: import_vcard(center)))
    return box


def import_vcard(center):
    chooser = Gtk.FileChooserNative(title=_("Import contacts"), transient_for=center.window,
                                    action=Gtk.FileChooserAction.OPEN, modal=True)
    vcf = Gtk.FileFilter()
    vcf.set_name(_("vCard files"))
    vcf.add_pattern("*.vcf")
    vcf.add_pattern("*.vcard")
    chooser.add_filter(vcf)

    def selected(widget, response):
        if response == Gtk.ResponseType.ACCEPT:
            file = widget.get_file()
            try:
                if not isinstance(file, Gio.File) or not file.get_path():
                    raise es.Invalid("vcf")
                source = Path(file.get_path())
                count = es.vcard_count(source.read_bytes())
                target_dir = Path.home() / _("Contacts")
                target_dir.mkdir(exist_ok=True)
                target = target_dir / source.name
                if source.resolve() != target.resolve():
                    shutil.copyfile(source, target)
            except (OSError, es.Invalid):
                dialog(center.window, _("Not a contacts file"), _("Select a valid .vcf (vCard) file."))
            else:
                thunderbird = shutil.which("thunderbird")
                if thunderbird:
                    subprocess.Popen([thunderbird, "-addressbook"], stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
                dialog(center.window, _("%d contacts ready") % count,
                       _("Copied to %s. In Thunderbird's address book choose Tools → Import → Address book "
                         "→ vCard file and select it.") % target)
        widget.destroy()

    chooser.connect("response", selected)
    chooser.show()


# ------------------------------------------------------------- Remote Desktop update compatibility

COMPAT = "/usr/lib/oe-rdp/oe-rdp-compat"


def compat_section(center):
    """Updates & Recovery: is the remote-session patch still compatible after system updates?"""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    rows = _section(box, _("Remote Desktop compatibility"),
                    _("After Omarchy, Hyprland or aquamarine updates, multisession remote desktops need the "
                      "remote-session patch rebuilt for the new version. Workstation mode is not affected. "
                      "After each of these updates a short test remote session is started to check them."))
    if not Path(COMPAT).exists():
        rows.add(Adw.ActionRow(title=_("Remote Desktop service"), subtitle=_("Not installed")))
        return box
    try:
        result = subprocess.run([COMPAT, "check", "--json"], capture_output=True, text=True, timeout=30)
        info = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        info = {"status": "unknown"}
    labels = {"compatible": _("Compatible"), "rebuild-needed": _("Patch update needed"),
              "session-failed": _("Remote desktops do not start"), "unknown": _("Unknown")}
    rows.add(Adw.ActionRow(title=_("State"), subtitle=labels.get(info.get("status"), _("Unknown"))))
    tests = {"pass": _("Passed"), "fail": _("Failed"), "never": _("Not run yet")}
    test = tests.get(info.get("selftest"), _("Not run yet"))
    if info.get("selftest_checked"):
        test += " · " + info["selftest_checked"][:16].replace("T", " ")
    test_row = Adw.ActionRow(title=_("Remote session self-test"), subtitle=test)
    if info.get("selftest") == "fail" and info.get("selftest_reason"):
        test_row.set_subtitle(test + "\n" + info["selftest_reason"])
    rows.add(test_row)
    rows.add(Adw.ActionRow(title="aquamarine", subtitle=_("system %s, patch %s") % (
        info.get("aquamarine_system", "?"), info.get("aquamarine_patch", "?"))))
    rows.add(Adw.ActionRow(title="Hyprland", subtitle=_("system %s, package built for %s") % (
        info.get("hyprland_system", "?"), info.get("hyprland_built_for", "?"))))

    def pending():
        def operation(_token):
            try:
                done = subprocess.run([COMPAT, "pending"], capture_output=True, text=True, timeout=120)
                return done.returncode == 0, (done.stdout + done.stderr).strip()
            except (OSError, subprocess.SubprocessError) as error:
                return False, str(error)
        center.work(operation, lambda value: _result(center, _("Pending updates"), *value), cancellable=False)

    def rebuild():
        def operation(_token):
            try:
                done = admin_auth.run([COMPAT, "rebuild"], timeout=1800)
            except (OSError, subprocess.SubprocessError) as error:
                return False, str(error)
            if done.returncode in (126, 127):
                return False, _("Administrator authorization was cancelled or refused.")
            return done.returncode == 0, (done.stdout + done.stderr).strip()

        def done(value):
            _result(center, _("Patch updated"), *value)
            center.refresh()

        center.work(operation, done, cancellable=False)

    def selftest():
        def operation(_token):
            try:
                done = admin_auth.run([COMPAT, "selftest"], timeout=180)
            except (OSError, subprocess.SubprocessError) as error:
                return False, str(error)
            if done.returncode in (126, 127):
                return False, _("Administrator authorization was cancelled or refused.")
            return done.returncode == 0, (done.stdout + done.stderr).strip()

        def done(value):
            _result(center, _("Remote session self-test"), *value)
            center.refresh()

        center.work(operation, done, cancellable=False)

    actions = Gtk.Box(spacing=8)
    actions.append(button(_("Check pending updates"), pending))
    actions.append(button(_("Test a remote session"), selftest))
    actions.append(button(_("Update the patch"), lambda: dialog(
        center.window, _("Update the remote-session patch?"),
        _("Downloads the official aquamarine source for the installed version, applies the patch and builds it "
          "(a few minutes). New remote desktops use it; administrator authorization is required."),
        _("Update"), rebuild), suggested=info.get("status") == "rebuild-needed"))
    box.append(actions)
    return box


def translated(text):
    """Translation of a text kept in data (profiles of Windows apps), present in the catalog."""
    from . import localization
    return localization._(text)


WINDOWS_LAUNCHER = "/usr/bin/omarchy-enterprise-windows"
WINDOWS_CONF = "/etc/omarchy-enterprise/windows-vm.conf"


def windows_apps_section(center):
    """Windows programs as Omarchy apps: in the Windows VM (RemoteApp) or with Wine on the PC."""
    from .. import windows_apps as wa
    from .. import wine_apps
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    rows = _section(box, _("Windows apps on Omarchy"),
                    _("Windows programs open as their own windows on Omarchy, with an icon in the menu: in the Windows "
                      "VM (it starts by itself when needed; for example Office) or with Wine on this PC (fast, little "
                      "memory, the VM stays off; each app in a Wine prefix of its own)."))
    vm = wa.tools()["vm"]
    policy = wine_apps.read_policy()
    if policy:
        rows.add(Adw.ActionRow(
            title=_("The engine of Windows apps is set by Group Policy"),
            subtitle=(_("You can change the engine of the apps without a rule.") if policy["allow_user_choice"]
                      else _("Users cannot change it on this PC.")), subtitle_lines=2))
    if not vm:
        rows.add(Adw.ActionRow(title=_("No Windows VM on this PC: apps open with Wine."),
                               subtitle=_("Configure the Windows VM launcher (section above) for programs that need Windows."),
                               subtitle_lines=2))

    def act(work, reload=True):
        try:
            work()
        except (ValueError, RuntimeError, OSError) as error:
            return dialog(center.window, _("Not applied"), str(error))
        if reload:
            center.refresh()

    engine_names = {"auto": _("Automatic"), "wine": _("Wine on this PC"), "vm": _("Windows VM")}
    source_names = {"policy": _("Group Policy"), "user": _("your choice"), "automatic": _("automatic")}
    apps = wa.load()
    for app in apps:
        chosen, source, note = wa.effective(app)
        subtitle = f"{app['program']}\n{engine_names[chosen]} ({source_names[source]})" + (f" — {translated(note)}" if note else "")
        if app.get("wine_failed") and chosen == "vm":
            subtitle += "\n" + _("Moved to the Windows VM: Wine could not run it on this PC.")
        row = Adw.ActionRow(title=app["name"], subtitle=subtitle, subtitle_lines=3)
        icon = wa.icon_path(app["id"])
        image = Gtk.Image.new_from_file(str(icon)) if icon.is_file() else Gtk.Image.new_from_icon_name("windows")
        image.set_pixel_size(32)
        row.add_prefix(image)
        open_button = Gtk.Button(label=_("Open"), valign=Gtk.Align.CENTER)
        # As the menu entry does: the first starts of a Wine app are watched for a while, off this window.
        open_button.connect("clicked", lambda _b, i=app["id"]: act(lambda: subprocess.Popen(
            ["/usr/bin/omarchy-enterprise", "winapp", "run", i], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, start_new_session=True), reload=False))
        remove_button = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER,
                                   tooltip_text=_("Remove from the menu"))
        remove_button.add_css_class("flat")
        remove_button.connect("clicked", lambda _b, i=app["id"]: act(lambda: wa.remove(i)))
        choice = Gtk.DropDown.new_from_strings([engine_names[e] for e in wa.ENGINES])
        choice.set_valign(Gtk.Align.CENTER)
        choice.set_tooltip_text(_("Open with"))
        choice.set_selected(wa.ENGINES.index(app.get("engine", "auto")))
        choice.set_sensitive(policy is None or policy["allow_user_choice"])
        choice.connect("notify::selected", lambda d, _p, i=app["id"]: act(lambda: wa.set_engine(i, wa.ENGINES[d.get_selected()])))
        row.add_suffix(choice)
        row.add_suffix(open_button)
        row.add_suffix(remove_button)
        rows.add(row)
    if not apps:
        rows.add(Adw.ActionRow(title=_("No Windows app in the menu yet")))

    box.append(wine_apps_section(center, act, policy))
    if not vm:
        return box

    add = _section(box, _("Add a Windows app to the menu"),
                   _("Choose a program found in the VM (\"Find the apps installed in the VM\") or a common one, or type "
                     "the path of any program installed in Windows."))
    taken = {a["program"].lower() for a in apps}
    choices = []
    chooser = Adw.ComboRow(title=_("Program"))
    add.add(chooser)
    name = _text(add, _("Name in the menu"))
    path = _text(add, _("Path in Windows (e.g. C:\\Program Files\\App\\app.exe)"))

    def fill(programs):
        choices[:] = ([(n, prog, icon) for n, prog, icon in programs if prog.lower() not in taken]
                      + [(_("Other program…"), "", None)])
        chooser.set_model(Gtk.StringList.new([n for n, _p, _i in choices]))
        chooser.set_selected(0)
        chosen()

    def chosen(*_args):
        index = chooser.get_selected()
        if 0 <= index < len(choices):
            n, prog, _icon = choices[index]
            name.set_text(n if prog else "")
            path.set_text(prog)

    def selected_icon():
        # The VM's icon only while the path is still the one found in the VM
        index = chooser.get_selected()
        if 0 <= index < len(choices) and choices[index][1] == path.get_text().strip():
            return choices[index][2]
        return None
    chooser.connect("notify::selected", chosen)

    def with_presets(found):
        # Windows 11 Store programs (Notepad, Paint…) have no program path in the Start menu: the common
        # programs stay in the list after the ones found, so they can still be added.
        paths = {a["program"].lower() for a in found}
        return ([(a["name"], a["program"], a["icon"]) for a in found]
                + [(n, prog, None) for n, prog in wa.VM_PRESETS if prog.lower() not in paths])
    # The list the VM gave at its last connection (refreshed by itself each time Windows apps are used)
    from oe import winapp_watch
    updated, cached = winapp_watch.load_found()
    fill(with_presets(cached))
    status = label(_("%d programs found in the VM (list updated %s)") % (len(cached), time.strftime("%Y-%m-%d %H:%M", time.localtime(updated)))
                   if updated else "", "dim-label")

    def find_installed():
        import threading
        from gi.repository import GLib
        status.set_text(_("Asking the VM for its programs… (it starts if it is off; this can take a few minutes). "
                          "Open Windows apps stay open."))

        def work():
            try:
                found = wa.scan()
                programs = with_presets(found)
                GLib.idle_add(lambda: (fill(programs),
                                       status.set_text(_("%d programs found in the VM") % len(found)), False)[-1])
            except (RuntimeError, OSError, subprocess.SubprocessError) as error:
                known = {
                    "the Windows VM launcher is not configured": _("the Windows VM launcher is not configured"),
                    "PowerShell in the VM could not list the programs":
                        _("PowerShell in the VM could not list the programs"),
                    "the VM did not open the Windows apps connection (is RemoteApp allowed in the VM? Close an open "
                    "Windows desktop session first)": _("the VM did not open the Windows apps connection (is RemoteApp "
                                                        "allowed in the VM? Close an open Windows desktop session first)"),
                    "the VM did not answer in time": _("the VM did not answer in time"),
                    "the list returned by the VM is not readable": _("the list returned by the VM is not readable")}
                GLib.idle_add(lambda e=str(error): (status.set_text(_("Not found: ") + known.get(e, e)), False)[-1])
        threading.Thread(target=work, daemon=True).start()
    box.append(button(_("Find the apps installed in the VM"), find_installed))
    box.append(status)
    box.append(button(_("Add to the menu"), lambda: act(lambda: wa.add_vm(name.get_text(), path.get_text(), selected_icon())), suggested=True))

    doctor_text = label("", "monospace")
    doctor_text.set_selectable(True)

    def run_doctor():
        from oe import winapp_doctor
        names = {"OK": _("OK"), "INFO": _("Info"), "WARN": _("Warning"), "FAIL": _("Problem")}
        doctor_text.set_text("\n".join(f"{names[level]} · {name}: {detail}"
                                       for level, name, detail in winapp_doctor.diagnose()))
    box.append(button(_("Diagnose Windows apps"), run_doctor))
    box.append(doctor_text)

    setup = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    setup.append(label(_("Once, in the VM: open a Command Prompt as administrator and run these three lines (Windows 10/11 "
                         "Pro or Enterprise: RemoteApp, and the clock synchronized after the VM resumes from suspension). Office paths are those of Microsoft 365 / Office 2016-2024; if a program "
                         "does not open, check its path in Windows (right click on its icon → Open file location).")))
    setup.append(scrolled_text(wa.VM_REGISTRY))
    setup.append(label(_("A program opens only when no full Windows desktop session of the same account is open: close "
                         "the Windows window first.")))
    box.append(Gtk.Expander(label=_("Prepare the VM for Windows apps (once)"), child=setup, expanded=not apps))
    return box


def wine_apps_section(center, act, policy):
    """Install a program with Wine in a prefix of its own (system Wine, or umu-launcher when Group Policy says so)."""
    import threading
    from gi.repository import GLib
    from .. import windows_apps as wa
    from .. import wine_apps
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    add = _section(box, _("Add a Windows app with Wine"),
                   _("The program is installed on this PC in a Wine prefix of its own and runs without the Windows VM. "
                     "Ready profiles know how to install it; any other program can be tried, without promises."))
    runtime = wine_apps.runtime_for_new_apps(policy)
    if not wine_apps.tools()["wine" if runtime == "system" else "umu"]:
        add.add(Adw.ActionRow(title=_("Wine is not installed") if runtime == "system" else _("umu-launcher is not installed"),
                              subtitle=_("An administrator installs it once: sudo pacman -S wine wine-mono wine-gecko winetricks")
                              if runtime == "system" else _("An administrator installs it once: sudo pacman -S umu-launcher"),
                              subtitle_lines=2))
        box.append(_wine_profiles_expander())
        return box
    profiles = [p for p in wine_apps.PROFILES if p["engine"] == "wine"]
    choices = ([(translated(p["name"]), p["id"]) for p in profiles] + [(_("Other program…"), "")]
               + [(_("Program without installation (.exe)"), wine_apps.PORTABLE)])
    chooser = Adw.ComboRow(title=_("Profile"), model=Gtk.StringList.new([n for n, _i in choices]))
    add.add(chooser)
    hint = Adw.ActionRow(subtitle_lines=3)
    add.add(hint)
    name = _text(add, _("Name in the menu"))
    program = _text(add, _("Program installed (only for other programs, e.g. C:\\Program Files\\App\\app.exe)"))
    whole_folder = Adw.SwitchRow(title=_("Copy the program's whole folder"),
                                 subtitle=_("For programs that need the files next to them (DLL, settings)."))
    add.add(whole_folder)
    share = (policy or {}).get("installer_share", "")
    downloads = (policy or {}).get("allow_download", True)
    installer = {"path": None, "share_name": None}
    source = Adw.ActionRow(title=_("Installer"), subtitle=_("none chosen"))
    add.add(source)
    status = label("", "dim-label")

    def catalog_source(p):
        """How the one-click install gets the installer of profile p, or None when a file must be chosen."""
        if not p or not p.get("download") and not share:
            return None
        if p.get("download") and downloads:
            if share:
                return _("From the shared folder, otherwise downloaded from the official site: version %s, checked "
                         "with SHA-256") % p["download"]["version"]
            return _("Downloaded from the official site: version %s, checked with SHA-256") % p["download"]["version"]
        return _("From the shared folder") if share else None

    def profile_id():
        index = chooser.get_selected()
        return choices[index][1] if 0 <= index < len(choices) else ""

    def chosen(*_args):
        p = wine_apps.profile(profile_id())
        portable = profile_id() == wine_apps.PORTABLE
        name.set_text(translated(p["name"]) if p else "")
        program.set_visible(p is None and not portable)
        whole_folder.set_visible(portable)
        source.set_title(_("Program") if portable else _("Installer"))
        if portable:
            hint.set_title(_("To be tried"))
            text = _("The .exe is copied into the app's own Wine prefix and added to the menu: the original can stay on a "
                     "USB stick or a network folder.")
        elif p:
            text = translated(p["note"]) if p.get("note") else (_("On Linux there is also: %s") % translated(p["native"]) if p.get("native") else "")
            hint.set_title(_("Tested on Omarchy Enterprise") if p.get("tested") else _("Reported working with Wine: to be tried"))
        else:
            text = _("Not a ready profile: it may or may not work. Programs that need Windows drivers, Microsoft 365 "
                     "or Teams need the Windows VM.")
            hint.set_title(_("To be tried"))
        hint.set_subtitle(text)
        installer.update(path=None, share_name=None)
        source.set_subtitle(catalog_source(p) or _("none chosen"))
    chooser.connect("notify::selected", chosen)
    chosen()

    def pick_file():
        dialog_ = Gtk.FileChooserNative(title=_("Choose the program") if profile_id() == wine_apps.PORTABLE
                                        else _("Choose the installer"), transient_for=center.window,
                                        action=Gtk.FileChooserAction.OPEN, modal=True)
        files = Gtk.FileFilter()
        files.set_name(_("Windows installers"))
        for pattern in ("*.exe", "*.EXE", "*.msi", "*.MSI"):
            files.add_pattern(pattern)
        dialog_.add_filter(files)

        def selected(widget, response):
            if response == Gtk.ResponseType.ACCEPT and widget.get_file() and widget.get_file().get_path():
                installer.update(path=widget.get_file().get_path(), share_name=None)
                source.set_subtitle(installer["path"])
            widget.destroy()
        dialog_.connect("response", selected)
        dialog_.show()

    def pick_share():
        status.set_text(_("Reading the shared folder…"))

        def work():
            try:
                found = wine_apps.share_installers(share, wine_apps.profile(profile_id()))
            except (RuntimeError, OSError, subprocess.SubprocessError) as error:
                GLib.idle_add(lambda e=str(error): (status.set_text(_("Not read: ") + e), False)[-1])
                return

            def show():
                if not found:
                    status.set_text(_("No installer for this program in the shared folder"))
                    return False
                installer.update(path=None, share_name=found[-1])
                source.set_subtitle(f"{share}\\{found[-1]}")
                status.set_text(_("%d installers found, the last one is chosen") % len(found))
                return False
            GLib.idle_add(show)
        threading.Thread(target=work, daemon=True).start()

    pickers = Gtk.Box(spacing=8)
    pickers.append(button(_("Choose a file…"), pick_file))
    if share:
        share_button = button(_("From the shared folder"), pick_share)
        pickers.append(share_button)
        chooser.connect("notify::selected", lambda *_a: share_button.set_visible(profile_id() != wine_apps.PORTABLE))
    box.append(pickers)

    def install():
        one_click = not installer["path"] and not installer["share_name"] and catalog_source(wine_apps.profile(profile_id()))
        if not installer["path"] and not installer["share_name"] and not one_click:
            return dialog(center.window, _("Not applied"), _("choose the program's installer (.exe or .msi)"))
        status.set_text(_("Downloading and installing with Wine… (a few minutes)") if one_click
                        else _("Installing with Wine… (a few minutes)"))
        install_button.set_sensitive(False)
        wanted = (profile_id(), name.get_text(), program.get_text().strip() or None, dict(installer), whole_folder.get_active())

        def work():
            temporary = None
            try:
                fallback = None
                if one_click:
                    app, fallback = wa.add_from_catalog(wanted[0])
                else:
                    path = wanted[3]["path"]
                    if wanted[3]["share_name"]:
                        path = temporary = wine_apps.fetch_installer(share, wanted[3]["share_name"])
                    app = wa.add_wine(wanted[0], path, wanted[1], wanted[2], whole_folder=wanted[4])
                result = (True, (_("%s does not work with Wine on this PC: it was added to the menu with the Windows "
                                   "VM, where its installer opens at the first start") if fallback
                                 else _("%s added to the menu")) % app["name"])
            except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as error:
                result = (False, str(error))
            finally:
                if temporary:
                    shutil.rmtree(temporary.parent, ignore_errors=True)

            def done():
                install_button.set_sensitive(True)
                status.set_text(result[1])
                if result[0]:
                    center.refresh()
                return False
            GLib.idle_add(done)
        threading.Thread(target=work, daemon=True).start()

    install_button = button(_("Install and add to the menu"), install, suggested=True)
    box.append(install_button)
    box.append(status)
    box.append(_wine_profiles_expander())
    return box


def _wine_profiles_expander():
    from .. import wine_apps
    rows = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
    rows.add_css_class("boxed-list")
    for p in wine_apps.PROFILES:
        status = ((_("Tested on Omarchy Enterprise") if p.get("tested") else _("Reported working with Wine: to be tried"))
                  if p["engine"] == "wine" else _("Needs the Windows VM"))
        if p.get("download"):
            status += " · " + _("one click, version %s") % p["download"]["version"]
        detail = p.get("reason") or p.get("note")
        if p.get("web"):
            status, detail = _("Web app on Omarchy"), p["web"]["note"]
        row = Adw.ActionRow(title=translated(p["name"]),
                            subtitle=status + (f" — {translated(detail)}" if detail else ""), subtitle_lines=3)
        if p.get("web"):
            row.add_suffix(_web_app_button(p["id"], row))
        rows.append(row)
    return Gtk.Expander(label=_("What works with Wine, what needs the Windows VM"), child=rows)


def _web_app_button(profile_id, row):
    """"Add to the menu" for a profile's web app (omarchy-webapp-install, in the background)."""
    import threading
    from gi.repository import GLib
    from .. import windows_apps

    def add():
        add_button.set_sensitive(False)

        def work():
            try:
                windows_apps.add_web(profile_id)
                text = _("Added to the menu: open it with Super + Space")
            except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as error:
                text = str(error)
                GLib.idle_add(lambda: add_button.set_sensitive(True) and False)
            GLib.idle_add(lambda: row.set_subtitle(text) and False)
        threading.Thread(target=work, daemon=True).start()

    add_button = button(_("Add to the menu"), add)
    add_button.set_valign(Gtk.Align.CENTER)
    return add_button


def windows_launcher(center):
    """Windows VM page: open, suspend/resume, and configure automatic suspension of the Windows VM."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    rows = _section(box, _("Windows VM launcher"),
                    _("Opens the Windows virtual machine: starts it when it is off, then connects. Every user "
                      "seated at this workstation can use it. Domain users sign in to Windows with the same account "
                      "they use here; the password is asked once and kept in the user's keyring."))
    if not os.access(WINDOWS_LAUNCHER, os.X_OK):
        rows.add(Adw.ActionRow(title=_("Launcher"), subtitle=_("Not installed")))
        return box
    if not Path(WINDOWS_CONF).exists():
        rows.add(Adw.ActionRow(title=_("Configuration"), subtitle=_(
            "Not configured: an administrator copies /usr/share/omarchy-enterprise/windows-vm.conf.example "
            "to /etc/omarchy-enterprise/windows-vm.conf and sets the container name.")))
        return box
    rows.add(Adw.ActionRow(title=_("Configuration"), subtitle=WINDOWS_CONF))
    from .. import winapp_doctor
    conf = winapp_doctor.read_conf(WINDOWS_CONF)
    vm_state = winapp_doctor._active(winapp_doctor.START_UNIT, subprocess.run)
    vm_paused = vm_state == "active" and winapp_doctor._active(winapp_doctor.PAUSE_UNIT, subprocess.run) == "active"
    idle_min = winapp_doctor.idle_elapsed_minutes() if (vm_state == "active" and not vm_paused) else None
    if vm_paused:
        state_label = _("Suspended (resumes in under a second)")
    elif vm_state == "active":
        state_label = (_("Running (idle for %d min)") % idle_min) if idle_min is not None else _("Running")
    elif vm_state == "failed":
        state_label = _("Failed")
    else:
        state_label = _("Stopped")
    rows.add(Adw.ActionRow(title=_("State"), subtitle=state_label))

    # Windows VM on demand (managed via polkit/pkexec, no terminal needed)
    from .. import vm_idle
    idle = vm_idle.settings(conf)
    cur_minutes = idle["pause_minutes"] if idle["pause"] else 0
    timer_active = winapp_doctor._active(winapp_doctor.IDLE_TIMER, subprocess.run) == "active"
    auto_row = Adw.ActionRow(
        title=_("Automatic suspension"),
        subtitle=(_("Suspends the VM when no RDP or web viewer session is open")
                  if (not (idle["pause"] or idle["shutdown"]) or timer_active)
                  else _("Timer inactive: save to enable automatic suspension")),
    )
    auto_switch = Gtk.Switch(active=cur_minutes > 0, valign=Gtk.Align.CENTER)
    auto_row.add_suffix(auto_switch)
    rows.add(auto_row)

    minutes_row = Adw.ActionRow(
        title=_("Minutes before suspend"),
        subtitle=_("Time without active connections before the VM is paused"),
    )
    adj = Gtk.Adjustment(value=cur_minutes if cur_minutes > 0 else 15, lower=1, upper=240, step_increment=1, page_increment=5)
    spin = Gtk.SpinButton(adjustment=adj, numeric=True, valign=Gtk.Align.CENTER)
    spin.set_sensitive(cur_minutes > 0)
    auto_switch.connect("notify::active", lambda s, _p: spin.set_sensitive(s.get_active()))
    minutes_row.add_suffix(spin)
    rows.add(minutes_row)

    shutdown_row = Adw.ActionRow(
        title=_("Automatic shutdown"),
        subtitle=_("Shuts Windows down cleanly after a longer time without connections; never while someone is "
                   "connected or Windows is busy (updates). It starts again with the next app."),
        subtitle_lines=3,
    )
    shutdown_switch = Gtk.Switch(active=idle["shutdown"], valign=Gtk.Align.CENTER)
    shutdown_row.add_suffix(shutdown_switch)
    rows.add(shutdown_row)
    shutdown_minutes_row = Adw.ActionRow(
        title=_("Minutes before shutdown"),
        subtitle=_("Time without active connections before Windows is shut down"),
    )
    shutdown_adj = Gtk.Adjustment(value=idle["shutdown_minutes"], lower=vm_idle.SHUTDOWN_RANGE[0],
                                  upper=vm_idle.SHUTDOWN_RANGE[1], step_increment=5, page_increment=30)
    shutdown_spin = Gtk.SpinButton(adjustment=shutdown_adj, numeric=True, valign=Gtk.Align.CENTER)
    shutdown_spin.set_sensitive(idle["shutdown"])
    shutdown_switch.connect("notify::active", lambda s, _p: shutdown_spin.set_sensitive(s.get_active()))
    shutdown_minutes_row.add_suffix(shutdown_spin)
    rows.add(shutdown_minutes_row)

    def save_suspend():
        command = ["/usr/bin/omarchy-enterprise", "vm", "idle", "set",
                   "--pause", "on" if auto_switch.get_active() else "off",
                   "--timeout", str(int(spin.get_value())),
                   "--shutdown", "on" if shutdown_switch.get_active() else "off",
                   "--shutdown-timeout", str(int(shutdown_spin.get_value()))]

        def operation(_token):
            try:
                done = admin_auth.run(command, timeout=30)
            except (OSError, subprocess.SubprocessError) as error:
                return False, str(error)
            if done.returncode in (126, 127):
                return False, _("Administrator authorization was cancelled or refused.")
            return done.returncode == 0, (done.stdout + done.stderr).strip()

        def finished(value):
            _result(center, _("Automatic suspension"), *value)
            center.refresh()

        center.work(operation, finished, cancellable=False)

    def run(*args):
        try:
            subprocess.Popen([WINDOWS_LAUNCHER, *args], start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as error:
            _result(center, _("Windows VM launcher"), False, str(error))

    actions = Gtk.Box(spacing=8)
    actions.append(button(_("Open Windows"), lambda: run(), suggested=True))
    if vm_paused:
        actions.append(button(_("Resume"), lambda: run("--resume")))
    elif vm_state == "active":
        actions.append(button(_("Suspend now"), lambda: run("--pause")))
    actions.append(button(_("Save suspension and shutdown settings"), save_suspend))
    actions.append(button(_("Shut down the VM"), lambda: dialog(
        center.window, _("Shut down the Windows VM?"), _("Windows is shut down for every user connected to it."),
        _("Shut down"), lambda: run("--stop"))))
    actions.append(button(_("Forget my Windows password"), lambda: run("--forget-password")))
    box.append(actions)
    return box


def windows_gpu_section(center):
    """Windows VM page: opt-in experimental GPU acceleration (VFIO / Intel SR-IOV)."""
    from .. import winapp_doctor, windows_gpu
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    rows = _section(box, _("GPU acceleration (experimental)"),
                    _("Off by default and not needed for office or administrative apps. Intended only for Windows "
                      "programs that require hardware graphics (not gaming: use Steam with Proton from the Omarchy "
                      "menu). Experimental and untested on real hardware."))
    if not Path(WINDOWS_CONF).exists():
        rows.add(Adw.ActionRow(title=_("GPU passthrough"), subtitle=_("Configure the Windows VM launcher first.")))
        return box

    conf = winapp_doctor.read_conf(WINDOWS_CONF)
    info = windows_gpu.detect()
    st = windows_gpu.ui_state(info, conf)

    current_label = (_("Off") if st["current_mode"] == "off"
                     else f"{st['current_mode']}" + (f" ({st['current_pci']})" if st["current_pci"] else ""))
    rows.add(Adw.ActionRow(title=_("Current state"), subtitle=current_label))
    rows.add(Adw.ActionRow(title=_("Detected capability"), subtitle=st["summary"], subtitle_lines=3))

    modes = ("off", "vfio", "sriov")
    mode_labels = [_("Off"), _("Second GPU (VFIO)"), _("Intel SR-IOV (experimental)")]
    mode_row = Adw.ActionRow(title=_("Mode"))
    mode_drop = Gtk.DropDown.new_from_strings(mode_labels)
    mode_drop.set_valign(Gtk.Align.CENTER)
    mode_drop.set_selected(modes.index(st["current_mode"]))
    mode_row.add_suffix(mode_drop)
    rows.add(mode_row)

    dev_row = Adw.ActionRow(title=_("Eligible device"))
    dev_drop = Gtk.DropDown.new_from_strings([_("None")])
    dev_drop.set_valign(Gtk.Align.CENTER)
    dev_row.add_suffix(dev_drop)
    rows.add(dev_row)

    note_row = Adw.ActionRow(title=_("Status"), subtitle="", subtitle_lines=3)
    rows.add(note_row)

    actions = Gtk.Box(spacing=8)
    enable_btn = Gtk.Button(label=_("Enable GPU passthrough"))
    disable_btn = Gtk.Button(label=_("Disable and restore host driver"))
    disable_btn.set_sensitive(st["can_disable"])
    actions.append(enable_btn)
    actions.append(disable_btn)
    box.append(actions)

    active_devices = []

    def refresh_controls(*_args):
        nonlocal active_devices
        sel = modes[mode_drop.get_selected()]
        if sel == "off":
            active_devices = []
            dev_drop.set_model(Gtk.StringList.new([_("None")]))
            dev_drop.set_sensitive(False)
            enable_btn.set_sensitive(False)
            note_row.set_subtitle(_("Software rendering is used (recommended default; compatible with automatic suspension)."))
        elif sel == "vfio":
            active_devices = st["vfio_devices"]
            labels = [d["label"] for d in active_devices] or [_("None available")]
            dev_drop.set_model(Gtk.StringList.new(labels))
            dev_drop.set_sensitive(st["vfio_available"])
            enable_btn.set_sensitive(st["vfio_available"])
            note_row.set_subtitle(st["vfio_reason"] if st["vfio_reason"] else _("Ready to bind the selected secondary GPU to vfio-pci."))
        else:
            active_devices = st["sriov_devices"]
            labels = [d["label"] for d in active_devices] or [_("None available")]
            dev_drop.set_model(Gtk.StringList.new(labels))
            dev_drop.set_sensitive(st["sriov_available"])
            enable_btn.set_sensitive(st["sriov_available"])
            note_row.set_subtitle(st["sriov_reason"] if st["sriov_reason"] else _(
                "Requires an SR-IOV-capable host driver (such as i915-sriov-dkms); Omarchy Enterprise does not install DKMS modules."))

    mode_drop.connect("notify::selected", refresh_controls)
    refresh_controls()

    def do_enable():
        sel = modes[mode_drop.get_selected()]
        idx = dev_drop.get_selected()
        pci = active_devices[idx]["pci"] if 0 <= idx < len(active_devices) else ""
        cmd = ["/usr/bin/omarchy-enterprise", "winapp", "gpu", "enable", "--mode", sel]
        if pci:
            cmd.extend(["--pci", pci])

        def operation(_token):
            try:
                done = admin_auth.run(cmd, timeout=60)
            except (OSError, subprocess.SubprocessError) as error:
                return False, str(error)
            if done.returncode in (126, 127):
                return False, _("Administrator authorization was cancelled or refused.")
            return done.returncode == 0, (done.stdout + done.stderr).strip()

        def finished(value):
            _result(center, _("GPU acceleration (experimental)"), *value)
            center.refresh()

        center.work(operation, finished, cancellable=False)

    def do_disable():
        def operation(_token):
            try:
                done = admin_auth.run(["/usr/bin/omarchy-enterprise", "winapp", "gpu", "disable"], timeout=60)
            except (OSError, subprocess.SubprocessError) as error:
                return False, str(error)
            if done.returncode in (126, 127):
                return False, _("Administrator authorization was cancelled or refused.")
            return done.returncode == 0, (done.stdout + done.stderr).strip()

        def finished(value):
            _result(center, _("GPU acceleration (experimental)"), *value)
            center.refresh()

        center.work(operation, finished, cancellable=False)

    enable_btn.connect("clicked", lambda _b: dialog(
        center.window,
        _("Enable experimental GPU passthrough?"),
        _("GPU passthrough is experimental and untested on real hardware. Automatic VM suspension (docker pause) "
          "is incompatible with VFIO devices, and out-of-tree SR-IOV drivers can break on kernel updates. "
          "You can undo this at any time with 'Disable and restore host driver'."),
        _("Enable"), do_enable,
    ))
    disable_btn.connect("clicked", lambda _b: do_disable())
    _gpu_passthrough_rows(center, box)
    return box


def _gpu_passthrough_rows(center, box):
    """Full GPU passthrough (omacom/omarchy#3454): boot configuration, modes, Looking Glass. Every action opens a
    terminal running `omarchy-enterprise gpu …`, where the warnings, confirmations and password prompt show."""
    from .. import gpu_passthrough
    rows = _section(box, _("Full GPU passthrough (experimental)"),
                    _("Gives a second graphics card of this PC to the Windows VM. Changes the boot configuration: on "
                      "some hardware the screen stays black at the first start; recovery from a text console "
                      "(Ctrl+Alt+F2) with: omarchy-enterprise gpu setup --uninstall. Not possible with a single GPU. "
                      "Based on the work of Sławomir Andreasik (omacom/omarchy#3454)."))
    try:
        state = gpu_passthrough.panel_state()
    except OSError as problem:
        rows.add(Adw.ActionRow(title=_("Check"), subtitle=str(problem)))
        return
    rows.add(Adw.ActionRow(title=_("Graphics cards"), subtitle=state["gpus"] or _("None found"), subtitle_lines=2))
    rows.add(Adw.ActionRow(title=_("Check"), subtitle=state["verdict"], subtitle_lines=4))
    rows.add(Adw.ActionRow(title=_("Setup"), subtitle=_("Done") if state["setup_done"] else _("Not done")))
    rows.add(Adw.ActionRow(title=_("GPU in the Windows VM"),
                           subtitle=_("Yes: Windows (GPU) in the menu opens the Windows desktop with Looking Glass")
                           if state.get("in_vm") else _("No")))

    def run(action):
        try:
            gpu_passthrough.open_terminal(action)
        except (OSError, RuntimeError, ValueError) as problem:
            _result(center, _("Full GPU passthrough (experimental)"), False, str(problem))

    def ask(title, text, action):
        return lambda: dialog(center.window, title, text, _("Open the terminal"), lambda: run(action))

    # The one button: GPU to the VM, VM made again with the GPU and Looking Glass (same Windows disk), then the VM and
    # Looking Glass start. Its opposite gives the GPU back.
    main = Gtk.Box(spacing=8)
    use = button(_("Use the GPU in the VM"), ask(
        _("Use the GPU in the Windows VM?"),
        _("A terminal opens. It installs Looking Glass if it is missing (after asking), shuts the Windows VM down "
          "(save your work first), gives the GPU to the VM and adds it to the VM with Looking Glass without touching "
          "the Windows disk, turns the automatic suspension of the VM off, then starts Windows and Looking Glass. "
          "sudo asks for your password."), "use-in-vm"))
    use.add_css_class("suggested-action")
    use.set_sensitive(state.get("can_use_in_vm", False))
    main.append(use)
    back = button(_("Give the GPU back to Omarchy…"), ask(
        _("Take the GPU out of the Windows VM?"),
        _("A terminal opens: the Windows VM is shut down (save your work first) and made again without the GPU (same "
          "disk), the automatic suspension is set as before and the GPU goes back to Omarchy."), "stop-using-in-vm"))
    back.set_sensitive(state.get("in_vm", False))
    main.append(back)
    box.append(main)

    actions = Gtk.Box(spacing=8)
    setup = button(_("Set up (experimental)…"), ask(
        _("Set up GPU passthrough?"),
        _("EXPERIMENTAL. A terminal opens with the warning and the recovery steps; a copy of every file is made "
          "before any change; the wizard asks again before it changes the bootloader and the initramfs, and asks "
          "for your password."), "setup"))
    setup.set_sensitive(state["can_setup"])
    actions.append(setup)
    for action, text in (("vm", _("GPU to the VM")), ("host", _("GPU to the host")), ("none", _("No driver"))):
        mode_button = button(text, ask(_("Change where the GPU is?"),
                                        _("A terminal opens and asks for your password. Refused while a monitor is "
                                          "connected to the GPU or programs use it."), action))
        mode_button.set_sensitive(state["can_change"])
        actions.append(mode_button)
    undo = button(_("Undo the setup…"), ask(
        _("Undo the GPU passthrough setup?"),
        _("A terminal opens: every file is put back as it was before the setup; then restart the PC."), "uninstall"))
    undo.set_sensitive(state["setup_done"])
    actions.append(undo)
    box.append(actions)
    lg = button(_("Install Looking Glass (optional)…"), ask(
        _("Install Looking Glass?"),
        _("Only for the whole Windows desktop while the GPU is given to the VM; Windows apps keep using RemoteApp. "
          "A terminal opens and lists the packages (some from the AUR, community packages) before installing them."),
        "looking-glass"))
    lg.set_sensitive(state["can_change"])
    box.append(lg)


# ------------------------------------------------------------------------ Domain administration

AD_COMMAND = "/usr/bin/omarchy-enterprise-ad"
AD_TOOLS = (
    ("users", _("Users and computers"), "system-users-symbolic",
     _("Accounts, groups, computers and organizational units; account options, attributes and security")),
    ("dns", _("DNS"), "network-server-symbolic", _("Zones and records; forwarders, aging and scavenging")),
    ("dhcp", _("DHCP"), "network-wired-symbolic", _("Scopes, leases, reservations, options and failover (WinRM)")),
    ("gpo", _("Group Policy"), "document-properties-symbolic",
     _("Create, link and enforce GPOs; registry-based settings")),
    ("sites", _("Sites and Services"), "mark-location-symbolic", _("Sites, subnets, site links and domain controllers")),
    ("trusts", _("Domains and Trusts"), "network-workgroup-symbolic",
     _("Functional levels, operations masters, trusts and UPN suffixes")),
    ("admincenter", _("Administrative Center"), "user-trash-symbolic",
     _("Active Directory Recycle Bin and password settings objects")),
    ("adsi", _("ADSI Edit"), "accessories-text-editor-symbolic", _("Every naming context, attributes and permissions")),
    ("pki", _("Certification Authority"), "channel-secure-symbolic",
     _("Issued, pending and revoked certificates; templates to issue (WinRM)")),
    ("dfs", _("DFS Management"), "folder-remote-symbolic", _("Namespace folders and targets (WinRM)")),
    ("shares", _("Shared Folders"), "folder-publicshare-symbolic", _("Shares, permissions, sessions and open files (WinRM)")),
)


def open_ad_tool(center, page):
    try:
        subprocess.Popen([AD_COMMAND, "--page", page], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as error:
        _result(center, _("Active Directory tools"), False, str(error))


def domain_tools(center):
    """Launchers for the native Active Directory tools (omarchy-enterprise-ad)."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    rows = _section(box, _("Tools"),
                    _("Native tools in the spirit of Windows RSAT. They sign in with your Kerberos ticket (or ask "
                      "for your domain password once); Active Directory decides what your account may change. "
                      "The tools marked WinRM need Windows Remote Management (port 5985) on those servers."))
    if not os.access(AD_COMMAND, os.X_OK):
        rows.add(Adw.ActionRow(title=_("Active Directory tools"), subtitle=_("Not installed")))
        return box
    for page, title, icon, subtitle in AD_TOOLS:
        row = Adw.ActionRow(title=title, subtitle=subtitle, activatable=True)
        row.add_prefix(Gtk.Image.new_from_icon_name(icon))
        row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        row.connect("activated", lambda _row, name=page: open_ad_tool(center, name))
        rows.add(row)
    box.append(label(_("Not covered (use Windows): creating trusts, transferring operations masters, Group Policy "
                       "security settings, scripts and preferences."), "dim-label"))
    _migration_section(center, box)
    return box


MIGRATION_PARTS = (
    ("files", _("Files"), _("Desktop, Documents, Pictures, Music, Videos, Downloads (also when moved into OneDrive)")),
    ("bookmarks", _("Bookmarks"), _("Edge, Chrome and Firefox → the browser of Omarchy and an HTML file")),
    ("drives", _("Network drives"), _("Mapped drives → bookmarks of the file manager (WinRM)")),
    ("printers", _("Printers"), _("Shared printers → print queues with the user's Kerberos ticket (WinRM)")),
    ("apps", _("Programs"), _("List of the installed programs, with where each one runs on Omarchy (WinRM)")),
)


def _migration_section(center, box):
    """Migration from a Windows PC: the technician's ticket reads the old PC; files go to the user's home."""
    from .. import windows_migration
    rows = _section(box, _("Migration from Windows"),
                    _("Moves a user from an old Windows PC of the domain to this PC in one step. It runs with your "
                      "Kerberos ticket, so your account needs administrator rights on the old PC (C$ and WinRM). "
                      "The user must have signed in on this PC once. Files already here are never replaced."))
    computer = _text(rows, _("Old Windows PC (e.g. PC-01)"))
    user = _text(rows, _("User (user, DOMAIN\\user or user@domain)"))
    switches = {}
    for key, title, subtitle in MIGRATION_PARTS:
        switches[key] = _switch(rows, title, True, subtitle)
    outlook = _switch(rows, _("Outlook data files (.pst, .ost)"), False,
                      _("Often many GB and not used on Omarchy: the mail stays on the mail server"))

    def start(dry_run):
        cache = windows_migration.own_ticket_cache()
        if not cache:
            _result(center, _("Migration from Windows"), False,
                    _("No Kerberos ticket in a file for your account: sign out and in again, or run kinit."))
            return
        parts = ",".join(key for key, switch in switches.items() if switch.get_active())
        if not parts:
            return
        progress = _progress_file()
        args = ["migrate", "--from", computer.get_text().strip(), "--user", user.get_text().strip(),
                "--ccache", cache, "--only", parts] + (["--dry-run"] if dry_run else []) \
            + (["--outlook"] if outlook.get_active() else []) + (["--progress", progress] if progress else [])

        def operation(_token):
            return run_admin(args, timeout=windows_migration.COPY_TIMEOUT)

        def done(value):
            watching["on"] = False
            if progress:
                Path(progress).unlink(missing_ok=True)
            _result(center, _("Migration from Windows"), *value)

        watching = {"on": True}
        center.work(operation, done, cancellable=False)
        if progress:
            _watch_progress(center, progress, watching)

    actions = Gtk.Box(spacing=8)
    actions.append(button(_("Preview"), lambda: start(True)))
    actions.append(button(_("Migrate"), lambda: dialog(
        center.window, _("Start the migration?"),
        _("The files are copied into the user's folders; it can take a long time. The old PC is only read."),
        _("Migrate"), lambda: start(False)), suggested=True))
    box.append(actions)


def _progress_file():
    """A private file the privileged migration appends its steps to; None if there is no runtime folder."""
    import tempfile as _tempfile
    folder = os.environ.get("XDG_RUNTIME_DIR")
    if not folder or not os.path.isdir(folder):
        return None
    fd, path = _tempfile.mkstemp(prefix="oe-migrate-", suffix=".log", dir=folder)
    os.close(fd)  # mkstemp: 0600, ours
    return path


def _watch_progress(center, path, watching):
    """Under the spinner: the last step of the migration and the time it has been running."""
    from gi.repository import GLib
    import time as _time
    line = label("", "dim-label")
    line.set_wrap(True)
    center.body.append(line)
    started = _time.monotonic()

    def tick():
        if not watching["on"]:
            return False
        try:
            with open(path, encoding="utf-8", errors="replace") as stream:
                lines = [text.strip() for text in stream.read()[-4096:].splitlines() if text.strip()]
        except OSError:
            lines = []
        minutes = int(_time.monotonic() - started) // 60
        line.set_text((lines[-1] if lines else _("Starting…")) + "  ·  " + _("%d min") % minutes)
        return True
    tick()
    GLib.timeout_add_seconds(2, tick)


# ------------------------------------------------------------------------------- Sign-in & SSH

def _run_oe_admin(center, title, args, *, stdin_text=None, timeout=60):
    """Run /usr/bin/omarchy-enterprise <args> as root through pkexec."""
    def operation(_token):
        try:
            done = admin_auth.run(["/usr/bin/omarchy-enterprise", *args], stdin_text=stdin_text, timeout=timeout)
        except (OSError, subprocess.SubprocessError) as error:
            return False, str(error)
        if done.returncode in (126, 127):
            return False, _("Administrator authorization was cancelled or refused.")
        return done.returncode == 0, (done.stdout + done.stderr).strip()

    def finished(value):
        _result(center, title, *value)
        center.refresh()

    center.work(operation, finished, cancellable=False)


def browser_sso_section(center):
    """Active Directory page: opt-in Kerberos SSO for Firefox and Chromium/Chrome."""
    from .. import browser_sso
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    rows = _section(
        box,
        _("Browser Kerberos SSO"),
        _("Off by default. Configures SPNEGO/Negotiate single sign-on in Firefox and Chromium/Chrome for the listed "
          "intranet domains without overwriting existing browser policies."),
    )
    st = browser_sso.status()
    summary = (_("Active ({count} domain(s))").format(count=len(st["allowlist"]))
               if st["enabled"] and st["allowlist"] else _("Off"))
    rows.add(Adw.ActionRow(title=_("Current state"), subtitle=summary))
    enabled = _switch(rows, _("Enable Kerberos SSO in browsers"), bool(st["enabled"]))
    allowlist = _text(rows, _("Allowed domains (comma-separated, e.g. .example.com)"),
                      ", ".join(st["allowlist"]))
    delegated = _text(rows, _("Delegated domains (optional, comma-separated)"),
                      ", ".join(st["delegated"]))
    non_fqdn = _switch(rows, _("Allow non-FQDN hostnames (Firefox)"), bool(st["allow_non_fqdn"]))

    def on_apply():
        if not enabled.get_active() or not allowlist.get_text().strip():
            _run_oe_admin(center, _("Browser Kerberos SSO"), ["browser-sso", "disable"])
            return
        cmd = ["browser-sso", "apply", "--allowlist", allowlist.get_text().strip()]
        if delegated.get_text().strip():
            cmd += ["--delegated", delegated.get_text().strip()]
        if non_fqdn.get_active():
            cmd.append("--allow-non-fqdn")
        _run_oe_admin(center, _("Browser Kerberos SSO"), cmd)

    actions = Gtk.Box(spacing=8)
    actions.append(button(_("Apply"), on_apply))
    actions.append(button(_("Disable"), lambda: _run_oe_admin(
        center, _("Browser Kerberos SSO"), ["browser-sso", "disable"])))
    box.append(actions)
    return box


def password_expiry_section(center):
    """Active Directory page: opt-in domain password expiry notice and password change."""
    from .. import password_expiry
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    rows = _section(
        box,
        _("Password expiry notice"),
        _("Off by default. Periodically checks Active Directory for the signed-in user's password expiry using "
          "their Kerberos ticket and notifies before it expires."),
    )
    st = password_expiry.status()
    summary = (_("Active (warn {days} day(s) before)").format(days=st["warn_days"])
               if st["enabled"] else _("Off"))
    rows.add(Adw.ActionRow(title=_("Current state"), subtitle=summary))
    enabled = _switch(rows, _("Enable password expiry notifications"), bool(st["enabled"]))
    warn_days = _spin(rows, _("Warn days before expiry"), int(st["warn_days"]), 1, 90)
    interval = _spin(rows, _("Check interval (hours)"), int(st["check_interval_hours"]), 1, 168)

    def on_apply():
        if not enabled.get_active():
            _run_oe_admin(center, _("Password expiry notice"), ["password-expiry", "disable"])
            return
        _run_oe_admin(center, _("Password expiry notice"), [
            "password-expiry", "apply",
            "--warn-days", str(int(warn_days.get_value())),
            "--interval-hours", str(int(interval.get_value())),
        ])

    def on_change_pw():
        try:
            password_expiry.launch_password_change()
        except (password_expiry.Invalid, OSError) as error:
            _result(center, _("Change domain password"), False, str(error))

    actions = Gtk.Box(spacing=8)
    actions.append(button(_("Apply"), on_apply))
    actions.append(button(_("Disable"), lambda: _run_oe_admin(
        center, _("Password expiry notice"), ["password-expiry", "disable"])))
    actions.append(button(_("Change domain password"), on_change_pw))
    box.append(actions)
    return box


def screen_lock_section(center):
    """Sign-in & SSH page: opt-in idle screen lock (non-RDP) and legal login banner."""
    from .. import screen_lock
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    rows = _section(
        box,
        _("Screen lock & legal login banner"),
        _("Off by default. Enforces idle screen locking via hypridle/hyprlock on local console sessions only "
          "(oe-rdp sessions are excluded) without overwriting user config files, and optionally shows a legal "
          "notice on the Enterprise login screen."),
    )
    st = screen_lock.status()
    parts = []
    if not st["available"]:
        parts.append(_("Idle lock not available: {programs} not installed").format(programs=", ".join(st["missing"])))
    elif st["active"]:
        parts.append(_("Lock after {minutes} min").format(minutes=st["idle_timeout_minutes"]))
    if st["banner_enabled"] and st["banner_text"]:
        parts.append(_("Legal banner active"))
    rows.add(Adw.ActionRow(title=_("Current state"), subtitle=", ".join(parts) if parts else _("Off")))

    lock_sw = _switch(rows, _("Enable idle screen lock policy"), bool(st["active"]))
    idle_min = _spin(rows, _("Idle timeout before lock (minutes)"), int(st["idle_timeout_minutes"]), 1, 240)
    dpms_min = _spin(rows, _("Display off timeout (minutes, 0 = off)"), int(st["dpms_off_minutes"]), 0, 480)
    for row in (lock_sw, idle_min, dpms_min):
        row.set_sensitive(st["available"])
    banner_sw = _switch(rows, _("Show legal banner on Enterprise login screen"), bool(st["banner_enabled"]))
    banner_title = _text(rows, _("Legal banner title"), st["banner_title"])
    banner_text = _text(rows, _("Legal banner text"), st["banner_text"])

    def on_apply():
        want_lock = st["available"] and lock_sw.get_active()
        want_banner = banner_sw.get_active() and bool(banner_text.get_text().strip())
        if not want_lock and not want_banner:
            _run_oe_admin(center, _("Screen lock & legal login banner"), ["screen-lock", "disable"])
            return
        cmd = [
            "screen-lock", "apply",
            "--idle-minutes", str(int(idle_min.get_value())),
            "--dpms-minutes", str(int(dpms_min.get_value())),
        ]
        if want_lock:
            cmd.append("--enable-lock")
        if want_banner:
            cmd += [
                "--enable-banner",
                "--banner-title", banner_title.get_text().strip(),
                "--banner-text", banner_text.get_text().strip(),
            ]
        _run_oe_admin(center, _("Screen lock & legal login banner"), cmd)

    actions = Gtk.Box(spacing=8)
    actions.append(button(_("Apply"), on_apply))
    actions.append(button(_("Disable"), lambda: _run_oe_admin(
        center, _("Screen lock & legal login banner"), ["screen-lock", "disable"])))
    box.append(actions)
    return box


def monitor_standby_section(center):
    """Sign-in & SSH page: monitors that disconnect in standby (screens lighting up again on the lock screen)."""
    from .. import monitor_standby as ms
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    rows = _section(
        box, _("Screens that light up again on the lock screen"),
        _("Some monitors disconnect a few seconds after the screen switches off, and come back switched on: on the "
          "lock screen the screens then go dark and light up again in a loop. The test finds them; keeping their "
          "connector connected fixes it from the next restart."))
    info = ms.status()
    test = info.get("last_test") or {}
    flapping = test.get("disconnected") or []
    connected = [c["name"] for c in info["connectors"] if c["status"] == "connected"]
    for name in sorted(set(connected) | set(info["held_next_boot"])):
        if name in info["held_now"] and name in info["held_next_boot"]:
            state_text = _("Kept connected")
        elif name in info["held_next_boot"]:
            state_text = _("Kept connected after the next restart")
        elif name in info["held_now"]:
            state_text = _("Released after the next restart")
        elif name in flapping:
            state_text = _("Disconnects in standby")
        elif test:
            state_text = _("OK")
        else:
            state_text = _("Not tested")
        row = Adw.ActionRow(title=name, subtitle=state_text)
        if info["boot_tools"]:
            if name in info["held_next_boot"]:
                release_button = button(_("Release"), lambda n=name: _run_oe_admin(
                    center, _("Monitors"), ["monitors", "release", n], timeout=900))
                release_button.set_valign(Gtk.Align.CENTER)
                row.add_suffix(release_button)
            else:
                hold_button = button(_("Keep connected"), lambda n=name: _run_oe_admin(
                    center, _("Monitors"), ["monitors", "hold", n], timeout=900))
                hold_button.set_valign(Gtk.Align.CENTER)
                if name in flapping:
                    hold_button.add_css_class("suggested-action")
                row.add_suffix(hold_button)
        rows.add(row)
    if test:
        rows.add(Adw.ActionRow(title=_("Last test"), subtitle=test.get("when", "")))
    if not info["boot_tools"]:
        rows.add(Adw.ActionRow(title=_("Not available"), subtitle=_("Keeping a monitor connected needs Omarchy 4.x.")))

    def run_test():
        def operation(_token):
            try:
                result = ms.run_test(out=lambda _line: None)
            except (RuntimeError, OSError) as error:
                return False, str(error)
            found = result["disconnected"]
            if found:
                return True, _("Disconnected in standby: {monitors}. Choose Keep connected, then restart the PC.").format(
                    monitors=", ".join(found))
            return True, _("No monitor disconnected in standby.")

        def finished(value):
            _result(center, _("Monitor test"), *value)
            center.refresh()

        center.work(operation, finished, cancellable=False)

    actions = Gtk.Box(spacing=8)
    actions.append(button(_("Test the monitors"), lambda: dialog(
        center.window, _("Test the monitors?"),
        _("The screens switch off for about 20 seconds. Do not touch the mouse or the keyboard until they come back."),
        _("Test"), run_test)))
    box.append(actions)
    return box


def printer_pjl_section(center):
    """Printers page: generic PostScript queues that print the code as text."""
    from .. import printer_pjl as pp
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    rows = _section(
        box, _("Printers that print code instead of the document"),
        _("A network printer added with the generic PostScript driver may print pages of code (%!PS-Adobe...). "
          "Adding PJL tells the printer the language before each job; it can be removed again."))
    items = pp.status()
    if not items:
        rows.add(Adw.ActionRow(title=_("No printer queue")))
    labels = {
        "pjl": _("PJL added"),
        "suggested": _("May print PostScript as text: add PJL"),
        "possible": _("PostScript sent to the printer: add PJL if it prints code"),
        "not-needed": _("Nothing to do"),
        "unknown": _("Driver not readable"),
    }
    for item in items:
        row = Adw.ActionRow(title=item["queue"], subtitle=f"{item['model'] or '?'} - {labels[item['advice']]}")
        if item["advice"] in ("suggested", "possible"):
            add = button(_("Add PJL"), lambda q=item["queue"]: _run_oe_admin(
                center, _("Printers"), ["printers", "pjl", "add", q]))
            if item["advice"] == "suggested":
                add.add_css_class("suggested-action")
            add.set_valign(Gtk.Align.CENTER)
            row.add_suffix(add)
        elif item["advice"] == "pjl":
            remove = button(_("Remove PJL"), lambda q=item["queue"]: _run_oe_admin(
                center, _("Printers"), ["printers", "pjl", "remove", q]))
            remove.set_valign(Gtk.Align.CENTER)
            row.add_suffix(remove)
        rows.add(row)
    return box


def network_drives_section(center):
    """File Servers page: opt-in asynchronous network drives at login per AD group."""
    from .. import network_drives
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    rows = _section(
        box,
        _("Network drives at login"),
        _("Off by default. Mounts SMB shares asynchronously after login per AD group using your Kerberos ticket "
          "(without modifying PAM). A slow or unreachable share never blocks sign-in. Managed Nautilus bookmarks "
          "remain independent."),
    )
    st = network_drives.status()
    summary = (_("Active ({count} drive(s))").format(count=len(st["drives"]))
               if st["enabled"] and st["drives"] else _("Off"))
    rows.add(Adw.ActionRow(title=_("Current state"), subtitle=summary))
    enabled = _switch(rows, _("Enable network drives at login"), bool(st["enabled"]))
    timeout = _spin(rows, _("Per-drive mount timeout (seconds)"), int(st["timeout_seconds"]), 3, 30)
    specs_text = "; ".join(network_drives.format_spec_line(d) for d in st["drives"])
    drives_entry = _text(rows, _("Drives (semicolon-separated: Name | smb://server/share | group1, group2)"),
                         specs_text)

    def on_apply():
        raw_items = [item.strip() for item in drives_entry.get_text().split(";") if item.strip()]
        if not enabled.get_active() or not raw_items:
            _run_oe_admin(center, _("Network drives at login"), ["network-drives", "disable"])
            return
        cmd = ["network-drives", "apply", "--timeout", str(int(timeout.get_value()))]
        for item in raw_items:
            cmd += ["--drive", item]
        _run_oe_admin(center, _("Network drives at login"), cmd)

    def on_mount_now():
        def operation(_token):
            res = network_drives.mount_all(force=True)
            if not res:
                return True, _("No eligible drives to mount (or no Kerberos ticket).")
            return True, "\n".join(f"{r.get('name', r['uri'])}: {r['status']}" for r in res)

        center.work(operation, lambda val: _result(center, _("Mount network drives"), *val), cancellable=False)

    actions = Gtk.Box(spacing=8)
    actions.append(button(_("Apply"), on_apply))
    actions.append(button(_("Disable"), lambda: _run_oe_admin(
        center, _("Network drives at login"), ["network-drives", "disable"])))
    actions.append(button(_("Mount eligible drives now"), on_mount_now))
    box.append(actions)
    return box


def update_policy_section(center):
    """Updates & Recovery page: opt-in scheduled update policy (no auto-reboot)."""
    from .. import update_policy
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    rows = _section(
        box,
        _("Update policy"),
        _("Off by default. Schedules update checks or unattended apply inside a maintenance window, takes a snapper "
          "snapshot before applying, and never auto-reboots. The whole system is updated, the kernel included, or "
          "nothing: when a critical package is waiting, users are only told. "
          "Nothing is installed while a Remote Desktop session is open."),
    )
    st = update_policy.status()
    summary = (_("Active ({mode}, {start}–{end})").format(mode=st["mode"], start=st["window_start"], end=st["window_end"])
               if st["enabled"] else _("Off"))
    rows.add(Adw.ActionRow(title=_("Current state"), subtitle=summary))
    if st["failure"]:
        failed = st["failure"]
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(failed["timestamp"] or 0))
        title = (_("Last update run postponed ({when})") if failed["status"] in update_policy.RETRIES
                 else _("Last update run failed ({when})"))
        rows.add(Adw.ActionRow(
            title=title.format(when=when), use_markup=False, subtitle_lines=0,
            subtitle="\n".join(filter(None, (
                update_policy.failure_text(failed["status"], failed["rollback_snapshot"]), failed["detail"])))))
    if st["rdp_postponed_days"]:
        postponed = Adw.ActionRow(
            title=_("Updates postponed for {days} days by Remote Desktop sessions").format(days=st["rdp_postponed_days"]),
            subtitle=_("Sessions that are open, or disconnected and never closed, hold the updates back. Close those that "
                       "are no longer needed on the Remote Desktop page: nothing is closed or installed by force."),
            subtitle_lines=0)
        postponed.add_prefix(Gtk.Image.new_from_icon_name("dialog-warning-symbolic"))
        rows.add(postponed)
    elif st["rdp_skipped_at"]:
        rows.add(Adw.ActionRow(
            title=_("Updates waiting: a Remote Desktop session was open"),
            subtitle=time.strftime("%Y-%m-%d %H:%M", time.localtime(st["rdp_skipped_at"]))))
    if st["reboot_required"]:
        rows.add(Adw.ActionRow(title=_("Restart to use the new kernel"),
                               subtitle=_("The computer never restarts by itself.")))
    if st["held"]:
        rows.add(Adw.ActionRow(
            title=_("Updates not installed: critical packages are waiting"),
            subtitle=(_("{packages}. Update this computer by hand (omarchy update), then check Remote Desktop.")
                      if incoming_rdp_installed() else
                      _("{packages}. Update this computer by hand (omarchy update).")).format(
                packages=", ".join(st["held"]))))
    enabled = _switch(rows, _("Enable scheduled update policy"), bool(st["enabled"]))

    modes = ("notify", "apply")
    mode_row = Adw.ActionRow(title=_("Mode"))
    mode_drop = Gtk.DropDown.new_from_strings([_("Notify only"), _("Apply updates (no auto-reboot)")])
    mode_drop.set_valign(Gtk.Align.CENTER)
    mode_drop.set_selected(modes.index(st["mode"]) if st["mode"] in modes else 0)
    mode_row.add_suffix(mode_drop)
    rows.add(mode_row)

    w_start = _text(rows, _("Window start (HH:MM)"), st["window_start"])
    w_end = _text(rows, _("Window end (HH:MM)"), st["window_end"])
    days = _text(rows, _("Days (mon,tue,wed,thu,fri,sat,sun)"), ",".join(st["days"]))
    snap_sw = _switch(rows, _("Take snapper snapshot before applying updates"), bool(st["snapshot_before_apply"]))
    crit_sw = _switch(
        rows,
        _("Install updates even with critical packages among them"),
        bool(st["allow_domain_critical"]),
        _("Off by default: with one of these waiting, nothing is installed: {packages}").format(
            packages=", ".join(update_policy.holding_packages({}))),
    )
    extra = _text(rows, _("Other packages that hold the updates back (comma-separated)"), ", ".join(st["extra_excluded"]))

    def on_apply():
        if not enabled.get_active():
            _run_oe_admin(center, _("Update policy"), ["update-policy", "disable"])
            return
        cmd = [
            "update-policy", "apply",
            "--mode", modes[mode_drop.get_selected()],
            "--window-start", w_start.get_text().strip() or "02:00",
            "--window-end", w_end.get_text().strip() or "05:00",
            "--days", days.get_text().strip() or "mon,tue,wed,thu,fri,sat,sun",
        ]
        if not snap_sw.get_active():
            cmd.append("--no-snapshot")
        if crit_sw.get_active():
            cmd.append("--allow-domain-critical")
        if extra.get_text().strip():
            cmd += ["--extra-excluded", extra.get_text().strip()]
        _run_oe_admin(center, _("Update policy"), cmd)

    actions = Gtk.Box(spacing=8)
    actions.append(button(_("Apply"), on_apply))
    actions.append(button(_("Disable"), lambda: _run_oe_admin(
        center, _("Update policy"), ["update-policy", "disable"])))
    box.append(actions)
    return box


def _admin_action(center, title, args, *, timeout=300):
    def operation(_token):
        return run_admin(args, timeout=timeout)

    def done(value):
        _result(center, title, *value)
        center.refresh()

    center.work(operation, done, cancellable=False)


def access_page(center, details):
    """Login screen (greetd + Enterprise screen, or SDDM) and SSH for domain groups."""
    from .. import remote_shell
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
    login = details.get("login_screen") or {}
    shell = details.get("ssh") or {}

    rows = _section(box, _("Login screen"),
                    _("The Enterprise login screen has Omarchy's look and signs in domain accounts and local accounts "
                      "(button in the top-left corner, or Tab on the name). Changes take effect at the next restart."))
    enterprise = login.get("display_manager") == "greetd" and login.get("greetd_config") == "enterprise"
    rows.add(Adw.ActionRow(title=_("In use"), subtitle=_("Enterprise login screen") if enterprise else
                           (login.get("display_manager") or _("Unknown"))))
    actions = Gtk.Box(spacing=8)
    actions.append(button(_("Use the Enterprise login screen"), lambda: dialog(
        center.window, _("Use the Enterprise login screen?"),
        _("It replaces the current login screen at the next restart. Administrator authorization is required."),
        _("Apply"), lambda: _admin_action(center, _("Login screen"), ["login-screen", "enable"])), suggested=not enterprise))
    actions.append(button(_("Go back to SDDM"), lambda: dialog(
        center.window, _("Go back to SDDM?"),
        _("SDDM is used from the next restart. Omarchy updates may switch back to their own screen."),
        _("Apply"), lambda: _admin_action(center, _("Login screen"), ["login-screen", "disable"]))))
    box.append(actions)

    rows = _section(box, _("SSH for domain accounts"),
                    _("Local accounts sign in over SSH as before. Domain accounts are accepted only when they belong "
                      "to one of these groups, with their password or a Kerberos ticket."))
    groups = _text(rows, _("Allowed AD groups (comma-separated, e.g. domain admins@example.com)"),
                   ", ".join(shell.get("groups") or []))
    kerberos = _switch(rows, _("Accept Kerberos tickets"), shell.get("kerberos", True) if shell.get("domain_ssh") else True,
                       _("Single sign-on from domain computers (GSSAPI)"))
    error = label("", "error")
    box.append(error)

    def apply():
        try:
            chosen = remote_shell.check_groups(_items(groups.get_text()))
        except ValueError:
            error.set_text(_("Check: ") + _("Allowed AD groups"))
            return
        error.set_text("")
        args = ["ssh", "enable"] + [part for group in chosen for part in ("--group", group)]
        if not kerberos.get_active():
            args.append("--no-kerberos")
        dialog(center.window, _("Apply SSH access?"),
               _("sshd is reloaded; open SSH sessions stay. Administrator authorization is required."),
               _("Apply"), lambda: _admin_action(center, _("SSH access"), args))

    actions = Gtk.Box(spacing=8)
    actions.append(button(_("Apply SSH access"), apply, suggested=True))
    if shell.get("domain_ssh"):
        actions.append(button(_("Turn off SSH for domain accounts"), lambda: dialog(
            center.window, _("Turn off SSH for domain accounts?"), _("Local accounts keep SSH access."),
            _("Turn off"), lambda: _admin_action(center, _("SSH access"), ["ssh", "disable"]), destructive=True)))
    box.append(actions)
    return box



def vmware_page(center, current):
    """Horizon and vCenter servers as menu entries; Horizon from the AUR; VMware Remote Console from its .bundle."""
    from .. import vmware_clients
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
    rows = _section(box, _("Servers"),
                    _("Each server becomes an entry of the Omarchy menu for every account of this PC. Horizon: the "
                      "connection server; vCenter: opens the vSphere Client in the browser. Format: name=host "
                      "(the name is optional)."))
    horizon = _text(rows, _("Horizon servers (comma-separated, e.g. Office=horizon.example.com)"),
                    ", ".join(f"{s['name']}={s['url'].removeprefix('https://')}" for s in current.get("horizon", [])))
    vsphere = _text(rows, _("vCenter servers (comma-separated, e.g. vcenter.example.com)"),
                    ", ".join(f"{s['name']}={s['url'].removeprefix('https://')}" for s in current.get("vsphere", [])))
    error = label("", "error")
    box.append(error)

    def save():
        try:
            chosen = vmware_clients.check(_items(horizon.get_text()), _items(vsphere.get_text()))
        except ValueError as problem:
            error.set_text(_("Check: ") + str(problem))
            return
        error.set_text("")
        args = ["vmware", "set"]
        for item in chosen["horizon"]:
            args += ["--horizon", f"{item['name']}={item['url']}"]
        for item in chosen["vsphere"]:
            args += ["--vsphere", f"{item['name']}={item['url']}"]
        _admin_action(center, _("VMware"), args)

    actions = Gtk.Box(spacing=8)
    actions.append(button(_("Save servers"), save, suggested=True))
    box.append(actions)

    clients = _section(box, _("Clients"),
                       _("The clients are not part of Omarchy Enterprise (licence of the vendors). Horizon comes from "
                         "the AUR package omnissa-horizon-client, built from Omnissa's own download; VMware Remote "
                         "Console from the file you download from the Broadcom support portal."))
    row = Adw.ActionRow(title=_("Omnissa Horizon Client"),
                        subtitle=(_("Installed") + " " + current.get("horizon_version", "")).strip()
                        if current.get("horizon_installed") else _("Not installed"))

    def install_horizon():
        try:
            vmware_clients.install_horizon()
        except (OSError, RuntimeError) as problem:
            _result(center, _("Omnissa Horizon Client"), False, str(problem))

    row.add_suffix(button(_("Update") if current.get("horizon_installed") else _("Install"), lambda: dialog(
        center.window, _("Install the Horizon client?"),
        _("A terminal opens and installs omnissa-horizon-client from the AUR (Arch User Repository, packages of the "
          "community): it asks for your password. The download comes from Omnissa."),
        _("Open the terminal"), install_horizon)))
    clients.add(row)

    vmrc = Adw.ActionRow(title=_("VMware Remote Console"),
                         subtitle=_("Installed") if current.get("vmrc_installed") else _("Not installed"))

    def choose_bundle():
        from gi.repository import GLib
        chooser = Gtk.FileDialog(title=_("VMware Remote Console for Linux (.bundle)"))

        def chosen(dialog_widget, outcome):
            try:
                path = dialog_widget.open_finish(outcome).get_path()
            except GLib.Error:
                return
            dialog(center.window, _("Install VMware Remote Console?"),
                   _("The VMware installer runs as administrator with the licence accepted (you accepted it when "
                     "downloading). Use only the file of the Broadcom support portal.") + "\n\n" + os.path.basename(path),
                   _("Accept the licence and install"),
                   lambda: _admin_action(center, _("VMware Remote Console"),
                                         ["vmware", "install-vmrc", "--bundle", path, "--accept-eula"]))
        chooser.open(center.window, None, chosen)

    vmrc.add_suffix(button(_("Install from file…"), choose_bundle))
    clients.add(vmrc)
    return box


def proxy_page(center, current):
    """HTTP proxy for every account: /etc/environment block + sudo drop-in, through services-apply."""
    from .. import proxy
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
    rows = _section(box, _("Proxy server"),
                    _("Browsers, updates (pacman) and command-line tools use it for every account, local and domain, "
                      "from the next sign-in. Addresses in the exceptions are reached directly: keep the domain and "
                      "the internal networks there, the Active Directory tools need them."))
    host = _text(rows, _("Proxy host (e.g. proxy.example.com)"), current.get("host", ""))
    port = _spin(rows, _("Port"), int(current.get("port") or 3128), 1, 65535)
    exceptions = _text(rows, _("Exceptions (comma-separated: .example.com, 10.0.0.0/8)"),
                       ", ".join(current.get("exceptions") or []))
    error = label("", "error")
    box.append(error)

    def apply():
        try:
            chosen_host, chosen_port, chosen = proxy.check(host.get_text(), int(port.get_value()), _items(exceptions.get_text()))
        except ValueError:
            error.set_text(_("Check: ") + _("Proxy server"))
            return
        error.set_text("")
        args = ["proxy", "enable", "--host", chosen_host, "--port", str(chosen_port)]
        for item in chosen:
            args += ["--exception", item]
        dialog(center.window, _("Use this proxy?"),
               _("It applies from the next sign-in; open sessions keep their settings. Administrator authorization is required."),
               _("Apply"), lambda: _admin_action(center, _("Proxy"), args))

    actions = Gtk.Box(spacing=8)
    actions.append(button(_("Apply proxy"), apply, suggested=True))
    if current.get("enabled"):
        actions.append(button(_("Turn off the proxy"), lambda: dialog(
            center.window, _("Turn off the proxy?"), _("Connections go direct from the next sign-in."),
            _("Turn off"), lambda: _admin_action(center, _("Proxy"), ["proxy", "disable"]), destructive=True)))
    box.append(actions)
    return box


def firewall_page(center, current):
    """ufw rules: allow Remote Desktop, SSH or a port from an address; delete a rule; turn the firewall on/off."""
    from .. import firewall
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
    if not current.get("installed"):
        box.append(label(_("ufw is not installed: install it with `sudo pacman -S ufw`.")))
        return box
    names = {"3389": _("Remote Desktop"), "22": "SSH"}

    rows = _section(box, _("Allow access"),
                    _("Lets one computer or network reach a service of this PC. Leave \"To\" empty for every "
                      "address of this PC."))
    services = (("rdp", _("Remote Desktop (3389/tcp)")), ("ssh", _("SSH (22/tcp)")), ("port", _("Other port")))
    service = Adw.ComboRow(title=_("Service"), model=Gtk.StringList.new([title for _key, title in services]))
    rows.add(service)
    port = _text(rows, _("Port or range (e.g. 8080 or 6000:6010)"))
    protocol = Adw.ComboRow(title=_("Protocol"), model=Gtk.StringList.new(list(firewall.PROTOCOLS)))
    rows.add(protocol)
    source = _text(rows, _("From: address or network (e.g. 192.0.2.0/24; empty = any)"))
    destination = _text(rows, _("To: address of this PC (optional)"))
    error = label("", "error")
    box.append(error)

    def chosen_service(*_args):
        other = services[service.get_selected()][0] == "port"
        port.set_visible(other)
        protocol.set_visible(other)
    service.connect("notify::selected", chosen_service)
    chosen_service()

    def allow():
        key = services[service.get_selected()][0]
        try:
            from_address = firewall.check_address(source.get_text())
            to_address = firewall.check_address(destination.get_text())
            args = ["firewall", "allow", "--from", from_address, "--to", to_address]
            if key == "port":
                args += ["--port", firewall.check_port(port.get_text()),
                         "--proto", firewall.PROTOCOLS[protocol.get_selected()]]
            else:
                args += ["--service", key]
        except ValueError as problem:
            error.set_text(_("Check: ") + str(problem))
            return
        error.set_text("")
        warning = _("Every computer that can reach this PC is allowed.") if from_address == "any" else ""
        dialog(center.window, _("Add this rule?"),
               (warning + " " if warning else "") + _("Administrator authorization is required."),
               _("Allow"), lambda: _admin_action(center, _("Firewall"), args))

    actions = Gtk.Box(spacing=8)
    actions.append(button(_("Allow"), allow, suggested=True))
    box.append(actions)

    rows = _section(box, _("Rules"), _("Incoming connections that do not match a rule are blocked."))
    for rule in current.get("rules") or []:
        if "port" not in rule:
            rows.add(Adw.ActionRow(title=rule["text"], subtitle=rule["comment"] or _("Not editable here")))
            continue
        title = f"{names.get(rule['port'], _('Port') + ' ' + rule['port'])} · {rule['port']}/{rule['proto']}"
        if rule["action"] != "allow":
            title += f" · {rule['action']}"
        subtitle = _("from {source} to {destination}").format(
            source=_("any") if rule["from"] == "any" else rule["from"],
            destination=_("any") if rule["to"] == "any" else rule["to"])
        if rule["comment"]:
            subtitle += f" · {rule['comment']}"
        row = Adw.ActionRow(title=title, subtitle=subtitle)
        if rule["editable"]:
            remove = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER,
                                tooltip_text=_("Delete the rule"))
            remove.add_css_class("flat")
            args = ["firewall", "delete", "--rule-action", rule["action"], "--proto", rule["proto"],
                    "--port", rule["port"], "--from", rule["from"], "--to", rule["to"]]
            risky = rule["port"] in ("22", "3389")
            remove.connect("clicked", lambda _b, args=args, risky=risky: dialog(
                center.window, _("Delete this rule?"),
                (_("If you are connected through this service you may be cut off.") + " " if risky else "")
                + _("Administrator authorization is required."),
                _("Delete"), lambda: _admin_action(center, _("Firewall"), args), destructive=True))
            row.add_suffix(remove)
        rows.add(row)

    actions = Gtk.Box(spacing=8)
    if current.get("enabled"):
        actions.append(button(_("Turn off the firewall"), lambda: dialog(
            center.window, _("Turn off the firewall?"), _("Every service of this PC becomes reachable from the network."),
            _("Turn off"), lambda: _admin_action(center, _("Firewall"), ["firewall", "disable"]), destructive=True)))
    else:
        actions.append(button(_("Turn on the firewall"), lambda: dialog(
            center.window, _("Turn on the firewall?"),
            _("Only the rules above stay reachable: check that SSH or Remote Desktop are listed if you use them."),
            _("Turn on"), lambda: _admin_action(center, _("Firewall"), ["firewall", "enable"])), suggested=True))
    box.append(actions)
    return box


def group_policy_page(center, current):
    """gpresult in the page; gpupdate, simulation and automatic refresh through services-apply group-policy."""
    from .. import group_policy
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
    last = current.get("last") or {}
    names = {"rdp": _("Remote Desktop"), "ssh": _("SSH for domain accounts"), "proxy": _("Proxy server"),
             "firewall": _("Firewall"), "admins": _("Administrators"), "login_screen": _("Login screen"),
             "winapps": _("Windows apps")}

    rows = _section(box, _("Applied Group Policy Objects"),
                    _("The GPOs linked to this computer's site, domain and OUs, in order of application: a later one wins."))
    for gpo in last.get("gpos") or []:
        rows.add(Adw.ActionRow(title=gpo.get("name") or gpo.get("guid", ""),
                               subtitle=_("{count} Omarchy Enterprise settings").format(count=gpo.get("omarchy_settings", 0))
                               + " · " + gpo.get("guid", "") + (f" · {gpo['note']}" if gpo.get("note") else "")))
    if not last.get("gpos"):
        rows.add(Adw.ActionRow(title=_("None yet"), subtitle=_("Press Refresh now.")))

    rows = _section(box, _("Settings from Group Policy"),
                    _("Areas not listed keep the settings made on this PC."))
    for area, values in sorted((last.get("settings") or {}).items()):
        detail = ", ".join(f"{key} = {', '.join(value) if isinstance(value, list) else value}"
                           for key, value in sorted(values.items()))
        rows.add(Adw.ActionRow(title=names.get(area, area), subtitle=detail, subtitle_lines=3))
    for error in last.get("errors") or []:
        rows.add(Adw.ActionRow(title=_("Not applied"), subtitle=error, subtitle_lines=3))

    def run(args, title):
        def operation(_token):
            return run_admin(args, timeout=900)

        def done(value):
            ok, output = value
            dialog(center.window, title if ok else _("Not completed"), "", child=scrolled_text(output or _("No output.")))
            center.refresh()
        center.work(operation, done, cancellable=False)

    actions = Gtk.Box(spacing=8)
    actions.append(button(_("Refresh now (gpupdate)"), lambda: run(["group-policy", "update"], _("Group Policy applied")),
                          suggested=True))
    actions.append(button(_("Simulate"), lambda: run(["group-policy", "update", "--dry-run"], _("What would change"))))
    if current.get("automatic"):
        actions.append(button(_("Turn off automatic refresh"),
                              lambda: _admin_action(center, _("Group Policy"), ["group-policy", "disable"])))
    else:
        actions.append(button(_("Turn on automatic refresh"),
                              lambda: _admin_action(center, _("Group Policy"), ["group-policy", "enable"])))
    box.append(actions)

    lap = last.get("laps") or {}
    rows = _section(box, _("LAPS"),
                    _("The domain's LAPS policy rotates the password of the local administrator account and keeps it in "
                      "Active Directory (ms-Mcs-AdmPwd), readable with the usual LAPS tools by whoever the domain allows."))
    if not lap.get("enabled"):
        rows.add(Adw.ActionRow(title=_("Not enabled by Group Policy")))
    else:
        import time as _time
        rows.add(Adw.ActionRow(title=_("Account"), subtitle=lap.get("account", "root")))
        if lap.get("expires"):
            rows.add(Adw.ActionRow(title=_("Valid until"),
                                   subtitle=_time.strftime("%d/%m/%Y %H:%M", _time.localtime(lap["expires"]))))
        if lap.get("waiting"):
            rows.add(Adw.ActionRow(title=_("Waiting for the domain's permission"), subtitle_lines=3,
                                   subtitle=_("This computer may not write its LAPS password yet: move it to an OU where "
                                              "Set-AdmPwdComputerSelfPermission was run. The password was not changed.")))
        if lap.get("error"):
            rows.add(Adw.ActionRow(title=_("Not applied"), subtitle=lap["error"], subtitle_lines=3))
        actions = Gtk.Box(spacing=8)
        actions.append(button(_("Change the password now"), lambda: dialog(
            center.window, _("Change the LAPS password now?"),
            _("A new password is stored in Active Directory, then set on this PC. Administrator authorization is required."),
            _("Change"), lambda: run(["group-policy", "update", "--laps-reset"], _("Group Policy applied")))))
        box.append(actions)

    rows = _section(box, _("Administrative template"),
                    _("Copy OmarchyEnterprise.admx to the domain's Central Store and the .adml files to its en-US and "
                      "it-IT folders; the settings appear in the Group Policy editor under Computer Configuration > "
                      "Administrative Templates > Omarchy Enterprise."))
    rows.add(Adw.ActionRow(title=_("Templates on this PC"), subtitle=group_policy.TEMPLATES, subtitle_selectable=True))
    rows.add(Adw.ActionRow(title=_("Central Store"), subtitle="\\\\example.com\\SYSVOL\\example.com\\Policies\\PolicyDefinitions"))
    return box
