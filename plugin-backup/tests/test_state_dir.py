"""state_dir / db_path: $PLUGIN_BACKUP_DB, plugin data dir, move of the legacy dir, CLI on an unusable dir.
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

import plugin_backup  # noqa: E402


class StateDir(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = dict(os.environ)
        root = self.tmp.name
        self.config = os.path.join(root, "claude")
        os.makedirs(os.path.join(self.config, "plugins"))
        self.xdg = os.path.join(root, "xdg")
        os.environ.update(CLAUDE_CONFIG_DIR=self.config, HOME=root, XDG_STATE_HOME=self.xdg)
        for key in ("PLUGIN_BACKUP_DB", "CLAUDE_PLUGIN_DATA"):
            os.environ.pop(key, None)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.env)
        self.tmp.cleanup()

    def install(self, *ids):
        with open(os.path.join(self.config, "plugins", "installed_plugins.json"), "w") as handle:
            json.dump({"version": 2, "plugins": {key: [{"scope": "user"}] for key in ids}}, handle)

    def test_env_db_wins(self):
        path = os.path.join(self.tmp.name, "a", "x.db")
        os.environ["PLUGIN_BACKUP_DB"] = path
        self.assertEqual(plugin_backup.db_path(), path)

    def test_plugin_data_dir(self):
        # the decoy plugin-backup-x@m must not match: the part before @ is compared whole
        self.install("plugin-backup-x@m", "plugin-backup@market")
        folder = os.path.join(self.config, "plugins", "data", "plugin-backup-market")
        self.assertEqual(plugin_backup.db_path(), os.path.join(folder, "plugin-backup.db"))
        self.assertTrue(os.path.isdir(folder))

    def test_legacy_moved_with_lock_beside_base(self):
        self.install("plugin-backup@market")
        legacy = os.path.join(self.xdg, "plugin-backup")
        os.makedirs(legacy)
        with open(os.path.join(legacy, "plugin-backup.db"), "w") as handle:
            handle.write("x")
        path = plugin_backup.db_path()
        self.assertTrue(os.path.isfile(path))
        self.assertFalse(os.path.exists(legacy))
        self.assertEqual(os.path.dirname(path), os.path.join(self.config, "plugins", "data", "plugin-backup-market"))

    def test_timer_log_in_data_dir(self):
        self.install("plugin-backup@market")
        self.assertEqual(plugin_backup.timer_log_path(),
                         os.path.join(self.config, "plugins", "data", "plugin-backup-market", "timer.log"))

    def test_cli_unusable_dir(self):
        blocker = os.path.join(self.tmp.name, "file")
        with open(blocker, "w"):
            pass
        os.environ["CLAUDE_PLUGIN_DATA"] = os.path.join(blocker, "sub")  # parent is a file
        done = subprocess.run([sys.executable, os.path.join(HERE, "plugin_backup.py"), "list"],
                              capture_output=True, text=True, env=os.environ)
        self.assertEqual(done.returncode, 1)
        self.assertTrue(done.stderr.startswith("plugin-backup: cannot use the state dir"))
        self.assertEqual(len(done.stderr.strip().splitlines()), 1)


if __name__ == "__main__":
    unittest.main()
