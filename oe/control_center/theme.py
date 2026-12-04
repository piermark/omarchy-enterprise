# SPDX-License-Identifier: MIT
"""Use Libadwaita defaults and the session's appearance preference, plus the Control Center accents."""
from pathlib import Path

from gi.repository import Adw, Gdk, Gtk

ASSETS = Path(__file__).resolve().parents[1] / "assets"
APP_ICON = "omarchy-enterprise"

CSS = """
.oe-status { border-radius: 999px; padding: 3px 10px; font-weight: 600; font-size: 0.92em; }
.oe-status-ok { background-color: alpha(@success_color, 0.14); color: @success_color; }
.oe-status-warning { background-color: alpha(@warning_color, 0.16); color: @warning_color; }
.oe-status-error { background-color: alpha(@error_color, 0.14); color: @error_color; }
.oe-status-neutral { background-color: alpha(currentColor, 0.08); }
.oe-brand { font-weight: 800; font-size: 1.05em; }
.oe-page-icon { background-color: alpha(@accent_bg_color, 0.14); color: @accent_color; border-radius: 14px;
                padding: 10px; }
.oe-hero { background-image: linear-gradient(135deg, alpha(@accent_bg_color, 0.16), alpha(@accent_bg_color, 0.04));
           border-radius: 18px; padding: 18px 22px; }
.oe-hero-title { font-weight: 800; font-size: 1.45em; }
.oe-chip { border-radius: 999px; padding: 4px 12px; font-weight: 700; }
.oe-brand-sub { font-size: 0.8em; opacity: 0.65; }
"""


def follow_session():
    Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.DEFAULT)
    display = Gdk.Display.get_default()
    if display is None:
        return
    provider = Gtk.CssProvider()
    provider.load_from_string(CSS)
    Gtk.StyleContext.add_provider_for_display(display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    # Installed icon: /usr/share/icons/hicolor; from a source tree: oe/assets.
    Gtk.IconTheme.get_for_display(display).add_search_path(str(ASSETS))
    Gtk.Window.set_default_icon_name(APP_ICON)
