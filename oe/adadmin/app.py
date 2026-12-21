# SPDX-License-Identifier: MIT
"""Active Directory administration window (GTK 4 / libadwaita)."""
from __future__ import annotations

import sys
from concurrent.futures import ThreadPoolExecutor

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from ..control_center.localization import _  # noqa: E402
from . import AdminError, session  # noqa: E402

ICONS = {"user": "avatar-default-symbolic", "group": "system-users-symbolic", "computer": "computer-symbolic",
         "organizationalUnit": "folder-symbolic", "container": "folder-symbolic", "contact": "contact-new-symbolic"}
KINDS = {"user": _("User"), "group": _("Group"), "computer": _("Computer"), "organizationalUnit": _("Organizational unit"),
         "container": _("Container"), "contact": _("Contact")}
LABELS = {
    "givenName": _("First name"), "initials": _("Initials"), "sn": _("Last name"), "displayName": _("Display name"),
    "description": _("Description"), "physicalDeliveryOfficeName": _("Office"), "telephoneNumber": _("Telephone"),
    "mobile": _("Mobile"), "mail": _("E-mail"), "wWWHomePage": _("Web page"), "title": _("Job title"),
    "department": _("Department"), "company": _("Company"), "streetAddress": _("Street"), "l": _("City"),
    "st": _("State/province"), "postalCode": _("Postal code"), "homeDirectory": _("Home folder"),
    "homeDrive": _("Home drive"), "profilePath": _("Profile path"), "scriptPath": _("Logon script"),
    "userPrincipalName": _("User logon name"), "location": _("Location"), "info": _("Notes"),
    "sAMAccountName": _("Logon name (pre-Windows 2000)"), "whenCreated": _("Created"), "whenChanged": _("Changed"),
    "operatingSystem": _("Operating system"), "operatingSystemVersion": _("OS version"), "dNSHostName": _("DNS name"),
    "distinguishedName": _("Distinguished name"),
}



PAGE_NAMES = ("users", "fleet", "dns", "dhcp", "gpo", "sites", "trusts", "admincenter", "adsi", "pki", "dfs", "shares",
              "powershell")


class Worker:
    """One background thread: the Samba connections are used from it only, one call at a time."""

    def __init__(self):
        self.pool = ThreadPoolExecutor(max_workers=1)

    def run(self, work, done, failed):
        future = self.pool.submit(work)

        def deliver():
            try:
                value = future.result()
            except AdminError as error:
                failed(str(error))
            except Exception as error:  # unexpected: show it rather than lose it
                failed(f"{type(error).__name__}: {error}")
            else:
                done(value)
            return False

        future.add_done_callback(lambda _f: GLib.idle_add(deliver))


def when(value):
    """AD generalized time (20260105101500.0Z) or ISO time → local date and time; anything else unchanged."""
    from datetime import datetime, timezone
    text = (value or "").strip()
    for pattern, utc in (("%Y%m%d%H%M%S.0Z", True), ("%Y-%m-%dT%H:%M:%S", False)):
        try:
            moment = datetime.strptime(text, pattern)
        except ValueError:
            continue
        if utc:
            moment = moment.replace(tzinfo=timezone.utc).astimezone()
        return moment.strftime("%d/%m/%Y %H:%M")
    return text


def count_text(n, one, many):
    return one if n == 1 else many % n


def timespan_hours(value):
    """PowerShell TimeSpan text (8.00:00:00 or 12:00:00) → whole hours."""
    import re
    match = re.fullmatch(r"(?:(\d+)\.)?(\d+):(\d+):(\d+)", (value or "").strip())
    if not match:
        return 192
    days, hours = int(match.group(1) or 0), int(match.group(2))
    return days * 24 + hours


def row(title, subtitle="", icon=None, activatable=False):
    item = Adw.ActionRow(title=GLib.markup_escape_text(title or "—"), subtitle=GLib.markup_escape_text(subtitle or ""),
                         activatable=activatable)
    if icon:
        item.add_prefix(Gtk.Image(icon_name=icon))
    return item


def pill(text, style):
    label = Gtk.Label(label=text, valign=Gtk.Align.CENTER)
    label.add_css_class(style)
    label.add_css_class("caption")
    return label


def icon_button(icon, tooltip, action):
    button = Gtk.Button(icon_name=icon, tooltip_text=tooltip, valign=Gtk.Align.CENTER)
    button.add_css_class("flat")
    button.connect("clicked", lambda *_a: action())
    return button


def form(parent, heading, fields, on_ok, *, ok=None, destructive=False, body=""):
    """A dialog with entry rows; fields: [(key, label, value, kind)] where kind is text|password|check|lines|choice."""
    if ok is None:
        ok = _("OK")
    box = Adw.PreferencesGroup()
    widgets = {}
    for key, label, value, kind in fields:
        if kind == "password":
            widget = Adw.PasswordEntryRow(title=label, text=value or "")
        elif kind == "check":
            widget = Adw.SwitchRow(title=label, active=bool(value))
        elif kind == "lines":
            widget = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, top_margin=8, bottom_margin=8, left_margin=8,
                                  right_margin=8, accepts_tab=False)
            widget.get_buffer().set_text("\n".join(value) if isinstance(value, (list, tuple)) else (value or ""))
            frame = Gtk.Frame(label=label, child=Gtk.ScrolledWindow(child=widget, min_content_height=120,
                                                                    hscrollbar_policy=Gtk.PolicyType.NEVER))
            widgets[key] = widget
            box.add(frame)
            continue
        elif isinstance(kind, (list, tuple)):
            widget = Adw.ComboRow(title=label, model=Gtk.StringList.new([text for _v, text in kind]))
            widget.set_selected(next((i for i, (v, _t) in enumerate(kind) if v == value), 0))
            widget.choices = [v for v, _t in kind]
        else:
            widget = Adw.EntryRow(title=label, text=value or "")
        widgets[key] = widget
        box.add(widget)
    dialog = Adw.AlertDialog(heading=heading, body=body)
    dialog.set_extra_child(box)
    dialog.add_response("cancel", _("Cancel"))
    dialog.add_response("ok", ok)
    dialog.set_response_appearance("ok", Adw.ResponseAppearance.DESTRUCTIVE if destructive else Adw.ResponseAppearance.SUGGESTED)
    dialog.set_default_response("ok")

    def answered(_dialog, response):
        if response != "ok":
            return
        values = {}
        for key, widget in widgets.items():
            if isinstance(widget, Adw.SwitchRow):
                values[key] = widget.get_active()
            elif isinstance(widget, Adw.ComboRow):
                values[key] = widget.choices[widget.get_selected()]
            elif isinstance(widget, Gtk.TextView):
                buffer = widget.get_buffer()
                values[key] = [line for line in buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False)
                               .splitlines() if line.strip()]
            else:
                values[key] = widget.get_text()
        on_ok(values)

    dialog.connect("response", answered)
    dialog.present(parent)


def confirm(parent, heading, body, on_ok, ok):
    form(parent, heading, [], lambda _v: on_ok(), ok=ok, destructive=True, body=body)


def menu_button(items, icon="view-more-symbolic", tooltip=None, label=None):
    """A popover menu of flat buttons: items = [(text, callback)]."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    for text, action in items:
        button = Gtk.Button(label=text)
        button.add_css_class("flat")
        button.get_child().set_xalign(0)
        button.connect("clicked", lambda _b, a=action: (popover.popdown(), a()))
        box.append(button)
    popover = Gtk.Popover(child=box)
    menu = Gtk.MenuButton(icon_name=icon, popover=popover, valign=Gtk.Align.CENTER, tooltip_text=tooltip or _("Actions"))
    if label:
        menu.set_label(label)
    else:
        menu.add_css_class("flat")
    return menu


class ListDialog(Adw.Dialog):
    """A dialog with a list loaded in the worker: load() → rows, render(row) → widget, buttons in the header."""

    def __init__(self, window, title, load, render, buttons=(), empty=None, width=760, height=560, note=""):
        super().__init__(title=title, content_width=width, content_height=height)
        self.window, self.load, self.render, self.empty = window, load, render, empty or _("Nothing to show")
        header = Adw.HeaderBar()
        for text, action in buttons:
            button = Gtk.Button(label=text)
            button.connect("clicked", lambda _b, a=action: a(self))
            header.pack_start(button)
        header.pack_end(icon_button("view-refresh-symbolic", _("Refresh"), self.refresh))
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, margin_top=12, margin_bottom=12,
                                margin_start=12, margin_end=12)
        self.list.add_css_class("boxed-list")
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        if note:
            label = Gtk.Label(label=note, wrap=True, xalign=0, margin_start=12, margin_end=12, margin_top=6)
            label.add_css_class("dim-label")
            content.append(label)
        content.append(Gtk.ScrolledWindow(child=self.list, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER))
        view = Adw.ToolbarView(content=content)
        view.add_top_bar(header)
        self.set_child(view)
        self.present(window)
        self.refresh()

    def refresh(self):
        self.window.busy(True)

        def done(rows):
            self.window.busy(False)
            while (child := self.list.get_first_child()) is not None:
                self.list.remove(child)
            for item in rows or []:
                self.list.append(self.render(item, self))
            if not rows:
                placeholder = row(self.empty)
                placeholder.add_css_class("dim-label")
                self.list.append(placeholder)

        def failed(message):
            self.window.busy(False)
            self.window.toast(message)
        self.window.worker.run(self.load, done, failed)

    def act(self, work, message):
        self.window.busy(True)

        def done(_value):
            self.window.busy(False)
            self.window.toast(message)
            self.refresh()

        def failed(text):
            self.window.busy(False)
            self.window.toast(text)
        self.window.worker.run(work, done, failed)


RIGHTS = {"full control": _("full control"), "read properties": _("read properties"),
          "write properties": _("write properties"), "create child objects": _("create child objects"),
          "delete child objects": _("delete child objects"), "list contents": _("list contents"),
          "list object": _("list object"), "validated write": _("validated write"),
          "extended right": _("extended right"), "delete subtree": _("delete subtree"), "delete": _("delete"),
          "read permissions": _("read permissions"), "modify permissions": _("modify permissions"),
          "modify owner": _("modify owner"), "reset_password": _("Reset password"),
          "change_password": _("Change password"), "apply_group_policy": _("Apply group policy"),
          "member": _("Members"), "lockoutTime": _("Unlock account"), "userAccountControl": _("Enable/disable account")}
PRESET_LABELS = [("read", _("Read")), ("write", _("Write")), ("full_control", _("Full control")),
                 ("reset_password", _("Reset password")), ("change_password", _("Change password")),
                 ("write_members", _("Change group members")), ("unlock", _("Unlock account")),
                 ("enable_disable", _("Enable/disable account")), ("apply_group_policy", _("Apply group policy"))]


def attribute_editor(window, dn, name):
    """The Attribute Editor tab / ADSI Edit properties of one object."""
    def render(attribute, dialog):
        values = attribute["values"]
        text = "; ".join(values)
        item = row(attribute["name"], text if len(text) < 300 else text[:300] + " …")
        if attribute["editable"]:
            item.add_suffix(icon_button("document-edit-symbolic", _("Edit"), lambda: edit(attribute, dialog)))
        else:
            item.add_suffix(pill(_("read-only"), "dim-label"))
        return item

    def edit(attribute, dialog):
        kind = "text" if attribute["single"] else "lines"
        value = (attribute["values"] or [""])[0] if attribute["single"] else attribute["values"]
        form(window, attribute["name"], [("values", _("Value") if attribute["single"] else _("Values, one per line"), value, kind)],
             lambda v: dialog.act(lambda: window.adsi().set_attribute(dn, attribute["name"],
                                                                     [v["values"]] if attribute["single"] else v["values"]),
                                  _("Saved")),
             ok=_("Save"), body=_("An empty value clears the attribute."))
    ListDialog(window, _("Attributes of %s") % name, lambda: window.adsi().attributes(dn), render, note=dn)


def security_dialog(window, dn, name):
    """The Security tab: access entries, add and remove (explicit entries only)."""
    def load():
        info = window.adsi().access(dn)
        return [{"owner": info["owner"], "protected": info["protected"]}] + info["entries"]

    def render(entry, dialog):
        if "owner" in entry:
            item = row(_("Owner: %s") % entry["owner"],
                       _("Inheritance from the parent is disabled") if entry["protected"] else _("Inherits permissions from the parent"),
                       "security-high-symbolic")
            return item
        rights = ", ".join(RIGHTS.get(r, r) for r in entry["rights"])
        if entry["target"]:
            rights += " · " + RIGHTS.get(entry["target"], entry["target"])
        where = [_("inherited") if entry["inherited"] else _("explicit")]
        if entry["only_children"]:
            where.append(_("descendant objects only"))
        elif entry["applies_to_children"]:
            where.append(_("this object and descendants"))
        item = row(f"{_('Allow') if entry['allow'] else _('Deny')} · {entry['trustee']}", f"{rights} · {' · '.join(where)}",
                   "object-select-symbolic" if entry["allow"] else "action-unavailable-symbolic")
        if not entry["inherited"]:
            item.add_suffix(icon_button("user-trash-symbolic", _("Remove"), lambda: confirm(
                window, _("Remove this permission?"), f"{entry['trustee']}: {rights}",
                lambda: dialog.act(lambda: window.adsi().remove_access(dn, entry["index"]), _("Permission removed")),
                _("Remove"))))
        return item

    def add(dialog):
        form(window, _("Add permission on %s") % name,
             [("who", _("User or group"), "", "text"), ("preset", _("Permission"), "read", PRESET_LABELS),
              ("allow", _("Allow (off = deny)"), True, "check"), ("children", _("Also on descendant objects"), False, "check")],
             lambda v: dialog.act(lambda: window.adsi().add_access(dn, v["who"], v["preset"], v["allow"], v["children"]),
                                  _("Permission added")), ok=_("Add"))
    ListDialog(window, _("Security of %s") % name, load, render, buttons=((_("Add…"), add),), note=dn)


class Page(Gtk.Box):
    title = ""
    icon = "folder-symbolic"

    def __init__(self, window):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=12, margin_bottom=12,
                         margin_start=12, margin_end=12)
        self.window = window
        self.toolbar = Gtk.Box(spacing=6)
        # long names (servers, CAs, namespaces) must not widen the window past the screen
        self.toolbar_scroll = Gtk.ScrolledWindow(child=self.toolbar, vscrollbar_policy=Gtk.PolicyType.NEVER,
                                                 hscrollbar_policy=Gtk.PolicyType.AUTOMATIC, propagate_natural_height=True)
        self.append(self.toolbar_scroll)
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.list.add_css_class("boxed-list")
        scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.set_child(self.list)
        self.append(scroll)
        self.loaded = False

    def busy(self, work, done):
        self.window.busy(True)

        def finished(value):
            self.window.busy(False)
            done(value)

        def failed(message):
            self.window.busy(False)
            self.window.toast(message)

        self.window.worker.run(work, finished, failed)

    def clear(self):
        while (child := self.list.get_first_child()) is not None:
            self.list.remove(child)

    def placeholder(self, text):
        self.clear()
        item = row(text)
        item.add_css_class("dim-label")
        self.list.append(item)

    def shown(self):
        if not self.loaded and self.window.ready:
            self.loaded = True
            self.refresh()

    def refresh(self):
        pass


class UsersPage(Page):
    title = _("Users and computers")
    icon = "system-users-symbolic"

    def __init__(self, window):
        super().__init__(window)
        self.path = []  # [(dn, name)]
        self.mode = "browse"
        self.up = icon_button("go-up-symbolic", _("Up"), self.go_up)
        self.where = Gtk.Label(xalign=0, hexpand=True, ellipsize=3)
        self.where.add_css_class("heading")
        self.search = Gtk.SearchEntry(placeholder_text=_("Find users, groups, computers…"), width_chars=28)
        self.search.connect("activate", lambda *_a: self.find())
        self.search.connect("stop-search", lambda *_a: self.browse_here())
        new = menu_button(((_("User"), self.new_user), (_("Group"), self.new_group), (_("Computer"), self.new_computer),
                           (_("Organizational unit"), self.new_ou)), icon="list-add-symbolic", tooltip=_("New"))
        self.entries, self.selected = [], {}
        self.select_button = Gtk.ToggleButton(icon_name="selection-mode-symbolic", tooltip_text=_("Select several objects"),
                                              valign=Gtk.Align.CENTER)
        self.select_button.add_css_class("flat")
        self.select_button.connect("toggled", lambda *_a: self.selection_changed(reset=True))
        more = menu_button(((_("Export the list to CSV…"), self.export_csv), (_("Import users from CSV…"), self.import_csv),
                            (_("Save a CSV template…"), self.save_template), (_("Operations log"), self.operations_log)),
                           tooltip=_("More"))
        for widget in (self.up, self.where, self.search, new, self.select_button, more,
                       icon_button("view-refresh-symbolic", _("Refresh"), self.refresh)):
            self.toolbar.append(widget)
        # Bar shown while several objects are selected
        self.selection_bar = Gtk.ActionBar(revealed=False)
        self.selection_label = Gtk.Label()
        self.selection_bar.pack_start(self.selection_label)
        self.selection_bar.pack_end(menu_button(
            ((_("Enable"), lambda: self.many("enable")), (_("Disable"), lambda: self.many("disable")),
             (_("Unlock"), lambda: self.many("unlock")),
             (_("User must change password at next logon"), lambda: self.many("must_change")),
             (_("Add to group…"), lambda: self.many("add_to_group")),
             (_("Remove from group…"), lambda: self.many("remove_from_group")),
             (_("Move…"), lambda: self.many("move")), (_("Delete…"), lambda: self.many("delete"))),
            icon="view-more-symbolic", label=_("Actions on the selection")))
        all_button = Gtk.Button(label=_("Select all"))
        all_button.connect("clicked", lambda *_a: self.select_all())
        self.selection_bar.pack_end(all_button)
        self.append(self.selection_bar)


    @property
    def current(self):
        return self.path[-1][0] if self.path else self.window.directory.base

    def refresh(self):
        if not self.path:
            self.path = [(self.window.directory.base, self.window.domain.dns_name)]
        if self.mode == "search" and self.search.get_text().strip():
            self.find()
        else:
            self.browse_here()

    def browse_here(self):
        self.mode = "browse"
        dn = self.current
        self.where.set_text(" › ".join(name for _dn, name in self.path))
        self.up.set_sensitive(len(self.path) > 1)
        self.busy(lambda: self.window.directory.children(dn), self.show)

    def find(self):
        text = self.search.get_text()
        if not text.strip():
            return self.browse_here()
        self.mode = "search"
        self.where.set_text(_("Search results"))
        self.busy(lambda: self.window.directory.search(text), self.show)

    def go_up(self):
        if len(self.path) > 1:
            self.path.pop()
            self.search.set_text("")
            self.browse_here()

    def open(self, entry):
        self.path.append((entry["dn"], entry["name"]))
        self.search.set_text("")
        self.browse_here()

    def show(self, entries):
        self.clear()
        self.entries = entries or []
        self.selected = {}
        self.selection_changed()
        if not entries:
            return self.placeholder(_("Empty"))
        for entry in entries:
            container = entry["kind"] in ("organizationalUnit", "container")
            subtitle = KINDS.get(entry["kind"], entry["kind"])
            if entry.get("description"):
                subtitle += " · " + entry["description"]
            if self.mode == "search":
                subtitle += " · " + entry["dn"]
            item = row(entry["name"], subtitle, ICONS.get(entry["kind"], "dialog-question-symbolic"), activatable=True)
            if entry.get("disabled"):
                item.add_suffix(pill(_("Disabled"), "warning"))
            if entry.get("locked"):
                item.add_suffix(pill(_("Locked"), "error"))
            if entry["kind"] == "group" and entry.get("scope"):
                item.add_suffix(pill(f"{_(entry['scope'])}{'' if entry.get('security') else ' · ' + _('distribution')}", "dim-label"))
            item.add_suffix(self.actions(entry))
            if self.select_button.get_active() and not container:
                check = Gtk.CheckButton(valign=Gtk.Align.CENTER)
                check.connect("toggled", lambda b, e=entry: self.toggle_selected(e, b.get_active()))
                item.add_prefix(check)
                entry["_check"] = check
            item.connect("activated", lambda _r, e=entry, c=container: self.open(e) if c else self.properties(e))
            self.list.append(item)

    def actions(self, entry):
        items = [(_("Properties"), lambda: self.properties(entry))]
        if entry["kind"] in ("user", "computer"):
            items.append((_("Enable") if entry.get("disabled") else _("Disable"), lambda: self.toggle(entry)))
        if entry["kind"] == "user":
            items.append((_("Reset password…"), lambda: self.reset(entry)))
            if entry.get("locked"):
                items.append((_("Unlock"), lambda: self.act(lambda: self.window.directory.unlock(entry["dn"]), _("Account unlocked"))))
        if entry["kind"] in ("user", "computer", "group", "contact"):
            items.append((_("Member of…"), lambda: self.member_of(entry)))
        if entry["kind"] == "group":
            items.append((_("Members…"), lambda: self.members(entry)))
        if entry["kind"] in ("user", "computer"):
            items.append((_("Account options…"), lambda: self.account_options(entry)))
        if entry["kind"] == "computer":
            items.append((_("LAPS password…"), lambda: self.laps(entry)))
        items += [(_("Move…"), lambda: self.move(entry)), (_("Rename…"), lambda: self.rename(entry)),
                  (_("Attribute editor…"), lambda: attribute_editor(self.window, entry["dn"], entry["name"])),
                  (_("Security…"), lambda: security_dialog(self.window, entry["dn"], entry["name"])),
                  (_("Delete…"), lambda: self.delete(entry))]
        return menu_button(items)

    # Several objects at once
    def selection_changed(self, reset=False):
        if reset:
            if not self.window.ready:
                return self.selection_bar.set_revealed(self.select_button.get_active())
            return self.browse_here() if self.mode == "browse" else self.find()
        count = len(self.selected)
        self.selection_label.set_text(count_text(count, _("1 object selected"), _("%d objects selected")))
        self.selection_bar.set_revealed(self.select_button.get_active())

    def toggle_selected(self, entry, on):
        if on:
            self.selected[entry["dn"]] = entry
        else:
            self.selected.pop(entry["dn"], None)
        self.selection_changed()

    def select_all(self):
        for entry in self.entries:
            if "_check" in entry:
                entry["_check"].set_active(True)

    def many(self, operation):
        entries = list(self.selected.values())
        if not entries:
            return self.window.toast(_("Select at least one object"))
        names = ", ".join(e["name"] for e in entries[:8]) + (" …" if len(entries) > 8 else "")
        count = count_text(len(entries), _("1 object"), _("%d objects"))

        def run(target=None):
            from . import bulk
            self.busy(lambda: bulk.apply_many(self.window.directory, entries, operation, target),
                      lambda results: self.results(_("Actions on the selection"), results))

        if operation in ("add_to_group", "remove_from_group"):
            def chosen(v):
                def work():
                    from . import bulk
                    group = bulk._find_group(self.window.directory, v["group"].strip())
                    if group is None:
                        raise AdminError(_("No single group matches “%s”") % v["group"])
                    return bulk.apply_many(self.window.directory, entries, operation, group)
                self.busy(work, lambda results: self.results(_("Actions on the selection"), results))
            return form(self.window, _("Add %s to a group") % count if operation == "add_to_group"
                        else _("Remove %s from a group") % count,
                        [("group", _("Group name"), "", "text")], chosen, ok=_("Apply"), body=names)
        if operation == "move":
            def show(ous):
                choices = [(self.window.directory.base, self.window.domain.dns_name)] + [(o["dn"], o["dn"]) for o in ous]
                form(self.window, _("Move %s") % count, [("target", _("Destination"), self.current, choices)],
                     lambda v: run(v["target"]), ok=_("Move"), body=names)
            return self.busy(self.window.directory_ous, show)
        if operation == "delete":
            return confirm(self.window, _("Delete %s?") % count,
                           _("These objects will be deleted from Active Directory: %s. This cannot be undone from here.") % names,
                           run, _("Delete"))
        confirm(self.window, _("Apply to %s?") % count, names, run, _("Apply"))

    def results(self, title, results):
        failed = [r for r in results if not r[1]]
        lines = [f"{'✓' if ok else '✗'} {name}: {message}" for name, ok, message in results]
        body = (_("%(ok)d done, %(failed)d failed") % {"ok": len(results) - len(failed), "failed": len(failed)}
                + "\n\n" + "\n".join(lines[:40]) + ("\n…" if len(lines) > 40 else ""))
        form(self.window, title, [], lambda _v: None, body=body)
        self.refresh()

    # CSV
    def _file(self, title, save, done, name=""):
        dialog = Gtk.FileDialog(title=title, initial_name=name or None)
        csv_filter = Gtk.FileFilter(name="CSV")
        csv_filter.add_pattern("*.csv")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(csv_filter)
        dialog.set_filters(filters)

        def finished(d, result):
            try:
                file = d.save_finish(result) if save else d.open_finish(result)
            except GLib.Error:
                return  # cancelled
            if file is not None and file.get_path():
                done(file.get_path())
        (dialog.save if save else dialog.open)(self.window, None, finished)

    def export_csv(self):
        from . import bulk
        if not self.entries:
            return self.window.toast(_("The list is empty"))
        text = bulk.export_csv(self.entries)
        def write(path):
            try:
                with open(path, "w", encoding="utf-8-sig", newline="") as handle:
                    handle.write(text)
            except OSError as error:
                return self.window.toast(str(error))
            self.window.toast(_("Exported %d objects") % len(self.entries))
        self._file(_("Export the list to CSV"), True, write, "active-directory.csv")

    def save_template(self):
        from . import bulk
        def write(path):
            try:
                with open(path, "w", encoding="utf-8", newline="") as handle:
                    handle.write(bulk.import_template())
            except OSError as error:
                return self.window.toast(str(error))
            self.window.toast(_("Template saved"))
        self._file(_("Save a CSV template"), True, write, "new-users.csv")

    def import_csv(self):
        from . import bulk
        parent, where = self.current, self.path[-1][1]

        def read(path):
            try:
                with open(path, encoding="utf-8-sig") as handle:
                    rows, problems = bulk.parse_users(handle.read(1_000_000))
            except (OSError, UnicodeDecodeError, AdminError) as error:
                return self.window.toast(str(error))
            if not rows:
                return self.window.toast(_("No users in the file"))
            preview = [f"{r['account']}  {r['given']} {r['surname']}".rstrip()
                       + ("" if r["password"] else "  (" + _("no password: created disabled") + ")") for r in rows[:30]]
            body = (_("%(n)d users will be created in %(where)s.") % {"n": len(rows), "where": where} + "\n\n"
                    + "\n".join(preview) + ("\n…" if len(rows) > 30 else "")
                    + ("\n\n" + _("Skipped:") + "\n" + "\n".join(f"{_('line')} {n}: {m}" for n, m in problems[:20])
                       if problems else ""))
            form(self.window, _("Import users"), [], lambda _v: self.busy(
                lambda: bulk.create_users(self.window.directory, parent, rows),
                lambda results: self.results(_("Import users"), results)), ok=_("Create"), body=body)
        self._file(_("Import users from CSV"), False, read)

    def operations_log(self):
        log = self.window.operations
        def render(entry, _dialog):
            import time as _time
            item = row(f"{entry.get('operation', '')} · {entry.get('target', '')}",
                       f"{_time.strftime('%d/%m/%Y %H:%M:%S', _time.localtime(entry.get('time', 0)))} · "
                       f"{entry.get('principal', '')} · {entry.get('dc', '')}"
                       + ("" if entry.get("ok") else " · " + entry.get("error", "")),
                       "emblem-ok-symbolic" if entry.get("ok") else "dialog-error-symbolic")
            return item
        ListDialog(self.window, _("Operations log"), lambda: log.entries() if log else [], render,
                   empty=_("No changes made from this console yet"), width=900,
                   note=_("Changes made from this console by this account (no values, no passwords): %s") %
                        (log.path if log else ""))

    # LAPS
    def laps(self, entry):
        def show(info):
            if not info["kind"]:
                return form(self.window, _("LAPS password of %s") % entry["name"], [], lambda _v: None,
                            body=_("No LAPS password for this computer: LAPS is not enabled for it, or it has not "
                                   "stored a password yet."))
            if not info["password"]:
                body = (_("This account may not read the password (it is protected by the domain's permissions).")
                        if not info["encrypted"] else
                        _("The password is encrypted (Windows LAPS): read it with Get-LapsADPassword on Windows."))
            else:
                body = _("The password is shown in the field below; it is not written anywhere.")
            if info["expires"]:
                body += "\n" + _("Expires: %s") % info["expires"]
            if info["account"]:
                body += "\n" + _("Account: %s") % info["account"]
            fields = [("password", _("Password"), info["password"], "password")] if info["password"] else []
            fields.append(("reset", _("Ask the computer for a new password at its next refresh"), False, "check"))
            form(self.window, _("LAPS password of %s") % entry["name"], fields,
                 lambda v: v["reset"] and self.act(lambda: self.window.directory.laps_reset(entry["dn"]),
                                                   _("The computer will change its password at the next refresh")),
                 ok=_("Close"), body=body)
        self.busy(lambda: self.window.directory.laps(entry["dn"]), show)

    def account_options(self, entry):
        def show(o):
            fields = []
            if not o["computer"]:
                fields += [("must_change", _("User must change password at next logon"), o["must_change"], "check"),
                           ("password_never_expires", _("Password never expires"), o["password_never_expires"], "check"),
                           ("smartcard_required", _("Smart card is required for interactive logon"), o["smartcard_required"], "check"),
                           ("not_delegated", _("Account is sensitive and cannot be delegated"), o["not_delegated"], "check"),
                           ("des_only", _("Use only Kerberos DES encryption types for this account"), o["des_only"], "check"),
                           ("no_preauth", _("Do not require Kerberos preauthentication"), o["no_preauth"], "check")]
            fields.append(("trusted_for_delegation", _("Trust for delegation to any service (Kerberos only)"),
                           o["trusted_for_delegation"], "check"))
            fields.append(("expires", _("Account expires at the end of (YYYY-MM-DD, empty = never)"), o["expires"], "text"))
            form(self.window, _("Account options of %s") % entry["name"], fields,
                 lambda v: self.act(lambda: self.window.directory.set_account_options(entry["dn"], v), _("Saved")),
                 ok=_("Save"), body=_("Disabled: %(d)s · Locked: %(l)s") % {"d": _("yes") if o["disabled"] else _("no"),
                                                                            "l": _("yes") if o["locked"] else _("no")})
        self.busy(lambda: self.window.directory.account_options(entry["dn"]), show)

    def act(self, work, message):
        self.busy(work, lambda _v: (self.window.toast(message), self.refresh()))

    # Object operations
    def properties(self, entry):
        self.busy(lambda: self.window.directory.properties(entry["dn"]), self.show_properties)

    def show_properties(self, info):
        values = info["values"]
        fields = [(a, LABELS.get(a, a), (values.get(a) or [""])[0], "text") for a in info["editable"]]
        readonly = [a for a in ("sAMAccountName", "dNSHostName", "operatingSystem", "operatingSystemVersion",
                                "whenCreated", "whenChanged", "distinguishedName") if values.get(a)]
        body = "\n".join(f"{LABELS.get(a, a)}: {when(values[a][0]) if a.startswith('when') else values[a][0]}"
                         for a in readonly)
        if "disabled" in info:
            body += "\n" + (_("Account disabled") if info["disabled"] else _("Account enabled"))
            if info.get("locked"):
                body += " · " + _("locked")
        name = (values.get("name") or [info["dn"]])[0]
        if not fields:
            return form(self.window, name, [], lambda _v: None, body=body)
        form(self.window, name, fields,
             lambda changed: self.act(lambda: self.window.directory.modify(info["dn"], changed), _("Saved")),
             ok=_("Save"), body=body)

    def toggle(self, entry):
        enable = bool(entry.get("disabled"))
        self.act(lambda: self.window.directory.set_enabled(entry["dn"], enable),
                 _("Account enabled") if enable else _("Account disabled"))

    def reset(self, entry):
        form(self.window, _("Reset password of %s") % entry["name"],
             [("password", _("New password"), "", "password"), ("again", _("Confirm password"), "", "password"),
              ("must", _("User must change password at next logon"), True, "check"),
              ("unlock", _("Unlock the account"), True, "check")],
             lambda v: self.window.toast(_("The passwords do not match")) if v["password"] != v["again"] else
             self.act(lambda: self.window.directory.reset_password(entry["dn"], v["password"], v["must"], v["unlock"]),
                      _("Password reset")), ok=_("Reset"))

    def member_of(self, entry):
        def show(groups):
            fields = [("add", _("Add to group (name)"), "", "text")]
            body = "\n".join(g.split(",", 1)[0].split("=", 1)[1] for g in groups) or _("No groups besides the primary group")
            form(self.window, _("%s is member of") % entry["name"], fields,
                 lambda v: v["add"].strip() and self.add_to_group(entry, v["add"]), ok=_("Add"), body=body)
        self.busy(lambda: self.window.directory.member_of(entry["dn"]), show)

    def add_to_group(self, entry, name):
        def work():
            matches = [e for e in self.window.directory.search(name) if e["kind"] == "group"]
            exact = [e for e in matches if e["name"].lower() == name.strip().lower()] or matches
            if len(exact) != 1:
                raise AdminError(_("No single group matches “%s”") % name)
            self.window.directory.set_membership(exact[0]["dn"], entry["dn"], True)
            return exact[0]["name"]
        self.busy(work, lambda group: (self.window.toast(_("Added to %s") % group), self.refresh()))

    def members(self, entry):
        def show(members):
            names = [f"{m['name']} ({KINDS.get(m['kind'], m['kind'])})" for m in members]
            fields = [("add", _("Add member (name)"), "", "text"), ("remove", _("Remove member (name)"), "", "text")]
            form(self.window, _("Members of %s") % entry["name"], fields,
                 lambda v: self.change_members(entry, members, v), ok=_("Apply"),
                 body="\n".join(names) or _("No members"))
        self.busy(lambda: self.window.directory.members(entry["dn"]), show)

    def change_members(self, group, members, values):
        def work():
            directory = self.window.directory
            if values["add"].strip():
                found = [e for e in directory.search(values["add"]) if e["kind"] in ("user", "group", "computer", "contact")]
                exact = [e for e in found if values["add"].strip().lower() in (e["name"].lower(), e.get("account", "").lower())] or found
                if len(exact) != 1:
                    raise AdminError(_("No single object matches “%s”") % values["add"])
                directory.set_membership(group["dn"], exact[0]["dn"], True)
            if values["remove"].strip():
                exact = [m for m in members if values["remove"].strip().lower() in (m["name"].lower(), m.get("account", "").lower())]
                if len(exact) != 1:
                    raise AdminError(_("No single member matches “%s”") % values["remove"])
                directory.set_membership(group["dn"], exact[0]["dn"], False)
        self.act(work, _("Members updated"))

    def move(self, entry):
        def show(ous):
            choices = [(self.window.directory.base, self.window.domain.dns_name)] + [(o["dn"], o["dn"]) for o in ous]
            form(self.window, _("Move %s") % entry["name"], [("target", _("Destination"), self.current, choices)],
                 lambda v: self.act(lambda: self.window.directory.move(entry["dn"], v["target"]), _("Moved")), ok=_("Move"))
        self.busy(self.window.directory_ous, show)

    def rename(self, entry):
        form(self.window, _("Rename %s") % entry["name"], [("name", _("New name"), entry["name"], "text")],
             lambda v: self.act(lambda: self.window.directory.rename(entry["dn"], v["name"]), _("Renamed")), ok=_("Rename"))

    def delete(self, entry):
        confirm(self.window, _("Delete %s?") % entry["name"],
                _("%s will be deleted from Active Directory. This cannot be undone from here.") % entry["dn"],
                lambda: self.act(lambda: self.window.directory.delete(entry["dn"]), _("Deleted")), _("Delete"))

    # New objects
    def new_user(self):
        def show(suffixes):
            form(self.window, _("New user in %s") % self.path[-1][1],
                 [("given", _("First name"), "", "text"), ("surname", _("Last name"), "", "text"),
                  ("account", _("Logon name"), "", "text"), ("suffix", _("Logon domain"), suffixes[0], [(s, "@" + s) for s in suffixes]),
                  ("password", _("Password"), "", "password"), ("again", _("Confirm password"), "", "password"),
                  ("must", _("User must change password at next logon"), True, "check"),
                  ("disabled", _("Account is disabled"), False, "check")],
                 lambda v: self.create_user(v), ok=_("Create"))
        self.busy(self.window.directory.domain_suffixes, show)

    def create_user(self, v):
        if v["password"] != v["again"]:
            return self.window.toast(_("The passwords do not match"))
        parent = self.current
        self.act(lambda: self.window.directory.create_user(parent, v["account"], v["password"], given=v["given"],
                                                           surname=v["surname"], upn_suffix=v["suffix"],
                                                           must_change=v["must"], disabled=v["disabled"]),
                 _("User created"))

    def new_group(self):
        form(self.window, _("New group in %s") % self.path[-1][1],
             [("name", _("Group name"), "", "text"), ("description", _("Description"), "", "text"),
              ("scope", _("Scope"), "global", [("global", _("Global")), ("domain local", _("Domain local")), ("universal", _("Universal"))]),
              ("security", _("Security group (otherwise distribution)"), True, "check")],
             lambda v: self.act(lambda: self.window.directory.create_group(self.current, v["name"], v["scope"], v["security"],
                                                                           v["description"]), _("Group created")),
             ok=_("Create"))

    def new_computer(self):
        form(self.window, _("New computer in %s") % self.path[-1][1],
             [("name", _("Computer name"), "", "text"), ("description", _("Description"), "", "text")],
             lambda v: self.act(lambda: self.window.directory.create_computer(self.current, v["name"], v["description"]),
                                _("Computer created")), ok=_("Create"))

    def new_ou(self):
        form(self.window, _("New organizational unit in %s") % self.path[-1][1],
             [("name", _("Name"), "", "text"), ("description", _("Description"), "", "text")],
             lambda v: self.act(lambda: self.window.directory.create_ou(self.current, v["name"], v["description"]),
                                _("Organizational unit created")), ok=_("Create"))


class DnsPage(Page):
    title = _("DNS")
    icon = "network-server-symbolic"

    def __init__(self, window):
        super().__init__(window)
        self.zones = Gtk.DropDown(model=Gtk.StringList(), hexpand=False)
        self.zones.connect("notify::selected", lambda *_a: self.load_records("@"))
        self.zone_names = []
        self.node = "@"
        self.up = icon_button("go-up-symbolic", _("Up"), self.go_up)
        self.where = Gtk.Label(xalign=0, hexpand=True, ellipsize=3)
        self.where.add_css_class("heading")
        add = Gtk.Button(label=_("New record"), icon_name="list-add-symbolic")
        add.connect("clicked", lambda *_a: self.edit_record(None))
        zone_menu = menu_button(((_("New zone…"), self.new_zone), (_("New reverse lookup zone…"), self.new_reverse_zone),
                                 (_("Zone properties…"), self.zone_properties), (_("Delete zone…"), self.delete_zone)),
                                icon="folder-symbolic", tooltip=_("Zones"))
        server_menu = menu_button(((_("Forwarders…"), self.forwarders), (_("Conditional forwarders…"), self.conditional),
                                   (_("Aging and scavenging…"), self.scavenging),
                                   (_("Scavenge stale records now"), lambda: self.server_action(
                                       lambda d: d.scavenge_now(), _("Scavenging started"))),
                                   (_("Clear cache"), lambda: self.server_action(lambda d: d.clear_cache(), _("Cache cleared")))),
                                  icon="network-server-symbolic", tooltip=_("DNS server"))
        for widget in (self.zones, self.up, self.where, add, zone_menu, server_menu,
                       icon_button("view-refresh-symbolic", _("Refresh"), self.refresh)):
            self.toolbar.append(widget)

    @property
    def zone(self):
        index = self.zones.get_selected()
        return self.zone_names[index] if 0 <= index < len(self.zone_names) else None

    def refresh(self):
        def show(zones):
            current = self.zone
            self.zone_names = [z["name"] for z in zones]
            self.zones.set_model(Gtk.StringList.new(self.zone_names))
            if current in self.zone_names:
                self.zones.set_selected(self.zone_names.index(current))
            self.load_records(self.node if current in self.zone_names else "@")
        self.busy(lambda: self.window.dns().zones(), show)

    def load_records(self, node):
        zone = self.zone
        if not zone:
            return self.placeholder(_("No zones"))
        self.node = node
        self.where.set_text(zone if node == "@" else f"{node}.{zone}")
        self.up.set_sensitive(node != "@")
        self.busy(lambda: self.window.dns().records(zone, node), self.show)

    def go_up(self):
        parts = self.node.split(".", 1)
        self.load_records(parts[1] if len(parts) > 1 else "@")

    def show(self, records):
        self.clear()
        if not records:
            return self.placeholder(_("No records"))
        seen = set()
        for record in records:
            if record["name"] != self.node and record["children"] and record["name"] not in seen:
                seen.add(record["name"])
                folder = row(record["name"], _("Subdomain"), "folder-symbolic", activatable=True)
                folder.connect("activated", lambda _r, n=record["name"]: self.load_records(n))
                self.list.append(folder)
            name = _("(same as parent folder)") if record["name"] == self.node else record["name"]
            item = row(f"{name}   {record['type']}", record["data"] + ("" if record["static"] else " · " + _("dynamic")),
                       "network-server-symbolic")
            if record["type"] != "SOA":
                item.add_suffix(icon_button("document-edit-symbolic", _("Edit"), lambda r=record: self.edit_record(r)))
                item.add_suffix(icon_button("user-trash-symbolic", _("Delete"), lambda r=record: self.delete_record(r)))
            self.list.append(item)

    def edit_record(self, record):
        zone = self.zone
        if not zone:
            return
        types = [(t, t) for t in ("A", "AAAA", "CNAME", "PTR", "MX", "TXT", "SRV", "NS")]
        if record is None:
            fields = [("name", _("Name (@ for the zone itself)"), "" if self.node == "@" else self.node, "text"),
                      ("type", _("Type"), "A", types), ("data", _("Data"), "", "text")]
            form(self.window, _("New record in %s") % zone, fields,
                 lambda v: self.busy(lambda: self.window.dns().add(zone, v["name"] or "@", v["type"], v["data"]),
                                     lambda _x: (self.window.toast(_("Record added")), self.load_records(self.node))),
                 ok=_("Add"), body=_("Data: A 192.0.2.10 · CNAME host.example.com · MX mail.example.com 10 · "
                                     "SRV host.example.com 389 0 100 · TXT \"text\""))
        else:
            form(self.window, f"{record['name']} {record['type']}", [("data", _("Data"), record["data"], "text")],
                 lambda v: self.busy(lambda: self.window.dns().update(zone, record["name"], record["type"], record["data"], v["data"]),
                                     lambda _x: (self.window.toast(_("Record updated")), self.load_records(self.node))),
                 ok=_("Save"))

    def delete_record(self, record):
        zone = self.zone
        confirm(self.window, _("Delete the record?"), f"{record['name']} {record['type']} {record['data']}",
                lambda: self.busy(lambda: self.window.dns().delete(zone, record["name"], record["type"], record["data"]),
                                  lambda _x: (self.window.toast(_("Record deleted")), self.load_records(self.node))),
                _("Delete"))


    # Zones
    def new_zone(self):
        form(self.window, _("New forward lookup zone"),
             [("name", _("Zone name"), "", "text"),
              ("scope", _("Replication"), "domain", [("domain", _("All DNS servers in the domain")),
                                                     ("forest", _("All DNS servers in the forest"))])],
             lambda v: self.busy(lambda: self.window.dns().create_zone(v["name"], v["scope"] == "forest"),
                                 lambda _x: (self.window.toast(_("Zone created")), self.refresh())),
             ok=_("Create"), body=_("Active Directory-integrated primary zone, secure dynamic updates off until you enable them."))

    def new_reverse_zone(self):
        from .dns import reverse_zone

        def create(v):
            self.busy(lambda: self.window.dns().create_zone(reverse_zone(v["network"]), v["scope"] == "forest"),
                      lambda _x: (self.window.toast(_("Zone created")), self.refresh()))
        form(self.window, _("New reverse lookup zone"),
             [("network", _("Network (for example 192.0.2.0/24)"), "", "text"),
              ("scope", _("Replication"), "domain", [("domain", _("All DNS servers in the domain")),
                                                     ("forest", _("All DNS servers in the forest"))])],
             create, ok=_("Create"))

    def zone_properties(self):
        zone = self.zone
        if not zone:
            return

        def show(info):
            current = {"none": "0", "nonsecure and secure": "1", "secure only": "2"}.get(info["updates"], "2")
            form(self.window, _("Properties of %s") % zone,
                 [("updates", _("Dynamic updates"), current, [("2", _("Secure only")), ("1", _("Nonsecure and secure")),
                                                               ("0", _("None"))]),
                  ("aging", _("Scavenge stale resource records"), info["aging"], "check"),
                  ("no_refresh", _("No-refresh interval (hours)"), str(info["no_refresh_hours"]), "text"),
                  ("refresh", _("Refresh interval (hours)"), str(info["refresh_hours"]), "text")],
                 lambda v: save(info, current, v), ok=_("Save"),
                 body=_("Stored in: %s") % (info["partition"] or _("Active Directory")))

        def save(info, current, v):
            def work():
                dns = self.window.dns()
                if v["updates"] != current:
                    dns.set_zone_option(zone, "AllowUpdate", int(v["updates"]))
                if v["aging"] != info["aging"]:
                    dns.set_zone_option(zone, "Aging", int(v["aging"]))
                for key, option, old in (("no_refresh", "NoRefreshInterval", info["no_refresh_hours"]),
                                         ("refresh", "RefreshInterval", info["refresh_hours"])):
                    try:
                        value = int(v[key])
                    except ValueError as error:
                        raise AdminError(_("Intervals are whole numbers of hours")) from error
                    if value != old:
                        dns.set_zone_option(zone, option, value)
            self.busy(work, lambda _x: self.window.toast(_("Saved")))
        self.busy(lambda: self.window.dns().zone_info(zone), show)

    def delete_zone(self):
        zone = self.zone
        if zone:
            confirm(self.window, _("Delete the zone %s?") % zone,
                    _("All its records are deleted from Active Directory on every DNS server."),
                    lambda: self.busy(lambda: self.window.dns().delete_zone(zone),
                                      lambda _x: (self.window.toast(_("Zone deleted")), self.refresh())), _("Delete"))

    # Server settings (WinRM)
    def server_action(self, work, message):
        self.busy(lambda: work(self.window.dns_settings()), lambda _x: self.window.toast(message))

    def forwarders(self):
        def show(info):
            form(self.window, _("Forwarders of %s") % self.window.domain.dc,
                 [("addresses", _("Forwarder addresses, one per line"), info.get("addresses") or [], "lines"),
                  ("hints", _("Use root hints if no forwarders are available"), info.get("root_hints", True), "check")],
                 lambda v: self.server_action(lambda d: d.set_forwarders(v["addresses"], v["hints"]), _("Saved")),
                 ok=_("Save"))
        self.busy(lambda: self.window.dns_settings().forwarders(), show)

    def conditional(self):
        def render(item, dialog):
            widget = row(item["zone"], ", ".join(item.get("addresses") or []) +
                         (" · " + _("stored in Active Directory") if item.get("ad_integrated") else ""), "mail-forward-symbolic")
            widget.add_suffix(icon_button("user-trash-symbolic", _("Delete"), lambda: confirm(
                self.window, _("Delete the conditional forwarder %s?") % item["zone"], "",
                lambda: dialog.act(lambda: self.window.dns_settings().remove_conditional_forwarder(item["zone"]),
                                   _("Deleted")), _("Delete"))))
            return widget

        def add(dialog):
            form(self.window, _("New conditional forwarder"),
                 [("zone", _("DNS domain"), "", "text"), ("addresses", _("Server addresses, one per line"), [], "lines"),
                  ("replicate", _("Store in Active Directory and replicate to the domain"), True, "check")],
                 lambda v: dialog.act(lambda: self.window.dns_settings().add_conditional_forwarder(
                     v["zone"], v["addresses"], v["replicate"]), _("Conditional forwarder added")), ok=_("Add"))
        ListDialog(self.window, _("Conditional forwarders"), lambda: self.window.dns_settings().conditional_forwarders(),
                   render, buttons=((_("Add…"), add),))

    def scavenging(self):
        def show(info):
            form(self.window, _("Aging and scavenging on %s") % self.window.domain.dc,
                 [("enabled", _("Scavenge stale records automatically"), info.get("enabled"), "check"),
                  ("hours", _("Scavenging period (hours)"), str(info.get("interval_hours") or 168), "text")],
                 lambda v: self.server_action(lambda d: d.set_scavenging(v["enabled"], v["hours"]), _("Saved")),
                 ok=_("Save"), body=(_("Last scavenging: %s") % when(info["last"])) if info.get("last") else "")
        self.busy(lambda: self.window.dns_settings().scavenging(), show)


class DhcpPage(Page):
    title = _("DHCP")
    icon = "network-wired-symbolic"
    VIEWS = (("leases", _("Address leases")), ("reservations", _("Reservations")), ("exclusions", _("Exclusions")),
             ("options", _("Scope options")), ("server_options", _("Server options")), ("failover", _("Failover")))
    SERVER_VIEWS = ("server_options", "failover")

    def __init__(self, window):
        super().__init__(window)
        self.servers, self.scope_list = [], []
        self.server_box = Gtk.DropDown(model=Gtk.StringList())
        self.server_box.connect("notify::selected", lambda *_a: self.load_scopes())
        self.scope_box = Gtk.DropDown(model=Gtk.StringList())
        self.scope_box.connect("notify::selected", lambda *_a: self.load_view())
        self.view_box = Gtk.DropDown(model=Gtk.StringList.new([t for _k, t in self.VIEWS]))
        self.view_box.connect("notify::selected", lambda *_a: self.load_view())
        self.info = Gtk.Label(xalign=0, hexpand=True, ellipsize=3)
        self.menu = menu_button(((_("New scope…"), self.new_scope), (_("Scope properties…"), self.edit_scope),
                                 (_("Delete scope…"), self.delete_scope),
                                 (_("New reservation…"), self.new_reservation), (_("New exclusion range…"), self.new_exclusion),
                                 (_("Set option…"), self.set_option),
                                 (_("Activate scope"), lambda: self.scope_state(True)),
                                 (_("Deactivate scope"), lambda: self.scope_state(False)),
                                 (_("Server statistics…"), self.statistics)))
        for widget in (self.server_box, self.scope_box, self.view_box, self.info, self.menu,
                       icon_button("view-refresh-symbolic", _("Refresh"), self.load_view)):
            self.toolbar.append(widget)

    def server(self):
        """Read in the UI thread; the worker gets the name, never the widget."""
        index = self.server_box.get_selected()
        return self.servers[index] if 0 <= index < len(self.servers) else None

    @property
    def scope(self):
        index = self.scope_box.get_selected()
        return self.scope_list[index] if 0 <= index < len(self.scope_list) else None

    def refresh(self):
        def show(servers):
            self.servers = servers
            self.server_box.set_model(Gtk.StringList.new(servers))
            if not servers:
                self.placeholder(_("No DHCP server is authorized in Active Directory"))
            else:
                self.load_scopes()
        self.busy(self.window.dhcp_servers, show)

    def load_scopes(self):
        server = self.server()
        if not server:
            return

        def show(scopes):
            self.scope_list = scopes
            self.scope_box.set_model(Gtk.StringList.new([f"{s['scope']} {s['name']}" for s in scopes]))
            self.load_view()
        self.busy(lambda: self.window.dhcp(server).scopes(), show)

    def load_view(self):
        view = self.VIEWS[self.view_box.get_selected()][0]
        server = self.server()
        if view in self.SERVER_VIEWS and server:
            self.info.set_text(server)
            return self.busy(lambda: getattr(self.window.dhcp(server), view)(), lambda rows: self.show(view, rows))
        scope = self.scope
        if not scope:
            return self.placeholder(_("No scopes"))
        self.info.set_text(f"{scope['start']} – {scope['end']} · {_(scope['state'].lower())} · "
                           + _("%(used)s in use, %(free)s free") % {"used": scope["used"], "free": scope["free"]})
        self.info.set_tooltip_text(self.info.get_text())
        self.busy(lambda: getattr(self.window.dhcp(server), view)(scope["scope"]), lambda rows: self.show(view, rows))

    def show(self, view, rows):
        self.clear()
        if not rows:
            return self.placeholder(_("Nothing to show"))
        scope = self.scope["scope"] if self.scope else None
        for item in rows:
            if view == "leases":
                expires = when(item.get("expires") or "")
                widget = row(f"{item['ip']}  {item.get('host') or ''}",
                             " · ".join(p for p in (item["mac"], _(item["state"]),
                                                    _("expires %s") % expires if expires else "") if p),
                             "network-wired-symbolic")
                widget.add_suffix(icon_button("bookmark-new-symbolic", _("Add to reservations"),
                                              lambda i=item: self.change(lambda d: d.reserve_lease(i["ip"]), _("Reserved"))))
                widget.add_suffix(icon_button("user-trash-symbolic", _("Delete lease"),
                                              lambda i=item: self.ask(_("Delete the lease of %s?") % i["ip"],
                                                                      lambda d: d.remove_lease(i["ip"]))))
            elif view == "reservations":
                widget = row(f"{item['ip']}  {item.get('name') or ''}", f"{item['mac']} · {item.get('description') or ''}",
                             "bookmark-new-symbolic")
                widget.add_suffix(icon_button("user-trash-symbolic", _("Delete reservation"),
                                              lambda i=item: self.ask(_("Delete the reservation of %s?") % i["ip"],
                                                                      lambda d: d.remove_reservation(scope, i["ip"]))))
            elif view == "exclusions":
                widget = row(f"{item['start']} – {item['end']}", _("Excluded from distribution"), "action-unavailable-symbolic")
                widget.add_suffix(icon_button("user-trash-symbolic", _("Delete exclusion"),
                                              lambda i=item: self.ask(_("Delete the exclusion %(start)s – %(end)s?") % i,
                                                                      lambda d: d.remove_exclusion(scope, i["start"], i["end"]))))
            elif view == "failover":
                widget = row(f"{item['name']} → {item.get('partner') or ''}",
                             f"{item.get('mode')} · {item.get('state')} · " + ", ".join(item.get("scopes") or []),
                             "network-transmit-receive-symbolic")
            else:
                where = None if view == "server_options" else scope
                widget = row(f"{item['id']} {item.get('name') or ''}", str(item.get("value") or ""), "preferences-system-symbolic")
                widget.add_suffix(icon_button("user-trash-symbolic", _("Delete option"),
                                              lambda i=item, w=where: self.ask(_("Delete option %s?") % i["id"],
                                                                               lambda d: d.remove_option(i["id"], w))))
            self.list.append(widget)

    def change(self, work, message):
        server = self.server()
        self.busy(lambda: work(self.window.dhcp(server)), lambda _v: (self.window.toast(message), self.load_view()))

    def ask(self, heading, work):
        confirm(self.window, heading, _("The change is made on %s.") % self.server(),
                lambda: self.change(work, _("Done")), _("Delete"))

    def new_reservation(self):
        scope = self.scope
        if scope:
            form(self.window, _("New reservation in %s") % scope["scope"],
                 [("name", _("Reservation name"), "", "text"), ("ip", _("IP address"), "", "text"),
                  ("mac", _("MAC address"), "", "text"), ("description", _("Description"), "", "text")],
                 lambda v: self.change(lambda d: d.add_reservation(scope["scope"], v["ip"], v["mac"], v["name"], v["description"]),
                                       _("Reservation added")), ok=_("Add"))

    def new_exclusion(self):
        scope = self.scope
        if scope:
            form(self.window, _("New exclusion range in %s") % scope["scope"],
                 [("start", _("Start IP address"), "", "text"), ("end", _("End IP address"), "", "text")],
                 lambda v: self.change(lambda d: d.add_exclusion(scope["scope"], v["start"], v["end"]), _("Exclusion added")),
                 ok=_("Add"))

    def new_scope(self):
        if not self.server():
            return
        form(self.window, _("New scope on %s") % self.server(),
             [("name", _("Name"), "", "text"), ("start", _("Start IP address"), "", "text"),
              ("end", _("End IP address"), "", "text"), ("mask", _("Subnet mask"), "255.255.255.0", "text"),
              ("hours", _("Lease duration (hours)"), "192", "text"), ("description", _("Description"), "", "text")],
             lambda v: self.change(lambda d: d.add_scope(v["name"], v["start"], v["end"], v["mask"], v["hours"], v["description"]),
                                   _("Scope created (inactive): set its options, then activate it")), ok=_("Create"))

    def edit_scope(self):
        scope = self.scope
        if scope:
            form(self.window, _("Properties of %s") % scope["scope"],
                 [("name", _("Name"), scope["name"], "text"), ("start", _("Start IP address"), scope["start"], "text"),
                  ("end", _("End IP address"), scope["end"], "text"),
                  ("hours", _("Lease duration (hours)"), str(timespan_hours(scope.get("lease"))), "text"),
                  ("description", _("Description"), scope.get("description") or "", "text")],
                 lambda v: self.change(lambda d: d.set_scope(scope["scope"], v["name"], v["start"], v["end"], v["hours"],
                                                             v["description"]), _("Saved")), ok=_("Save"))

    def delete_scope(self):
        scope = self.scope
        if scope:
            confirm(self.window, _("Delete the scope %s?") % scope["scope"],
                    _("Its leases, reservations and options are deleted on %s.") % self.server(),
                    lambda: self.change(lambda d: d.remove_scope(scope["scope"]), _("Scope deleted")), _("Delete"))

    def set_option(self):
        from .dhcp import OPTIONS
        view = self.VIEWS[self.view_box.get_selected()][0]
        scope = None if view == "server_options" or not self.scope else self.scope["scope"]
        where = scope or _("the server")
        form(self.window, _("Set option on %s") % where,
             [("id", _("Option"), 3, [(k, f"{k:03d} {_(n)}") for k, (n, _kind) in OPTIONS.items()]),
              ("value", _("Value (addresses separated by commas)"), "", "text")],
             lambda v: self.change(lambda d: d.set_option(v["id"], v["value"], scope), _("Option set")), ok=_("Set"),
             body=_("To set server options choose “Server options” in the view list first."))

    def statistics(self):
        server = self.server()
        if not server:
            return

        def show(st):
            body = "\n".join(f"{label}: {st.get(key, '')}" for key, label in (
                ("scopes", _("Scopes")), ("addresses", _("Total addresses")), ("in_use", _("In use")),
                ("available", _("Available")), ("percent", _("Percent in use")), ("discovers", _("Discovers")),
                ("offers", _("Offers")), ("requests", _("Requests")), ("acks", _("Acks")), ("naks", _("Naks")),
                ("declines", _("Declines")), ("releases", _("Releases"))))
            if st.get("started"):
                body += "\n" + _("Started: %s") % when(st["started"])
            form(self.window, _("Statistics of %s") % server, [], lambda _v: None, body=body)
        self.busy(lambda: self.window.dhcp(server).statistics(), show)

    def scope_state(self, active):
        scope = self.scope
        if scope:
            confirm(self.window, (_("Activate %s?") if active else _("Deactivate %s?")) % scope["scope"],
                    _("Clients get addresses from an active scope only."),
                    lambda: self.change(lambda d: d.set_scope_active(scope["scope"], active), _("Done")),
                    _("Activate") if active else _("Deactivate"))


class GpoPage(Page):
    title = _("Group Policy")
    icon = "document-properties-symbolic"

    def __init__(self, window):
        super().__init__(window)
        new = Gtk.Button(label=_("New GPO"), icon_name="list-add-symbolic")
        new.connect("clicked", lambda *_a: self.new_gpo())
        inheritance = Gtk.Button(label=_("Inheritance…"))
        inheritance.connect("clicked", lambda *_a: self.inheritance())
        note = Gtk.Label(label=_("Settings: registry-based policies (Administrative Templates). Security settings, scripts "
                                 "and preferences stay with Windows' Group Policy Management Editor."),
                         xalign=0, hexpand=True, wrap=True)
        note.add_css_class("dim-label")
        for widget in (new, inheritance, note, icon_button("view-refresh-symbolic", _("Refresh"), self.refresh)):
            self.toolbar.append(widget)

    def refresh(self):
        from . import gpo
        self.busy(lambda: gpo.policies(self.window.directory), self.show)

    def show(self, policies):
        self.clear()
        if not policies:
            return self.placeholder(_("No Group Policy objects"))
        for policy in policies:
            item = Adw.ExpanderRow(title=GLib.markup_escape_text(policy["name"]),
                                   subtitle=GLib.markup_escape_text(
                                       f"{_(policy['status'])} · " + (_("1 link") if len(policy["links"]) == 1 else
                                                                      _("%(n)s links") % {"n": len(policy["links"])})
                                       + f" · {policy['guid']}"))
            item.add_prefix(Gtk.Image(icon_name="document-properties-symbolic"))
            item.add_suffix(menu_button((
                (_("Settings…"), lambda p=policy: self.settings(p)), (_("Link to…"), lambda p=policy: self.link(p)),
                (_("GPO status…"), lambda p=policy: self.status(p)), (_("Rename…"), lambda p=policy: self.rename(p)),
                (_("Security filtering…"), lambda p=policy: self.filtering(p)),
                (_("Delete…"), lambda p=policy: self.delete(p)))))
            for link in policy["links"]:
                flags = [_("enforced")] if link["enforced"] else []
                if not link["enabled"]:
                    flags.append(_("link disabled"))
                link_row = row(link["name"] or link["target"], " · ".join([link["target"]] + flags), "folder-symbolic")
                link_row.add_suffix(menu_button((
                    (_("Enforced: off") if link["enforced"] else _("Enforced: on"),
                     lambda p=policy, l=link: self.relink(p, l, not l["enforced"], l["enabled"])),
                    (_("Disable link") if link["enabled"] else _("Enable link"),
                     lambda p=policy, l=link: self.relink(p, l, l["enforced"], not l["enabled"])),
                    (_("Delete link…"), lambda p=policy, l=link: confirm(
                        self.window, _("Delete the link to %s?") % (l["name"] or l["target"]), _("The GPO itself is kept."),
                        lambda: self.act(lambda: self.window.gpo_admin().unlink(l["target"], p["guid"]), _("Link deleted")),
                        _("Delete"))))))
                item.add_row(link_row)
            if not policy["links"]:
                item.add_row(row(_("Not linked")))
            self.list.append(item)

    def act(self, work, message):
        self.busy(work, lambda _v: (self.window.toast(message), self.refresh()))

    def new_gpo(self):
        def create(v):
            def work():
                admin = self.window.gpo_admin()
                guid = admin.create(v["name"])
                if v["target"]:
                    admin.link(v["target"], guid)
                return guid
            self.act(work, _("GPO created"))

        def show(containers):
            choices = [("", _("Do not link now"))] + [(c["dn"], c["dn"]) for c in containers]
            form(self.window, _("New Group Policy object"),
                 [("name", _("Name"), "", "text"), ("target", _("Link to"), "", choices)], create, ok=_("Create"))
        from . import gpo
        self.busy(lambda: gpo.containers(self.window.directory), show)

    def link(self, policy):
        from . import gpo

        def show(containers):
            form(self.window, _("Link %s") % policy["name"],
                 [("target", _("Container"), self.window.directory.base, [(c["dn"], c["dn"]) for c in containers]),
                  ("enforced", _("Enforced"), False, "check")],
                 lambda v: self.act(lambda: self.window.gpo_admin().link(v["target"], policy["guid"], v["enforced"]),
                                    _("Linked")), ok=_("Link"))
        self.busy(lambda: gpo.containers(self.window.directory), show)

    def relink(self, policy, link, enforced, enabled):
        self.act(lambda: self.window.gpo_admin().link(link["target"], policy["guid"], enforced, not enabled), _("Saved"))

    def status(self, policy):
        form(self.window, _("Status of %s") % policy["name"],
             [("status", _("GPO status"), policy["status"],
               [("enabled", _("enabled")), ("user settings disabled", _("user settings disabled")),
                ("computer settings disabled", _("computer settings disabled")),
                ("all settings disabled", _("all settings disabled"))])],
             lambda v: self.act(lambda: self.window.gpo_admin().set_status(policy["dn"], v["status"]), _("Saved")),
             ok=_("Save"))

    def rename(self, policy):
        form(self.window, _("Rename %s") % policy["name"], [("name", _("New name"), policy["name"], "text")],
             lambda v: self.act(lambda: self.window.gpo_admin().rename(policy["dn"], v["name"]), _("Renamed")),
             ok=_("Rename"))

    def delete(self, policy):
        confirm(self.window, _("Delete %s?") % policy["name"],
                _("The GPO and its links are deleted from Active Directory and SYSVOL."),
                lambda: self.act(lambda: self.window.gpo_admin().delete(policy["guid"]), _("Deleted")), _("Delete"))

    def inheritance(self):
        from . import gpo

        def show(containers):
            choices = [(c["dn"], f"{c['dn']}{' · ' + _('blocked') if c['blocked'] else ''}") for c in containers]
            form(self.window, _("Block inheritance"),
                 [("target", _("Container"), self.window.directory.base, choices),
                  ("block", _("Block inheritance"), False, "check")],
                 lambda v: self.act(lambda: self.window.gpo_admin().set_inheritance(v["target"], v["block"]), _("Saved")),
                 ok=_("Save"))
        self.busy(lambda: gpo.containers(self.window.directory), show)

    def settings(self, policy):
        from .gpo import REG_TYPES
        classes = {"MACHINE": _("Computer"), "USER": _("User")}

        def render(entry, dialog):
            data = entry.get("data")
            data = ", ".join(map(str, data)) if isinstance(data, list) else str(data)
            item = row(f"{classes.get(entry.get('class'), entry.get('class'))} · {entry.get('keyname')}",
                       f"{entry.get('valuename')} = {data} ({entry.get('type')})", "dialog-information-symbolic")
            item.add_suffix(icon_button("user-trash-symbolic", _("Remove"), lambda: confirm(
                self.window, _("Remove this setting?"), f"{entry.get('keyname')}\\{entry.get('valuename')}",
                lambda: dialog.act(lambda: self.window.gpo_admin().remove_setting(
                    policy["guid"], entry["class"], entry["keyname"], entry["valuename"]), _("Setting removed")),
                _("Remove"))))
            return item

        def add(dialog):
            def save(v):
                lines = v["data"]
                data = "\n".join(lines) if v["type"] == "REG_MULTI_SZ" else (lines[0] if lines else "")
                dialog.act(lambda: self.window.gpo_admin().set_setting(policy["guid"], v["class"], v["key"], v["name"],
                                                                       v["type"], data), _("Setting saved"))
            form(self.window, _("New setting in %s") % policy["name"],
                 [("class", _("Applies to"), "MACHINE", list(classes.items())),
                  ("key", _("Registry key (for example Software\\Policies\\Example)"), "", "text"),
                  ("name", _("Value name"), "", "text"), ("type", _("Type"), "REG_DWORD", [(t, t) for t in REG_TYPES]),
                  ("data", _("Data (one line; one value per line for REG_MULTI_SZ)"), [], "lines")],
                 save, ok=_("Save"))
        ListDialog(self.window, _("Settings of %s") % policy["name"],
                   lambda: self.window.gpo_admin().settings(policy["guid"]), render, buttons=((_("Add…"), add),),
                   empty=_("No registry-based settings"),
                   note=_("A setting with the same key and value name is replaced. Clients apply changes at their next "
                          "Group Policy refresh."))

    def filtering(self, policy):
        def load():
            entries = self.window.adsi().access(policy["dn"])["entries"]
            return [e for e in entries if e["allow"] and (e["target"] == "apply_group_policy" or "full control" in e["rights"])]

        def render(entry, _dialog):
            return row(entry["trustee"], _("Apply group policy") if entry["target"] == "apply_group_policy" else _("full control"),
                       "system-users-symbolic")
        ListDialog(self.window, _("Security filtering of %s") % policy["name"], load, render,
                   note=_("Who receives this GPO. Change it with Windows' Group Policy Management: it also sets the "
                          "matching SYSVOL permissions."))


class ViewPage(Page):
    """A page with a view selector (dropdown) whose rows come from load(view) and render(view, row)."""
    VIEWS = ()

    def __init__(self, window, extra=()):
        super().__init__(window)
        self.view_box = Gtk.DropDown(model=Gtk.StringList.new([t for _k, t in self.VIEWS]))
        self.view_box.connect("notify::selected", lambda *_a: self.refresh() if self.window.ready and self.loaded else None)
        self.toolbar.append(self.view_box)
        for widget in extra:
            self.toolbar.append(widget)
        spacer = Gtk.Box(hexpand=True)
        self.toolbar.append(spacer)
        self.toolbar.append(icon_button("view-refresh-symbolic", _("Refresh"), self.refresh))

    @property
    def view(self):
        return self.VIEWS[self.view_box.get_selected()][0]

    def refresh(self):
        view = self.view
        self.busy(lambda: self.load(view), lambda rows: self.show(view, rows))

    def show(self, view, rows):
        self.clear()
        if not rows:
            return self.placeholder(_("Nothing to show"))
        for item in rows:
            self.list.append(self.render(view, item))

    def act(self, work, message):
        self.busy(work, lambda _v: (self.window.toast(message), self.refresh()))


class SitesPage(ViewPage):
    title = _("Sites and Services")
    icon = "mark-location-symbolic"
    VIEWS = (("sites", _("Sites")), ("subnets", _("Subnets")), ("links", _("Site links")))

    def __init__(self, window):
        new = menu_button(((_("New site…"), self.new_site), (_("New subnet…"), self.new_subnet),
                           (_("New site link…"), self.new_link)), icon="list-add-symbolic", tooltip=_("New"))
        super().__init__(window, (new,))

    def load(self, view):
        sites = self.window.sites()
        return {"sites": sites.sites, "subnets": sites.subnets, "links": sites.site_links}[view]()

    def render(self, view, item):
        if view == "sites":
            widget = Adw.ExpanderRow(title=GLib.markup_escape_text(item["name"]),
                                     subtitle=GLib.markup_escape_text(" · ".join(p for p in (
                                         item["description"], item["location"],
                                         count_text(len([x for x in item["servers"] if x["is_dc"]]), _("1 domain controller"), _("%d domain controllers"))) if p)))
            widget.add_prefix(Gtk.Image(icon_name="mark-location-symbolic"))
            widget.add_suffix(menu_button(((_("Properties…"), lambda: self.describe(item)),
                                           (_("Delete…"), lambda: confirm(
                                               self.window, _("Delete the site %s?") % item["name"],
                                               _("Only a site without servers can be deleted."),
                                               lambda: self.act(lambda: self.window.sites().delete_site(item["name"]),
                                                                _("Site deleted")), _("Delete"))))))
            for server in item["servers"]:
                server_row = row(server["name"], " · ".join(p for p in (
                    server["host"], _("global catalog") if server["global_catalog"] else "") if p), "network-server-symbolic")
                server_row.add_suffix(menu_button(((_("Move to another site…"), lambda x=server: self.move_server(x)),)))
                widget.add_row(server_row)
            if not item["servers"]:
                widget.add_row(row(_("No servers")))
            return widget
        if view == "subnets":
            widget = row(item["name"], " · ".join(p for p in (item["site"] or _("no site"), item["description"],
                                                               item["location"]) if p), "network-workgroup-symbolic")
            widget.add_suffix(menu_button((
                (_("Change site…"), lambda: self.choose_site(_("Site of %s") % item["name"], item["site"],
                                                             lambda site: self.act(lambda: self.window.sites().set_subnet_site(
                                                                 item["name"], site), _("Saved")))),
                (_("Properties…"), lambda: self.describe(item)),
                (_("Delete…"), lambda: confirm(self.window, _("Delete the subnet %s?") % item["name"], "",
                                               lambda: self.act(lambda: self.window.sites().delete_subnet(item["name"]),
                                                                _("Subnet deleted")), _("Delete"))))))
            return widget
        widget = row(item["name"], f"{', '.join(item['sites'])} · " + _("cost %(cost)s, every %(interval)s minutes")
                     % {"cost": item["cost"], "interval": item["interval"]}, "network-transmit-receive-symbolic")
        widget.add_suffix(menu_button(((_("Properties…"), lambda: self.edit_link(item)),
                                       (_("Delete…"), lambda: confirm(
                                           self.window, _("Delete the site link %s?") % item["name"], "",
                                           lambda: self.act(lambda: self.window.sites().delete_site_link(item["dn"]),
                                                            _("Deleted")), _("Delete"))))))
        return widget

    def choose_site(self, heading, current, done):
        def show(sites):
            names = [x["name"] for x in sites]
            form(self.window, heading, [("site", _("Site"), current or (names[0] if names else ""), [(n, n) for n in names])],
                 lambda v: done(v["site"]), ok=_("OK"))
        self.busy(lambda: self.window.sites().sites(), show)

    def describe(self, item):
        form(self.window, _("Properties of %s") % item["name"],
             [("description", _("Description"), item.get("description", ""), "text"),
              ("location", _("Location"), item.get("location", ""), "text")],
             lambda v: self.act(lambda: self.window.sites().describe(item["dn"], v["description"], v["location"]), _("Saved")),
             ok=_("Save"))

    def move_server(self, server):
        self.choose_site(_("Move %s to") % server["name"], server["site"],
                         lambda site: confirm(self.window, _("Move %(server)s to %(site)s?") % {"server": server["name"], "site": site},
                                              _("Clients and replication follow the server's site: move it only if its "
                                                "address is in that site's subnets."),
                                              lambda: self.act(lambda: self.window.sites().move_server(server["dn"], site),
                                                               _("Moved")), _("Move")))

    def new_site(self):
        form(self.window, _("New site"), [("name", _("Name"), "", "text")],
             lambda v: self.act(lambda: self.window.sites().create_site(v["name"]), _("Site created")), ok=_("Create"),
             body=_("Link the site to others with a site link and give it subnets."))

    def new_subnet(self):
        def show(sites):
            names = [x["name"] for x in sites]
            form(self.window, _("New subnet"), [("subnet", _("Network (for example 192.0.2.0/24)"), "", "text"),
                                                ("site", _("Site"), names[0] if names else "", [(n, n) for n in names])],
                 lambda v: self.act(lambda: self.window.sites().create_subnet(v["subnet"], v["site"]), _("Subnet created")),
                 ok=_("Create"))
        self.busy(lambda: self.window.sites().sites(), show)

    def new_link(self):
        form(self.window, _("New site link"),
             [("name", _("Name"), "", "text"), ("sites", _("Sites, one per line (at least two)"), [], "lines"),
              ("cost", _("Cost"), "100", "text"), ("interval", _("Replicate every (minutes)"), "180", "text")],
             lambda v: self.act(lambda: self.window.sites().create_site_link(v["name"], v["sites"], v["cost"], v["interval"]),
                                _("Site link created")), ok=_("Create"))

    def edit_link(self, item):
        form(self.window, _("Properties of %s") % item["name"],
             [("sites", _("Sites, one per line (at least two)"), item["sites"], "lines"),
              ("cost", _("Cost"), str(item["cost"]), "text"), ("interval", _("Replicate every (minutes)"), str(item["interval"]), "text")],
             lambda v: self.act(lambda: self.window.sites().update_site_link(item["dn"], v["sites"], v["cost"], v["interval"]),
                                _("Saved")), ok=_("Save"))


class TrustsPage(ViewPage):
    title = _("Domains and Trusts")
    icon = "network-workgroup-symbolic"
    VIEWS = (("forest", _("Forest and domains")), ("trusts", _("Trusts")), ("suffixes", _("UPN suffixes")))
    ROLES = {"schema": _("Schema master"), "naming": _("Domain naming master"), "pdc": _("PDC emulator"),
             "rid": _("RID master"), "infrastructure": _("Infrastructure master")}

    def __init__(self, window):
        add = Gtk.Button(label=_("Add UPN suffix…"))
        add.connect("clicked", lambda *_a: self.add_suffix())
        super().__init__(window, (add,))

    def load(self, view):
        trusts = self.window.trusts()
        if view == "forest":
            info = trusts.forest()
            rows = [("level", _("Forest functional level"), info["forest_level"]),
                    ("level", _("Domain functional level"), info["domain_level"])]
            rows += [("domain", d["dns"], f"{d['netbios']} · " + (_("child domain") if d["child"] else _("tree root")))
                     for d in info["domains"]]
            rows += [("role", label, info["roles"].get(key) or "—") for key, label in self.ROLES.items()]
            return rows
        if view == "trusts":
            return trusts.trusts()
        return trusts.upn_suffixes()

    def render(self, view, item):
        if view == "forest":
            kind, title, subtitle = item
            return row(title, subtitle, {"level": "starred-symbolic", "domain": "network-workgroup-symbolic",
                                         "role": "emblem-system-symbolic"}[kind])
        if view == "trusts":
            return row(f"{item['name']} ({item['netbios']})",
                       " · ".join([_(item["direction"]), _(item["type"])] + [_(f) for f in item["flags"]]),
                       "network-transmit-receive-symbolic")
        widget = row(item, _("Alternative UPN suffix"), "mail-send-symbolic")
        widget.add_suffix(icon_button("user-trash-symbolic", _("Remove"), lambda: confirm(
            self.window, _("Remove the UPN suffix %s?") % item, _("Accounts using it keep it until you change them."),
            lambda: self.act(lambda: self.window.trusts().set_upn_suffix(item, False), _("Removed")), _("Remove"))))
        return widget

    def add_suffix(self):
        form(self.window, _("Add UPN suffix"), [("suffix", _("Suffix (for example example.org)"), "", "text")],
             lambda v: self.act(lambda: self.window.trusts().set_upn_suffix(v["suffix"], True), _("Added")), ok=_("Add"),
             body=_("New users can then log on as name@suffix."))


class AdminCenterPage(ViewPage):
    title = _("Administrative Center")
    icon = "user-trash-symbolic"
    VIEWS = (("recycle", _("Recycle Bin")), ("passwords", _("Password policies")))
    PSO_LABELS = (("precedence", _("Precedence (lower wins)")), ("min_length", _("Minimum password length")),
                  ("history", _("Passwords remembered")), ("complexity", _("Password must meet complexity requirements")),
                  ("reversible", _("Store passwords using reversible encryption")),
                  ("min_age_days", _("Minimum password age (days)")), ("max_age_days", _("Maximum password age (days, 0 = never)")),
                  ("lockout_threshold", _("Lockout after failed attempts (0 = never)")),
                  ("lockout_window_minutes", _("Reset the failed attempts counter after (minutes)")),
                  ("lockout_duration_minutes", _("Lockout duration (minutes, 0 = until an administrator unlocks)")))

    def __init__(self, window):
        self.search = Gtk.SearchEntry(placeholder_text=_("Find deleted objects…"), width_chars=24)
        self.search.connect("activate", lambda *_a: self.refresh())
        new = Gtk.Button(label=_("New password settings…"))
        new.connect("clicked", lambda *_a: self.new_pso())
        super().__init__(window, (self.search, new))

    def load(self, view):
        center = self.window.admincenter()
        if view == "recycle":
            enabled = center.recycle_bin_enabled()
            return [{"status": enabled}] + (center.deleted_objects(self.search.get_text()) if enabled else [])
        return [{"domain": center.domain_policy()}] + center.password_settings()

    def render(self, view, item):
        if "status" in item:
            if item["status"]:
                return row(_("The Recycle Bin is enabled"), _("Deleted objects keep their attributes and can be restored."),
                           "object-select-symbolic")
            widget = row(_("The Recycle Bin is not enabled"), _("Objects deleted until now cannot be restored from here."),
                         "dialog-warning-symbolic")
            enable = Gtk.Button(label=_("Enable…"), valign=Gtk.Align.CENTER)
            enable.connect("clicked", lambda *_a: confirm(
                self.window, _("Enable the Active Directory Recycle Bin?"),
                _("This changes the whole forest and cannot be undone. It needs Enterprise Admins rights."),
                lambda: self.act(lambda: self.window.admincenter().enable_recycle_bin(), _("Recycle Bin enabled")),
                _("Enable")))
            widget.add_suffix(enable)
            return widget
        if view == "recycle":
            widget = row(item["name"], _("%(kind)s · from %(parent)s · deleted %(when)s") % {
                             "kind": KINDS.get(item["class"], item["class"]), "parent": item["parent"], "when": when(item["deleted"])},
                         ICONS.get(item["class"], "edit-delete-symbolic"))
            widget.add_suffix(icon_button("edit-undo-symbolic", _("Restore"), lambda: self.act(
                lambda: self.window.admincenter().restore(item["dn"], item["name"], item["parent"]), _("Restored"))))
            widget.add_suffix(icon_button("document-send-symbolic", _("Restore to…"), lambda: self.restore_to(item)))
            return widget
        if "domain" in item:
            policy = item["domain"]
            widget = Adw.ExpanderRow(title=_("Domain password policy"),
                                     subtitle=_("Set by the Default Domain Policy GPO (read-only here)"))
            widget.add_prefix(Gtk.Image(icon_name="security-medium-symbolic"))
            for key, label in self.PSO_LABELS[1:]:
                widget.add_row(row(label, self.value(policy[key])))
            return widget
        widget = Adw.ExpanderRow(title=GLib.markup_escape_text(item["name"]),
                                 subtitle=GLib.markup_escape_text(_("precedence %(p)s · applies to %(n)s") % {
                                     "p": item["precedence"], "n": len(item["applies_to"])}))
        widget.add_prefix(Gtk.Image(icon_name="security-high-symbolic"))
        widget.add_suffix(menu_button(((_("Properties…"), lambda: self.edit_pso(item)),
                                       (_("Applies to…"), lambda: self.applies_to(item)),
                                       (_("Delete…"), lambda: confirm(
                                           self.window, _("Delete %s?") % item["name"], "",
                                           lambda: self.act(lambda: self.window.directory.delete(item["dn"]), _("Deleted")),
                                           _("Delete"))))))
        for key, label in self.PSO_LABELS[1:]:
            widget.add_row(row(label, self.value(item[key])))
        for target in item["applies_to"]:
            widget.add_row(row(target, _("applies to"), "system-users-symbolic"))
        return widget

    @staticmethod
    def value(value):
        return (_("yes") if value else _("no")) if isinstance(value, bool) else str(value)

    def restore_to(self, item):
        def show(ous):
            choices = [(self.window.directory.base, self.window.domain.dns_name)] + [(o["dn"], o["dn"]) for o in ous]
            form(self.window, _("Restore %s to") % item["name"], [("target", _("Destination"), item["parent"], choices)],
                 lambda v: self.act(lambda: self.window.admincenter().restore(item["dn"], item["name"], item["parent"], v["target"]),
                                    _("Restored")), ok=_("Restore"))
        self.busy(self.window.directory_ous, show)

    def pso_fields(self, values):
        from .admincenter import PSO_FIELDS
        return [(key, label, values[key] if PSO_FIELDS[key][1] == "bool" else str(values[key]),
                 "check" if PSO_FIELDS[key][1] == "bool" else "text") for key, label in self.PSO_LABELS]

    def new_pso(self):
        from .admincenter import PSO_DEFAULTS
        form(self.window, _("New password settings"), [("name", _("Name"), "", "text")] + self.pso_fields(PSO_DEFAULTS),
             lambda v: self.act(lambda: self.window.admincenter().create_password_settings(v.pop("name"), v), _("Created")),
             ok=_("Create"), body=_("Then choose the users and groups it applies to."))

    def edit_pso(self, item):
        form(self.window, _("Properties of %s") % item["name"], self.pso_fields(item),
             lambda v: self.act(lambda: self.window.admincenter().update_password_settings(item["dn"], v), _("Saved")),
             ok=_("Save"))

    def applies_to(self, item):
        def work(v):
            directory = self.window.directory
            center = self.window.admincenter()
            if v["add"].strip():
                found = [e for e in directory.search(v["add"]) if e["kind"] in ("user", "group")]
                exact = [e for e in found if v["add"].strip().lower() in (e["name"].lower(), e.get("account", "").lower())] or found
                if len(exact) != 1:
                    raise AdminError(_("No single user or group matches “%s”") % v["add"])
                center.set_applies_to(item["dn"], exact[0]["dn"], True)
            if v["remove"].strip():
                exact = [t for t in item["applies_to"] if v["remove"].strip().lower() in t.lower()]
                if len(exact) != 1:
                    raise AdminError(_("No single entry matches “%s”") % v["remove"])
                center.set_applies_to(item["dn"], exact[0], False)
        form(self.window, _("%s applies to") % item["name"],
             [("add", _("Add user or group (name)"), "", "text"), ("remove", _("Remove (part of the name)"), "", "text")],
             lambda v: self.act(lambda: work(v), _("Saved")), ok=_("Apply"),
             body="\n".join(item["applies_to"]) or _("Nobody yet"))


class AdsiPage(Page):
    title = _("ADSI Edit")
    icon = "accessories-text-editor-symbolic"

    def __init__(self, window):
        super().__init__(window)
        self.contexts, self.path = [], []
        self.context_box = Gtk.DropDown(model=Gtk.StringList())
        self.context_box.connect("notify::selected", lambda *_a: self.open_context())
        self.up = icon_button("go-up-symbolic", _("Up"), self.go_up)
        self.where = Gtk.Label(xalign=0, hexpand=True, ellipsize=1)
        for widget in (self.context_box, self.up, self.where, icon_button("view-refresh-symbolic", _("Refresh"), self.browse)):
            self.toolbar.append(widget)
        warning = Gtk.Label(label=_("Low-level editor: changes here bypass the checks of the other tools."), xalign=0)
        warning.add_css_class("warning")
        self.insert_child_after(warning, self.toolbar_scroll)

    def refresh(self):
        def show(contexts):
            self.contexts = contexts
            self.context_box.set_model(Gtk.StringList.new([c["label"] for c in contexts]))
            self.open_context()
        self.busy(lambda: self.window.adsi().naming_contexts(), show)

    def open_context(self):
        index = self.context_box.get_selected()
        if 0 <= index < len(self.contexts):
            self.path = [self.contexts[index]["dn"]]
            self.browse()

    def go_up(self):
        if len(self.path) > 1:
            self.path.pop()
            self.browse()

    def browse(self):
        if not self.path:
            return
        dn = self.path[-1]
        self.where.set_text(dn)
        self.up.set_sensitive(len(self.path) > 1)
        self.busy(lambda: self.window.adsi().children(dn), self.show)

    def show(self, rows):
        self.clear()
        here = row(_("This object"), self.path[-1], "document-properties-symbolic")
        here.add_suffix(icon_button("document-edit-symbolic", _("Attribute editor…"),
                                    lambda: attribute_editor(self.window, self.path[-1], self.path[-1])))
        here.add_suffix(icon_button("security-high-symbolic", _("Security…"),
                                    lambda: security_dialog(self.window, self.path[-1], self.path[-1])))
        self.list.append(here)
        for item in rows:
            widget = row(item["rdn"], item["class"], "folder-symbolic", activatable=True)
            widget.connect("activated", lambda _r, d=item["dn"]: (self.path.append(d), self.browse()))
            widget.add_suffix(menu_button(((_("Attribute editor…"), lambda d=item["dn"]: attribute_editor(self.window, d, d)),
                                           (_("Security…"), lambda d=item["dn"]: security_dialog(self.window, d, d)),
                                           (_("Rename…"), lambda i=item: self.rename(i)),
                                           (_("Delete…"), lambda i=item: self.delete(i)))))
            self.list.append(widget)

    def rename(self, item):
        form(self.window, _("Rename %s") % item["rdn"], [("name", _("New name"), item["rdn"].split("=", 1)[-1], "text")],
             lambda v: self.busy(lambda: self.window.directory.rename(item["dn"], v["name"]),
                                 lambda _x: (self.window.toast(_("Renamed")), self.browse())), ok=_("Rename"))

    def delete(self, item):
        confirm(self.window, _("Delete %s?") % item["rdn"], item["dn"],
                lambda: self.busy(lambda: self.window.directory.delete(item["dn"]),
                                  lambda _x: (self.window.toast(_("Deleted")), self.browse())), _("Delete"))


class PkiPage(ViewPage):
    title = _("Certification Authority")
    icon = "channel-secure-symbolic"
    VIEWS = (("issued", _("Issued certificates")), ("pending", _("Pending requests")), ("revoked", _("Revoked certificates")),
             ("failed", _("Failed requests")), ("templates", _("Certificate templates to issue")))
    REASONS = [(str(k), _(v)) for k, v in (("0", "unspecified"), ("1", "key compromise"), ("2", "CA compromise"),
                                           ("3", "affiliation changed"), ("4", "superseded"), ("5", "cessation of operation"),
                                           ("6", "certificate hold"))]

    def __init__(self, window):
        self.cas = []
        self.ca_box = Gtk.DropDown(model=Gtk.StringList())
        self.ca_box.connect("notify::selected", lambda *_a: self.refresh() if self.cas else None)
        actions = menu_button(((_("Add a template to issue…"), self.add_template), (_("Publish the CRL"), self.publish)))
        super().__init__(window, (self.ca_box, actions))

    @property
    def ca(self):
        index = self.ca_box.get_selected()
        return self.cas[index] if 0 <= index < len(self.cas) else None

    def refresh(self):
        if not self.cas:
            from . import winservers

            def show(cas):
                self.cas = cas
                self.ca_box.set_model(Gtk.StringList.new([f"{c['name']} ({c['host']})" for c in cas]))
                if not cas:
                    return self.placeholder(_("No enterprise certification authority is registered in Active Directory"))
                ViewPage.refresh(self)
            return self.busy(lambda: winservers.authorities(self.window.directory), show)
        ViewPage.refresh(self)

    def load(self, view):
        ca = self.ca
        if ca is None:
            return []
        if view == "templates":
            from . import winservers
            current = {c["name"]: c for c in winservers.authorities(self.window.directory)}.get(ca["name"], ca)
            return [{"template": t} for t in current["templates"]]
        return self.window.ca(ca["host"], ca["name"]).requests(view)

    def render(self, view, item):
        ca = self.ca
        if view == "templates":
            widget = row(item["template"], _("Issued by %s") % ca["name"], "text-x-generic-symbolic")
            widget.add_suffix(icon_button("user-trash-symbolic", _("Stop issuing"), lambda: confirm(
                self.window, _("Stop issuing %s?") % item["template"], _("Certificates already issued stay valid."),
                lambda: self.act(lambda: self.set_template(item["template"], False), _("Saved")), _("Stop issuing"))))
            return widget
        widget = row(f"{item.get('id')} · {item.get('name') or item.get('requester')}",
                     " · ".join(p for p in (item.get("requester"), item.get("template"),
                                            _("until %s") % item["until"] if item.get("until") else "",
                                            item.get("serial")) if p), "channel-secure-symbolic")
        authority = self.window.ca(ca["host"], ca["name"])
        if view == "issued":
            widget.add_suffix(icon_button("action-unavailable-symbolic", _("Revoke…"), lambda: form(
                self.window, _("Revoke certificate %s") % item.get("serial"), [("reason", _("Reason"), "0", self.REASONS)],
                lambda v: self.act(lambda: authority.revoke(item["serial"], int(v["reason"])), _("Certificate revoked")),
                ok=_("Revoke"), destructive=True)))
        elif view == "revoked":
            widget.add_suffix(icon_button("edit-undo-symbolic", _("Unrevoke (certificate hold only)"),
                                          lambda: self.act(lambda: authority.unrevoke(item["serial"]), _("Certificate reinstated"))))
        elif view == "pending":
            widget.add_suffix(icon_button("object-select-symbolic", _("Issue"),
                                          lambda: self.act(lambda: authority.issue(item["id"]), _("Certificate issued"))))
            widget.add_suffix(icon_button("window-close-symbolic", _("Deny"),
                                          lambda: confirm(self.window, _("Deny request %s?") % item["id"], "",
                                                          lambda: self.act(lambda: authority.deny(item["id"]), _("Request denied")),
                                                          _("Deny"))))
        return widget

    def set_template(self, name, issue):
        from . import winservers
        winservers.set_template_issued(self.window.directory, self.ca["dn"], name, issue)

    def add_template(self):
        if not self.ca:
            return
        from . import winservers

        def show(templates):
            available = [(t["name"], t["display"]) for t in templates if t["name"] not in self.ca["templates"]]
            if not available:
                return self.window.toast(_("All templates are already issued"))
            form(self.window, _("Template to issue on %s") % self.ca["name"], [("name", _("Template"), available[0][0], available)],
                 lambda v: self.act(lambda: self.set_template(v["name"], True), _("Saved")), ok=_("Add"))
        self.busy(lambda: winservers.templates(self.window.directory), show)

    def publish(self):
        if self.ca:
            ca = self.ca
            self.act(lambda: self.window.ca(ca["host"], ca["name"]).publish_crl(), _("CRL published"))


class DfsPage(ViewPage):
    title = _("DFS Management")
    icon = "folder-remote-symbolic"
    VIEWS = (("folders", _("Namespace folders")), ("servers", _("Namespace servers")), ("replication", _("Replication")))

    def __init__(self, window):
        self.roots = []
        self.root_box = Gtk.DropDown(model=Gtk.StringList())
        self.root_box.connect("notify::selected", lambda *_a: self.refresh() if self.roots else None)
        new = Gtk.Button(label=_("New folder…"))
        new.connect("clicked", lambda *_a: self.new_folder())
        super().__init__(window, (self.root_box, new))

    @property
    def root(self):
        index = self.root_box.get_selected()
        return self.roots[index] if 0 <= index < len(self.roots) else None

    def refresh(self):
        if not self.roots:
            from . import winservers

            def show(roots):
                self.roots = roots
                self.root_box.set_model(Gtk.StringList.new(roots))
                if not roots and self.view != "replication":
                    return self.placeholder(_("No domain-based namespace in Active Directory"))
                ViewPage.refresh(self)
            return self.busy(lambda: winservers.namespace_paths(self.window.directory, self.window.domain.dns_name), show)
        ViewPage.refresh(self)

    def dfs(self):
        return self.window.dfs(self.root or f"\\\\{self.window.domain.dns_name}\\none")

    def load(self, view):
        if view == "replication":
            return self.dfs().replication()
        if not self.root:
            return []
        return self.dfs().folders() if view == "folders" else self.dfs().root_targets()

    def render(self, view, item):
        if view == "replication":
            return row(item["name"], " · ".join([_(item.get("state") or "")] + [", ".join(item.get("folders") or []),
                                                                                 ", ".join(item.get("members") or [])]),
                       "view-refresh-symbolic")
        if view == "servers":
            return row(item["target"], _(item.get("state") or ""), "network-server-symbolic")
        widget = Adw.ExpanderRow(title=GLib.markup_escape_text(item["path"]),
                                 subtitle=GLib.markup_escape_text(" · ".join(p for p in (_(item.get("state") or ""),
                                                                                           item.get("description")) if p)))
        widget.add_prefix(Gtk.Image(icon_name="folder-remote-symbolic"))
        widget.add_suffix(menu_button(((_("Add folder target…"), lambda: self.add_target(item)),
                                       (_("Delete folder…"), lambda: confirm(
                                           self.window, _("Delete %s?") % item["path"],
                                           _("Only the namespace folder is deleted: the shared folders and their files stay."),
                                           lambda: self.act(lambda: self.dfs().remove_folder(item["path"]), _("Deleted")),
                                           _("Delete"))))))
        for target in item.get("targets") or []:
            online = target.get("state") == "Online"
            target_row = row(target["target"], _("online") if online else _("offline"), "folder-symbolic")
            target_row.add_suffix(menu_button((
                (_("Take offline") if online else _("Bring online"),
                 lambda t=target, o=online: self.act(lambda: self.dfs().set_target_online(item["path"], t["target"], not o),
                                                     _("Saved"))),
                (_("Remove target…"), lambda t=target: confirm(
                    self.window, _("Remove the target %s?") % t["target"], "",
                    lambda: self.act(lambda: self.dfs().remove_target(item["path"], t["target"]), _("Removed")),
                    _("Remove"))))))
            widget.add_row(target_row)
        return widget

    def new_folder(self):
        if self.root:
            form(self.window, _("New folder in %s") % self.root,
                 [("name", _("Name"), "", "text"), ("target", _("Folder target (\\\\server\\share)"), "", "text"),
                  ("description", _("Description"), "", "text")],
                 lambda v: self.act(lambda: self.dfs().new_folder(v["name"], v["target"], v["description"]), _("Folder created")),
                 ok=_("Create"))

    def add_target(self, item):
        form(self.window, _("New target for %s") % item["path"], [("target", _("Folder target (\\\\server\\share)"), "", "text")],
             lambda v: self.act(lambda: self.dfs().add_target(item["path"], v["target"]), _("Target added")), ok=_("Add"))


class SharesPage(ViewPage):
    title = _("Shared Folders")
    icon = "folder-publicshare-symbolic"
    VIEWS = (("shares", _("Shares")), ("sessions", _("Sessions")), ("files", _("Open files")))

    def __init__(self, window):
        self.servers = []
        self.server_box = Gtk.DropDown(model=Gtk.StringList(), enable_search=True)
        self.server_box.connect("notify::selected", lambda *_a: self.refresh() if self.servers else None)
        new = Gtk.Button(label=_("New share…"))
        new.connect("clicked", lambda *_a: self.new_share())
        super().__init__(window, (self.server_box, new))

    @property
    def server(self):
        index = self.server_box.get_selected()
        return self.servers[index] if 0 <= index < len(self.servers) else None

    def refresh(self):
        if not self.servers:
            from . import winservers

            def show(servers):
                self.servers = servers
                self.server_box.set_model(Gtk.StringList.new(servers))
                if not servers:
                    return self.placeholder(_("No Windows server found in Active Directory"))
                ViewPage.refresh(self)
            return self.busy(lambda: winservers.servers(self.window.directory), show)
        ViewPage.refresh(self)

    def load(self, view):
        server = self.server
        if not server:
            return []
        shares = self.window.shares(server)
        return {"shares": shares.shares, "sessions": shares.sessions, "files": shares.open_files}[view]()

    def render(self, view, item):
        shares = self.window.shares(self.server)
        if view == "shares":
            widget = row(item["name"], " · ".join(p for p in (item.get("path"), item.get("description"),
                                                               _("%d connected") % item.get("sessions", 0)) if p),
                         "folder-publicshare-symbolic")
            widget.add_suffix(menu_button(((_("Share permissions…"), lambda: self.permissions(item)),
                                           (_("Stop sharing…"), lambda: confirm(
                                               self.window, _("Stop sharing %s?") % item["name"],
                                               _("The folder and its files stay on the server."),
                                               lambda: self.act(lambda: shares.remove_share(item["name"]), _("Share removed")),
                                               _("Stop sharing"))))))
            return widget
        if view == "sessions":
            widget = row(f"{item.get('user')} · {item.get('client')}",
                         _("%(files)s open files · connected for %(minutes)s minutes") % {
                             "files": item.get("files"), "minutes": int(item.get("seconds") or 0) // 60},
                         "avatar-default-symbolic")
            widget.add_suffix(icon_button("window-close-symbolic", _("Close session"), lambda: confirm(
                self.window, _("Close the session of %s?") % item.get("user"), _("Unsaved data in open files may be lost."),
                lambda: self.act(lambda: shares.close_session(item["id"]), _("Session closed")), _("Close"))))
            return widget
        widget = row(item.get("path"), f"{item.get('user')} · {item.get('client')}", "text-x-generic-symbolic")
        widget.add_suffix(icon_button("window-close-symbolic", _("Close file"), lambda: confirm(
            self.window, _("Close %s?") % item.get("path"), _("Unsaved data in the file may be lost."),
            lambda: self.act(lambda: shares.close_file(item["id"]), _("File closed")), _("Close"))))
        return widget

    def new_share(self):
        server = self.server
        if server:
            form(self.window, _("New share on %s") % server,
                 [("name", _("Share name"), "", "text"), ("path", _("Folder on the server (for example D:\\Shares\\Office)"), "", "text"),
                  ("description", _("Description"), "", "text")],
                 lambda v: self.act(lambda: self.window.shares(server).new_share(v["name"], v["path"], v["description"]),
                                    _("Share created")), ok=_("Create"),
                 body=_("Share permission: Everyone can read. Give more rights in Share permissions; NTFS permissions still apply."))

    def permissions(self, item):
        shares = self.window.shares(self.server)
        rights = [("Read", _("Read")), ("Change", _("Change")), ("Full", _("Full control"))]

        def render(entry, dialog):
            widget = row(entry["account"], f"{_(entry['control'])} · {dict(rights).get(entry['right'], entry['right'])}",
                         "system-users-symbolic")
            widget.add_suffix(icon_button("user-trash-symbolic", _("Remove"), lambda: dialog.act(
                lambda: shares.revoke(item["name"], entry["account"]), _("Permission removed"))))
            return widget

        def add(dialog):
            form(self.window, _("Share permission on %s") % item["name"],
                 [("who", _("Account (DOMAIN\\name or Everyone)"), "", "text"), ("right", _("Permission"), "Read", rights)],
                 lambda v: dialog.act(lambda: shares.grant(item["name"], v["who"], v["right"]), _("Permission added")),
                 ok=_("Add"))
        ListDialog(self.window, _("Share permissions of %s") % item["name"], lambda: shares.access(item["name"]), render,
                   buttons=((_("Add…"), add),))



class FleetPage(Page):
    title = _("Workstation fleet")
    icon = "computer-symbolic"
    FILTERS = (("all", _("All workstations")), ("omarchy", _("Omarchy")), ("windows", _("Windows")),
               ("problems", _("Needing attention")))

    def __init__(self, window):
        super().__init__(window)
        self.computers, self.reach, self.stats = [], {}, {}
        self.filter_box = Gtk.DropDown(model=Gtk.StringList.new([t for _k, t in self.FILTERS]))
        self.filter_box.connect("notify::selected", lambda *_a: self.render())
        self.search = Gtk.SearchEntry(placeholder_text=_("Find a computer…"), width_chars=22)
        self.search.connect("search-changed", lambda *_a: self.render())
        for widget in (self.filter_box, self.search, Gtk.Box(hexpand=True),
                       icon_button("view-refresh-symbolic", _("Refresh"), self.refresh)):
            self.toolbar.append(widget)
        self.tiles = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=7, min_children_per_line=2,
                                 column_spacing=8, row_spacing=8, homogeneous=True)
        self.insert_child_after(self.tiles, self.toolbar_scroll)

    def tile(self, value, label, style=None, key=None):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_top=10, margin_bottom=10,
                      margin_start=12, margin_end=12)
        number = Gtk.Label(label=str(value), xalign=0)
        number.add_css_class("title-1")
        if style:
            number.add_css_class(style)
        text = Gtk.Label(label=label, xalign=0, wrap=True)
        text.add_css_class("dim-label")
        box.append(number)
        box.append(text)
        frame = Gtk.Frame(child=box)
        frame.add_css_class("card")
        if key:
            click = Gtk.GestureClick()
            click.connect("released", lambda *_a: self.filter_box.set_selected([k for k, _t in self.FILTERS].index(key)))
            frame.add_controller(click)
        return frame

    def refresh(self):
        from . import fleet

        def loaded(computers):
            self.computers, self.reach = computers, {}
            self.stats = fleet.summary(computers)
            self.render()
            self.window.worker.run(lambda: fleet.probe(computers), self.probed, lambda _m: None)
        self.busy(lambda: fleet.inventory(self.window.directory), loaded)

    def probed(self, reach):
        self.reach = reach
        self.render()

    def render(self):
        while (child := self.tiles.get_first_child()) is not None:
            self.tiles.remove(child)
        st = self.stats
        if not st:
            return
        online = sum(1 for r in self.reach.values() if any(r.values()))
        for value, label, style, key in (
                (st["total"], _("workstations"), None, "all"),
                (st["omarchy"], _("Omarchy"), "accent", "omarchy"),
                (st["windows"], _("Windows"), None, "windows"),
                (online if self.reach else "…", _("reachable now"), "success", None),
                (st["inactive"], _("not seen for 30 days"), "warning" if st["inactive"] else None, "problems"),
                (st["laps_missing"], _("without a valid LAPS password"), "warning" if st["laps_missing"] else None, "problems"),
                (st["outdated"], _("Omarchy to update") + (" · " + _("newest %s") % st["newest"].split(" ")[0] if st["newest"] else ""),
                 "warning" if st["outdated"] else None, "problems")):
            self.tiles.append(self.tile(value, label, style, key))
        self.clear()
        what = self.FILTERS[self.filter_box.get_selected()][0]
        text = self.search.get_text().strip().lower()
        shown = 0
        for c in self.computers:
            problem = (c["inactive"] or c["laps"] != "ok" or c.get("outdated")) and not c["disabled"]
            if (what in ("omarchy", "windows") and c["family"] != what) or (what == "problems" and not problem):
                continue
            if text and text not in c["name"].lower() and text not in c["os"].lower():
                continue
            shown += 1
            seen = c["last_logon"].astimezone().strftime("%d/%m/%Y") if c["last_logon"] else _("never")
            subtitle = " · ".join(p for p in (" ".join(p for p in (c["os"] or _("unknown system"), c["version"]) if p),
                                              c["ou"], _("last logon %s") % seen) if p)
            item = row(c["name"], subtitle, "computer-symbolic")
            reach = self.reach.get(c["host"])
            if c["disabled"]:
                item.add_suffix(pill(_("Disabled"), "dim-label"))
            elif reach is not None:
                ports = [k.upper() for k, ok in reach.items() if ok]
                item.add_suffix(pill(" + ".join(ports) if ports else _("Offline"), "success" if ports else "dim-label"))
            if c.get("outdated"):
                item.add_suffix(pill(_("To update"), "warning"))
            if c["inactive"] and not c["disabled"]:
                item.add_suffix(pill(_("Inactive"), "warning"))
            if c["laps"] != "ok" and not c["disabled"]:
                item.add_suffix(pill(_("LAPS %s") % {"expired": _("expired"), "missing": _("missing")}[c["laps"]], "warning"))
            users_page = self.window.pages[0]
            entry = {"dn": c["dn"], "name": c["name"], "kind": "computer"}
            item.add_suffix(menu_button(((_("LAPS password…"), lambda e=entry, u=users_page: u.laps(e)),
                                         (_("Properties"), lambda e=entry, u=users_page: u.properties(e)),
                                         (_("Copy the host name"), lambda h=c["host"] or c["name"]: (
                                             self.get_clipboard().set(h), self.window.toast(_("Copied")))))))
            self.list.append(item)
        if not shown:
            self.placeholder(_("No workstation matches"))


class PowerShellPage(Page):
    title = _("PowerShell")
    icon = "utilities-terminal-symbolic"

    def __init__(self, window):
        super().__init__(window)
        self.remove(self.get_last_child())  # no list on this page
        self.targets = []
        self.target_box = Gtk.DropDown(model=Gtk.StringList(), enable_search=True, tooltip_text=_("Run on"))
        self.target_box.set_expression(Gtk.PropertyExpression.new(Gtk.StringObject, None, "string"))
        from . import powershell
        snippets = menu_button([(label, lambda t=text: self.script.get_buffer().set_text(t))
                                for label, text in powershell.SNIPPETS], icon="view-list-bullet-symbolic",
                               tooltip=_("Ready-made commands"))
        files = menu_button(((_("Open a script (.ps1)…"), self.open_script), (_("Save the script…"), self.save_script),
                             (_("Save the output…"), self.save_output), (_("Clear the output"), self.clear_output)),
                            icon="document-open-symbolic", tooltip=_("Files"))
        self.run_button = Gtk.Button(label=_("Run"), tooltip_text=_("Run on the selected computer (Ctrl+Enter)"))
        self.run_button.add_css_class("suggested-action")
        self.run_button.connect("clicked", lambda *_a: self.run())
        for widget in (Gtk.Label(label=_("Run on")), self.target_box, Gtk.Box(hexpand=True), snippets, files, self.run_button):
            self.toolbar.append(widget)
        self.script = Gtk.TextView(monospace=True, wrap_mode=Gtk.WrapMode.NONE, top_margin=8, bottom_margin=8,
                                   left_margin=8, right_margin=8)
        shortcut = Gtk.ShortcutController()
        shortcut.add_shortcut(Gtk.Shortcut(trigger=Gtk.ShortcutTrigger.parse_string("<Control>Return"),
                                           action=Gtk.CallbackAction.new(lambda *_a: (self.run(), True)[1])))
        self.script.add_controller(shortcut)
        self.output = Gtk.TextView(monospace=True, editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.NONE,
                                   top_margin=8, bottom_margin=8, left_margin=8, right_margin=8)
        buffer = self.output.get_buffer()
        buffer.create_tag("error", foreground="#e01b24")
        buffer.create_tag("prompt", foreground="#1c71d8", weight=700)
        paned = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL, vexpand=True, position=180,
                          start_child=Gtk.Frame(child=Gtk.ScrolledWindow(child=self.script)),
                          end_child=Gtk.Frame(child=Gtk.ScrolledWindow(child=self.output)))
        self.append(paned)
        note = Gtk.Label(wrap=True, xalign=0, label=_(
            "Runs on the chosen Windows computer with your Kerberos ticket (WinRM must be enabled there). Each run is a "
            "new session: variables do not carry over, a multi-line script runs as a whole. What you type is not saved."))
        note.add_css_class("dim-label")
        self.append(note)

    @property
    def target(self):
        index = self.target_box.get_selected()
        return self.targets[index] if 0 <= index < len(self.targets) else None

    def refresh(self):
        if self.targets:
            return
        from . import powershell

        def show(targets):
            self.targets = targets
            self.target_box.set_model(Gtk.StringList.new(targets))
            if not targets:
                self.window.toast(_("No Windows computer found in Active Directory"))
        self.busy(lambda: powershell.computers(self.window.directory), show)

    def write(self, text, tag=None):
        buffer = self.output.get_buffer()
        end = buffer.get_end_iter()
        if tag:
            buffer.insert_with_tags_by_name(end, text, tag)
        else:
            buffer.insert(end, text)
        GLib.idle_add(lambda: (self.output.scroll_to_iter(buffer.get_end_iter(), 0, False, 0, 1), False)[1])

    def run(self):
        target = self.target
        buffer = self.script.get_buffer()
        text = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False)
        if not target:
            return self.window.toast(_("Choose the computer to run on"))
        if not text.strip():
            return self.window.toast(_("Type a command"))
        from . import powershell
        first_line = text.strip().splitlines()[0]
        self.write(f"PS {target}> {first_line}{' …' if len(text.strip().splitlines()) > 1 else ''}\n", "prompt")
        self.run_button.set_sensitive(False)
        log = self.window.operations

        def work():
            return powershell.Console(target).run(text)

        def done(result):
            self.run_button.set_sensitive(True)
            if log:
                log.record("powershell", target, result["ok"], "" if result["ok"] else _("the script reported errors"))
            if result["output"]:
                self.write(result["output"] + "\n")
            if result["errors"]:
                self.write(result["errors"] + "\n", "error")
            self.write("\n")

        def failed(message):
            self.run_button.set_sensitive(True)
            if log:
                log.record("powershell", target, False, message)
            self.write(message + "\n\n", "error")
        self.window.worker.run(work, done, failed)

    def clear_output(self):
        self.output.get_buffer().set_text("")

    def _file(self, title, save, pattern, done, name=""):
        dialog = Gtk.FileDialog(title=title, initial_name=name or None)
        file_filter = Gtk.FileFilter(name=pattern)
        file_filter.add_pattern(pattern)
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(file_filter)
        dialog.set_filters(filters)

        def finished(d, result):
            try:
                file = d.save_finish(result) if save else d.open_finish(result)
            except GLib.Error:
                return
            if file is not None and file.get_path():
                done(file.get_path())
        (dialog.save if save else dialog.open)(self.window, None, finished)

    def open_script(self):
        from . import powershell

        def read(path):
            try:
                with open(path, "rb") as handle:
                    raw = handle.read(powershell.MAX_FILE + 1)
            except OSError as error:
                return self.window.toast(str(error))
            if len(raw) > powershell.MAX_FILE:
                return self.window.toast(_("The script is too long (at most 64 KiB)"))
            for encoding in ("utf-8-sig", "utf-16", "cp1252"):
                try:
                    text = raw.decode(encoding)
                    break
                except UnicodeDecodeError:
                    continue
            self.script.get_buffer().set_text(text)
        self._file(_("Open a script (.ps1)"), False, "*.ps1", read)

    def _save(self, view, title, pattern, name):
        buffer = view.get_buffer()
        text = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False)

        def write(path):
            try:
                with open(path, "w", encoding="utf-8-sig" if path.endswith(".ps1") else "utf-8") as handle:
                    handle.write(text)
            except OSError as error:
                return self.window.toast(str(error))
            self.window.toast(_("Saved"))
        self._file(title, True, pattern, write, name)

    def save_script(self):
        self._save(self.script, _("Save the script"), "*.ps1", "script.ps1")

    def save_output(self):
        self._save(self.output, _("Save the output"), "*.txt", "powershell-output.txt")


class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title=_("Active Directory administration"), default_width=1100, default_height=760)
        self.worker = Worker()
        self.credentials = session.Credentials()
        self.domain = self.directory = None
        self.operations = None
        self._reset()
        self.ready = False
        self.lp = None

        self.toasts = Adw.ToastOverlay()
        self.spinner = Gtk.Spinner()
        self.who = Gtk.Label(wrap=True, max_width_chars=40)
        switch = Gtk.Button(label=_("Sign in as…"))
        switch.connect("clicked", lambda *_a: (account.popdown(), self.sign_in_dialog()))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=12, margin_bottom=12,
                      margin_start=12, margin_end=12)
        box.append(self.who)
        box.append(switch)
        account = Gtk.Popover(child=box)
        self.account_button = Gtk.MenuButton(icon_name="avatar-default-symbolic", popover=account,
                                             tooltip_text=_("Account and domain controller"))

        self.pages = [UsersPage(self), FleetPage(self), DnsPage(self), DhcpPage(self), GpoPage(self), SitesPage(self), TrustsPage(self),
                      AdminCenterPage(self), AdsiPage(self), PkiPage(self), DfsPage(self), SharesPage(self),
                      PowerShellPage(self)]
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.sidebar = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.sidebar.add_css_class("navigation-sidebar")
        for name, page in zip(PAGE_NAMES, self.pages):
            self.stack.add_named(page, name)
            line = Gtk.Box(spacing=12, margin_top=6, margin_bottom=6, margin_start=6)
            line.append(Gtk.Image(icon_name=page.icon))
            line.append(Gtk.Label(label=page.title, xalign=0))
            self.sidebar.append(line)
        self.sidebar.connect("row-selected", lambda _l, r: r is not None and self.select(r.get_index()))
        self.header_title = Adw.WindowTitle(title=_("Active Directory administration"))

        content_header = Adw.HeaderBar()
        content_header.set_title_widget(self.header_title)
        content_header.pack_start(self.spinner)
        content_header.pack_end(self.account_button)
        self.status = Adw.StatusPage(icon_name="system-lock-screen-symbolic", title=_("Active Directory administration"),
                                     description=_("Connecting…"))
        self.main = Gtk.Stack()
        self.main.add_named(self.status, "status")
        self.main.add_named(self.stack, "pages")
        self.toasts.set_child(self.main)
        content = Adw.ToolbarView(content=self.toasts)
        content.add_top_bar(content_header)

        sidebar_header = Adw.HeaderBar(show_end_title_buttons=False)
        sidebar_header.set_title_widget(Adw.WindowTitle(title=_("Tools")))
        sidebar_view = Adw.ToolbarView(content=Gtk.ScrolledWindow(child=self.sidebar, hscrollbar_policy=Gtk.PolicyType.NEVER))
        sidebar_view.add_top_bar(sidebar_header)
        split = Adw.NavigationSplitView(sidebar=Adw.NavigationPage(child=sidebar_view, title=_("Tools")),
                                        content=Adw.NavigationPage(child=content, title=_("Active Directory administration")),
                                        min_sidebar_width=230, max_sidebar_width=280)
        self.split = split
        self.set_content(split)
        self.start()

    def show_page(self, name):
        index = PAGE_NAMES.index(name) if name in PAGE_NAMES else 0
        self.sidebar.select_row(self.sidebar.get_row_at_index(index))

    def select(self, index):
        page = self.pages[index]
        self.stack.set_visible_child(page)
        self.header_title.set_title(page.title)
        self.split.set_show_content(True)
        page.shown()

    def busy(self, on):
        self.spinner.set_spinning(on)

    def toast(self, message):
        self.toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(message), timeout=6))

    def start(self):
        def work():
            principal = session.ticket_principal()
            if principal is None:
                return None
            return self.connect_all(principal)

        def done(result):
            if result is None:
                self.status.set_description(_("No Kerberos ticket: sign in with a domain account."))
                self.sign_in_dialog()
            else:
                self.connected(result)

        self.worker.run(work, done, self.failed)

    def connect_all(self, principal):
        from .directory import Directory
        self.lp = self.lp or session.loadparm()
        domain = session.find_domain(self.lp)
        creds = session.samba_credentials(self.lp)
        directory = Directory.connect(domain, self.lp, creds)
        return principal, domain, directory, creds

    def connected(self, result):
        from .bulk import OperationsLog, attach_log
        principal, self.domain, self.directory, self.creds = result
        self.operations = OperationsLog(principal=principal, dc=self.domain.dc)
        attach_log(self.directory, self.operations)
        self._reset()
        self.ready = True
        self.who.set_text(_("Signed in as %(principal)s\nDomain controller: %(dc)s") % {"principal": principal, "dc": self.domain.dc})
        self.account_button.set_tooltip_text(f"{principal} · {self.domain.dc}")
        self.header_title.set_subtitle(f"{self.domain.dns_name} · {self.domain.dc}")
        self.main.set_visible_child_name("pages")
        for page in self.pages:
            page.loaded = False
        self.stack.get_visible_child().shown()

    def failed(self, message):
        self.status.set_description(message)
        self.main.set_visible_child_name("status")
        self.toast(message)

    def sign_in_dialog(self):
        realm = ""
        try:
            with open(session.SMB_CONF, encoding="utf-8") as stream:
                realm, _wg = session.read_domain(stream.read())
        except (OSError, AdminError):
            pass
        current = (session.ticket_principal() or "").split("@")[0]
        form(self, _("Sign in to %s") % (realm or _("the domain")),
             [("user", _("Administrator account"), current, "text"), ("password", _("Password"), "", "password")],
             lambda v: self.sign_in(v["user"], v["password"], realm), ok=_("Sign in"),
             body=_("The password goes to Kerberos only; it is not saved."))

    def sign_in(self, user, password, realm):
        def work():
            principal = session.principal_for(user, realm)
            self.credentials.sign_in(principal, password)
            return self.connect_all(principal)
        self.status.set_description(_("Signing in…"))
        self.worker.run(work, self.connected, self.failed)

    # Connections and helpers, made in the worker thread
    def _reset(self):
        self._dns = self._dns_settings = self._ous = None
        self._dhcp, self._remote, self._tools = {}, {}, {}

    def _tool(self, name, factory):
        if name not in self._tools:
            self._tools[name] = factory()
        return self._tools[name]

    def adsi(self):
        from .adsi import Adsi
        from .bulk import attach_log
        return self._tool("adsi", lambda: attach_log(Adsi(self.directory), self.operations))

    def admincenter(self):
        from .admincenter import AdminCenter
        return self._tool("admincenter", lambda: AdminCenter(self.directory))

    def sites(self):
        from .sites import Sites
        return self._tool("sites", lambda: Sites(self.directory))

    def trusts(self):
        from .trusts import Trusts
        return self._tool("trusts", lambda: Trusts(self.directory))

    def gpo_admin(self):
        from .gpo import GpoAdmin
        return self._tool("gpo", lambda: GpoAdmin(self.directory, self.domain.dc))

    def dns_settings(self):
        from .dns import DnsServerSettings
        return self._tool("dns_settings", lambda: DnsServerSettings(self.domain.dc))

    def ca(self, host, name):
        from .winservers import CertificateAuthority
        return self._remote.setdefault(("ca", host, name), CertificateAuthority(host, name))

    def dfs(self, root):
        from .winservers import Dfs
        return self._remote.setdefault(("dfs", root), Dfs(self.domain.dc, root))

    def shares(self, server):
        from .winservers import Shares
        return self._remote.setdefault(("shares", server), Shares(server))

    def dns(self):
        from .dns import Dns
        if self._dns is None:
            self._dns = Dns.connect(self.domain.dc, self.lp, self.creds)
        return self._dns

    def dhcp(self, server):
        from .dhcp import Dhcp
        if server not in self._dhcp:
            self._dhcp[server] = Dhcp(server)
        return self._dhcp[server]

    def dhcp_servers(self):
        from . import dhcp
        return dhcp.discover(self.directory)

    def directory_ous(self):
        if self._ous is None:
            found = self.directory._search(self.directory.base, "sub", "(objectClass=organizationalUnit)", ["name"])
            self._ous = sorted(({"dn": str(m.dn)} for m in found), key=lambda o: o["dn"].lower())
        return self._ous


class Application(Adw.Application):
    def __init__(self):
        super().__init__(application_id="org.omarchy.Enterprise.ADAdmin")

    page = "users"

    def do_activate(self):
        window = self.get_active_window() or Window(self)
        window.show_page(self.page)
        window.present()


def main(argv=None):
    """argv: [program] [--page users|fleet|dns|dhcp|gpo|sites|trusts|admincenter|adsi|pki|dfs|shares|powershell]"""
    argv = list(argv if argv is not None else sys.argv)
    app = Application()
    if "--page" in argv:
        index = argv.index("--page")
        if index + 1 < len(argv) and argv[index + 1] in PAGE_NAMES:
            app.page = argv[index + 1]
        del argv[index:index + 2]
    return app.run(argv[:1])


if __name__ == "__main__":
    sys.exit(main())
