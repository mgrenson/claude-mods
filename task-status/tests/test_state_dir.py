"""state_dir: $TASK_STATUS_DIR, plugin data dir, move of the legacy dir, CLI on an unwritable dir.
Everything happens in a temporary folder.

Run: python3 -m unittest discover -s tests (from the plugin folder).
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, HERE)

import task_status as ts  # noqa: E402


class StateDir(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = dict(os.environ)
        root = self.tmp.name
        self.config = os.path.join(root, "claude")
        os.makedirs(os.path.join(self.config, "plugins"))
        self.xdg = os.path.join(root, "xdg")
        os.environ.update(CLAUDE_CONFIG_DIR=self.config, HOME=root, XDG_STATE_HOME=self.xdg)
        for key in ("TASK_STATUS_DIR", "CLAUDE_PLUGIN_DATA"):
            os.environ.pop(key, None)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.env)
        self.tmp.cleanup()

    def install(self, *ids):
        with open(os.path.join(self.config, "plugins", "installed_plugins.json"), "w") as handle:
            json.dump({"version": 2, "plugins": {key: [{"scope": "user"}] for key in ids}}, handle)

    def test_env_dir_created(self):
        folder = os.path.join(self.tmp.name, "a", "b")
        os.environ["TASK_STATUS_DIR"] = folder
        self.assertEqual(ts.state_dir(), folder)
        self.assertTrue(os.path.isdir(folder))

    def test_plugin_data_dir(self):
        # task-status-odoo-ps@x must not match: the part before @ is compared whole
        self.install("task-status-odoo-ps@market", "task-status@market")
        folder = ts.state_dir()
        self.assertEqual(folder, os.path.join(self.config, "plugins", "data", "task-status-market"))
        self.assertTrue(os.path.isdir(folder))

    def test_legacy_moved(self):
        self.install("task-status@market")
        legacy = os.path.join(self.xdg, "task-status")
        os.makedirs(legacy)
        with open(os.path.join(legacy, "task-status.db"), "w") as handle:
            handle.write("x")
        folder = ts.state_dir()
        self.assertTrue(os.path.isfile(os.path.join(folder, "task-status.db")))
        self.assertFalse(os.path.exists(legacy))

    def test_cli_unwritable_dir(self):
        blocker = os.path.join(self.tmp.name, "file")
        with open(blocker, "w"):
            pass
        os.environ["TASK_STATUS_DIR"] = os.path.join(blocker, "sub")  # parent is a file
        done = subprocess.run([sys.executable, os.path.join(HERE, "task_status.py"), "list"],
                              capture_output=True, text=True, env=os.environ)
        self.assertEqual(done.returncode, 1)
        self.assertTrue(done.stderr.startswith("task-status: cannot use the state dir"))
        self.assertEqual(len(done.stderr.strip().splitlines()), 1)


class ConfigDir(StateDir):
    """config_dir: $TASK_STATUS_CONFIG, `<plugin data dir>/config`, move of the legacy dir, unusable dir."""

    def setUp(self):
        super().setUp()
        self.xdg_config = os.path.join(self.tmp.name, "xdgconf")
        os.environ["XDG_CONFIG_HOME"] = self.xdg_config
        os.environ.pop("TASK_STATUS_CONFIG", None)
        ts._warned.clear()

    def tearDown(self):
        ts._warned.clear()
        super().tearDown()

    def data(self):
        return os.path.join(self.config, "plugins", "data", "task-status-market")

    def test_env_override(self):
        os.environ["TASK_STATUS_CONFIG"] = "/some/where"
        self.assertEqual(ts.config_dir(), "/some/where")

    def test_installed_plugin(self):
        self.install("task-status-odoo-ps@m", "task-status@market")
        folder = ts.config_dir()
        self.assertEqual(folder, os.path.join(self.data(), "config"))
        self.assertTrue(os.path.isdir(folder))

    def test_decoy_only(self):
        self.install("task-status-odoo-ps@m")
        self.assertEqual(ts.config_dir(), os.path.join(self.xdg_config, "task-status"))

    def test_legacy_moved(self):
        self.install("task-status@market")
        legacy = os.path.join(self.xdg_config, "task-status")
        os.makedirs(os.path.join(legacy, "profiles"))
        with open(os.path.join(legacy, "profiles", "home.yaml"), "w") as handle:
            handle.write("phases: []\n")
        with open(os.path.join(legacy, "keys.conf"), "w") as handle:
            handle.write("profile home/* home\n")
        folder = ts.config_dir()
        self.assertTrue(os.path.isfile(os.path.join(folder, "profiles", "home.yaml")))
        self.assertFalse(os.path.exists(legacy))
        self.assertEqual(ts.keys_conf()[1], [("home/*", "home")])
        self.assertEqual(ts.profile_dirs()[0], os.path.join(folder, "profiles"))

    def test_unusable_dir(self):
        self.install("task-status@market")
        os.makedirs(os.path.dirname(self.data()))
        with open(self.data(), "w"):
            pass  # the data dir is a file
        done = subprocess.run([sys.executable, os.path.join(HERE, "task_status.py"), "config-dir"],
                              capture_output=True, text=True, env=os.environ)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("cannot use the config dir", done.stderr)
        self.assertEqual(ts.config_dir(), os.devnull)
        self.assertEqual(ts.config_dir(), os.devnull)
        self.assertEqual(ts.keys_conf(), ([], []))

    def test_cli_prints_dir(self):
        self.install("task-status@market")
        done = subprocess.run([sys.executable, os.path.join(HERE, "task_status.py"), "config-dir"],
                              capture_output=True, text=True, env=os.environ)
        self.assertEqual(done.stdout.strip(), os.path.join(self.data(), "config"))


if __name__ == "__main__":
    unittest.main()
