"""Exercise deployment failure paths without touching Docker or local state."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from argparse import Namespace

import deploy


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)
        self.current = self.state / "current"
        self.previous = self.state / "previous"
        self.args = Namespace(action="up")
        self.env = {}
        self.enterContext(patch.multiple(deploy, STATE=self.state, args=self.args, env=self.env, create=True))
        self.compose = self.enterContext(patch.object(deploy, "compose"))
        self.smoke = self.enterContext(patch.object(deploy, "smoke"))

    def test_first_release_has_no_rollback(self):
        deploy.deploy()
        self.args.action = "rollback"
        with self.assertRaises(SystemExit):
            deploy.deploy()
        self.assertFalse(self.previous.exists())

    def test_switch_back(self):
        self.current.write_text("old")
        deploy.deploy()
        new = self.current.read_text()
        self.args.action = "rollback"
        deploy.deploy()
        self.assertEqual(self.env["TR_RELEASE"], "old")
        self.assertEqual(self.current.read_text(), "old")
        self.assertEqual(self.previous.read_text(), new)

    def test_failed_smoke_restarts_last_good_images(self):
        self.current.write_text("stable")
        self.previous.write_text("earlier")
        self.smoke.side_effect = [RuntimeError("unhealthy"), None]
        with self.assertRaisesRegex(RuntimeError, "unhealthy"):
            deploy.deploy()
        self.assertEqual(self.smoke.call_count, 2)
        self.assertEqual(self.env["TR_RELEASE"], "stable")
        self.assertEqual(self.current.read_text(), "stable")
        self.assertEqual(self.previous.read_text(), "earlier")

    def test_failed_build_does_not_restart(self):
        self.current.write_text("stable")
        self.compose.side_effect = RuntimeError("build")
        with self.assertRaisesRegex(RuntimeError, "build"):
            deploy.deploy()
        self.compose.assert_called_once_with("build")
        self.assertEqual(self.current.read_text(), "stable")
