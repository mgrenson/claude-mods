"""`collect-usage link`: the shim written in a temporary folder, found through a fake `claude`.

Run: python3 -m unittest discover -s tests (from the mod folder).
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, HERE)

import collect_usage  # noqa: E402

CLI = f"{HERE}/bin/collect-usage"


def read_text(path):
    with open(path) as f:
        return f.read()


class TestLink(unittest.TestCase):
    FIXTURE = [
        {"id": "collect-usage@local", "enabled": False, "installPath": "/nonexistent"},
        {"id": "collect-usage@local", "enabled": True, "readFromFolder": HERE},
        {"id": "builtin", "enabled": True},
    ]

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = dict(os.environ)
        self.env.pop("COLLECT_USAGE_LINK_DIR", None)

    def run_cli(self, *args, env=None):
        return subprocess.run([CLI, *args], capture_output=True, text=True, env=env or self.env)

    def shim(self, *extra):
        d = f"{self.tmp.name}/bin"
        r = self.run_cli("link", "--dir", d, *extra)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), f"{d}/collect-usage")
        return f"{d}/collect-usage"

    def test_writes_executable_shim(self):
        path = self.shim()
        self.assertTrue(os.access(path, os.X_OK))
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o755)
        self.assertEqual(read_text(path).splitlines()[1], collect_usage.SHIM_MARK)
        self.assertEqual(os.listdir(os.path.dirname(path)), ["collect-usage"])
        self.shim()  # an earlier shim is replaced

    def test_env_dir(self):
        d = f"{self.tmp.name}/envbin"
        r = self.run_cli("link", env=dict(self.env, COLLECT_USAGE_LINK_DIR=d))
        self.assertEqual(r.stdout.strip(), f"{d}/collect-usage")

    def test_shim_runs_plugin_through_cache(self):
        path = self.shim()
        root = self.tmp.name
        for d in ("home", "cache", "fakebin"):
            os.makedirs(f"{root}/{d}")
        log = f"{root}/claude.log"
        with open(f"{root}/fakebin/claude", "w") as f:
            f.write(f"#!/bin/sh\necho call >> {log}\ncat <<'EOF'\n{json.dumps(self.FIXTURE)}\nEOF\n")
        os.chmod(f"{root}/fakebin/claude", 0o755)
        env = dict(self.env, HOME=f"{root}/home", XDG_CACHE_HOME=f"{root}/cache",
                   PATH=f"{root}/fakebin:{os.environ['PATH']}")
        target = f"{root}/out"

        def call():  # the plugin itself writes a shim in `target`
            return subprocess.run([path, "link", "--dir", target], capture_output=True, text=True, env=env)

        first = call()
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(first.stdout.strip(), f"{target}/collect-usage")
        self.assertEqual(read_text(log).count("call"), 1)
        self.assertEqual(read_text(f"{root}/cache/collect-usage/cli"), f"{HERE}/bin/collect-usage")
        self.assertEqual(call().returncode, 0)
        self.assertEqual(read_text(log).count("call"), 1)
        os.unlink(f"{root}/cache/collect-usage/cli")  # plugin absent
        with open(f"{root}/fakebin/claude", "w") as f:
            f.write("#!/bin/sh\necho '[]'\n")
        missing = call()
        self.assertEqual(missing.returncode, 127)
        self.assertIn("plugin not installed", missing.stderr)

    def test_other_file_needs_force(self):
        d = f"{self.tmp.name}/bin"
        os.makedirs(d)
        with open(f"{d}/collect-usage", "w") as f:
            f.write("#!/bin/sh\necho mine\n")
        r = self.run_cli("link", "--dir", d)
        self.assertEqual(r.returncode, 2)
        self.assertIn("--force", r.stderr)
        self.assertIn("echo mine", read_text(f"{d}/collect-usage"))
        self.assertEqual(self.run_cli("link", "--dir", d, "--force").returncode, 0)
        self.assertEqual(read_text(f"{d}/collect-usage"), collect_usage.SHIM)

    def test_symlink_replaced(self):
        d = f"{self.tmp.name}/bin"
        os.makedirs(d)
        os.symlink(CLI, f"{d}/collect-usage")
        self.shim()
        self.assertFalse(os.path.islink(f"{d}/collect-usage"))
        self.assertEqual(read_text(f"{d}/collect-usage"), collect_usage.SHIM)
        self.assertTrue(os.path.exists(CLI))


if __name__ == "__main__":
    unittest.main()
