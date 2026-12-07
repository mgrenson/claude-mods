"""plugin_data: id lookup, order of the dirs, move of the legacy dir. Everything happens in a temporary folder.

Run: python3 -m unittest discover -s tests (from the plugin folder).
"""
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, HERE)

import plugin_data as pd  # noqa: E402


class PluginData(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = dict(os.environ)
        self.config = os.path.join(self.tmp.name, "claude")
        os.makedirs(os.path.join(self.config, "plugins"))
        os.environ["CLAUDE_CONFIG_DIR"] = self.config
        os.environ["HOME"] = self.tmp.name
        os.environ.pop("CLAUDE_PLUGIN_DATA", None)
        self.legacy = os.path.join(self.tmp.name, "legacy")

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.env)
        self.tmp.cleanup()

    def install(self, *ids):
        with open(os.path.join(self.config, "plugins", "installed_plugins.json"), "w") as handle:
            json.dump({"version": 2, "plugins": {key: [{"scope": "user"}] for key in ids}}, handle)

    def data(self, name):
        return os.path.join(self.config, "plugins", "data", name)

    def fill(self, folder, **files):
        os.makedirs(folder, exist_ok=True)
        for name, text in files.items():
            with open(os.path.join(folder, name), "w") as handle:
                handle.write(text)

    def test_config_dir(self):
        self.assertEqual(pd.config_dir(), self.config)
        del os.environ["CLAUDE_CONFIG_DIR"]
        self.assertEqual(pd.config_dir(), os.path.join(self.tmp.name, ".claude"))

    def test_plugin_id(self):
        self.assertIsNone(pd.plugin_id("task-status"))  # no file
        self.install("task-status-odoo-ps@odoo-ps-mods", "task-status@odoo-ps-mods")
        self.assertEqual(pd.plugin_id("task-status"), "task-status@odoo-ps-mods")
        self.assertIsNone(pd.plugin_id("task"))
        self.install("x@zz", "x@aa")
        self.assertEqual(pd.plugin_id("x"), "x@aa")

    def test_plugin_id_bad_file(self):
        with open(os.path.join(self.config, "plugins", "installed_plugins.json"), "w") as handle:
            handle.write("{not json")
        self.assertIsNone(pd.plugin_id("x"))

    def test_sanitize(self):
        self.install("task-status@odoo-ps mods.v2")
        self.assertEqual(pd.data_dir("task-status"), self.data("task-status-odoo-ps-mods-v2"))

    def test_order(self):
        os.environ["CLAUDE_PLUGIN_DATA"] = "/inline/data"
        self.assertEqual(pd.data_dir("a", self.legacy), "/inline/data")  # not installed
        self.install("a@odoo-ps-mods")
        self.assertEqual(pd.data_dir("a", self.legacy), self.data("a-odoo-ps-mods"))  # installed id wins
        del os.environ["CLAUDE_PLUGIN_DATA"]
        self.install()
        self.assertEqual(pd.data_dir("a", self.legacy), self.legacy)
        self.assertEqual(pd.data_dir("a"), self.data("a"))

    def test_migrate_db_and_wal(self):
        self.fill(self.legacy, **{"s.db": "1", "s.db-wal": "2", "s.db-shm": "3"})
        target = os.path.join(self.tmp.name, "target")
        self.assertEqual(pd.migrate(self.legacy, target), [])
        self.assertEqual(sorted(os.listdir(target)), ["s.db", "s.db-shm", "s.db-wal"])
        self.assertFalse(os.path.exists(self.legacy))
        with open(os.path.join(target, "s.db-wal")) as handle:
            self.assertEqual(handle.read(), "2")

    def test_migrate_conflict(self):
        target = os.path.join(self.tmp.name, "target")
        self.fill(self.legacy, a="old", b="old")
        self.fill(target, a="new")
        self.assertEqual(pd.migrate(self.legacy, target), ["a"])
        self.assertEqual(os.listdir(self.legacy), ["a"])
        with open(os.path.join(target, "a")) as handle:
            self.assertEqual(handle.read(), "new")
        self.assertTrue(os.path.exists(os.path.join(target, "b")))

    def test_migrate_idempotent_and_empty(self):
        target = os.path.join(self.tmp.name, "target")
        self.assertEqual(pd.migrate(self.legacy, target), [])  # no legacy
        self.assertFalse(os.path.exists(target))
        self.fill(self.legacy, a="1")
        pd.migrate(self.legacy, target)
        self.assertEqual(pd.migrate(self.legacy, target), [])
        os.makedirs(self.legacy)  # empty legacy: removed
        pd.migrate(self.legacy, target)
        self.assertFalse(os.path.exists(self.legacy))
        self.assertEqual(os.listdir(target), ["a"])

    def test_ensure(self):
        self.install("a@odoo-ps-mods")
        self.fill(self.legacy, a="1")
        target = pd.ensure("a", self.legacy)
        self.assertEqual(target, self.data("a-odoo-ps-mods"))
        self.assertEqual(os.listdir(target), ["a"])
        self.assertFalse(os.path.exists(self.legacy))
        self.assertEqual(pd.ensure("a", self.legacy), target)

    def test_ensure_legacy_is_target(self):
        self.fill(self.legacy, a="1")
        self.assertEqual(pd.ensure("a", self.legacy), self.legacy)
        self.assertEqual(os.listdir(self.legacy), ["a"])

    def test_ensure_error(self):
        blocker = os.path.join(self.tmp.name, "file")
        open(blocker, "w").close()
        os.environ["CLAUDE_PLUGIN_DATA"] = os.path.join(blocker, "sub")
        with self.assertRaises(OSError):
            pd.ensure("a", self.legacy)

    def test_cli_unwritable_state_dir(self):
        import subprocess
        blocker = os.path.join(self.tmp.name, "file")
        open(blocker, "w").close()
        env = dict(os.environ, CLAUDE_PLUGIN_DATA=os.path.join(blocker, "sub"))
        env.pop("SESSION_LABELS_DIR", None)
        run = subprocess.run([sys.executable, os.path.join(HERE, "session_labels.py"), "db"], env=env,
                             capture_output=True, text=True)
        self.assertEqual(run.returncode, 1)
        self.assertEqual(len(run.stderr.strip().splitlines()), 1)
        self.assertIn("session-labels: cannot use the state dir", run.stderr)

    def test_cli_db_in_plugin_data(self):
        import subprocess
        self.install("session-labels@odoo-ps-mods")
        env = dict(os.environ, XDG_STATE_HOME=os.path.join(self.tmp.name, "state"))
        env.pop("SESSION_LABELS_DIR", None)
        run = subprocess.run([sys.executable, os.path.join(HERE, "session_labels.py"), "db"], env=env,
                             capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(run.stdout.strip(), os.path.join(self.data("session-labels-odoo-ps-mods"), "session-labels.db"))

    def run_config_dir(self, **extra):
        import subprocess
        env = dict(os.environ)
        env.pop("SESSION_LABELS_CONFIG", None)
        env.update(extra)
        return subprocess.run([sys.executable, os.path.join(HERE, "session_labels.py"), "config-dir"], env=env,
                              capture_output=True, text=True)

    def test_cli_config_dir_env(self):
        folder = os.path.join(self.tmp.name, "conf")
        run = self.run_config_dir(SESSION_LABELS_CONFIG=folder)
        self.assertEqual((run.returncode, run.stdout.strip()), (0, folder))

    def test_cli_config_dir_installed(self):
        self.install("session-labels@odoo-ps-mods")
        run = self.run_config_dir()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(run.stdout.strip(), os.path.join(self.data("session-labels-odoo-ps-mods"), "config"))

    def test_cli_config_dir_unusable(self):
        self.install("session-labels@odoo-ps-mods")
        os.makedirs(os.path.join(self.config, "plugins", "data"))
        open(self.data("session-labels-odoo-ps-mods"), "w").close()  # the data dir is a file
        run = self.run_config_dir()
        self.assertEqual(run.returncode, 1)
        self.assertEqual(run.stdout, "")
        self.assertIn("cannot use the config dir", run.stderr)

    def test_settings_dir_installed(self):
        self.install("session-labels@odoo-ps-mods")
        legacy = os.path.join(self.tmp.name, "cfg")
        got = pd.settings_dir("session-labels", legacy)
        self.assertEqual(got, os.path.join(self.data("session-labels-odoo-ps-mods"), "config"))
        self.assertTrue(os.path.isdir(got))
        self.assertFalse(os.path.exists(legacy))

    def test_settings_dir_plugin_data_env(self):
        os.environ["CLAUDE_PLUGIN_DATA"] = os.path.join(self.tmp.name, "pd")
        got = pd.settings_dir("session-labels", self.legacy)
        self.assertEqual(got, os.path.join(self.tmp.name, "pd", "config"))
        self.assertTrue(os.path.isdir(got))

    def test_settings_dir_neither(self):
        self.assertEqual(pd.settings_dir("session-labels", self.legacy), self.legacy)
        self.assertFalse(os.path.exists(self.legacy))
        self.assertFalse(os.path.exists(os.path.join(self.config, "plugins", "data")))

    def test_settings_dir_migrates(self):
        self.install("session-labels@odoo-ps-mods")
        self.fill(self.legacy, **{"a.conf": "A"})
        self.fill(os.path.join(self.legacy, "sub"), **{"b.conf": "B"})
        got = pd.settings_dir("session-labels", self.legacy)
        self.assertEqual(sorted(os.listdir(got)), ["a.conf", "sub"])
        self.assertEqual(open(os.path.join(got, "sub", "b.conf")).read(), "B")
        self.assertFalse(os.path.exists(self.legacy))
        self.assertEqual(pd.settings_dir("session-labels", self.legacy), got)  # idempotent
        self.assertEqual(open(os.path.join(got, "a.conf")).read(), "A")

    def test_settings_dir_error(self):
        os.environ["CLAUDE_PLUGIN_DATA"] = os.path.join(self.tmp.name, "pd")
        self.fill(os.path.join(self.tmp.name, "pd"), config="file")
        with self.assertRaises(OSError):
            pd.settings_dir("session-labels", self.legacy)


if __name__ == "__main__":
    unittest.main()
