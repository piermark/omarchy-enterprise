# SPDX-License-Identifier: MIT
"""Remote Desktop review settings in the existing GTK Control Center."""

from gi.repository import Adw, Gtk

from .. import hypr_rdp, rdp_multiuser, remote_desktop
from .localization import _
from .model import state
from .widgets import button, entry, group, label


def panel(center, current):
    current = current or {}
    enterprise = current.get("enterprise", current.get("workstation", {}))
    multiuser = rdp_multiuser.DEFAULTS | current.get("multiuser", {})
    graphics = current.get("hypr_rdp", {})
    tls = enterprise.get("tls") or {}
    panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)

    def section(title):
        rows = Adw.PreferencesGroup(title=title)
        panel.append(rows)
        return rows

    def choice(rows, title, labels, selected):
        keys = tuple(labels)
        row = Adw.ComboRow(title=title, model=Gtk.StringList.new(list(labels.values())),
                           selected=keys.index(selected) if selected in keys else 0)
        rows.add(row)
        return lambda: keys[row.get_selected()]

    def text(rows, title, value=None):
        row = entry(rows, title, "" if value is None else str(value))
        return lambda: row.get_text().strip()

    def items(value):
        return [item.strip() for item in value.split(",") if item.strip()]

    rows = section(_("Remote Desktop settings"))
    enable = choice(rows, _("RDP enablement requested"), {False: _("No"), True: _("Yes")},
                    enterprise.get("enable_requested", False))
    mode = choice(rows, _("Desktop mode"), {"workstation": _("Workstation Mode"), "multiuser": _("Multiuser Mode")},
                  enterprise.get("desktop_mode"))
    auth = choice(rows, _("Authentication policy"),
                  {"standalone": _("Standalone NTLMv2 (laboratory)"),
                   "active-directory": _("AD Kerberos")}, enterprise.get("authentication"))
    groups = text(rows, _("Allowed AD groups (comma-separated)"),
                  ", ".join(enterprise.get("allowed_groups") or
                            ([current["authorization_group"]] if current.get("authorization_group") else [])))
    listen = text(rows, _("Listening address"), current.get("listen", "127.0.0.1"))
    port = text(rows, _("Listening port"), current.get("port", 3389))
    sources = text(rows, _("Allowed source CIDRs (comma-separated)"), ", ".join(current.get("sources", [])))

    rows = section(_("Display profiles"))
    profiles = {"hd": _("HD"), "balanced": _("Balanced"), "performance": _("Performance"), "qhd": _("QHD"),
                "ultrawide": _("Ultrawide"), "4k": _("4K"), "4k-performance": _("4K Performance"),
                "low-bandwidth": _("Low bandwidth"), "high-motion": _("High motion")}
    profile_name = graphics.get("profile", "balanced")
    profile = choice(rows, _("Performance profile"), profiles, profile_name)
    display = choice(rows, _("Resolution"), {"automatic": _("Client-selected"), "fixed": _("Fixed resolution")},
                     "automatic" if graphics.get("dynamic_resolution") else "fixed")
    resolution = text(rows, _("Fixed resolution (WxH, blank uses profile)"),
                      None if graphics.get("resolution") == hypr_rdp.TARGETS[profile_name][0]
                      else graphics.get("resolution"))
    maximum = text(rows, _("Maximum resolution (WxH)"), graphics.get("maximum_resolution", "3840x2160"))
    scale = text(rows, _("HiDPI scale"), graphics.get("scale", 1.0))
    fps = text(rows, _("Maximum FPS (blank uses profile)"), graphics.get("fps"))
    bitrate = text(rows, _("Bitrate in bits per second (blank uses profile)"), graphics.get("bitrate"))
    quality = text(rows, _("H.264 quality (0–51)"), graphics.get("quality", 23))
    encoder = choice(rows, _("H.264 encoder policy"), {"auto": _("Automatic"), "vaapi": "VA-API",
                     "software": "OpenH264"}, graphics.get("h264_backend"))
    codec = choice(rows, _("Graphics codec"), {"avc420": "AVC420", "avc444": _("AVC444 (experimental)")},
                   graphics.get("codec"))

    rows = section(_("Session limits"))
    capacity = choice(rows, _("Multiuser capacity"), {count: str(count) for count in rdp_multiuser.CAPACITIES},
                      current.get("max_connections"))
    memory_budget = text(rows, _("Memory budget (MiB)"), multiuser["memory_budget_mib"])
    memory_session = text(rows, _("Memory per session (MiB)"), multiuser["memory_per_session_mib"])
    cpu_budget = text(rows, _("CPU budget (%)"), multiuser["cpu_budget_percent"])
    cpu_session = text(rows, _("CPU per session (%)"), multiuser["cpu_per_session_percent"])
    idle = text(rows, _("Idle timeout (seconds)"), current.get("idle_timeout", 900))
    retain = text(rows, _("Disconnected timeout (seconds)"), multiuser["disconnected_timeout"]
                  if enterprise.get("desktop_mode") == "multiuser" else enterprise.get("disconnected_timeout", 900))
    disconnect = choice(rows, _("Workstation disconnect policy"), {"retain": _("Allow same-owner reconnect"),
                        "local-resume": _("Require authenticated local resume")}, enterprise.get("disconnect_policy"))

    rows = section(_("Redirection policy"))
    off = _("Off")
    clipboard = choice(rows, _("Clipboard text and images"), {"off": off, "bidirectional": _("Bidirectional")},
                       graphics.get("clipboard"))
    audio = choice(rows, _("Audio playback policy"), {"off": off, "redirect": _("Redirect to client"),
                                                      "mirror": _("Mirror local and client")},
                   graphics.get("audio_mode"))
    files = choice(rows, _("Clipboard file transfer policy"), {"off": off, "to-client": _("To client"),
                   "to-server": _("To server"), "both": _("Bidirectional")}, graphics.get("file_transfer_mode"))
    panel.append(group(tuple((name, state("UNAVAILABLE")) for name in
                             (_("Drive redirection policy"), _("Printer redirection"),
                              _("Microphone redirection"), _("Smart-card redirection")))))

    rows = section(_("Certificates"))
    cert = choice(rows, _("TLS certificate policy"), {"automatic": _("Automatic"),
                  "enterprise-pki": _("Enterprise PKI")}, tls.get("mode"))
    fqdn = text(rows, _("Certificate DNS name"), tls.get("fqdn"))
    ips = text(rows, _("Certificate IP SANs (comma-separated)"), ", ".join(tls.get("ip_sans", [])))
    renew = text(rows, _("Renewal window (days)"), tls.get("renew_days", 30))
    error = label("", "error")

    def build():
        settings = graphics | {"profile": profile(), "maximum_resolution": maximum(),
                               "dynamic_resolution": display() == "automatic", "scale": float(scale()),
                               "fps": int(fps()) if fps() else None, "bitrate": int(bitrate()) if bitrate() else None,
                               "quality": int(quality()), "h264_backend": encoder(), "codec": codec(),
                               "audio_mode": audio(), "clipboard": clipboard(), "file_transfer_mode": files()}
        settings.pop("resolution", None)
        if settings["dynamic_resolution"] or resolution():
            settings["resolution"] = None if settings["dynamic_resolution"] else resolution()
        tls_settings = None
        if fqdn() or ips():
            tls_settings = {"mode": cert(), "fqdn": fqdn(), "ip_sans": items(ips()), "renew_days": int(renew())}
            if fqdn() == tls.get("fqdn") and tls.get("hostname"):
                tls_settings["hostname"] = tls["hostname"]
        settings_document = {"version": 2, "mode": "strict" if enable() else "off", "backend": "hypr-rdp",
                             "listen": listen(), "port": int(port()), "sources": items(sources()),
                             "idle_timeout": int(idle()), "hypr_rdp": settings,
                             "enterprise": {"desktop_mode": mode(), "authentication": auth(),
                                            "enable_requested": enable(), "allowed_groups": items(groups()),
                                            "tls": tls_settings, "disconnected_timeout": int(retain()),
                                            "disconnect_policy": disconnect() if mode() == "workstation" else "retain"}}
        if mode() == "multiuser":
            settings_document["max_connections"] = capacity()
            settings_document["multiuser"] = {"memory_budget_mib": int(memory_budget()),
                                              "memory_per_session_mib": int(memory_session()),
                                              "cpu_budget_percent": int(cpu_budget()),
                                              "cpu_per_session_percent": int(cpu_session()),
                                              "disconnected_timeout": int(retain())}
        return remote_desktop.validate(settings_document)

    def save():
        try:
            document = build()
        except (ValueError, OverflowError):
            error.set_text(_("Check resolution, scaling, limits, addresses and channel settings."))
            return
        center.work(lambda token: center.backend.save_remote(token, document), center.show_view, cancellable=False,
                    invalid=_("Remote Desktop settings could not be saved."))

    panel.append(label(_("These settings save a review policy for display, redirection and certificates. Use the Remote Desktop service section above to change the live service.")))
    panel.append(error)
    panel.append(button(_("Save review settings"), save, suggested=True))
    return panel
