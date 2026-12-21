# SPDX-License-Identifier: MIT
"""Control Center: "Configure this PC", a step-by-step wizard over oe.workstation_setup.

Steps: profile (import a file exported from a reference workstation, or start empty), domain,
administrators, login screen, Remote Desktop, SSH, proxy, summary. The summary applies everything
with one administrator authorization (`services-apply workstation apply` through pkexec). The
password of the joining account goes to that command on standard input only: it is not kept in the
draft, in the page after use, or anywhere on disk.
"""
from __future__ import annotations

import os
import socket
from pathlib import Path

from gi.repository import Adw, Gio, GLib, Gtk

from .. import enterprise_services as es
from .. import workstation_setup as ws
from .localization import _
from .services_page import (RDP_OFF_WARNING, _items, _section, _switch, _text, choose_rdp_package, drafts_dir,
                            incoming_rdp_installed, run_admin)
from .widgets import button, dialog, label, scrolled_text

STEPS = ("profile", "domain", "admins", "login", "rdp", "ssh", "proxy", "summary")


def _local_state():
    """(realm, keytab present) from files readable without privileges."""
    try:
        text = Path(ws.SMB_CONF).read_text(encoding="utf-8")
    except OSError:
        text = ""
    realm = ws.ini_sections(text).get("global", {}).get("realm", "").lower()
    return realm, os.path.exists(ws.KEYTAB)


class Wizard:
    def __init__(self, center):
        self.center = center
        self.profile = ws.default_profile()
        self.step = 0
        self.rdp_installed = incoming_rdp_installed()
        self.remove_rdp = False
        self.rdp_package = None
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        self.error = label("", "error")
        self.navigation = Gtk.Box(spacing=8)
        self.box.append(self.content)
        self.box.append(self.error)
        self.box.append(self.navigation)
        self.read = lambda: None
        realm, keytab = _local_state()
        self.member_of = realm if keytab else ""
        if self.member_of:
            self.profile["domain"]["name"] = realm
        self.show()

    # ------------------------------------------------------------ navigation

    def show(self):
        for parent in (self.content, self.navigation):
            while (child := parent.get_first_child()) is not None:
                parent.remove(child)
        self.error.set_text("")
        name = STEPS[self.step]
        self.content.append(label(_("Step {current} of {total}").format(current=self.step + 1, total=len(STEPS)),
                                  "dim-label"))
        if self.step:
            self.navigation.append(button(_("Back"), self.back))
        getattr(self, f"step_{name}")()
        if name != "summary":
            self.navigation.append(button(_("Next"), self.next, suggested=True))

    def next(self):
        try:
            self.read()
            if STEPS[self.step] == "domain":
                ws.validate(self.profile)
        except (ws.Invalid, ValueError) as error:
            self.error.set_text(_("Check: ") + str(error))
            return
        self.step += 1
        self.show()

    def back(self):
        try:
            self.read()
        except (ws.Invalid, ValueError):
            pass
        self.step -= 1
        self.show()

    # ------------------------------------------------------------ steps

    def step_profile(self):
        rows = _section(self.content, _("Configure this PC"),
                        _("Joins this PC to the Active Directory domain and applies the settings of your reference "
                          "workstation: administrators, login screen, Remote Desktop, SSH and proxy. Start from a "
                          "file exported on the reference workstation, or fill in the steps."))
        if self.member_of:
            rows.add(Adw.ActionRow(title=_("This PC"), subtitle=_("Already configured for {domain}: the join is "
                                                                  "skipped if its trust verifies.").format(
                domain=self.member_of)))
        else:
            rows.add(Adw.ActionRow(title=_("This PC"), subtitle=_("Not in a domain")))
        actions = Gtk.Box(spacing=8)
        actions.append(button(_("Import a workstation profile…"), self.import_profile, suggested=True))
        actions.append(button(_("Export this workstation's profile…"), self.export_profile))
        self.content.append(actions)
        self.read = lambda: None

    def step_domain(self):
        domain = self.profile["domain"]
        rows = _section(self.content, _("Domain"),
                        _("The domain controllers are found in DNS; list them only to prefer some of them."))
        name = _text(rows, _("Domain (e.g. example.com)"), domain["name"])
        workgroup = _text(rows, _("NetBIOS domain name (e.g. EXAMPLE)"), domain["workgroup"])
        ou = _text(rows, _("Organizational unit for the computer (e.g. Workstations/Omarchy, optional)"), domain["ou"])
        controllers = _text(rows, _("Preferred domain controllers (comma-separated, optional)"),
                            ", ".join(domain["controllers"]))
        computer = _text(rows, _("Computer name"), getattr(self, "computer", "") or
                         socket.gethostname().split(".")[0].upper())

        def read():
            domain.update(name=name.get_text().strip().lower(), workgroup=workgroup.get_text().strip().upper(),
                          ou=ou.get_text().strip(), controllers=[c.lower() for c in _items(controllers.get_text())])
            self.computer = computer.get_text().strip().upper()
            if not ws.COMPUTER.fullmatch(self.computer):
                raise ws.Invalid(_("Computer name"))
        self.read = read

    def step_admins(self):
        access = self.profile["access"]
        rows = _section(self.content, _("Administrators of this PC"),
                        _("Members of these AD groups use sudo and administrator prompts with their own password. "
                          "Who may sign in is decided by Group Policy in the domain (\"Allow log on locally\")."))
        groups = _text(rows, _("AD groups (comma-separated, e.g. domain admins)"), ", ".join(access["admin_groups"]))
        cache = _switch(rows, _("Allow sign-in without the domain (cached credentials)"), access["cache_credentials"],
                        _("Laptops away from the office; off on the reference workstation by default."))

        def read():
            access.update(admin_groups=_items(groups.get_text()), cache_credentials=cache.get_active())
        self.read = read

    def step_login(self):
        rows = _section(self.content, _("Login screen"),
                        _("The Enterprise login screen signs in domain and local accounts, with Omarchy's look. "
                          "It takes effect at the next restart."))
        enabled = _switch(rows, _("Use the Enterprise login screen"), self.profile["login_screen"]["enabled"])
        self.read = lambda: self.profile["login_screen"].update(enabled=enabled.get_active())

    def step_rdp(self):
        rdp = self.profile["rdp"]
        existing = self._rdp_settings()
        rows = _section(self.content, _("Remote Desktop"),
                        _("Windows Remote Desktop (mstsc) to this PC with domain accounts."))
        enabled = _switch(rows, _("Incoming Remote Desktop (RDP)"),
                          (rdp["enabled"] or self.rdp_installed) and not self.remove_rdp,
                          _("When off, this PC accepts no Remote Desktop connections. The Windows apps of the VM work without it."))
        warning = label(RDP_OFF_WARNING, "error")
        self.content.append(warning)
        if not self.rdp_installed:
            package = Adw.ActionRow(title=_("Package omarchy-enterprise-rdp (.pkg.tar.zst)"), use_markup=False)
            in_repository = _("From the configured repositories, or choose the file of the release")

            def show_package():
                package.set_subtitle(os.path.basename(self.rdp_package) if self.rdp_package else in_repository)

            def chosen(path):
                self.rdp_package = path or self.rdp_package
                show_package()
            show_package()
            package.add_suffix(button(_("Choose…"), lambda: choose_rdp_package(self.center, chosen)))
            rows.add(package)

        if existing:
            rows.add(Adw.ActionRow(title=_("Settings"), subtitle=_("This PC already has Remote Desktop settings: they are kept. "
                                                                   "Change them on the Remote Desktop page.")))
        else:
            groups = _text(rows, _("Allowed AD groups (comma-separated, e.g. domain users@example.com)"),
                           ", ".join(rdp["allowed_groups"]))
            multi = _switch(rows, _("A separate desktop for each user (multisession)"),
                            rdp["session_mode"] == "multisession")
            by_ip = _switch(rows, _("Allow connections by IP address"), rdp["allow_ip_logon"])

        def show_warning(*_args):
            warning.set_visible(self.rdp_installed and not enabled.get_active())
        enabled.connect("notify::active", show_warning)
        show_warning()

        def read():
            active = enabled.get_active()
            self.remove_rdp = self.rdp_installed and not active
            if existing:
                rdp.update(existing, enabled=active)
            else:
                rdp.update(enabled=active, allowed_groups=_items(groups.get_text()),
                           session_mode="multisession" if multi.get_active() else "workstation",
                           allow_ip_logon=by_ip.get_active())
        self.read = read

    @staticmethod
    def _rdp_settings():
        """The settings already on this PC, which the wizard never changes."""
        try:
            return es.rdp_parse(Path(es.RDP_CONFIG).read_text(encoding="utf-8"))
        except (OSError, ValueError, es.Invalid):
            return None

    def step_ssh(self):
        ssh = self.profile["ssh"]
        rows = _section(self.content, _("SSH for domain accounts"),
                        _("Local accounts keep SSH. Domain accounts only from these groups."))
        enabled = _switch(rows, _("Turn on SSH for domain accounts"), ssh["enabled"])
        groups = _text(rows, _("AD groups (comma-separated)"), ", ".join(ssh["groups"]))
        kerberos = _switch(rows, _("Accept Kerberos tickets"), ssh["kerberos"])

        def read():
            ssh.update(enabled=enabled.get_active(), groups=_items(groups.get_text()), kerberos=kerberos.get_active())
        self.read = read

    def step_proxy(self):
        px = self.profile["proxy"]
        rows = _section(self.content, _("Proxy server"), _("Optional. Keep the domain and internal networks in the "
                                                           "exceptions."))
        enabled = _switch(rows, _("Use a proxy server"), px["enabled"])
        host = _text(rows, _("Proxy host (e.g. proxy.example.com)"), px["host"])
        port = _text(rows, _("Port"), str(px["port"]))
        exceptions = _text(rows, _("Exceptions (comma-separated: .example.com, 10.0.0.0/8)"),
                           ", ".join(px["exceptions"]))

        def read():
            px.update(enabled=enabled.get_active(), host=host.get_text().strip(),
                      port=int(port.get_text().strip() or 3128), exceptions=_items(exceptions.get_text()))
        self.read = read

    def step_summary(self):
        try:
            profile = ws.validate(self.profile)
        except ws.Invalid as error:
            self.content.append(label(_("Check: ") + str(error), "error"))
            self.read = lambda: None
            return
        on, off = _("on"), _("off")
        rows = _section(self.content, _("Summary"))
        domain = profile["domain"]
        summary = (
            (_("Domain"), f"{domain['name']} ({domain['workgroup']})" + (f", OU {domain['ou']}" if domain["ou"] else "")),
            (_("Computer name"), getattr(self, "computer", "")),
            (_("Administrators"), ", ".join(profile["access"]["admin_groups"])),
            (_("Login screen"), on if profile["login_screen"]["enabled"] else off),
            (_("Incoming Remote Desktop (RDP)"), (on + ": " + ", ".join(profile["rdp"]["allowed_groups"]))
             if profile["rdp"]["enabled"] else off + (". " + RDP_OFF_WARNING if self.remove_rdp else "")),
            (_("SSH for domain accounts"), (on + ": " + ", ".join(profile["ssh"]["groups"])) if profile["ssh"]["enabled"] else off),
            (_("Proxy server"), f"{profile['proxy']['host']}:{profile['proxy']['port']}" if profile["proxy"]["enabled"] else off),
        )
        for title, value in summary:
            rows.add(Adw.ActionRow(title=title, subtitle=value or "—"))
        join_rows = _section(self.content, _("Join the domain"),
                             _("An account allowed to join computers. The password is used once for a Kerberos "
                               "ticket and is not saved. Leave it empty if this PC is already in the domain."))
        account = _text(join_rows, _("Account (e.g. admin.user)"))
        password = Adw.PasswordEntryRow(title=_("Password"))
        join_rows.add(password)
        self.read = lambda: None

        def apply():
            path = drafts_dir() / "workstation-profile.toml"
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            path.write_text(ws.render(profile), encoding="utf-8")
            os.chmod(path, 0o600)
            args = ["workstation", "apply", "--profile", str(path), "--computer", getattr(self, "computer", "")]
            name = account.get_text().strip()
            secret = password.get_text()
            password.set_text("")
            if name:
                args += ["--account", name]
            if self.remove_rdp:
                args.append("--remove-rdp")
            elif profile["rdp"]["enabled"] and self.rdp_package:
                args += ["--rdp-package", self.rdp_package]

            def operation(_token):
                return run_admin(args, stdin_text=(secret + "\n") if name else None, timeout=1800)

            def done(value):
                ok, output = value
                dialog(self.center.window, _("This PC is configured") if ok else _("Not completed"),
                       _("Restart the PC to use the login screen.") if ok else
                       _("Read the report: files changed before the failure keep a backup."),
                       child=scrolled_text(output or _("No output.")))
                self.center.refresh()
            self.center.work(operation, done, cancellable=False)

        self.navigation.append(button(_("Configure this PC"), lambda: dialog(
            self.center.window, _("Configure this PC?"),
            _("Domain files, administrators and the chosen services are written (each with a backup). "
              "Administrator authorization is required."), _("Configure"), apply), suggested=True))

    # ------------------------------------------------------------ files

    def import_profile(self):
        chooser = Gtk.FileDialog(title=_("Import a workstation profile"))
        filters = Gio.ListStore.new(Gtk.FileFilter)
        toml = Gtk.FileFilter(name=_("Workstation profile (*.toml)"))
        toml.add_pattern("*.toml")
        filters.append(toml)
        chooser.set_filters(filters)

        def chosen(dialog_, result):
            try:
                file = dialog_.open_finish(result)
            except GLib.Error:
                return
            try:
                text = Path(file.get_path()).read_text(encoding="utf-8")
                self.profile = ws.parse(text)
            except (OSError, UnicodeDecodeError, ws.Invalid) as error:
                self.error.set_text(_("Not a valid workstation profile: ") + str(error))
                return
            self.step = 1
            self.show()
        chooser.open(self.center.window, None, chosen)

    def export_profile(self):
        def operation(_token):
            return run_admin(["workstation", "export"])

        def done(value):
            ok, output = value
            if not ok:
                dialog(self.center.window, _("Not exported"), _("This PC must be in a domain."),
                       child=scrolled_text(output))
                self.center.refresh()
                return
            target = Path.home() / "omarchy-enterprise-workstation.toml"
            target.write_text(output.strip() + "\n", encoding="utf-8")
            dialog(self.center.window, _("Profile exported"),
                   _("Saved in {path}. Copy it to the new PC and import it in Configure this PC.").format(path=target),
                   child=scrolled_text(output))
            self.center.refresh()
        self.center.work(operation, done, cancellable=False)


def page(center):
    return Wizard(center).box
