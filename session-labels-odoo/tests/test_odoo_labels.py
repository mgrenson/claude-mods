"""session-labels-odoo (odoo_labels.py): conf, resolve by name / worktree / cwd, archives, state.

Run: python3 -m unittest discover -s tests (from the mod folder). Everything happens in a temporary folder.
"""
import json
import os
import subprocess
from unittest import mock
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))

import odoo_labels as odoo  # noqa: E402

SESSION = r"^(?:\[(?P<task_id>\d+)\]\s*)?(?P<client>[a-z0-9-]+)\s*:"  # task optional


def touch(path, text=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


class TestOdoo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.conf = touch(f"{self.dir}/odoo.conf", "\n".join([
            "# comment",
            f"task {self.dir}/clients/{{client}}/tasks/{{task_id}}-*.md",
            f"archive {self.dir}/clients/{{client}}/tasks/archive/{{task_id}}-*.md",
            f"archive {self.dir}/clients/{{client}}/tasks/archive/{{task_id}}.md",
            f"worktree {self.dir}/worktrees/*-{{task_id}}",
            f"session {SESSION}",
            "project clients/{client}",
            f"client_file {self.dir}/clients/{{client}}/CLAUDE.md",
            "client_var version ODOO_VERSION",
            "client_var flow UAT_FLOW",
        ]) + "\n")
        self.settings = odoo.conf(self.conf)
        self.task = touch(f"{self.dir}/clients/acme/tasks/1234567-big-feature.md",
                          "---\nphases:\n---\n# 1234567 (v2) - Big feature\n")
        self.old = touch(f"{self.dir}/clients/acme/tasks/archive/7654321.md", "# Old one\n")

    def test_conf(self):
        self.assertEqual(self.settings["session"], SESSION)
        self.assertEqual(len(self.settings["archive"]), 2)
        self.assertEqual(odoo.conf(f"{self.dir}/none.conf"), {})
        self.assertEqual(odoo.conf(touch(f"{self.dir}/partial.conf", "worktree ~/wt/*-{task_id}\n")), {})
        self.assertEqual(odoo.state({"project": "clients/acme"}, {}), {})
        self.assertEqual(self.settings["client_var"], {"version": "ODOO_VERSION", "flow": "UAT_FLOW"})

    def test_state(self):
        touch(f"{self.dir}/clients/acme/CLAUDE.md", "# acme\n- ODOO_VERSION : odoo18\n- UAT_FLOW : staging\n")
        url = "https://www.odoo.com/odoo/project.task/1234567"
        self.assertEqual(odoo.state({"project": "clients/acme", "task": "clients/acme/1234567"}, self.settings),
                         {"client": "acme", "version": "18.0", "flow": "staging", "taskId": "1234567",
                          "links": [{"label": "Task", "href": url, "text": "#1234567"}]})
        # session of the client without task: no link, no worktree
        self.assertEqual(odoo.state({"project": "clients/acme"}, self.settings),
                         {"client": "acme", "version": "18.0", "flow": "staging", "links": []})
        self.assertEqual(odoo.state({"project": "clients/other"}, self.settings), {})  # not a client folder
        self.assertEqual(odoo.state({"project": "shared/x", "task": "shared/x"}, self.settings), {})
        self.assertNotIn("taskId", odoo.state({"project": "clients/acme", "task": "clients/acme/x"}, self.settings))

    def test_state_worktree_branch(self):
        wt = f"{self.dir}/worktrees/acme-repo-1234567"
        subprocess.run(["git", "init", "-q", "-b", "acme-1234567-feature", wt], check=True)
        got = odoo.state({"project": "clients/acme", "task": "clients/acme/1234567"}, self.settings)
        self.assertEqual((got["worktree"], got["branch"]), (wt, "acme-1234567-feature"))
        self.assertNotIn("version", got)  # no client file

    def test_state_cli_without_labels(self):
        # no --labels (even with --session): empty labels, no other plugin's CLI called
        with mock.patch.object(odoo.subprocess, "run") as run:
            self.assertEqual(odoo.main(["state", "--session", "abc"]), {})
        run.assert_not_called()

    def test_client_vars(self):
        for raw, shown in (("saas-17.4", "17.4"), ("17.0", "17.0"), ("odoo16", "16.0")):
            touch(f"{self.dir}/clients/acme/CLAUDE.md", f"- ODOO_VERSION : {raw}\n")
            self.assertEqual(odoo.client_vars("acme", self.settings), {"version": shown})

    def test_client_var_repo(self):
        self.settings["client_var"]["repo"] = "ADDONS_PATH"
        touch(f"{self.dir}/clients/acme/CLAUDE.md", "- ADDONS_PATH : /src/psbe-acme,/src/psbe-acme/sub\n")
        for stdout, code, shown in (("git@github.com:odoo-ps/psbe-acme.git\n", 0, {"repo": "odoo-ps/psbe-acme"}),
                                    ("https://github.com/o/r\n", 0, {"repo": "o/r"}),
                                    ("git@gitlab.com:o/r.git\n", 0, {}), ("", 2, {})):
            with mock.patch.object(odoo.subprocess, "run", return_value=mock.Mock(returncode=code, stdout=stdout)) as run:
                self.assertEqual(odoo.client_vars("acme", self.settings), shown)
            self.assertEqual(run.call_args.args[0], ["git", "-C", "/src/psbe-acme", "remote", "get-url", "origin"])

    def resolve(self, title="", cwd="/elsewhere"):
        return odoo.resolve({"title": title, "cwd": cwd}, self.settings).get("labels")

    def test_resolve_name(self):
        self.assertEqual(self.resolve("[1234567] acme : implementation - big feature"),
                         {"project": "clients/acme", "task": "clients/acme/1234567", "activity": "implementation",
                          "subject": "big feature", "file": self.task})
        self.assertEqual(self.resolve("[1234567] acme : analysis"),
                         {"project": "clients/acme", "task": "clients/acme/1234567", "activity": "analysis",
                          "file": self.task})
        # no task: free session of the client; task without file: no file label
        self.assertEqual(self.resolve("acme : release notes"), {"project": "clients/acme", "subject": "release notes"})
        self.assertEqual(self.resolve("[999] acme : x"),
                         {"project": "clients/acme", "task": "clients/acme/999", "activity": "x"})
        self.assertIsNone(self.resolve("outils : x"))  # not a client folder
        self.settings["activity"] = r"^(analysis|implementation|review pull/\d+)$"  # known activities
        self.assertEqual(self.resolve("[999] acme : fix the export")["subject"], "fix the export")
        self.assertNotIn("activity", self.resolve("[999] acme : fix - the export"))
        self.assertEqual(self.resolve("[999] acme : fix - the export")["subject"], "fix - the export")
        got = self.resolve("[999] acme : review pull/12 - typo")
        self.assertEqual((got["activity"], got["subject"]), ("review pull/12", "typo"))
        self.assertEqual(self.resolve("acme : analysis")["activity"], "analysis")
        del self.settings["activity"]
        self.assertIsNone(self.resolve("[1] unknown : x"))
        self.assertIsNone(self.resolve("[1234567] other : x"))  # unknown client

    def test_resolve_archive(self):
        self.assertNotIn("file", self.resolve("[7654321] acme : x"))  # closed task: no file label

    def test_resolve_cwd(self):
        os.makedirs(f"{self.dir}/worktrees/acme-1234567/sub")
        self.assertEqual(self.resolve(cwd=f"{self.dir}/worktrees/acme-1234567/sub"),
                         {"project": "clients/acme", "task": "clients/acme/1234567", "file": self.task})
        self.assertEqual(self.resolve(cwd=f"{self.dir}/worktrees/acme-1234567")["file"], self.task)
        self.assertEqual(self.resolve(cwd=f"{self.dir}/worktrees/acme-1234567x"), None)
        self.assertEqual(self.resolve(cwd=f"{self.dir}/worktrees/acme-555"), None)
        self.assertEqual(self.resolve(cwd=f"{self.dir}/clients/acme/tasks"), {"project": "clients/acme"})
        self.assertIsNone(self.resolve(cwd=f"{self.dir}/clients"))
        self.assertEqual(odoo.resolve({"title": "acme : x"}, {}), {})  # no conf


class ConfigDir(unittest.TestCase):
    """odoo.config_dir: $SESSION_LABELS_ODOO_CONFIG, `<plugin data dir>/config`, move of the legacy dir, unusable dir."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = dict(os.environ)
        root = self.tmp.name
        self.config = os.path.join(root, "claude")
        os.makedirs(os.path.join(self.config, "plugins"))
        self.xdg_config = os.path.join(root, "xdgconf")
        os.environ.update(CLAUDE_CONFIG_DIR=self.config, HOME=root, XDG_CONFIG_HOME=self.xdg_config)
        for key in ("SESSION_LABELS_ODOO_CONFIG", "CLAUDE_PLUGIN_DATA"):
            os.environ.pop(key, None)
        odoo._warned.clear()

    def tearDown(self):
        odoo._warned.clear()
        os.environ.clear()
        os.environ.update(self.env)
        self.tmp.cleanup()

    def install(self, *ids):
        with open(os.path.join(self.config, "plugins", "installed_plugins.json"), "w") as handle:
            json.dump({"version": 2, "plugins": {key: [{"scope": "user"}] for key in ids}}, handle)

    def data(self):
        return os.path.join(self.config, "plugins", "data", "session-labels-odoo-market")

    def run_cli(self):
        return subprocess.run([sys.executable, os.path.join(os.path.dirname(odoo.__file__), "odoo_labels.py"),
                               "config-dir"], capture_output=True, text=True, env=os.environ)

    def test_env_override(self):
        os.environ["SESSION_LABELS_ODOO_CONFIG"] = "/some/where"
        self.assertEqual(odoo.config_dir(), "/some/where")
        self.assertEqual(odoo.conf_path(), "/some/where/odoo.conf")

    def test_installed_plugin(self):
        # the decoy session-labels-odoo-mgr@m must not match: the part before @ is compared whole
        self.install("session-labels-odoo-mgr@m", "session-labels-odoo@market")
        folder = odoo.config_dir()
        self.assertEqual(folder, os.path.join(self.data(), "config"))
        self.assertTrue(os.path.isdir(folder))

    def test_decoy_only(self):
        self.install("session-labels-odoo-mgr@m")
        self.assertEqual(odoo.config_dir(), os.path.join(self.xdg_config, "session-labels-odoo"))

    def test_legacy_moved(self):
        self.install("session-labels-odoo@market")
        legacy = os.path.join(self.xdg_config, "session-labels-odoo")
        touch(os.path.join(legacy, "odoo.conf"), "task /t/{client}/{task_id}.md\n")
        moved = os.path.join(self.data(), "config", "odoo.conf")
        self.assertEqual(odoo.conf_path(), moved)
        self.assertEqual(odoo.conf()["task"], "/t/{client}/{task_id}.md")
        self.assertTrue(os.path.isfile(moved))
        self.assertFalse(os.path.exists(legacy))

    def test_unusable_dir(self):
        self.install("session-labels-odoo@market")
        os.makedirs(os.path.dirname(self.data()))
        touch(self.data())  # the data dir is a file
        done = self.run_cli()
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("cannot use the config dir", done.stderr)
        self.assertEqual(odoo.config_dir(), os.devnull)
        self.assertEqual(odoo.config_dir(), os.devnull)
        self.assertEqual(odoo.conf(), {})  # inactive, no exception
        self.assertEqual(odoo.resolve({"title": "acme : x"}, odoo.conf()), {})

    def test_cli_prints_dir(self):
        self.install("session-labels-odoo@market")
        done = self.run_cli()
        self.assertEqual(done.returncode, 0)
        self.assertEqual(done.stdout.strip(), os.path.join(self.data(), "config"))


if __name__ == "__main__":
    unittest.main()
