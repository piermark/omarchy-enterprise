# SPDX-License-Identifier: MIT
"""Credential-free coverage for the Enterprise RDP policy entry points."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import tempfile
from threading import Barrier, Event
import tomllib
import unittest
from unittest.mock import create_autospec, patch

from oe import hypr_rdp, rdp_directory_policy, rdp_multiuser, remote_desktop
from oe.control_center import model
from oe.rdp_graphics import RESOLUTIONS, Size
from oe.remote_broker_model import CredSSPLogon, DirectoryRoles
from oe.remote_session_model import ResourceUsage, SessionState
from oe.state import Store


BASE = {"version": 2, "mode": "off", "backend": "hypr-rdp", "enterprise": {}}
DOMAIN = "lab.example"
SID = "S-1-5-21-1-2-3-1000"
GROUP = "remote-desktop-users@lab.example"


class DisplayTests(unittest.TestCase):
    def settings(self, **graphics):
        return remote_desktop.validate(BASE | {"hypr_rdp": graphics})["hypr_rdp"]

    def test_graphics_profiles_render_pinned_engine_toml(self):
        for profile, mode, fps, mbps in (
            ("hd", "1600x900", 30, 10), ("balanced", "1920x1080", 30, 10),
            ("performance", "1920x1080", 60, 15), ("qhd", "2560x1440", 60, 25),
            ("ultrawide", "3440x1440", 60, 30), ("4k", "3840x2160", 30, 40),
            ("4k-performance", "3840x2160", 60, 60),
        ):
            with self.subTest(profile=profile):
                spec = tomllib.loads(hypr_rdp.managed_toml(self.settings(profile=profile)))
                self.assertEqual((spec["resolution"], spec["fps"], spec["bitrate"]), (mode, fps, mbps * 10**6))
                self.assertEqual(spec["egfx_codec"], "avc420")
                self.assertEqual(spec["file_transfer_mode"], "off")
                self.assertFalse(spec["clipboard_enabled"])
                self.assertFalse({"output", "bind", "auth_mode", "password"} & spec.keys())
        for size in RESOLUTIONS:
            self.assertEqual(self.settings(resolution=size)["resolution"], size)

    def test_dynamic_startup_respects_operator_max_and_hidpi(self):
        options = hypr_rdp.managed_options(self.settings(
            profile="4k", resolution=None, dynamic_resolution=True, maximum_resolution="1600x900",
            scale=2, fps=55, bitrate=12_000_000))
        self.assertNotIn("resolution", options)
        self.assertEqual(options["headless_startup_resolution"], "1600x900")
        self.assertEqual(options["headless_max_resolution"], "1600x900")
        self.assertEqual((options["scale"], options["fps"], options["bitrate"]), (2.0, 55, 12_000_000))

    def test_invalid_profiles_limits_and_codec(self):
        for override in ({"profile": "unlimited"}, {"resolution": "3440x1440", "maximum_resolution": "2560x1600"},
                         {"resolution": "1600x900", "scale": 1.5}, {"fps": 61}, {"bitrate": 60_000_001},
                         {"scale": float("nan")}, {"quality": None}, {"codec": "avc444", "h264_backend": "vaapi"}):
            with self.subTest(override=override), self.assertRaises(ValueError):
                self.settings(**override)

    def test_control_center_saves_review_without_enabling_service(self):
        with tempfile.TemporaryDirectory() as root:
            backend = model.Backend(Store(Path(root) / "state"), None)
            original = {"version": 2, "mode": "off", "backend": "hypr-rdp",
                        "enterprise": {"enable_requested": True, "desktop_mode": "multiuser",
                                       "authentication": "active-directory", "allowed_groups": [GROUP]}}
            with (patch("oe.rdp_qualification.detect", return_value={}),
                  patch.object(model.diagnostics, "services", return_value={})):
                saved = backend.save_remote(Event(), original)
                reopened = backend.remote(Event())
            self.assertEqual(saved.remote_policy, reopened.remote_policy)
            self.assertFalse(saved.remote_policy["enabled"])
            self.assertTrue(saved.advanced["enterprise"]["enable_requested"])
            self.assertEqual(saved.advanced["enterprise"]["authenticated_routing"], "BLOCKED")
            self.assertIsNone(saved.advanced["enterprise"]["active_sessions"])
            self.assertEqual(backend.store.file_path("rdp-review.json").stat().st_mode & 0o777, 0o600)
            self.assertEqual(backend.store.snapshot(), backend.store.empty)


class DirectoryTests(unittest.TestCase):
    def setUp(self):
        self.accounts = create_autospec(rdp_directory_policy.AccountResolver, instance=True, spec_set=True)
        self.accounts.lookup.return_value = rdp_directory_policy.UnixAccount("user@lab.example", 1000, "/fixture/home/user")
        self.accounts.active.return_value = True
        self.accounts.member.return_value = True
        self.peer = rdp_directory_policy.VerifiedPeer("LAB\\User", SID, "kerberos", True, True)
        self.policy = rdp_directory_policy.DirectoryAdmission(domain=DOMAIN, workgroup="LAB", allowed_groups=[GROUP],
                                                       accounts=self.accounts, verified_peer=lambda: self.peer)

    def test_provider_qualified_principal_and_upn_share_sid_owner(self):
        self.assertEqual(self.policy.authorize(), rdp_directory_policy.SessionOwner(SID, 1000))
        self.peer = replace(self.peer, principal="User@LAB.EXAMPLE")
        self.assertEqual(self.policy.authorize(), rdp_directory_policy.SessionOwner(SID, 1000))
        self.accounts.lookup.assert_called_with("user@lab.example")
        self.accounts.active.assert_called_with(self.accounts.lookup.return_value, SID)

    def test_rejects_unverified_wrong_domain_disabled_and_nonmember(self):
        peer = self.peer
        for changes, code in (({"tls_binding_verified": False}, "AUTHENTICATED_KERBEROS_REQUIRED"),
                              ({"mechanism": "ntlmv2"}, "AUTHENTICATED_KERBEROS_REQUIRED"),
                              ({"principal": "user@other.example"}, "IDENTITY_OUTSIDE_DIRECTORY")):
            with self.subTest(changes=changes):
                self.peer = replace(peer, **changes)
                with self.assertRaisesRegex(rdp_directory_policy.AdmissionDenied, code):
                    self.policy.authorize()
        self.accounts.lookup.assert_not_called()
        self.peer = peer
        self.accounts.active.return_value = False
        with self.assertRaisesRegex(rdp_directory_policy.AdmissionDenied, "ACCOUNT_NOT_AUTHORIZED"):
            self.policy.authorize()
        self.accounts.active.return_value = True
        self.accounts.member.return_value = False
        with self.assertRaisesRegex(rdp_directory_policy.AdmissionDenied, "AD_GROUP_REQUIRED"):
            self.policy.authorize()

    def test_account_authority_diagnostics_and_ambiguous_nss_failure(self):
        for status in rdp_directory_policy.AccountStatus:
            if status is rdp_directory_policy.AccountStatus.ACTIVE:
                continue
            with self.subTest(status=status):
                self.accounts.active.return_value = status
                with self.assertRaisesRegex(rdp_directory_policy.AdmissionDenied, status.value):
                    self.policy.authorize()
        self.accounts.member.assert_not_called()
        self.accounts.lookup.side_effect = KeyError
        with self.assertRaisesRegex(rdp_directory_policy.AdmissionDenied, "UNIX_MAPPING_NOT_FOUND"):
            self.policy.authorize()
        self.accounts.lookup.side_effect = OSError
        with self.assertRaisesRegex(rdp_directory_policy.AdmissionDenied, "DIRECTORY_LOOKUP_UNAVAILABLE"):
            self.policy.authorize()

    def test_multiuser_broker_requires_verified_context_and_fresh_mapping(self):
        processes = create_autospec(rdp_multiuser.Supervisor, instance=True, spec_set=True)
        processes.running.return_value = True
        roles = DirectoryRoles(*(f"S-1-5-21-1-2-3-{rid}" for rid in (100, 101, 102)))
        settings = BASE | {"enterprise": {"desktop_mode": "multiuser", "authentication": "active-directory"}}
        with self.assertRaises(PermissionError):
            rdp_multiuser.MultiuserBroker(processes, {SID: 1000}, roles, remote_desktop.validate(settings),
                                          directory_admission=self.policy)
        settings["enterprise"]["enable_requested"] = True
        broker = rdp_multiuser.MultiuserBroker(processes, {SID: 1000}, roles, remote_desktop.validate(settings),
                                             directory_admission=self.policy)
        fixture_logon = CredSSPLogon(SID, frozenset((roles.login, roles.terminate)), True, "kerberos", True, True)
        with self.assertRaisesRegex(PermissionError, "DIRECTORY_LOGIN_CONTEXT_REQUIRED"):
            broker.open(fixture_logon)
        processes.allocate.assert_not_called()
        first = broker.open(None)
        with self.assertRaises(PermissionError):
            broker.terminate(fixture_logon, first.identifier)
        broker.disconnect(first)
        self.accounts.active.return_value = rdp_directory_policy.AccountStatus.DISABLED
        with self.assertRaisesRegex(PermissionError, "ACCOUNT_DISABLED"):
            broker.reconnect(None, first.identifier)
        self.accounts.active.return_value = rdp_directory_policy.AccountStatus.ACTIVE
        account = self.accounts.lookup.return_value
        self.accounts.lookup.return_value = replace(account, uid=1001)
        with self.assertRaisesRegex(PermissionError, "BROKER_OWNER_MAPPING_MISMATCH"):
            broker.reconnect(None, first.identifier)
        self.accounts.lookup.return_value = account
        self.assertGreater(broker.reconnect(None, first.identifier).attachment, first.attachment)
        processes.start.assert_called_once()


class MultiuserTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.processes = create_autospec(rdp_multiuser.Supervisor, instance=True, spec_set=True)
        self.processes.running.return_value = True
        self.processes.usage.return_value = ResourceUsage(1, 2, 0)
        roles = DirectoryRoles(*(f"S-1-5-21-1-2-3-{rid}" for rid in (100, 101, 102)))
        bindings = {f"S-1-5-21-1-2-3-{uid}": uid for uid in range(1000, 1003)}
        self.peers = [CredSSPLogon(sid, frozenset((roles.login, roles.inspect, roles.terminate)),
                                  True, "kerberos", True, True) for sid in bindings]
        values = remote_desktop.validate(BASE | {
            "enterprise": {"desktop_mode": "multiuser"}, "max_connections": 4,
            "multiuser": {"disconnected_timeout": 900},
            "hypr_rdp": {"dynamic_resolution": True, "resolution": None, "maximum_resolution": "2560x1440"},
        })
        self.broker = rdp_multiuser.MultiuserBroker(self.processes, bindings, roles, values, clock=lambda: self.now)

    def test_isolation_contract_admission_and_retention(self):
        first = self.broker.open(self.peers[0], size=Size(1920, 1200))
        second = self.broker.open(self.peers[1], size=Size(2560, 1440))
        allocated = [call.args[1] for call in self.processes.allocate.call_args_list]
        for field in ("runtime", "home", "wayland_socket", "audio_socket", "clipboard_scope"):
            self.assertNotEqual(getattr(allocated[0], field), getattr(allocated[1], field))
        self.assertEqual(self.processes.start.call_args.args[1]["headless_startup_resolution"], "2560x1440")
        with self.assertRaisesRegex(ValueError, "admission budget"):
            self.broker.open(self.peers[2])
        self.assertEqual(self.broker.disconnect(first).state, SessionState.DISCONNECTED)
        with self.assertRaises(LookupError):
            self.broker.reconnect(self.peers[1], first.identifier)
        self.now = 500
        with self.assertRaises(PermissionError):
            self.broker.reconnect(replace(self.peers[0], nla_complete=False), first.identifier)
        self.broker.reconnect(self.peers[0], first.identifier)
        self.assertEqual(self.processes.start.call_count, 2)
        with self.assertRaises(ValueError):
            self.broker.activity(first)
        self.assertEqual(self.broker.overview(self.peers[1]).rows[0].identifier, second.identifier)

    def test_bad_geometry_and_crash_cleanup_retry(self):
        with self.assertRaises(ValueError):
            self.broker.open(self.peers[0], size=Size(3440, 1440))
        self.processes.allocate.assert_not_called()
        first = self.broker.open(self.peers[0])
        self.processes.running.return_value = False
        self.processes.cleanup.side_effect = OSError("fixture process still busy")
        self.broker.supervise()
        self.assertEqual(self.broker.overview(self.peers[0]).rows[0].state, SessionState.FAILED)
        self.processes.cleanup.side_effect = None
        self.broker.supervise()
        self.assertEqual(self.processes.cleanup.call_count, 2)
        self.assertEqual(self.broker.overview(self.peers[0]).rows, ())
        self.assertEqual(self.broker.lifecycle[-1].identifier, first.identifier)

    def test_concurrent_requests_cannot_overbook_budget(self):
        start = Barrier(3)

        def reserve(peer):
            start.wait(timeout=5)
            try:
                return self.broker.open(peer)
            except ValueError as exc:
                self.assertIn("admission budget", str(exc))

        with ThreadPoolExecutor(max_workers=3) as executor:
            leases = [lease for lease in executor.map(reserve, self.peers) if lease is not None]
        self.assertEqual(len(leases), 2)
        self.assertEqual(self.processes.allocate.call_count, 2)
        self.assertEqual(len({lease.owner for lease in leases}), 2)


if __name__ == "__main__":
    unittest.main()
