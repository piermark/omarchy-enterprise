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
from pathlib import Path

from gi.repository import Adw, Gio, Gtk

from .. import enterprise_services as es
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
        result = subprocess.run([PKEXEC, ADMIN_COMMAND, "services-apply", *args], input=stdin_text, text=True,
                                capture_output=True, timeout=timeout)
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
}


def rdp_service(center):
    """The live oe-rdp service: state, settings written to /etc/oe-rdp/oe-rdp.toml, sessions."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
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
                done = subprocess.run([PKEXEC, COMPAT, "rebuild"], capture_output=True, text=True, timeout=1800)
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
                done = subprocess.run([PKEXEC, COMPAT, "selftest"], capture_output=True, text=True, timeout=180)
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


WINDOWS_LAUNCHER = "/usr/bin/omarchy-enterprise-windows"
WINDOWS_CONF = "/etc/omarchy-enterprise/windows-vm.conf"


def windows_apps_section(center):
    """Programs installed in the Windows VM, opened as their own windows on Omarchy (RemoteApp)."""
    from .. import windows_apps as wa
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    rows = _section(box, _("Windows apps on Omarchy"),
                    _("Programs installed in the Windows VM (for example Office) open as their own windows on Omarchy, "
                      "with an icon in the menu: the Windows desktop is not shown and nothing is installed on Omarchy. "
                      "The VM starts by itself when needed."))
    if not wa.tools()["vm"]:
        rows.add(Adw.ActionRow(title=_("Configure the Windows VM launcher first (section above).")))
        return box

    def act(work, reload=True):
        try:
            work()
        except (ValueError, RuntimeError, OSError) as error:
            return dialog(center.window, _("Not applied"), str(error))
        if reload:
            center.refresh()

    apps = wa.load()
    for app in apps:
        row = Adw.ActionRow(title=app["name"], subtitle=app["program"], subtitle_lines=1)
        icon = wa.icon_path(app["id"])
        image = Gtk.Image.new_from_file(str(icon)) if icon.is_file() else Gtk.Image.new_from_icon_name("windows")
        image.set_pixel_size(32)
        row.add_prefix(image)
        open_button = Gtk.Button(label=_("Open"), valign=Gtk.Align.CENTER)
        open_button.connect("clicked", lambda _b, i=app["id"]: act(lambda: wa.run(i), reload=False))
        remove_button = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER,
                                   tooltip_text=_("Remove from the menu"))
        remove_button.add_css_class("flat")
        remove_button.connect("clicked", lambda _b, i=app["id"]: act(lambda: wa.remove(i)))
        row.add_suffix(open_button)
        row.add_suffix(remove_button)
        rows.add(row)
    if not apps:
        rows.add(Adw.ActionRow(title=_("No Windows app in the menu yet")))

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
    fill([(n, prog, None) for n, prog in wa.VM_PRESETS])
    status = label("", "dim-label")

    def find_installed():
        import threading
        from gi.repository import GLib
        status.set_text(_("Asking the VM for its programs… (it starts if it is off; this can take a few minutes). "
                          "Open Windows apps stay open."))

        def work():
            try:
                found = wa.scan()
                # Windows 11 Store programs (Notepad, Paint…) have no program path in the Start menu: the common
                # programs stay in the list after the ones found, so they can still be added.
                paths = {a["program"].lower() for a in found}
                programs = ([(a["name"], a["program"], a["icon"]) for a in found]
                            + [(n, prog, None) for n, prog in wa.VM_PRESETS if prog.lower() not in paths])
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

    setup = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    setup.append(label(_("Once, in the VM: open a Command Prompt as administrator and run these two lines (Windows 10/11 "
                         "Pro or Enterprise). Office paths are those of Microsoft 365 / Office 2016-2024; if a program "
                         "does not open, check its path in Windows (right click on its icon → Open file location).")))
    setup.append(scrolled_text(wa.VM_REGISTRY))
    setup.append(label(_("A program opens only when no full Windows desktop session of the same account is open: close "
                         "the Windows window first.")))
    box.append(Gtk.Expander(label=_("Prepare the VM for Windows apps (once)"), child=setup, expanded=not apps))
    return box


def windows_launcher(center):
    """Windows VM page: open the VM with the launcher (starts it if needed, same domain account)."""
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

    def run(*args):
        try:
            subprocess.Popen([WINDOWS_LAUNCHER, *args], start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as error:
            _result(center, _("Windows VM launcher"), False, str(error))

    actions = Gtk.Box(spacing=8)
    actions.append(button(_("Open Windows"), lambda: run(), suggested=True))
    actions.append(button(_("Shut down the VM"), lambda: dialog(
        center.window, _("Shut down the Windows VM?"), _("Windows is shut down for every user connected to it."),
        _("Shut down"), lambda: run("--stop"))))
    actions.append(button(_("Forget my Windows password"), lambda: run("--forget-password")))
    box.append(actions)
    return box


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
    return box


# ------------------------------------------------------------------------------- Sign-in & SSH

def _admin_action(center, title, args):
    def operation(_token):
        return run_admin(args, timeout=300)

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
             "firewall": _("Firewall"), "admins": _("Administrators"), "login_screen": _("Login screen")}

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
