# SPDX-License-Identifier: MIT
"""Administrator authorization in the Control Center window, against fake pkttyagent and pkexec programs."""
import os
import stat
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from oe.control_center import admin_auth

AGENT = r'''#!/bin/sh
# fake pkttyagent: --process PID --notify-fd FD
exec 3>&-
eval "exec $4>&-"
trap '[ -n "$answered" ] || touch "$DIR/cancel"; exit 0' TERM
printf '==== AUTHENTICATING FOR org.freedesktop.policykit.exec ====\nAuthentication is needed to run x\n'
if [ -n "$CHOOSE" ]; then
  printf 'Multiple identities can be used for authentication:\n 1.  admin1\n 2.  user1 (User One)\nChoose identity to authenticate as (1-2): '
  read choice; echo "$choice" > "$DIR/choice"
fi
printf 'Password: '
stty -echo 2>/dev/null
read answer
answered=1
if [ "$answer" = "test-only" ]; then touch "$DIR/ok"; echo '==== AUTHENTICATION COMPLETE ===='
else touch "$DIR/fail"; echo '==== AUTHENTICATION FAILED ===='; fi
while :; do sleep 1; done
'''
PKEXEC = r'''#!/bin/sh
i=0
while [ $i -lt 100 ]; do
  [ -e "$DIR/ok" ] && { rm -f "$DIR/ok"; echo "ran $*"; exit 0; }
  [ -e "$DIR/fail" ] && { rm -f "$DIR/fail"; exit 127; }
  [ -e "$DIR/cancel" ] && { rm -f "$DIR/cancel"; exit 126; }
  sleep 0.1; i=$((i+1))
done
exit 99
'''
SETSID = '#!/bin/sh\nshift\nexec "$@"\n'


class _Fakes(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="oe-admin-auth-"))
        paths = {}
        for name, body in (("pkttyagent", AGENT), ("pkexec", PKEXEC), ("setsid", SETSID)):
            path = self.dir / name
            path.write_text(body)
            path.chmod(stat.S_IRWXU)
            paths[name] = str(path)
        self.patches = [mock.patch.object(admin_auth, "PKTTYAGENT", paths["pkttyagent"]),
                        mock.patch.object(admin_auth, "PKEXEC", paths["pkexec"]),
                        mock.patch.object(admin_auth, "SETSID", paths["setsid"]),
                        mock.patch.dict(os.environ, {"DIR": str(self.dir)})]
        for patch in self.patches:
            patch.start()
        self.calls = []

    def tearDown(self):
        admin_auth.set_asker(None)
        for patch in reversed(self.patches):
            patch.stop()

    def asker(self, *answers):
        answers = list(answers)

        def ask(message, identity, failed):
            self.calls.append((identity, failed))
            return answers.pop(0)
        admin_auth.set_asker(ask)


class AdminAuth(_Fakes):
    def test_the_password_goes_to_the_agent_and_the_command_runs(self):
        self.asker("test-only")
        done = admin_auth.run(["/usr/bin/omarchy-enterprise", "services-apply", "rdp"], timeout=30)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "ran /usr/bin/omarchy-enterprise services-apply rdp"))
        self.assertEqual(len(self.calls), 1)
        self.assertFalse(self.calls[0][1])

    def test_a_wrong_password_is_asked_again_and_says_so(self):
        self.asker("wrong", "test-only")
        done = admin_auth.run(["cmd"], timeout=30)
        self.assertEqual(done.returncode, 0)
        self.assertEqual([failed for _, failed in self.calls], [False, True])

    def test_three_wrong_passwords_give_up(self):
        self.asker("a", "b", "c")
        self.assertEqual(admin_auth.run(["cmd"], timeout=30).returncode, 127)
        self.assertEqual(len(self.calls), 3)

    def test_cancel_stops_without_running_the_command(self):
        self.asker(None)
        done = admin_auth.run(["cmd"], timeout=30)
        self.assertEqual(done.returncode, 126)
        self.assertEqual(done.stdout, "")

    def test_the_signed_in_user_is_chosen_among_several_identities(self):
        os.environ["CHOOSE"] = "1"
        try:
            with mock.patch.object(admin_auth, "getuser", return_value="user1"):
                self.asker("test-only")
                self.assertEqual(admin_auth.run(["cmd"], timeout=30).returncode, 0)
        finally:
            del os.environ["CHOOSE"]
        self.assertEqual((self.dir / "choice").read_text().strip(), "2")
        self.assertEqual(self.calls[0][0], "user1")

    def test_without_an_asker_pkexec_runs_as_before(self):
        (self.dir / "ok").touch()
        done = admin_auth.run(["cmd"], timeout=30)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "ran cmd"))


class AdminAuthAsUser(_Fakes):
    """Programs that ask polkit themselves (systemctl): the agent is registered for the program's own pid."""

    def program(self, *args):
        return [str(self.dir / "pkexec"), *args]

    def test_the_agent_is_registered_for_the_program_and_the_dialog_answers(self):
        self.asker("test-only")
        done = admin_auth.run_as_user(self.program("start", "unit.service"), timeout=30)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "ran start unit.service"))
        self.assertEqual(len(self.calls), 1)

    def test_cancel_runs_nothing(self):
        self.asker(None)
        done = admin_auth.run_as_user(self.program("start", "u"), timeout=30)
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(done.stdout, "")

    def test_wrong_then_right(self):
        self.asker("wrong", "test-only")
        self.assertEqual(admin_auth.run_as_user(self.program("x"), timeout=30).returncode, 0)
        self.assertEqual([failed for _, failed in self.calls], [False, True])


    def test_no_preexec_fn_in_admin_auth(self):
        # M5: preexec_fn is unsafe in multi-threaded GTK/GLib processes
        src = (Path(__file__).resolve().parent.parent / "oe/control_center/admin_auth.py").read_text(encoding="utf-8")
        self.assertNotIn("preexec_fn", src)

if __name__ == "__main__":
    unittest.main()
