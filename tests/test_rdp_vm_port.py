import pathlib
import tempfile
import unittest

from oe.control_center import model


class RdpWindowsVmPortTests(unittest.TestCase):
    def check(self, bind, conf="CONTAINER=windows\n"):
        with tempfile.TemporaryDirectory() as tmp:
            env = pathlib.Path(tmp, "oe-rdp.env")
            vm = pathlib.Path(tmp, "windows-vm.conf")
            if bind is not None:
                env.write_text(f"OE_RDP_REALM=EXAMPLE.COM\nOE_RDP_BIND={bind}\n")
            if conf is not None:
                vm.write_text(conf)
            return model.rdp_windows_port_conflict(env=env, conf=vm)

    def test_a_wildcard_listener_on_the_vm_port_is_a_conflict(self):
        self.assertTrue(self.check("0.0.0.0:3389"))
        self.assertTrue(self.check("[::]:3389"))

    def test_a_lan_address_or_another_port_is_fine(self):
        self.assertFalse(self.check("192.0.2.10:3389"))
        self.assertFalse(self.check("0.0.0.0:3390"))
        self.assertFalse(self.check("0.0.0.0:3389", conf="PORT=3390\n"))
        self.assertFalse(self.check("0.0.0.0:3389", conf="HOST=192.0.2.20\n"))

    def test_nothing_to_compare_is_not_a_conflict(self):
        self.assertFalse(self.check(None))
        self.assertFalse(self.check("0.0.0.0:3389", conf=None))


if __name__ == "__main__":
    unittest.main()
