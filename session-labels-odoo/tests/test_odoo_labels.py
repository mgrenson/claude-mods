"""session-labels-odoo (odoo_labels.py): conf, worktree -> task resolver, find_task, state, client vars, context hook.

Run: python3 -m unittest discover -s tests (from the mod folder). Everything happens in a temporary folder; the layout
module comes from the sibling plugin session-labels, the layout itself is built in the tests.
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

layout = odoo.layout_module()
GIT = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def touch(path, text=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


def git(*args):
    subprocess.run(["git", *args], check=True, capture_output=True, env={**os.environ, **GIT})


@unittest.skipUnless(layout, "layout.py of session-labels not found")
class TestOdoo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = d = os.path.realpath(self.tmp.name)
        self.conf = touch(f"{d}/odoo.conf", "\n".join([
            "# comment",
            f"worktree {d}/worktrees/*-{{task_id}}",
            f"client_file {d}/clients/{{client}}/CLAUDE.md",
            "client_var version ODOO_VERSION",
            "client_var flow UAT_FLOW",
            "client_var repo ADDONS_PATH",
            "client_var db DB",
            "client_var branch BRANCH",
            "stacked_base branch.{branch}.my-base",
            "worktree_hint Ports: `my-tool status {db} {task_id}`.",
            "task value ignored",
        ]) + "\n")
        self.settings = odoo.conf(self.conf)
        self.settings["_layout"] = layout.Layout([["project", "odoo", f"{d}/clients/*"], ["items", "chantiers"],
                                                  ["item", "odoo", "[0-9]+"]])
        self.repo = f"{d}/repos/psbe-acme"
        touch(f"{d}/clients/acme/CLAUDE.md", f"# acme\n- ODOO_VERSION : odoo18\n- ADDONS_PATH : {self.repo},{self.repo}/x\n")
        self.task = touch(f"{d}/clients/acme/chantiers/1234567-big-feature.md", "# 1234567 - Big feature\n")
        self.old = touch(f"{d}/clients/acme/chantiers/archive/7654321.md", "# Old one\n")
        patch = mock.patch.object(odoo, "launch_name", return_value="")  # not the claude running the tests
        patch.start()
        self.addCleanup(patch.stop)

    def worktree(self, task_id="1234567", branch="18.0-1234567-x"):
        if not os.path.isdir(self.repo):
            git("init", "-q", "-b", "18.0", self.repo)
            git("-C", self.repo, "commit", "-q", "--allow-empty", "-m", "init")
        wt = f"{self.dir}/worktrees/psbe-acme-{task_id}"
        git("-C", self.repo, "worktree", "add", "-q", "-b", branch, wt)
        return wt

    def test_conf(self):
        self.assertEqual(self.settings["project"], "odoo/{client}")
        self.assertNotIn("task", self.settings)  # former key: ignored
        self.assertEqual(odoo.conf(f"{self.dir}/none.conf"), {})
        self.assertEqual(odoo.conf(touch(f"{self.dir}/old.conf", "task ~/t/{client}/{task_id}.md\n")), {})
        self.assertEqual(odoo.state({"project": "odoo/acme"}, {}), {})
        self.assertEqual(self.settings["client_var"]["db"], "DB")

    def test_clients(self):
        touch(f"{self.dir}/clients/beta/notes.md")  # a project of the layout without client file
        self.assertEqual(odoo.clients(self.settings), ["acme"])
        self.assertTrue(odoo.is_client("beta", self.settings))  # project of the layout
        self.settings["_layout"] = None  # no layout: client file only
        self.assertTrue(odoo.is_client("acme", self.settings))
        self.assertFalse(odoo.is_client("beta", self.settings))
        self.assertIsNone(odoo.task_file("acme", "1234567", self.settings))

    def test_task_file(self):
        self.assertEqual(odoo.task_file("acme", "1234567", self.settings), self.task)
        self.assertEqual(odoo.task_file("acme", "7654321", self.settings), self.old)  # archived
        self.assertIsNone(odoo.task_file("acme", "999", self.settings))

    def test_state(self):
        touch(f"{self.dir}/clients/acme/CLAUDE.md", "# acme\n- ODOO_VERSION : odoo18\n- UAT_FLOW : staging\n- DB : x\n")
        url = "https://www.odoo.com/odoo/project.task/1234567"
        self.assertEqual(odoo.state({"project": "odoo/acme", "task": "odoo/acme/1234567"}, self.settings),
                         {"client": "acme", "version": "18.0", "flow": "staging", "taskId": "1234567",
                          "links": [{"label": "Task", "href": url, "text": "#1234567"}]})
        self.assertEqual(odoo.state({"project": "odoo/acme"}, self.settings),
                         {"client": "acme", "version": "18.0", "flow": "staging", "links": []})
        self.assertEqual(odoo.state({"project": "odoo/other"}, self.settings), {})  # not a client
        self.assertEqual(odoo.state({"project": "shared/x", "task": "shared/x"}, self.settings), {})
        self.assertNotIn("taskId", odoo.state({"project": "odoo/acme", "task": "odoo/acme/x"}, self.settings))

    def test_state_worktree_branch(self):
        wt = self.worktree()
        with mock.patch.object(odoo, "github_repo", return_value=""):
            got = odoo.state({"project": "odoo/acme", "task": "odoo/acme/1234567"}, self.settings)
        self.assertEqual((got["worktree"], got["branch"]), (wt, "18.0-1234567-x"))

    def test_state_cli_without_labels(self):
        with mock.patch.object(odoo.subprocess, "run") as run:
            self.assertEqual(odoo.main(["state", "--session", "abc"]), {})
        run.assert_not_called()

    def test_client_vars(self):
        for raw, shown in (("saas-17.4", "17.4"), ("17.0", "17.0"), ("odoo16", "16.0")):
            touch(f"{self.dir}/clients/acme/CLAUDE.md", f"- ODOO_VERSION : {raw}\n- DB : x\n- BRANCH : y\n")
            self.assertEqual(odoo.client_vars("acme", self.settings), {"version": shown})

    def test_client_var_repo(self):
        touch(f"{self.dir}/clients/acme/CLAUDE.md", "- ADDONS_PATH : /src/psbe-acme,/src/psbe-acme/sub\n")
        for stdout, code, shown in (("git@github.com:odoo-ps/psbe-acme.git\n", 0, {"repo": "odoo-ps/psbe-acme"}),
                                    ("https://github.com/o/r\n", 0, {"repo": "o/r"}),
                                    ("git@gitlab.com:o/r.git\n", 0, {}), ("", 2, {})):
            with mock.patch.object(odoo.subprocess, "run", return_value=mock.Mock(returncode=code, stdout=stdout)) as run:
                self.assertEqual(odoo.client_vars("acme", self.settings), shown)
            self.assertEqual(run.call_args.args[0], ["git", "-C", "/src/psbe-acme", "remote", "get-url", "origin"])

    def resolve(self, cwd, title=""):
        return odoo.resolve({"title": title, "cwd": cwd}, self.settings).get("labels")

    def test_resolve_worktree(self):
        wt = self.worktree()
        os.makedirs(f"{wt}/sub")
        want = {"project": "odoo/acme", "task": "odoo/acme/1234567", "file": self.task}
        self.assertEqual(self.resolve(f"{wt}/sub"), want)
        self.assertEqual(self.resolve(wt, "odoo/acme : notes"), want)  # name of the same client without item
        self.assertEqual(self.resolve(wt, "tools/x : y"), want)  # name outside the layout
        self.assertIsNone(self.resolve(wt, "odoo/acme/1234567 : analysis - x"))  # session-name decides
        touch(f"{self.dir}/clients/beta/CLAUDE.md")
        self.assertIsNone(self.resolve(wt, "odoo/beta : x"))  # another client named: no contradiction
        self.assertIsNone(self.resolve(f"{wt}x"))
        self.assertIsNone(self.resolve(f"{self.dir}/clients/acme"))  # no worktree: session-name's job
        self.assertIsNone(self.resolve(f"{self.dir}/worktrees/psbe-acme-1234567"[:-1]))
        self.assertEqual(odoo.resolve({"cwd": wt}, {}), {})  # no conf

    def test_worktree_client_shared_repo(self):
        wt = self.worktree()
        touch(f"{self.dir}/clients/beta/CLAUDE.md", f"- ADDONS_PATH : {self.repo}\n- BRANCH : 18.0-beta\n")
        self.assertEqual(odoo.worktree_client(wt, "1234567", self.settings), "acme")  # the task file decides
        os.remove(self.task)
        self.assertIsNone(odoo.worktree_client(wt, "1234567", self.settings))  # ambiguous
        touch(f"{self.dir}/clients/beta/chantiers/1234567-x.md")
        self.assertEqual(odoo.worktree_client(wt, "1234567", self.settings), "beta")

    def test_worktree_client_without_repo(self):
        os.makedirs(f"{self.dir}/worktrees/old-1234567")  # not a git folder: the task file decides
        self.assertEqual(odoo.worktree_client(f"{self.dir}/worktrees/old-1234567", "1234567", self.settings), "acme")
        self.assertIsNone(odoo.worktree_client(f"{self.dir}/worktrees/old-1234567", "555", self.settings))

    def test_find_task(self):
        wt = self.worktree()
        self.assertEqual(odoo.find_task("/elsewhere", "odoo/acme/999 : x", self.settings), ("acme", "999"))
        self.assertEqual(odoo.find_task("/elsewhere", "[999] odoo/acme : x", self.settings), ("acme", "999"))  # former form
        self.assertEqual(odoo.find_task("/elsewhere", "[999] acme : x", self.settings), ("acme", "999"))
        self.assertEqual(odoo.find_task(wt, "odoo/acme : x", self.settings), ("acme", "1234567"))
        self.assertEqual(odoo.find_task("/elsewhere", "odoo/unknown/1 : x", self.settings), (None, None))
        self.assertEqual(odoo.find_task("/elsewhere", "perso/acme/1 : x", self.settings), (None, None))  # other area
        self.assertEqual(odoo.find_task("/elsewhere", "odoo/acme : x", self.settings), (None, None))
        self.settings["_layout"] = None  # no layout: client known by its client file
        self.assertEqual(odoo.find_task("/elsewhere", "odoo/acme/999 : x", self.settings), ("acme", "999"))
        self.assertEqual(odoo.find_task("/elsewhere", "[999] acme : x", self.settings), ("acme", "999"))
        self.assertEqual(odoo.find_task("/elsewhere", "perso/acme/999 : x", self.settings), (None, None))

    def context(self, cwd, title="", now=None, session="s1"):
        transcript = touch(f"{self.dir}/t.jsonl", json.dumps({"type": "custom-title", "customTitle": title}) + "\n"
                           if title else "")
        with mock.patch.object(odoo, "labels_now", return_value=now or {}) as asked:
            out = odoo.context({"session_id": session, "cwd": cwd, "transcript_path": transcript}, self.settings)
        self.asked = asked.called
        return json.loads(out)["hookSpecificOutput"]["additionalContext"] if out else ""

    def test_context_worktree(self):
        wt = self.worktree()
        text = self.context(wt, "odoo/acme/1234567 : implementation - big feature")
        self.assertIn("Odoo task 1234567 of client acme (version 18.0).", text)
        self.assertIn(f"Task file: {self.task}.", text)
        self.assertIn(f"worktree {wt} (branch 18.0-1234567-x) -> work and commit only there, never in the main repo "
                      f"{self.repo}.", text)
        self.assertIn("Ports: `my-tool status odoo18_acme 1234567`.", text)
        self.assertIn('Session name already set: "odoo/acme/1234567 : implementation - big feature"', text)
        self.assertNotIn("base branch", text)
        self.assertFalse(self.asked)
        text = self.context(wt)  # no name: task from the worktree, no rename line
        self.assertIn("Odoo task 1234567 of client acme", text)
        self.assertNotIn("Session name", text)
        touch(f"{self.dir}/clients/acme/CLAUDE.md", f"- ODOO_VERSION : saas-17.4\n- ADDONS_PATH : {self.repo}\n"
                                                     "- DB : acme_db\n- BRANCH : saas-17.4-acme\n")
        text = self.context(wt)
        self.assertIn("`my-tool status acme_db 1234567`", text)
        self.assertIn("base branch of the client = saas-17.4-acme", text)
        self.assertIn("`gh pr create --base saas-17.4-acme`", text)

    def test_context_stacked(self):
        wt = self.worktree()
        git("-C", self.repo, "config", "branch.18.0-1234567-x.my-base", "18.0-group")
        self.assertNotIn("stacked", self.context(wt))  # not on origin (any more): ignored
        git("-C", self.repo, "update-ref", "refs/remotes/origin/18.0-group", "HEAD")
        touch(f"{self.dir}/clients/acme/CLAUDE.md", f"- ODOO_VERSION : odoo18\n- ADDONS_PATH : {self.repo}\n"
                                                     "- BRANCH : 18.0-acme\n")
        text = self.context(wt)
        self.assertIn("base branch of the task = 18.0-group", text)
        self.assertIn("`gh pr create --base 18.0-group`", text)
        self.assertNotIn("18.0-acme", text)  # one base only
        del self.settings["stacked_base"], self.settings["worktree_hint"]  # optional keys
        text = self.context(wt)
        self.assertNotIn("stacked", text)
        self.assertNotIn("my-tool", text)

    def test_context_main_repo(self):
        os.makedirs(f"{self.repo}/addons")
        text = self.context(f"{self.repo}/addons", "odoo/acme/1234567 : analysis - x")
        self.assertIn(f"WARNING: no worktree for this task, the session is in the main repo {self.repo}.", text)
        self.assertIn("origin/<default branch>", text)
        self.assertNotIn("my-tool", text)
        text = self.context("/elsewhere", "[1234567] acme : analysis - x")  # neither worktree nor main repo
        self.assertNotIn("WARNING", text)
        self.assertIn("Session name already set", text)

    def test_context_from_labels(self):
        # name without task (e.g. after /clear): the labels of session-labels give it
        now = {"title": "odoo/acme : notes", "labels": {"project": "odoo/acme", "task": "odoo/acme/1234567"}}
        text = self.context("/elsewhere", now=now)
        self.assertIn("Odoo task 1234567 of client acme", text)
        self.assertIn('Session name already set: "odoo/acme : notes"', text)

    def test_context_no_task(self):
        self.assertEqual(self.context("/elsewhere", "odoo/acme : release notes"), "")
        self.assertTrue(self.asked)
        self.assertEqual(self.context("/elsewhere", now={"labels": {"project": "odoo/acme", "task": "odoo/acme/x"}}), "")
        self.assertEqual(self.context("/elsewhere", "tools/x : y"), "")
        self.assertEqual(odoo.context({"cwd": "/"}, {}), "")  # no conf
        self.assertEqual(odoo.context(None, self.settings), "")

    def test_context_cli_never_fails(self):
        script = os.path.join(os.path.dirname(odoo.__file__), "odoo_labels.py")
        env = {**os.environ, "SESSION_LABELS_ODOO_CONFIG": self.dir, "SESSION_LABELS_ROOT": ""}
        for stdin in ("not json", "[1]", json.dumps({"cwd": "/", "session_id": "x", "transcript_path": "/none"})):
            done = subprocess.run([sys.executable, script, "context"], input=stdin, capture_output=True, text=True,
                                  env=env, timeout=30)
            self.assertEqual((done.returncode, done.stdout), (0, ""))
        wt = self.worktree()  # without layout: task from the worktree (repo match), no task file line
        done = subprocess.run([sys.executable, script, "context"], input=json.dumps({"cwd": wt, "session_id": ""}),
                              capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(done.returncode, 0)
        text = json.loads(done.stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("Odoo task 1234567 of client acme", text)
        self.assertNotIn("Task file", text)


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
        touch(os.path.join(legacy, "odoo.conf"), "worktree /w/*-{task_id}\n")
        moved = os.path.join(self.data(), "config", "odoo.conf")
        self.assertEqual(odoo.conf_path(), moved)
        self.assertEqual(odoo.conf()["worktree"], "/w/*-{task_id}")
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
        self.assertEqual(odoo.resolve({"cwd": "/w/x-1"}, odoo.conf()), {})

    def test_cli_prints_dir(self):
        self.install("session-labels-odoo@market")
        done = self.run_cli()
        self.assertEqual(done.returncode, 0)
        self.assertEqual(done.stdout.strip(), os.path.join(self.data(), "config"))


if __name__ == "__main__":
    unittest.main()
