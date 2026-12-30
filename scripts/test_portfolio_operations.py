"""Exercise the portfolio jobs with no hosting account, remote writes or internet."""
import contextlib
import importlib.util
import json
from pathlib import Path
import socket
import sys
import tempfile
import types
import unittest
from unittest.mock import call, patch

import portfolio_deploy_ci as deploy
import portfolio_editorial_preview as preview
import portfolio_transport as transport
from test_portfolio_deploy_ci import BRIDGE, SHA, RID

OLD = "a" * 40
OLD_ROUTER = BRIDGE + deploy.make_block(OLD, OLD[:12])
TAG = b'<meta name="portfolio-release" content="' + SHA.encode() + b'">'


class Reports(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(contextlib.chdir(temp))
        self.enterContext(patch("builtins.print"))

    def stub(self, module, name, **opts):
        return self.enterContext(patch.object(module, name, **opts))


class VersionGate(Reports):
    def setUp(self):
        super().setUp()
        self.stub(deploy, "read_source", return_value=(SHA, {}))
        self.stub(deploy, "release_files", return_value=(RID, {"index.html": TAG}))
        self.get = self.stub(deploy, "get", return_value=(200, TAG.replace(SHA.encode(), OLD.encode())))
        self.mir = self.stub(deploy, "mir_smoke", return_value={})
        self.personal = self.stub(deploy, "production_smoke", return_value={})
        self.git = self.stub(deploy, "git", return_value=SHA + "\trefs/heads/main")
        self.connect = self.stub(deploy, "connect")
        self.remote = self.connect.return_value.__enter__.return_value
        self.remote.read.return_value = OLD_ROUTER
        self.upload = self.stub(deploy, "upload_release", return_value="release")
        self.stub(deploy, "release_smoke", return_value={})

    def report(self):
        return json.loads(Path("portfolio_deploy_report.json").read_text())

    def publish(self):
        deploy.main(publish=True, expected_main=SHA)

    def test_no_changes_no_ssh_even_in_publish_mode(self):
        self.get.return_value = (200, TAG)
        self.publish()
        self.personal.assert_called_once()
        self.connect.assert_not_called()
        self.assertEqual(self.report()["phase"], "unchanged")
        self.assertEqual(self.report()["ssh_attempts"], 0)

    def test_health_check_never_writes_on_difference(self):
        deploy.main()
        self.connect.assert_not_called()
        self.assertEqual(self.report()["phase"], "change_detected")

    def test_http_failure_or_ambiguous_marker_cannot_trigger_ssh(self):
        for response in [(503, TAG), (200, b""), (200, TAG + TAG), (200, TAG.upper())]:
            self.get.return_value = response
            with self.subTest(response=response), self.assertRaises(deploy.shared.Stop):
                self.publish()
        self.connect.assert_not_called()

    def test_mir_failure_stops_before_ssh(self):
        self.mir.side_effect = deploy.shared.Stop("MIR unavailable")
        with self.assertRaises(deploy.shared.Stop):
            self.publish()
        self.connect.assert_not_called()

    def test_changed_main_or_wrong_checked_commit_stops_before_ssh(self):
        with self.assertRaises(deploy.shared.Stop):
            deploy.main(publish=True, expected_main=OLD)
        self.git.return_value = OLD + "\trefs/heads/main"
        with self.assertRaises(deploy.shared.Stop):
            self.publish()
        self.connect.assert_not_called()

    def test_changed_tip_during_staging_aborts_before_router_switch(self):
        self.git.side_effect = [SHA + "\trefs/heads/main", OLD + "\trefs/heads/main"]
        with self.assertRaises(deploy.shared.Stop):
            self.publish()
        self.remote.atomic_replace.assert_not_called()

    def test_router_disagreement_never_uploads(self):
        self.remote.read.return_value = BRIDGE + deploy.make_block("b" * 40, "b" * 12)
        with self.assertRaises(deploy.shared.Stop):
            self.publish()
        self.upload.assert_not_called()
        self.remote.atomic_replace.assert_not_called()

    def test_new_main_preserves_mir_and_switches_once(self):
        new_router = BRIDGE + deploy.make_block(SHA, RID)
        self.remote.read.side_effect = [OLD_ROUTER, new_router]
        self.publish()
        self.remote.lock.assert_called_once()
        self.remote.atomic_replace.assert_called_once_with(deploy.ROUTER, new_router, OLD_ROUTER)
        self.assertEqual(self.report()["phase"], "active")
        self.assertEqual(self.mir.call_count, 3)

    def test_post_activation_failure_rolls_back_exact_router(self):
        new_router = BRIDGE + deploy.make_block(SHA, RID)
        self.remote.read.side_effect = [OLD_ROUTER, new_router]
        self.personal.side_effect = deploy.shared.Stop("route failed")
        with self.assertRaises(deploy.shared.Stop):
            self.publish()
        self.assertEqual(self.remote.atomic_replace.call_args_list, [
            call(deploy.ROUTER, new_router, OLD_ROUTER), call(deploy.ROUTER, OLD_ROUTER, new_router)])
        self.assertEqual(self.report()["phase"], "rolled_back")
        self.connect.assert_called_once()


class PreviewGate(Reports):
    def setUp(self):
        super().setUp()
        self.stub(preview, "load_release", return_value=(SHA, {"index.html": b"page", "avatar-yeop.jpg": b"jpg"}))
        self.get = self.stub(preview, "get")
        self.connect = self.stub(preview, "connect")
        self.baseline = [(200, TAG, "text/html"), (200, b'name="yeop-release"', "text/html")]

    def test_same_preview_skips_all_sftp(self):
        self.get.side_effect = self.baseline + [(200, b"page", "text/html"), (200, b"jpg", "image/jpeg")]
        preview.main(publish=True)
        self.assertEqual(json.loads(preview.REPORT.read_text())["state"], "unchanged")
        self.connect.assert_not_called()

    def test_changed_portrait_only_signals_change(self):
        self.get.side_effect = self.baseline + [(200, b"page", "text/html"), (200, b"old", "image/jpeg")]
        preview.main()
        self.assertEqual(json.loads(preview.REPORT.read_text())["state"], "change_detected")
        self.connect.assert_not_called()

    def test_preview_write_is_isolated_and_preserves_router(self):
        self.stub(preview, "checked_git", return_value=SHA + "\trefs/heads/review/simplified")
        remote = self.connect.return_value.__enter__.return_value
        remote.read.side_effect = [BRIDGE, b"old", b"page", b"jpg", b"jpg", BRIDGE]
        baseline = [(200, TAG, "text/html"), (200, b'name="yeop-release" content="same"', "text/html")]
        self.get.side_effect = (baseline + [(200, b"old", "text/html"), (200, b"jpg", "image/jpeg"),
                                           (200, b"page", "text/html"), (200, b"jpg", "image/jpeg")] + baseline)
        preview.main(publish=True)
        remote.atomic_replace.assert_called_once_with(preview.RELEASE + "/index.html", b"page", b"old")
        self.assertEqual(json.loads(preview.REPORT.read_text())["state"], "published")

    def test_unavailable_preview_stops_before_ssh(self):
        self.get.side_effect = self.baseline + [(503, b"", "text/html")]
        with self.assertRaises(preview.Stop):
            preview.main(publish=True)
        self.connect.assert_not_called()


class HandshakeTests(unittest.TestCase):
    class SSHException(Exception):
        pass

    def setUp(self):
        self.enterContext(patch.dict(sys.modules, paramiko=types.SimpleNamespace(SSHException=self.SSHException)))
        self.sleep = self.enterContext(patch.object(transport.time, "sleep"))
        self.factory = self.enterContext(patch.object(transport, "Remote"))
        self.client = self.factory.return_value
        self.client.t.remote_version = ""
        self.banner = self.SSHException("Error reading SSH protocol banner")
        self.report = {}

    def test_retry_transient_errors_then_use_session_once(self):
        self.client.__enter__.side_effect = [self.banner, ConnectionResetError(), TimeoutError(), "ready"]
        with transport.connect(self.report) as session:
            self.assertEqual(session, "ready")
        self.assertEqual(self.sleep.call_args_list, [call(5), call(15), call(30)])
        self.assertEqual(self.report["ssh_attempts"], 4)
        self.assertEqual(self.client.__exit__.call_count, 4)

    def test_bounded_retries_fail_visibly(self):
        self.client.__enter__.side_effect = self.banner
        with self.assertRaises(self.SSHException), transport.connect(self.report):
            self.fail("unexpected connection")
        self.assertEqual(self.sleep.call_count, 3)
        self.assertEqual(self.factory.call_count, 4)

    def test_no_retry_on_trust_auth_or_post_banner_errors(self):
        for phase, error in [("", deploy.shared.Stop("host key mismatch")),
                             ("", self.SSHException("authentication failed")),
                             ("SSH-2.0", TimeoutError()), ("SSH-2.0", EOFError())]:
            self.client.t.remote_version = phase
            self.client.__enter__.side_effect = error
            with self.subTest(error=error), self.assertRaises(type(error)), transport.connect(self.report):
                self.fail("unexpected connection")
            self.assertEqual(self.report["ssh_attempts"], 1)
        self.sleep.assert_not_called()

    def test_no_retry_after_entering_session(self):
        with self.assertRaises(ConnectionResetError), transport.connect(self.report):
            raise ConnectionResetError("interrupted operation")
        self.factory.assert_called_once()
        self.sleep.assert_not_called()


@unittest.skipUnless(importlib.util.find_spec("paramiko"), "CI push installs the pinned SFTP library")
class LocalBannerEOF(unittest.TestCase):
    def test_real_paramiko_peer_closes_before_banner(self):
        import paramiko

        with contextlib.ExitStack() as stack:
            def closed_peer(*args, **kwargs):
                client, peer = socket.socketpair()
                stack.enter_context(client)
                stack.enter_context(peer)
                peer.shutdown(socket.SHUT_WR)
                return client

            stack.enter_context(patch.object(socket, "create_connection", side_effect=closed_peer))
            sleep = stack.enter_context(patch.object(transport.time, "sleep"))
            stack.enter_context(patch("paramiko.Transport.auth_password", side_effect=AssertionError("unexpected auth")))
            report = {}
            with self.assertLogs("paramiko.transport", level="ERROR"), self.assertRaisesRegex(
                paramiko.SSHException, "Error reading SSH protocol banner"
            ), transport.connect(report):
                self.fail("unexpected connection")
            self.assertEqual(report["ssh_attempts"], 4)
            self.assertEqual(sleep.call_count, 3)
