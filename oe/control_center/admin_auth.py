# SPDX-License-Identifier: MIT
"""Administrator authorization asked in a window of the program that needs it, in whichever session it runs.

Apps started from an RDP session run in the user's shared systemd manager, not in the logind session, so polkit
cannot tell which session asked and shows its password prompt on the session at the physical screen (dark while
someone works over RDP). Omarchy Enterprise therefore answers polkit itself, with polkit's own text agent on a
private pseudo-terminal:

- pkexec (run): `pkttyagent --process` is registered for this process, the parent pkexec authorizes;
- programs that ask polkit themselves over D-Bus, such as systemctl start/stop of a system unit (run_as_user): the
  program is started held on a pipe, pkttyagent is registered for its pid, then it runs (exec keeps the pid and
  start time polkit identifies it by). An agent registered for a process also receives the requests made with that
  process's bus name; systemctl's own agent is not used, it registers for the session and would lose to the agent
  of the physical screen.

The password goes from the dialog to pkttyagent, which hands it to polkit's helper; it is never stored, logged or
returned. Without pkttyagent the program runs as before with the session's agent. Scripts use run_as_user through
`omarchy-enterprise authorize -- COMMAND…`.
"""
import os
import pty
import re
import select
import signal
import subprocess
import threading
from getpass import getuser

PKEXEC = "/usr/bin/pkexec"
PKTTYAGENT = "/usr/bin/pkttyagent"
SETSID = "/usr/bin/setsid"
ATTEMPTS = 3
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_IDENTITY = re.compile(r"^\s*(\d+)\.\s+(\S+)")

# Called from a worker thread with (message, identity, failed); returns the password or None to cancel. Blocks the
# worker, never the GTK main loop.
_asker = None


def set_asker(asker):
    global _asker
    _asker = asker


class _Terminal:
    """The private pseudo-terminal the polkit text agent writes its prompts to."""

    def __init__(self, master):
        self.master = master
        self.text = ""
        self.closed = False

    def read(self, timeout):
        ready, _, _ = select.select([self.master], [], [], timeout)
        if not ready:
            return False
        try:
            data = os.read(self.master, 4096)
        except OSError:
            return False
        # Echo is off while the agent reads the password: the text holds prompts and messages only.
        self.text = (self.text + _ANSI.sub("", data.decode("utf-8", "replace")).replace("\r", ""))[-8192:]
        return bool(data)

    def write(self, text):
        os.write(self.master, text.encode("utf-8"))

    def close(self):
        self.closed = True
        try:
            os.close(self.master)
        except OSError:
            pass


class _Agent(_Terminal):
    """pkttyagent registered for one process."""

    def __init__(self, pid):
        master, slave = pty.openpty()
        super().__init__(master)
        ready_r, ready_w = os.pipe()
        try:
            self.process = subprocess.Popen(
                [SETSID, "-c", PKTTYAGENT, "--process", str(pid), "--notify-fd", str(ready_w)],
                stdin=slave, stdout=slave, stderr=slave, pass_fds=(ready_w,),
                env=dict(os.environ, LC_ALL="C", LANG="C"))
        finally:
            os.close(slave)
            os.close(ready_w)
        try:
            registered, _, _ = select.select([ready_r], [], [], 5)
            ok = bool(registered) and os.read(ready_r, 1) == b"" and self.process.poll() is None
        finally:
            os.close(ready_r)
        if not ok:
            self.close()
            raise OSError("pkttyagent did not register")

    def cancel(self):
        self.close()

    def close(self):
        self.closed = True
        process = getattr(self, "process", None)
        if process is not None and process.poll() is None:
            process.send_signal(signal.SIGTERM)
            try:
                process.wait(5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        super().close()


def _identity_choice(text):
    """The number to answer pkttyagent's identity list with: the signed-in user when listed, else the first."""
    choices = [match.groups() for match in map(_IDENTITY.match, text.splitlines()) if match]
    if not choices:
        return "1"
    user = getuser().lower()
    for number, name in choices:
        if name.lower() == user:
            return number
    return choices[0][0]


def _message(text):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    useful = [line for line in lines if not line.startswith("====") and not line.lower().startswith("password")
              and "identit" not in line.lower() and not _IDENTITY.match(line)]
    return useful[0] if useful else ""


def _identity(text):
    match = re.search(r"Authenticating as: (.+)", text)
    if match:
        return match.group(1).strip()
    number = _identity_choice(text)
    for match in map(_IDENTITY.match, text.splitlines()):
        if match and match.group(1) == number:
            return match.group(2)
    return getuser()


def _start(argv, stdin_text, as_user):
    """Starts the program with an agent registered for the right process; None if the agent is unavailable."""
    if not as_user:
        try:
            agent = _Agent(os.getpid())
        except OSError:
            return None
        process = subprocess.Popen([PKEXEC, *argv], stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        return agent, process, [PKEXEC, *argv]
    # Held until the agent is registered for its pid; stdin is not a terminal, so systemctl starts no agent of its own.
    hold_r, hold_w = os.pipe()
    try:
        process = subprocess.Popen(["/bin/sh", "-c", 'read _ <&3; exec 3<&-; exec "$@"', "sh", *argv],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                   pass_fds=(hold_r,), preexec_fn=lambda: os.dup2(hold_r, 3))
    finally:
        os.close(hold_r)
    try:
        agent = _Agent(process.pid)
    except OSError:
        os.close(hold_w)
        process.kill()
        process.communicate()
        return None
    os.write(hold_w, b"go\n")
    os.close(hold_w)
    return agent, process, list(argv)


def _once(argv, stdin_text, timeout, failed, as_user):
    """One run with the prompts answered here; returns (CompletedProcess, auth_failed) or None if not possible."""
    started = _start(argv, stdin_text, as_user)
    if started is None:
        return None
    agent, process, command = started
    try:
        result = {}

        def communicate():
            try:
                result["out"] = process.communicate(None if as_user else stdin_text, timeout=timeout)
            except subprocess.TimeoutExpired:
                process.kill()
                result["out"] = process.communicate()

        worker = threading.Thread(target=communicate, daemon=True)
        worker.start()
        answered = auth_failed = False
        header = ""
        while worker.is_alive():
            if agent.closed:
                worker.join(0.2)
                continue
            if not agent.read(0.2):
                continue
            tail = agent.text.rstrip()
            if "AUTHENTICATION FAILED" in agent.text:
                auth_failed = True
            if re.search(r"\(1-\d+\):$", tail):
                agent.write(_identity_choice(agent.text) + "\n")
                header, agent.text = agent.text, ""
            elif tail.lower().endswith("password:") and not answered:
                text = header + agent.text
                password = _asker(_message(text), _identity(text), failed) if _asker else None
                if password is None:
                    agent.cancel()
                else:
                    agent.write(password + "\n")
                    answered = True
                password = None
                agent.text = ""
        worker.join()
        stdout, stderr = result.get("out", ("", ""))
        return subprocess.CompletedProcess(command, process.returncode, stdout, stderr), auth_failed
    finally:
        agent.close()


def run(argv, *, stdin_text=None, timeout=900):
    """Runs argv as root through pkexec, the password asked by the asker when there is one.

    Returns a CompletedProcess like subprocess.run(capture_output=True, text=True). Must run off the GTK thread.
    """
    return _run(argv, stdin_text, timeout, as_user=False)


def run_as_user(argv, *, timeout=900):
    """Runs a program as this user that asks polkit itself (systemctl), its password prompt answered by the asker."""
    return _run(argv, None, timeout, as_user=True)


def _run(argv, stdin_text, timeout, as_user):
    if _asker is not None and os.access(PKTTYAGENT, os.X_OK) and os.access(SETSID, os.X_OK):
        done, failed = None, False
        for _ in range(ATTEMPTS):
            outcome = _once(argv, stdin_text, timeout, failed, as_user)
            if outcome is None:
                break
            done, failed = outcome
            if not failed:
                return done
        if done is not None:
            return done
    command = list(argv) if as_user else [PKEXEC, *argv]
    return subprocess.run(command, input=stdin_text, text=True, capture_output=True, timeout=timeout)


def authorize_main(argv):
    """`omarchy-enterprise authorize -- COMMAND…`: runs COMMAND as this user; a polkit password prompt it causes
    appears in a dialog. The exit status and output are COMMAND's."""
    import sys

    if argv[:1] == ["--"]:
        argv = argv[1:]
    if not argv:
        print("usage: omarchy-enterprise authorize -- COMMAND [ARGS...]", file=sys.stderr)
        return 2
    if not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
        return subprocess.run(argv).returncode
    try:
        import gi
        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Adw, GLib
        Adw.init()
    except (ImportError, ValueError, RuntimeError):
        return subprocess.run(argv).returncode
    loop = GLib.MainLoop()
    set_asker(password_asker(lambda: None))
    result = {}

    def work():
        try:
            result["done"] = run_as_user(argv)
        finally:
            GLib.idle_add(loop.quit)

    threading.Thread(target=work, daemon=True).start()
    loop.run()
    done = result.get("done")
    if done is None:
        return 1
    sys.stdout.write(done.stdout)
    sys.stderr.write(done.stderr)
    return done.returncode


def password_asker(get_parent):
    """An asker for set_asker(): a modal password dialog on the Control Center window, shown from the GTK thread."""
    import threading as _threading

    from gi.repository import Adw, GLib, Gtk

    from .localization import _

    def ask(message, identity, failed):
        done = _threading.Event()
        answer = {"password": None}

        def show():
            entry = Gtk.PasswordEntry(show_peek_icon=True, activates_default=True)
            body = _("Omarchy Enterprise needs administrator rights for this change.") + "\n" + \
                _("Password of %s:") % identity
            if failed:
                body = _("Wrong password or account not allowed. Try again.") + "\n\n" + body
            widget = Adw.MessageDialog(transient_for=get_parent(), modal=True,
                                       heading=_("Administrator authorization"), body=body)
            widget.set_extra_child(entry)
            widget.add_response("cancel", _("Cancel"))
            widget.add_response("confirm", _("Authorize"))
            widget.set_response_appearance("confirm", Adw.ResponseAppearance.SUGGESTED)
            widget.set_default_response("confirm")
            widget.set_close_response("cancel")

            def respond(_widget, response):
                if response == "confirm":
                    answer["password"] = entry.get_text()
                entry.set_text("")
                done.set()

            widget.connect("response", respond)
            widget.present()
            entry.grab_focus()
            return False

        GLib.idle_add(show)
        done.wait()
        password, answer["password"] = answer["password"], None
        return password

    return ask
