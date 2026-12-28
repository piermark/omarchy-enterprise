# SPDX-License-Identifier: MIT
"""Window classes of Windows apps on the one shared RemoteApp connection, and the list of the VM's programs.

FreeRDP names every RemoteApp window RAIL:<window id> (no fixed class since 1.3.0, so that Hyprland keeps the
Windows window id as the window's initial class for the launcher): the dock and window rules could not tell Word
from Excel. The starter in the VM writes which program owns each window title (owners.txt in the
private queue); while the connection runs, this watcher sets the X11 WM_CLASS of each app window to
oe-winapp-<app id> (Hyprland follows the change), or oe-winapp-<program> for programs not in the menu, or
oe-winapp until its program is known. A RAIL: window is renamed only once it is shown (mapped), after Hyprland took
its initial class.

It also keeps the list of programs found in the VM (apps.json, written by the starter once per connection) in
~/.cache/omarchy-enterprise/winapps-found.json for the Control Center, and gives menu entries their icon.
Started by omarchy-enterprise-windows (`omarchy-enterprise winapp window-watch RUN_DIR OWNER_PID`); it ends with
the connection."""
from __future__ import annotations

import ctypes
import ctypes.util
import json
import os
import re
import time
from pathlib import Path, PureWindowsPath

PREFIX = "oe-winapp"
RAIL = re.compile(r"^RAIL:[0-9A-Fa-f]+$")


def classify(x, owners, programs):
    """Sets the class of each RemoteApp window (see the module text)."""
    for window in x.windows():
        current = x.window_class(window)
        if not current:
            continue
        if RAIL.match(current):
            if not x.viewable(window):
                continue
        elif not current.startswith(PREFIX):
            continue
        wanted = class_for(x.title(window) or "", owners, programs) if owners else None
        if not wanted and RAIL.match(current):
            wanted = PREFIX
        if wanted and wanted != current:
            x.set_class(window, wanted)


def class_for(title, owners, programs):
    """The window class for a window title: owners = {title: program path}, programs = {program lower: app id}."""
    program = owners.get(title)
    if not program and len(title) >= 100:
        # Long titles (Edge: page, profile and browser) reach Omarchy cut by RemoteApp: the one Windows title that
        # starts with the cut title is the same window
        matches = [p for t, p in owners.items() if t.startswith(title)]
        program = matches[0] if len(matches) == 1 else None
    if not program:
        return None
    app_id = programs.get(program.lower())
    if app_id:
        return f"{PREFIX}-{app_id}"
    stem = re.sub(r"[^a-z0-9]+", "-", PureWindowsPath(program).stem.lower()).strip("-")[:30]
    return f"{PREFIX}-{stem}" if stem else None


def read_owners(path):
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")[:200_000]
    except OSError:
        return {}
    owners = {}
    for line in text.splitlines():
        title, _, program = line.partition("\t")
        if title and program:
            owners[title] = program.strip()
    return owners


def cache_path():
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "omarchy-enterprise" / "winapps-found.json"


def save_found(found, *, path=None, now=None):
    """Keeps the list of programs found in the VM (icons as base64 PNG) for the Control Center."""
    import base64
    path = path or cache_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    data = {"updated": int(now or time.time()),
            "apps": [{"name": a["name"], "program": a["program"],
                      "icon": base64.b64encode(a["icon"]).decode() if a.get("icon") else ""} for a in found]}
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.chmod(temporary, 0o600)
    temporary.replace(path)


def load_found(path=None):
    """(updated, [{"name", "program", "icon"}]) of the last list found in the VM, or (None, [])."""
    from . import windows_apps
    try:
        data = json.loads((path or cache_path()).read_text(encoding="utf-8"))
        apps = windows_apps.parse_found(data.get("apps", []))
        return int(data.get("updated")), apps
    except (OSError, ValueError, TypeError, AttributeError):
        return None, []


def refresh_icons(found):
    """Menu entries of VM apps without an icon get the one found in the VM."""
    from . import windows_apps
    icons = {a["program"].lower(): a["icon"] for a in found if a.get("icon")}
    for app in windows_apps.load():
        icon = icons.get(app["program"].lower())
        path = windows_apps.icon_path(app["id"])
        if icon and app.get("kind") == "vm" and not path.is_file():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(icon)
            windows_apps.write_desktop(app)


# ---------------------------------------------------------------- X11 (libX11 through ctypes, no extra package)

class _WindowAttributes(ctypes.Structure):
    _fields_ = [("x", ctypes.c_int), ("y", ctypes.c_int), ("width", ctypes.c_int), ("height", ctypes.c_int),
                ("border_width", ctypes.c_int), ("depth", ctypes.c_int), ("visual", ctypes.c_void_p),
                ("root", ctypes.c_ulong), ("class_", ctypes.c_int), ("bit_gravity", ctypes.c_int),
                ("win_gravity", ctypes.c_int), ("backing_store", ctypes.c_int), ("backing_planes", ctypes.c_ulong),
                ("backing_pixel", ctypes.c_ulong), ("save_under", ctypes.c_int), ("colormap", ctypes.c_ulong),
                ("map_installed", ctypes.c_int), ("map_state", ctypes.c_int), ("all_event_masks", ctypes.c_long),
                ("your_event_mask", ctypes.c_long), ("do_not_propagate_mask", ctypes.c_long),
                ("override_redirect", ctypes.c_int), ("screen", ctypes.c_void_p)]


class X11:
    WM_CLASS, STRING = 67, 31

    def __init__(self):
        name = ctypes.util.find_library("X11")
        if not name:
            raise OSError("libX11 not found")
        x = self.lib = ctypes.cdll.LoadLibrary(name)
        x.XOpenDisplay.restype = ctypes.c_void_p
        x.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        x.XDefaultRootWindow.restype = ctypes.c_ulong
        x.XQueryTree.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong),
                                 ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.POINTER(ctypes.c_ulong)),
                                 ctypes.POINTER(ctypes.c_uint)]
        x.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        x.XInternAtom.restype = ctypes.c_ulong
        x.XGetWindowProperty.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_long, ctypes.c_long,
                                         ctypes.c_int, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong),
                                         ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_ulong),
                                         ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_void_p)]
        x.XChangeProperty.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_int,
                                      ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
        x.XGetWindowAttributes.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p]
        x.XFree.argtypes = [ctypes.c_void_p]
        x.XFlush.argtypes = [ctypes.c_void_p]
        x.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
        # A window can close between listing and reading it: ignore X errors (the default handler exits).
        self._handler = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)(lambda d, e: 0)
        x.XSetErrorHandler(self._handler)
        self.display = x.XOpenDisplay(None)
        if not self.display:
            raise OSError("no X display (XWayland)")
        self.root = x.XDefaultRootWindow(self.display)
        self.utf8 = x.XInternAtom(self.display, b"UTF8_STRING", 0)
        self.net_name = x.XInternAtom(self.display, b"_NET_WM_NAME", 0)

    def windows(self):
        root, parent, count = ctypes.c_ulong(), ctypes.c_ulong(), ctypes.c_uint()
        children = ctypes.POINTER(ctypes.c_ulong)()
        if not self.lib.XQueryTree(self.display, self.root, ctypes.byref(root), ctypes.byref(parent),
                                   ctypes.byref(children), ctypes.byref(count)):
            return []
        out = [children[i] for i in range(count.value)]
        if children:
            self.lib.XFree(children)
        return out

    def _property(self, window, atom, kind):
        actual, fmt, items, after = ctypes.c_ulong(), ctypes.c_int(), ctypes.c_ulong(), ctypes.c_ulong()
        data = ctypes.c_void_p()
        status = self.lib.XGetWindowProperty(self.display, window, atom, 0, 4096, 0, kind, ctypes.byref(actual),
                                             ctypes.byref(fmt), ctypes.byref(items), ctypes.byref(after),
                                             ctypes.byref(data))
        if status != 0 or not data.value:
            return None
        try:
            return ctypes.string_at(data.value, items.value) if fmt.value == 8 else None
        finally:
            self.lib.XFree(data)

    def window_class(self, window):
        raw = self._property(window, self.WM_CLASS, self.STRING)
        if not raw:
            return None
        parts = raw.split(b"\0")
        return parts[1].decode("latin-1") if len(parts) > 1 else None

    def title(self, window):
        raw = self._property(window, self.net_name, self.utf8) or self._property(window, 39, self.STRING)  # WM_NAME
        return raw.decode("utf-8", "replace") if raw else None

    def viewable(self, window):
        attrs = _WindowAttributes()
        if not self.lib.XGetWindowAttributes(self.display, window, ctypes.byref(attrs)):
            return False
        return attrs.map_state == 2 and not attrs.override_redirect   # IsViewable, managed by Hyprland

    def set_class(self, window, name):
        value = f"{PREFIX}\0{name}\0".encode()
        self.lib.XChangeProperty(self.display, window, self.WM_CLASS, self.STRING, 8, 0, value, len(value))
        self.lib.XFlush(self.display)


def watch(run_dir, owner_pid, *, interval=0.5, x11=None):
    """Runs while the launcher process owner_pid lives."""
    from . import windows_apps
    queue = Path(run_dir) / "queue"
    x = x11 or X11()
    programs, programs_at, found_mtime = {}, 0.0, None
    while _alive(owner_pid):
        now = time.monotonic()
        if now - programs_at > 5:
            programs = {a["program"].lower(): a["id"] for a in windows_apps.load()}
            programs_at = now
        classify(x, read_owners(queue / "owners.txt"), programs)
        try:
            mtime = (queue / "apps.json").stat().st_mtime
        except OSError:
            mtime = None
        if mtime and mtime != found_mtime:
            found_mtime = mtime
            try:
                found = windows_apps.parse_found(json.loads((queue / "apps.json").read_bytes()[:8_000_000].decode("utf-8-sig")))
                save_found(found)
                refresh_icons(found)
            except (OSError, ValueError, UnicodeDecodeError):
                pass
        time.sleep(interval)


def _alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError):
        return False
