"""state_dir and config.user_dir: $COLLECT_USAGE_DIR, plugin data dir, move of the legacy dir, CLI on an unwritable dir.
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

import config  # noqa: E402
import store  # noqa: E402


class StateDir(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = dict(os.environ)
        root = self.tmp.name
        self.config = os.path.join(root, "claude")
        os.makedirs(os.path.join(self.config, "plugins"))
        self.xdg = os.path.join(root, "xdg")
        os.environ.update(CLAUDE_CONFIG_DIR=self.config, HOME=root, XDG_STATE_HOME=self.xdg)
        for key in ("COLLECT_USAGE_DIR", "CLAUDE_PLUGIN_DATA"):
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
        os.environ["COLLECT_USAGE_DIR"] = folder
        self.assertEqual(store.state_dir(), folder)
        self.assertTrue(os.path.isdir(folder))

    def test_plugin_data_dir(self):
        # the decoy collect-usage-x@m must not match: the part before @ is compared whole
        self.install("collect-usage-x@m", "collect-usage@market")
        folder = store.state_dir()
        self.assertEqual(folder, os.path.join(self.config, "plugins", "data", "collect-usage-market"))
        self.assertTrue(os.path.isdir(folder))

    def test_legacy_moved(self):
        self.install("collect-usage@market")
        legacy = os.path.join(self.xdg, "collect-usage")
        os.makedirs(legacy)
        with open(os.path.join(legacy, "collect-usage.db"), "w") as handle:
            handle.write("x")
        folder = store.state_dir()
        self.assertTrue(os.path.isfile(os.path.join(folder, "collect-usage.db")))
        self.assertFalse(os.path.exists(legacy))

    def test_cli_unwritable_dir(self):
        blocker = os.path.join(self.tmp.name, "file")
        with open(blocker, "w"):
            pass
        os.environ["COLLECT_USAGE_DIR"] = os.path.join(blocker, "sub")  # parent is a file
        done = subprocess.run([sys.executable, os.path.join(HERE, "collect_usage.py"), "report"],
                              capture_output=True, text=True, env=os.environ)
        self.assertEqual(done.returncode, 1)
        self.assertTrue(done.stderr.startswith("collect-usage: cannot use the state dir"))
        self.assertEqual(len(done.stderr.strip().splitlines()), 1)


class ConfigDir(StateDir):
    """config.user_dir: $COLLECT_USAGE_CONFIG, `<plugin data dir>/config`, move of the legacy dir, unusable dir."""

    def setUp(self):
        super().setUp()
        self.xdg_config = os.path.join(self.tmp.name, "xdgconf")
        os.environ["XDG_CONFIG_HOME"] = self.xdg_config
        os.environ.pop("COLLECT_USAGE_CONFIG", None)
        config._warned.clear()

    def tearDown(self):
        config._warned.clear()
        super().tearDown()

    def data(self):
        return os.path.join(self.config, "plugins", "data", "collect-usage-market")

    def run_cli(self):
        return subprocess.run([sys.executable, os.path.join(HERE, "collect_usage.py"), "config-dir"],
                              capture_output=True, text=True, env=os.environ)

    def test_env_override(self):
        os.environ["COLLECT_USAGE_CONFIG"] = "/some/where"
        self.assertEqual(config.user_dir(), "/some/where")

    def test_installed_plugin(self):
        self.install("collect-usage-x@m", "collect-usage@market")
        folder = config.user_dir()
        self.assertEqual(folder, os.path.join(self.data(), "config"))
        self.assertTrue(os.path.isdir(folder))

    def test_decoy_only(self):
        self.install("collect-usage-x@m")
        self.assertEqual(config.user_dir(), os.path.join(self.xdg_config, "collect-usage"))

    def test_legacy_moved(self):
        self.install("collect-usage@market")
        legacy = os.path.join(self.xdg_config, "collect-usage")
        os.makedirs(legacy)
        with open(os.path.join(legacy, "prices.yaml"), "w") as handle:
            handle.write("models:\n  m: [1, 2, 3, 4, 5]\n")
        moved = os.path.join(self.data(), "config", "prices.yaml")
        self.assertEqual(config.path("prices.yaml"), moved)
        self.assertTrue(os.path.isfile(moved))
        self.assertFalse(os.path.exists(legacy))

    def test_unusable_dir(self):
        self.install("collect-usage@market")
        os.makedirs(os.path.dirname(self.data()))
        with open(self.data(), "w"):
            pass  # the data dir is a file
        done = self.run_cli()
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("cannot use the config dir", done.stderr)
        self.assertEqual(config.user_dir(), os.devnull)
        self.assertEqual(config.user_dir(), os.devnull)
        self.assertEqual(config.path("prices.yaml"), os.path.join(config.MOD, "prices.yaml"))

    def test_cli_prints_dir(self):
        self.install("collect-usage@market")
        done = self.run_cli()
        self.assertEqual(done.returncode, 0)
        self.assertEqual(done.stdout.strip(), os.path.join(self.data(), "config"))


if __name__ == "__main__":
    unittest.main()
