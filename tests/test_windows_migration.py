# SPDX-License-Identifier: MIT
import importlib.machinery
import importlib.util
import io
import json
import os
import sqlite3
import tarfile
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from oe import windows_migration as wm

ROOT = Path(__file__).resolve().parent.parent

LS = """  .                                   D        0  Mon Dec 15 10:00:00 2026
  ..                                  D        0  Mon Dec 15 10:00:00 2026
  alice                               D        0  Mon Dec 15 10:00:00 2026
  bob.EXAMPLE                         D        0  Tue Dec  1 09:05:00 2026
  Public                             DR        0  Mon Dec 15 10:00:00 2026
  desktop.ini                       AHS      174  Sat Dec  7 09:14:00 2019

\t\t65 blocks of size 4096. 10 blocks available
"""

WINRM = {
    "profile": "C:\\Users\\alice", "loaded": False,
    "drives": [{"letter": "Z", "path": "\\\\files.example.com\\Office\\Sales"}, {"letter": "Y", "path": "bad"}],
    "printers": ["\\\\prn01.example.com\\Kyocera 3554ci", "not a printer"],
    "default": "\\\\prn01.example.com\\Kyocera 3554ci,winspool,Ne01:",
    "folders": {"Personal": "C:\\Users\\alice\\OneDrive - Example\\Documents",
                "My Pictures": "\\\\files.example.com\\home$\\alice\\Pictures"},
    "apps": [{"name": "7-Zip 26.06 (x64)", "version": "26.06"}, {"name": "Microsoft Teams", "version": "25"},
             {"name": "Microsoft 365 Apps for enterprise - it-it", "version": "16"},
             {"name": "Microsoft Visual C++ 2022 X64 Minimum Runtime", "version": "14"},
             {"name": "Contoso Accounting", "version": "3.1"}],
}


def tar_stream(entries):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w") as tar:
        for name, content in entries:
            info = tarfile.TarInfo(name)
            if content is None:
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
            elif isinstance(content, tuple):
                info.type, info.linkname = tarfile.SYMTYPE, content[1]
                tar.addfile(info)
            else:
                info.size, info.mtime = len(content), 1700000000
                tar.addfile(info, io.BytesIO(content))
    data.seek(0)
    return data


class NamesTests(unittest.TestCase):
    def test_names(self):
        self.assertEqual(wm.computer_name("PC-01", "example.com"), "pc-01.example.com")
        self.assertEqual(wm.computer_name("\\\\pc-01.example.com", "example.com"), "pc-01.example.com")
        for bad in ("", "pc 01", "pc;rm", "-pc"):
            with self.assertRaises(wm.MigrationError):
                wm.computer_name(bad, "example.com")
        self.assertEqual(wm.account("EXAMPLE\\alice", "example.com", "EXAMPLE"),
                         ("alice", "EXAMPLE\\alice", "alice@example.com"))
        self.assertEqual(wm.account("alice@Example.com", "example.com", "EXAMPLE")[2], "alice@example.com")
        with self.assertRaises(wm.MigrationError):
            wm.account("alice@other.org", "example.com", "EXAMPLE")
        self.assertEqual(wm.windows_to_share("C:\\Users\\alice\\OneDrive - Example\\Documents"),
                         "Users/alice/OneDrive - Example/Documents")
        for other in ("D:\\Data", "\\\\srv\\share", "C:\\Users\\..\\Windows", "C:\\"):
            self.assertIsNone(wm.windows_to_share(other))
        self.assertEqual(wm.smb_url("\\\\Files.example.com\\Office\\Sales Team"),
                         "smb://files.example.com/Office/Sales%20Team")
        self.assertEqual(wm.printer_share("\\\\prn01\\Kyocera 3554ci"), ("prn01", "Kyocera 3554ci"))
        self.assertIsNone(wm.printer_share("\\\\prn01\\a\\b"))
        self.assertEqual(wm.queue_name("prn01.example.com", "Kyocera 3554ci (Floor 2)"), "Kyocera_3554ci_Floor_2_prn01")

    def test_the_ticket_must_be_the_technicians_own(self):
        directory = tempfile.mkdtemp()
        cache = Path(directory) / "krb5cc_1000_x"
        cache.write_bytes(b"x")
        cache.chmod(0o600)
        self.assertEqual(wm.ticket_cache(f"FILE:{cache}", os.getuid()), f"FILE:{cache}")
        with self.assertRaisesRegex(wm.MigrationError, "not the technician"):
            wm.ticket_cache(f"FILE:{cache}", os.getuid() + 1)
        cache.chmod(0o644)
        with self.assertRaisesRegex(wm.MigrationError, "not the technician"):
            wm.ticket_cache(str(cache), os.getuid())
        with self.assertRaisesRegex(wm.MigrationError, "in a file"):
            wm.ticket_cache("KCM:1000", os.getuid())

    def test_the_sign_in_ticket_is_found_without_krb5ccname(self):
        directory = Path(tempfile.mkdtemp())
        uid = os.getuid()
        old, new, other = directory / f"krb5cc_{uid}_old", directory / f"krb5cc_{uid}_G0oXNC", directory / f"krb5cc_{uid}9"
        for path, when in ((old, 100), (new, 200), (other, 300)):
            path.write_bytes(b"x")
            path.chmod(0o600)
            os.utime(path, (when, when))
        self.assertEqual(wm.own_ticket_cache(uid, {}, dirs=(str(directory),)), f"FILE:{new}")
        self.assertEqual(wm.own_ticket_cache(uid, {"KRB5CCNAME": "/x/cc"}, dirs=(str(directory),)), "FILE:/x/cc")
        new.chmod(0o644)
        self.assertEqual(wm.own_ticket_cache(uid, {"KRB5CCNAME": "KCM:"}, dirs=(str(directory),)), f"FILE:{old}")
        self.assertEqual(wm.own_ticket_cache(uid, {}, dirs=(str(directory / "none"),)), "")

    def test_the_target_account_must_have_signed_in(self):
        home = Path(tempfile.mkdtemp())
        entry = SimpleNamespace(pw_name="alice@example.com", pw_uid=os.getuid(), pw_gid=os.getgid(), pw_dir=str(home))
        self.assertIs(wm.target_user("alice@example.com", getpwnam=lambda n: entry), entry)
        gone = SimpleNamespace(**dict(vars(entry), pw_dir=str(home / "missing")))
        with self.assertRaisesRegex(wm.MigrationError, "never signed in"):
            wm.target_user("alice@example.com", getpwnam=lambda n: gone)
        with self.assertRaisesRegex(wm.MigrationError, "not known"):
            wm.target_user("nobody@example.com", getpwnam=mock.Mock(side_effect=KeyError))


class OldPCTests(unittest.TestCase):
    def pc(self, outputs):
        calls = []

        def run(args, **kwargs):
            calls.append(args)
            command = args[args.index("-c") + 1]
            out = next((v for k, v in outputs.items() if command.startswith(k)), "")
            failed = out.startswith("NT_STATUS")
            return SimpleNamespace(returncode=1 if failed else 0, stdout="" if failed else out,
                                   stderr=out if failed else "")
        return wm.OldPC("pc-01.example.com", "FILE:/tmp/krb5cc_1", run=run), calls

    def test_listing_and_the_profile_folder(self):
        pc, calls = self.pc({'ls "Users\\*"': LS})
        self.assertEqual(pc.listdir("Users"), [("alice", True), ("bob.EXAMPLE", True), ("Public", True),
                                               ("desktop.ini", False)])
        self.assertEqual(calls[0][:6], ["smbclient", "//pc-01.example.com/C$", "--use-kerberos=required", "-m",
                                        "SMB3", "--client-protection=sign"])
        self.assertEqual(wm.find_profile(pc, "alice"), "Users/alice")
        self.assertEqual(wm.find_profile(pc, "bob"), "Users/bob.EXAMPLE")
        with self.assertRaisesRegex(wm.MigrationError, "no single profile"):
            wm.find_profile(pc, "carol")
        pc, _ = self.pc({"ls": "NT_STATUS_ACCESS_DENIED listing \\Users"})
        with self.assertRaisesRegex(wm.MigrationError, "NT_STATUS_ACCESS_DENIED"):
            pc.listdir("Users")

    def test_smbclient_runs_as_the_technician(self):
        pc = wm.OldPC("pc-01.example.com", "FILE:/tmp/krb5cc_1", technician="admin@example.com")
        self.assertEqual(pc.smb_args("-c", "ls")[:6], ["runuser", "-u", "admin@example.com", "--", "smbclient",
                                                      "//pc-01.example.com/C$"])
        self.assertEqual(pc.env["KRB5CCNAME"], "FILE:/tmp/krb5cc_1")

    def test_folder_size_for_the_preview(self):
        pc, calls = self.pc({"recurse ON; du": "  1000 blocks of size 4096. 10 blocks available\nTotal number of bytes: 427819008\n"})
        self.assertEqual(pc.size("Users/alice/Documents"), 427819008)
        self.assertEqual(calls[0][-1], 'recurse ON; du "Users\\alice\\Documents\\*"')
        self.assertEqual(wm.human_size(427819008), "408.0 MiB")
        self.assertEqual(wm.human_size(10 * 1024 ** 3), "10.0 GiB")
        pc, _ = self.pc({})
        self.assertIsNone(pc.size("Users/alice/Documents"))

    def test_plan_follows_the_folders_windows_moved(self):
        pc, _ = self.pc({})
        plan = wm.plan(pc, "alice", "EXAMPLE\\alice", set(wm.PARTS), WINRM)
        folders = dict(plan["folders"])
        self.assertEqual(folders["documents"], "Users/alice/OneDrive - Example/Documents")
        self.assertEqual(folders["desktop"], "Users/alice/Desktop")
        self.assertNotIn("pictures", folders)  # on the file server: already reachable, not copied
        self.assertEqual(plan["skipped"], [("pictures", "\\\\files.example.com\\home$\\alice\\Pictures")])
        self.assertEqual(len(plan["drives"]), 1)
        self.assertEqual(plan["printers"], ["\\\\prn01.example.com\\Kyocera 3554ci"])
        self.assertEqual(plan["default"], "\\\\prn01.example.com\\Kyocera 3554ci")
        only = wm.plan(pc, "alice", "EXAMPLE\\alice", {"bookmarks"}, WINRM)
        self.assertEqual((only["folders"], only["drives"], only["printers"]), ([], [], []))

    def test_the_profile_script_never_expands_with_the_technicians_variables(self):
        self.assertIn("DoNotExpandEnvironmentNames", wm.PROFILE_SCRIPT)
        self.assertIn("reg.exe unload", wm.PROFILE_SCRIPT)


class BookmarkTests(unittest.TestCase):
    def test_edge_and_firefox(self):
        edge = {"roots": {"bookmark_bar": {"type": "folder", "name": "Bar", "children": [
            {"type": "url", "name": "Intranet", "url": "https://intranet.example.com/"},
            {"type": "url", "name": "Bad", "url": "javascript:alert(1)"},
            {"type": "folder", "name": "Work", "children": [{"type": "url", "name": "Wiki", "url": "https://wiki.example.com"}]},
            {"type": "folder", "name": "Empty", "children": []}]}, "other": {"type": "folder", "children": []}}}
        trees = wm.chromium_bookmarks(json.dumps(edge))
        self.assertEqual(wm.count_links(trees), 2)
        self.assertEqual([c["name"] for c in trees[0]["children"]], ["Intranet", "Work"])
        path = Path(tempfile.mkdtemp()) / "places.sqlite"
        db = sqlite3.connect(path)
        db.executescript("""
            CREATE TABLE moz_places (id INTEGER PRIMARY KEY, url TEXT);
            CREATE TABLE moz_bookmarks (id INTEGER PRIMARY KEY, type INTEGER, fk INTEGER, parent INTEGER,
                                        position INTEGER, title TEXT);
            INSERT INTO moz_places VALUES (1, 'https://example.com/'), (2, 'place:sort=8');
            INSERT INTO moz_bookmarks VALUES (1, 2, NULL, 0, 0, ''), (2, 2, NULL, 1, 0, 'menu'),
                (3, 2, NULL, 1, 1, 'toolbar'), (4, 1, 1, 3, 0, 'Example'), (5, 1, 2, 3, 1, 'Recent');""")
        db.commit()
        db.close()
        trees = wm.firefox_bookmarks(path)
        self.assertEqual(trees, [{"name": "toolbar", "children": [{"name": "Example", "url": "https://example.com/"}]}])

    def test_merge_into_chromium_keeps_ids_unique(self):
        path = Path(tempfile.mkdtemp()) / "Default/Bookmarks"
        wm.merge_into_chromium(path, [("From Windows (Edge)", [{"name": "A", "url": "https://a.example.com"}])])
        first = json.loads(path.read_text())
        self.assertNotIn("checksum", first)
        bar = first["roots"]["bookmark_bar"]["children"]
        self.assertEqual(bar[0]["name"], "From Windows (Edge)")
        first["checksum"] = "x"
        path.write_text(json.dumps(first))
        wm.merge_into_chromium(path, [("From Windows (Chrome)", [{"name": "B", "url": "https://b.example.com"}])])
        data = json.loads(path.read_text())
        ids = []

        def walk(node):
            ids.append(node["id"])
            for child in node.get("children", []):
                walk(child)
        for root in data["roots"].values():
            walk(root)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(data["roots"]["bookmark_bar"]["children"]), 2)
        html = wm.bookmarks_html([("From Windows (Edge)", [{"name": "<A>", "url": "https://a.example.com/?x=1&y=2"}])])
        self.assertIn("&lt;A&gt;", html)
        self.assertIn("x=1&amp;y=2", html)


class ReceiveTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        (self.home / ".config").mkdir()
        (self.home / ".config/user-dirs.dirs").write_text('XDG_DOCUMENTS_DIR="$HOME/Documenti"\n')

    def test_files_land_in_the_users_folder_without_replacing_anything(self):
        docs = self.home / "Documenti"
        docs.mkdir()
        (docs / "report.docx").write_bytes(b"mine")
        stream = tar_stream([
            ("./Users/alice/Documents", None), ("./Users/alice/Documents/report.docx", b"windows"),
            ("./Users/alice/Documents/Sub/notes.txt", b"n"), ("./Users/alice/Documents/desktop.ini", b"x"),
            ("./Users/alice/Documents/Shortcut.lnk", b"x"), ("./Users/alice/Documents/~$report.docx", b"x"),
            ("./Users/alice/Documents/link", (None, "/etc/passwd")), ("./Users/alice/Documents/../../evil", b"x")])
        summary = wm.receive_files(stream, "documents", "Users/alice/Documents", home=self.home)
        self.assertEqual((summary["files"], summary["renamed"]), (2, 1))
        self.assertEqual((docs / "report.docx").read_bytes(), b"mine")
        self.assertEqual((docs / "report (Windows).docx").read_bytes(), b"windows")
        self.assertEqual((docs / "Sub/notes.txt").read_bytes(), b"n")
        self.assertEqual((docs / "Sub/notes.txt").stat().st_mtime, 1700000000)
        for name in ("desktop.ini", "Shortcut.lnk", "~$report.docx", "link"):
            self.assertFalse(os.path.lexists(docs / name), name)
        self.assertFalse(os.path.lexists(self.home.parent / "evil"))
        self.assertGreaterEqual(summary["skipped"], 4)
        with self.assertRaisesRegex(ValueError, "no data"):
            wm.receive_files(io.BytesIO(b""), "documents", "Users/alice/Documents", home=self.home)

    def test_outlook_data_files_are_left_unless_asked(self):
        stream = lambda: tar_stream([("./Users/alice/Documents/mail.PST", b"x" * 10),  # noqa: E731
                                     ("./Users/alice/Documents/Outlook/a.ost", b"y"), ("./Users/alice/Documents/n.txt", b"n")])
        summary = wm.receive_files(stream(), "documents", "Users/alice/Documents", home=self.home)
        self.assertEqual((summary["files"], summary["outlook"]), (1, 2))
        self.assertFalse((self.home / "Documenti/mail.PST").exists())
        summary = wm.receive_files(stream(), "documents", "Users/alice/Documents", home=self.home, outlook=True)
        self.assertEqual((summary["files"], summary.get("outlook", 0)), (3, 0))

    def test_progress_goes_to_a_private_file_of_the_technician(self):
        path = self.home / "progress.log"
        path.write_text("")
        path.chmod(0o600)
        seen = []
        write = wm.progress_writer(str(path), os.getuid(), seen.append)
        write("Copying documents…")
        self.assertEqual((seen, path.read_text()), (["Copying documents…"], "Copying documents…\n"))
        with self.assertRaisesRegex(wm.MigrationError, "not a private file"):
            wm.progress_writer(str(path), os.getuid() + 1, seen.append)
        link = self.home / "link.log"
        os.symlink(path, link)
        with self.assertRaises(wm.MigrationError):
            wm.progress_writer(str(link), os.getuid(), seen.append)

    def test_bookmarks_go_to_the_default_browser_even_without_bookmarks(self):
        (self.home / ".config/mimeapps.list").write_text("[Default Applications]\nx-scheme-handler/https=google-chrome.desktop\n")
        self.assertEqual(wm.browser_targets(self.home), [self.home / ".config/google-chrome/Default/Bookmarks"])
        used = self.home / ".config/chromium/Default"
        used.mkdir(parents=True)
        (used / "Preferences").write_text("{}")
        self.assertEqual(len(wm.browser_targets(self.home)), 2)

    def test_settings_bookmarks_drives_printer_and_report(self):
        calls = []
        run = lambda args, **kw: calls.append(args) or SimpleNamespace(returncode=0)  # noqa: E731
        report = {"old_pc": "pc-01.example.com", "account": "EXAMPLE\\alice",
                  "folders": [{"kind": "documents", "files": 3, "bytes": 10, "renamed": 1, "folder": "/x"}],
                  "skipped": [["pictures", "\\\\files\\home$\\alice\\Pictures"]],
                  "drives": [{"letter": "Z", "path": "\\\\files.example.com\\Office\\Sales"}],
                  "printers": [{"unc": "\\\\prn01\\Kyocera", "queue": "Kyocera_prn01"}],
                  "default_printer": "Kyocera_prn01",
                  "bookmarks": [["Edge", [{"name": "Bar", "children": [{"name": "A", "url": "https://a.example.com"}]}]]],
                  "apps": [["7-Zip", "26.06", "wine", "one click in the catalog"], ["Contoso", "3", "vm", "no profile"]],
                  "system_apps": 4}
        lines = wm.receive_settings(report, home=self.home, run=run, browser_running=lambda: False)
        self.assertTrue((self.home / "Documenti/Bookmarks from Windows.html").exists())
        bookmarks = json.loads((self.home / ".config/chromium/Default/Bookmarks").read_text())
        self.assertEqual(bookmarks["roots"]["bookmark_bar"]["children"][0]["name"], "From Windows (Edge)")
        self.assertEqual((self.home / ".config/gtk-3.0/bookmarks").read_text(),
                         "smb://files.example.com/Office/Sales Z: Sales\n")
        self.assertIn(["lpoptions", "-d", "Kyocera_prn01"], calls)
        text = (self.home / "Documenti/Migration from PC-01.txt").read_text()
        self.assertIn("7-Zip 26.06 — Wine on Omarchy: one click in the catalog", text)
        self.assertIn("+ 4 Windows components", text)
        self.assertIn("chrome://password-manager/settings", text)
        self.assertTrue(any(line.startswith("report: ") for line in lines))
        # again: the drive is not added twice, the report gets a new name, the open browser is left alone
        wm.receive_settings(report, home=self.home, run=run, browser_running=lambda: True)
        self.assertEqual(len((self.home / ".config/gtk-3.0/bookmarks").read_text().splitlines()), 1)
        self.assertTrue((self.home / "Documenti/Migration from PC-01 (Windows).txt").exists())
        bookmarks = json.loads((self.home / ".config/chromium/Default/Bookmarks").read_text())
        self.assertEqual(len(bookmarks["roots"]["bookmark_bar"]["children"]), 1)


class ProgramsAndPrintersTests(unittest.TestCase):
    def test_programs_of_the_old_pc(self):
        rows, system = wm.classify_apps(WINRM["apps"])
        where = {name: w for name, _v, w, _d in rows}
        self.assertEqual(where["7-Zip 26.06 (x64)"], "wine")
        self.assertEqual(where["Microsoft Teams"], "web")
        self.assertEqual(where["Microsoft 365 Apps for enterprise - it-it"], "vm")
        self.assertEqual(where["Contoso Accounting"], "vm")
        self.assertEqual(system, 1)

    def test_printer_queues(self):
        calls = []

        def run(args, **kwargs):
            calls.append(args)
            if args[0] == "lpstat":
                return SimpleNamespace(returncode=0, stdout="device for Kyocera_3554ci_prn01: ipp://other/x\n"
                                                            "device for Old_prn01: oe-smb://prn01/Old\n", stderr="")
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        done = wm.add_printers(["\\\\prn01\\Kyocera 3554ci", "\\\\prn01\\Old"], "pc-01", run=run,
                               ppd=wm.PPDS["pcl"])
        self.assertEqual(done, [("\\\\prn01\\Kyocera 3554ci", "Kyocera_3554ci_prn01_2", ""),
                                ("\\\\prn01\\Old", "Old_prn01", "")])
        add = calls[1]
        self.assertEqual(add[:7], ["lpadmin", "-p", "Kyocera_3554ci_prn01_2", "-E", "-v", "oe-smb://prn01/Kyocera 3554ci", "-m"])
        self.assertIn("auth-info-required=negotiate", add)
        self.assertEqual(len(calls), 2)  # the queue that already prints there is reused


class MigrateTests(unittest.TestCase):
    def test_dry_run_and_errors_before_anything_is_copied(self):
        home = Path(tempfile.mkdtemp())
        cache = home / "krb5cc"
        cache.write_bytes(b"x")
        cache.chmod(0o600)
        entry = SimpleNamespace(pw_name="alice@example.com", pw_uid=os.getuid(), pw_gid=os.getgid(), pw_dir=str(home))
        lines = []
        winrm = lambda text: json.dumps(WINRM)  # noqa: E731
        edge = json.dumps({"roots": {"bookmark_bar": {"type": "folder", "children": [
            {"type": "url", "name": "Intranet", "url": "https://intranet.example.com/"}]}}})

        def run(args, **kwargs):  # the dry run only reads: smbclient get/ls, never a write on this PC
            self.assertEqual(args[0], "smbclient")
            command = args[args.index("-c") + 1]
            self.assertTrue(command.startswith(("get ", "ls ", "recurse ON; du ")), command)
            if command.startswith("recurse ON; du "):
                return SimpleNamespace(returncode=0, stdout="Total number of bytes: 2097152\n", stderr="")
            if command.startswith('get "Users\\alice\\AppData\\Local\\Microsoft\\Edge'):
                Path(command.rsplit('"', 2)[1]).write_text(edge)
                return SimpleNamespace(returncode=0, stdout="", stderr="")
            return SimpleNamespace(returncode=1, stdout="", stderr="NT_STATUS_OBJECT_PATH_NOT_FOUND")
        code = wm.migrate("PC-01", "EXAMPLE\\alice", f"FILE:{cache}", dry_run=True, out=lines.append,
                          run=run,
                          winrm=winrm, getpwnam=lambda n: entry, domain="example.com", workgroup="EXAMPLE",
                          uid=os.getuid())
        self.assertEqual(code, 0)
        text = "\n".join(lines)
        self.assertIn("Old PC: pc-01.example.com · account EXAMPLE\\alice → alice@example.com", text)
        self.assertIn("documents: C:\\Users\\alice\\OneDrive - Example\\Documents", text)
        self.assertIn("Network drives: 1, shared printers: 1", text)
        self.assertIn("Bookmarks of Edge: 1", text)
        self.assertIn("documents: C:\\Users\\alice\\OneDrive - Example\\Documents — 2.0 MiB", text)
        self.assertIn("total: ", text)
        self.assertIn("Dry run", text)
        with self.assertRaisesRegex(wm.MigrationError, "unknown parts"):
            wm.migrate("PC-01", "alice", f"FILE:{cache}", parts=["registry"], out=lines.append, winrm=winrm,
                       getpwnam=lambda n: entry, domain="example.com", workgroup="EXAMPLE", uid=os.getuid())

    def test_without_winrm_the_profile_comes_from_c_users(self):
        home = Path(tempfile.mkdtemp())
        cache = home / "krb5cc"
        cache.write_bytes(b"x")
        cache.chmod(0o600)
        entry = SimpleNamespace(pw_name="alice@example.com", pw_uid=os.getuid(), pw_gid=os.getgid(), pw_dir=str(home))
        from oe.adadmin import AdminError

        def winrm(text):
            raise AdminError("WinRM on pc-01: connection refused")
        run = lambda args, **kw: SimpleNamespace(returncode=0, stdout=LS, stderr="")  # noqa: E731
        lines = []
        wm.migrate("PC-01", "alice", f"FILE:{cache}", dry_run=True, out=lines.append, run=run, winrm=winrm,
                   getpwnam=lambda n: entry, domain="example.com", workgroup="EXAMPLE", uid=os.getuid())
        text = "\n".join(lines)
        self.assertIn("WinRM not available", text)
        self.assertIn("documents: C:\\Users\\alice\\Documents", text)
        self.assertIn("Bookmarks: none found", text)


class BackendTests(unittest.TestCase):
    def setUp(self):
        loader = importlib.machinery.SourceFileLoader("oe_smb_backend", str(ROOT / "cups/oe-smb"))
        spec = importlib.util.spec_from_loader("oe_smb_backend", loader)
        self.backend = importlib.util.module_from_spec(spec)
        loader.exec_module(self.backend)

    def test_ticket_of_the_user_and_pjl(self):
        directory = Path(tempfile.mkdtemp())
        uid = os.getuid()
        mine = directory / f"krb5cc_{uid}_AbC"
        mine.write_bytes(b"x")
        mine.chmod(0o600)
        other = directory / f"krb5cc_{uid + 1}"
        other.write_bytes(b"x")
        other.chmod(0o600)
        self.assertEqual(self.backend.ticket_cache(uid, dirs=(str(directory),)), str(mine))
        mine.chmod(0o644)
        self.assertIsNone(self.backend.ticket_cache(uid, dirs=(str(directory),)))
        self.assertTrue(self.backend.pjl_wrapper(b"%!PS-Adobe-3.0")[0].endswith(b"POSTSCRIPT\r\n"))
        self.assertEqual(self.backend.pjl_wrapper(b"\x1bE"), (b"", b""))
        self.assertTrue(self.backend.URI.match("oe-smb://prn01.example.com/Kyocera 3554ci"))
        self.assertFalse(self.backend.URI.match("oe-smb://prn01/a/b"))


if __name__ == "__main__":
    unittest.main()
