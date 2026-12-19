"""Register, state, events, session task, bindings and resolver, export / import, hook, CLI.

Run: python3 -m unittest discover -s tests (from the plugin folder). Everything happens in a temporary folder;
session-labels is the plugin next to this one (given by $SESSION_LABELS_CLI), on a temporary base, with the resolver of
task-status registered (as the module does at session start).
"""
import contextlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock

HERE = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, HERE)

import task_status as ts  # noqa: E402

CLI = os.path.join(HERE, "bin", "task-status")
ODOO_PS = os.path.join(os.path.dirname(HERE), "task-status-odoo-ps", "profiles")  # profile odoo-ps, given by its plugin



SESSION_LABELS = os.path.join(os.path.dirname(HERE), "session-labels", "bin", "session-labels")


def read_text(path):
    with open(path) as f:
        return f.read()

class Base(unittest.TestCase):
    def setUp(self):
        if not os.path.isfile(SESSION_LABELS):
            self.skipTest(f"no {SESSION_LABELS}")
        self.tmp = tempfile.TemporaryDirectory()
        self.env = dict(os.environ)
        root = self.tmp.name
        for name in ("state", "config", "sc", "files"):
            os.makedirs(f"{root}/{name}")
        os.environ.update(TASK_STATUS_DIR=f"{root}/state", TASK_STATUS_CONFIG=f"{root}/config",
                          SESSION_LABELS_DIR=f"{root}/sc", SESSION_LABELS_CONFIG=f"{root}/sc")
        os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
        os.environ["SESSION_LABELS_CLI"] = SESSION_LABELS
        self.files = f"{root}/files"
        with open(f"{root}/config/keys.conf", "w") as f:
            f.write(f"file {self.files}/odoo/{{client}}/archive/{{id}}-{{rest}}.md odoo/{{client}}/{{id}} closed\n"
                    f"file {self.files}/odoo/{{client}}/{{id}}-{{rest}}.md odoo/{{client}}/{{id}}\n"
                    f"file {self.files}/shared/plan-{{path}}.md shared/{{path}} track\n"
                    f"file {self.files}/shared/{{path}}.md shared/{{path}}\n"
                    "profile odoo/* odoo-ps\n"
                    "done_next odoo-ps my-clean {project} (drops the DB)\n"
                    "skill odoo-ps my-analysis brainstorming\nskill odoo-ps my-review quality\n")
        self.conn = ts.connect()
        ts.give_dirs(self.conn, "task-status-odoo-ps", ODOO_PS)

    def tearDown(self):
        self.conn.close()
        ts._GIVEN = None
        ts._STANDINS.clear()
        ts._WARNED.clear()
        ts._KEY_OF.clear()
        os.environ.clear()
        os.environ.update(self.env)
        self.tmp.cleanup()

    def write(self, rel, text):
        path = os.path.join(self.files, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)
        return path

    def ctx(self, *args, stdin=None):
        return ts.context(self.conn, *args, stdin=stdin)

    def run_cli(self, *args, session="", stdin=""):
        env = dict(os.environ, CLAUDE_CODE_SESSION_ID=session)
        return subprocess.run([CLI, *args], capture_output=True, text=True, env=env, input=stdin)

    def new(self, key, profile="default", **kw):
        with ts.transaction(self.conn):
            ts.create(self.conn, key, profile, **kw)

    def set(self, key, *pairs, origin="claude"):
        phases, fields = ts.parse_pairs(ts.load_profile(ts.get_task(self.conn, key)["profile"]), pairs)
        with ts.transaction(self.conn):
            return ts.apply_set(self.conn, key, phases, fields, "s1", origin)


class TestProfiles(Base):
    def test_given_folders(self):
        self.assertIn("odoo-ps", ts.profile_names())  # given by task-status-odoo-ps in setUp
        other = f"{self.tmp.name}/other"
        os.makedirs(other)
        with open(f"{other}/odoo-ps.yaml", "w") as f:
            f.write("phases:\n  - key: x\n")
        ts.give_dirs(self.conn, "a-first", other)  # sorted by source: before task-status-odoo-ps
        self.assertEqual([p["key"] for p in ts.load_profile("odoo-ps")["phases"]], ["x"])
        out = self.run_cli("profiles", "--source", "a-first", "--dir", "")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn(f"{ODOO_PS}: odoo-ps", out.stdout)
        self.assertNotIn(other, out.stdout)
        ts._GIVEN = None
        self.assertEqual(ts.load_profile("odoo-ps")["phases"][0]["key"], "brainstorming")
        ts.give_dirs(self.conn, "gone", f"{self.tmp.name}/nothing")  # missing folder: skipped
        self.assertNotIn(f"{self.tmp.name}/nothing", ts.profile_dirs())


class TestBase(Base):
    def test_open_writes_nothing_once_created(self):
        # another writer holds the base: opening it and reading still works (no write lock taken on open)
        self.assertEqual(ts.get_meta(self.conn, "version"), str(ts.VERSION))
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            other = ts.connect()
            other.execute("PRAGMA busy_timeout = 0")
            try:
                self.assertEqual(ts.get_meta(other, "version"), str(ts.VERSION))
            finally:
                other.close()
        finally:
            self.conn.execute("ROLLBACK")

    def test_version_written_at_creation(self):
        fresh = ts.connect(f"{self.tmp.name}/fresh.db")
        try:
            self.assertEqual(ts.get_meta(fresh, "version"), str(ts.VERSION))
        finally:
            fresh.close()

    def test_older_schema_refused(self):
        """A base of an older schema is refused, left as it is."""
        path = f"{self.tmp.name}/old.db"
        old = sqlite3.connect(path)
        old.executescript("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT) WITHOUT ROWID;"
                          "INSERT INTO meta VALUES ('version', '0');")
        old.close()
        with self.assertRaisesRegex(RuntimeError, "older version of the plugin"):
            ts.connect(path)
        old = sqlite3.connect(path)
        self.assertEqual([r[0] for r in old.execute("SELECT name FROM sqlite_master")], ["meta"])
        old.close()

    def test_context_db_revalidated(self):
        # the session-labels base kept in meta is gone -> asked again to its CLI, meta updated
        self.conn.execute("INSERT OR REPLACE INTO meta VALUES ('context.db', ?)", (f"{self.tmp.name}/gone.db",))
        path = ts.context_db(self.conn)
        self.assertTrue(os.path.isfile(path), path)
        self.assertEqual(ts.get_meta(self.conn, "context.db"), path)

    def test_context_db_asked_again_after_install(self):
        # kept path still there, but the list of installed plugins is newer (reinstall can move the data folder)
        kept, moved = f"{self.tmp.name}/old.db", f"{self.tmp.name}/new.db"
        installed = f"{self.tmp.name}/installed_plugins.json"
        for name in (kept, moved, installed):
            open(name, "w").close()
        self.conn.execute("INSERT OR REPLACE INTO meta VALUES ('context.db', ?)", (kept,))
        self.conn.execute("INSERT OR REPLACE INTO meta VALUES ('context.db.at', ?)", (str(time.time() - 60),))
        with unittest.mock.patch.object(ts, "PLUGINS_FILE", installed), \
                unittest.mock.patch.object(ts, "context", return_value=moved + "\n") as ask:
            self.assertEqual(ts.context_db(self.conn, ask=False), kept)
            self.assertEqual(ts.context_db(self.conn), moved)
            self.assertEqual(ts.context_db(self.conn), moved)
        self.assertEqual(ask.call_count, 1)

    def test_hook_budget(self):
        # out of the time budget of a hook run, no more session-labels call (the hook timeout is never reached)
        ts._DEADLINE = 0
        try:
            with self.assertRaisesRegex(OSError, "budget"):
                ts.context(self.conn, "db")
        finally:
            ts._DEADLINE = None
        self.assertTrue(ts.context(self.conn, "db").strip())
        hooks = json.loads(ts.read(os.path.join(HERE, "hooks", "hooks.json")))["hooks"]
        for groups in hooks.values():
            for hook in (h for g in groups for h in g["hooks"]):
                self.assertGreater(hook["timeout"], ts.HOOK_BUDGET + 5)  # + 5: busy_timeout of the base


class TestKeys(Base):
    def test_file_key(self):
        self.assertEqual(ts.file_key(f"{self.files}/odoo/acme/archive/4321-a-b.md"), ("odoo/acme/4321", True))
        self.assertEqual(ts.file_key(f"{self.files}/odoo/acme/4321-a-b.md"), ("odoo/acme/4321", False))
        self.assertEqual(ts.file_key(f"{self.files}/shared/plan-composants-usage.md")[0], "shared/composants-usage")
        self.assertEqual(ts.file_key(f"{self.files}/shared/x/y.md")[0], "shared/x/y")
        self.assertEqual(ts.file_key("/elsewhere/z.md"), (None, False))
        self.assertEqual(ts.file_key(f"{self.files}/odoo/acme/tests-fixed.md"), (None, False))  # {id}: digits

    def test_pattern_repeated_name(self):
        rx = ts.pattern_regex("/t/{id}-{rest}/{id}-{rest}.md")
        self.assertEqual(rx.match("/t/12-fix/12-fix.md").groupdict(), {"id": "12", "rest": "fix"})
        self.assertIsNone(rx.match("/t/12-fix/plan.md"))
        self.assertIsNone(rx.match("/t/12-fix/13-fix.md"))

    def layout(self):
        with open(f"{self.tmp.name}/sc/layout.conf", "w") as f:
            f.write(f"project odoo {self.files}/work/*\nitem odoo [0-9]+\n")
        return self.write("work/acme/tasks/4321-fix.md", "# Fix\n"), self.write("work/acme/tasks/archive/77-old.md", "x\n")

    def test_key_of_layout(self):
        # a work item of the session-labels layout: key = its task, open -> tracked, archived -> closed
        open_item, archived = self.layout()
        self.assertEqual(ts.file_rule(open_item, conn=self.conn), ("odoo/acme/4321", False, True))
        self.assertEqual(ts.file_rule(archived, conn=self.conn), ("odoo/acme/77", True, False))
        # in the layout but not an item: no task, keys.conf not read
        readme = self.write("work/acme/tasks/README.md", "x\n")
        with open(f"{self.tmp.name}/config/keys.conf", "a") as f:
            f.write(f"file {self.files}/work/{{client}}/tasks/{{name}}.md work/{{client}}/{{name}} track\n")
        self.assertEqual(ts.file_rule(readme, conn=self.conn), (None, False, False))
        # outside the layout: the file lines of keys.conf
        self.assertEqual(ts.file_key(f"{self.files}/odoo/acme/4321-a-b.md"), ("odoo/acme/4321", False))

    def test_key_of_cached(self):
        open_item, _archived = self.layout()
        self.assertEqual(ts.file_key(open_item)[0], "odoo/acme/4321")
        os.remove(f"{self.tmp.name}/sc/layout.conf")
        self.assertEqual(ts.file_key(open_item)[0], "odoo/acme/4321")  # same process: answer kept

    def test_written_tracks_layout_item(self):
        open_item, archived = self.layout()
        payload = {"session_id": "s1", "tool_input": {"file_path": open_item}}
        self.assertIn("created", ts.written(self.conn, payload))
        self.assertEqual(ts.get_task(self.conn, "odoo/acme/4321")["file"], os.path.realpath(open_item))
        self.assertEqual(ts.written(self.conn, {"session_id": "s1", "tool_input": {"file_path": archived}}), "")

    def fallback(self, cli):
        self.layout()
        os.environ["SESSION_LABELS_CLI"] = cli
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            first = ts.file_rule(f"{self.files}/odoo/acme/archive/4321-a-b.md", conn=self.conn)
            second = ts.file_key(f"{self.files}/work/acme/tasks/4321-fix.md")
        self.assertEqual(first, ("odoo/acme/4321", True, False))  # keys.conf
        self.assertEqual(second, (None, False))  # layout not asked: not in keys.conf
        self.assertEqual(err.getvalue().count("warning: session-labels key-of"), 1, err.getvalue())

    def test_fallback_cli_missing(self):
        self.fallback("")

    def test_fallback_cli_fails(self):
        fake = f"{self.tmp.name}/broken"
        with open(fake, "w") as f:
            f.write("#!/bin/sh\necho boom >&2\nexit 2\n")
        os.chmod(fake, 0o755)
        self.fallback(fake)

    def test_fallback_cli_timeout(self):
        fake = f"{self.tmp.name}/slow"
        with open(fake, "w") as f:
            f.write("#!/bin/sh\nexec sleep 5\n")
        os.chmod(fake, 0o755)
        with unittest.mock.patch.object(ts, "CLI_TIMEOUT", 0.6):
            self.fallback(fake)

    def test_profile_of_key(self):
        self.assertEqual(ts.key_profile("odoo/acme/4321"), "odoo-ps")
        self.assertEqual(ts.key_profile("shared/x"), "default")

    def test_user_profile_first(self):
        os.makedirs(f"{self.tmp.name}/config/profiles")
        with open(f"{self.tmp.name}/config/profiles/default.yaml", "w") as f:
            f.write("phases:\n  - key: only\n    label: Only\n")
        self.assertEqual([p["key"] for p in ts.load_profile("default")["phases"]], ["only"])
        with unittest.mock.patch("sys.stderr", io.StringIO()) as err:  # a missing profile: default, with a warning
            self.assertEqual(ts.load_profile("nope")["name"], "default")
        self.assertIn("profile nope not found", err.getvalue())


class TestState(Base):
    def test_create(self):
        self.new("shared/x", title="X")
        st = ts.state(self.conn, "shared/x")
        self.assertEqual(st["phases"], dict.fromkeys(["brainstorming", "analysis", "implementation", "validation"],
                                                     "todo"))
        self.assertEqual(st["title"], "X")
        with self.assertRaises(ValueError):
            self.new("shared/x")
        path = self.write("shared/y.md", "# Y\n")
        self.new("shared/y", path=path)
        with self.assertRaisesRegex(ValueError, "already the file"):
            self.new("shared/z", path=path)

    def test_set_phases_and_fields(self):
        self.new("shared/x")
        changed = self.set("shared/x", "brain=ok", "analysis=start", "next=write it", "waiting=me")
        self.assertEqual(changed, ["brainstorming", "analysis", "next", "waiting"])
        st = ts.state(self.conn, "shared/x")
        self.assertEqual(st["phases"]["brainstorming"], "done")
        self.assertEqual(st["phases"]["analysis"], "active")
        self.assertEqual(st["fields"], {"next": "write it", "waiting": "me"})
        self.assertEqual(self.set("shared/x", "analysis=active", "next=write it"), [])
        self.set("shared/x", "waiting=", "title=Goal")
        st = ts.state(self.conn, "shared/x")
        self.assertNotIn("waiting", st["fields"])
        self.assertEqual(st["title"], "Goal")
        events = self.conn.execute("SELECT name, value, origin, session FROM events WHERE task = 'shared/x' "
                                   "ORDER BY ts, name").fetchall()
        self.assertIn(("phase:analysis", "active", "claude", "s1"), events)
        self.assertIn(("waiting", "", "claude", "s1"), events)

    def test_unknown_names(self):
        self.new("shared/x")
        with self.assertRaisesRegex(ValueError, "unknown phase or field"):
            self.set("shared/x", "foo=1")
        with self.assertRaisesRegex(ValueError, "unknown state"):
            self.set("shared/x", "analysis=maybe")
        with self.assertRaisesRegex(ValueError, "unknown phase or field"):
            self.set("shared/x", "pr=org/repo#1")  # pr: field of odoo-ps only

    def test_repo_field(self):
        self.new("shared/x")
        self.set("shared/x", "repo=mgrenson/claude-mods")
        st = ts.state(self.conn, "shared/x")
        self.assertEqual(st["fields"]["repo"], "mgrenson/claude-mods")
        self.assertEqual(ts.pane(st)["repo"], "mgrenson/claude-mods")
        with self.assertRaisesRegex(ValueError, "expected repo=<org>/<repo>"):
            self.set("shared/x", "repo=https://github.com/mgrenson/claude-mods")
        self.set("shared/x", "repo=")
        self.assertEqual(ts.pane(ts.state(self.conn, "shared/x"))["repo"], "")

    def test_phase_or_field(self):
        self.new("odoo/acme/1", "odoo-ps")
        self.set("odoo/acme/1", "pr=org/repo#12", "flow=staging")
        self.set("odoo/acme/1", "pr=done")
        st = ts.state(self.conn, "odoo/acme/1")
        self.assertEqual(st["fields"]["pr"], "org/repo#12")
        self.assertEqual(st["phases"]["pr"], "done")
        self.assertEqual(list(st["phases"])[-1], "uat")  # order of the flow staging

    def test_passes(self):
        self.new("shared/x")
        self.set("shared/x", "implementation=active")
        self.set("shared/x", "implementation=done", "validation=active")
        self.set("shared/x", "validation=ko", "implementation=active")  # KO: implementation again
        self.set("shared/x", "implementation=done", "validation=active")  # second pass of validation
        self.set("shared/x", "validation=done")
        self.set("shared/x", "validation=active")  # reopened
        self.set("shared/x", "validation=done")
        self.set("shared/x", "validation=active")  # same ms or not: every event kept
        passes = self.conn.execute("SELECT name, value FROM events WHERE name LIKE 'pass:%' ORDER BY rowid").fetchall()
        self.assertEqual(passes, [("pass:implementation", "validation"), ("pass:validation", "implementation"),
                                  ("pass:validation", "reopen"), ("pass:validation", "reopen")])
        self.assertEqual(ts.state(self.conn, "shared/x")["passes"], {"implementation": 2, "validation": 4})

    def test_find_task(self):
        self.new("odoo/acme/4321")
        self.new("odoo/acme/4322")
        self.assertEqual(ts.find_task(self.conn, "4321"), "odoo/acme/4321")
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            ts.find_task(self.conn, "432")
        with self.assertRaisesRegex(ValueError, "unknown"):
            ts.find_task(self.conn, "nope")

    def test_list(self):
        self.new("shared/a")
        self.new("shared/b")
        self.set("shared/a", "analysis=active", "next=go")
        with ts.transaction(self.conn):
            self.conn.execute("UPDATE tasks SET closed = 'x' WHERE key = 'shared/b'")
        rows = ts.list_rows(self.conn, "shared/", open_only=True)
        self.assertEqual([(r["key"], r["state"], r["next"]) for r in rows], [("shared/a", "◆ Analysis", "go")])
        self.assertEqual(len(ts.list_rows(self.conn, "shared/")), 2)


class TestPane(Base):
    def pane(self, key):
        return ts.pane(ts.state(self.conn, key))

    def test_without_task(self):
        out = self.run_cli("pane", "--json", session="s1")
        self.assertEqual((out.returncode, out.stdout.strip()), (0, "{}"))

    def test_odoo_in_progress(self):
        path = self.write("odoo/acme/4321-x.md", "---\ntask: odoo/acme/4321\n---\n# Change recurring tasks\n")
        self.new("odoo/acme/4321", "odoo-ps", title="Registered title", path=path)
        self.set("odoo/acme/4321", "flow=staging", "brain=ok", "analysis=ok", "impl=active", "next=write it",
                 "pr=odoo-ps/acme#12")
        self.set("odoo/acme/4321", "impl=ok", "quality=ok", "local=active")
        self.set("odoo/acme/4321", "local=ko", "impl=active")  # KO: implementation again
        data = self.pane("odoo/acme/4321")
        self.assertEqual(data["title"], "Change recurring tasks")  # H1 of the file first
        self.assertEqual(data["description"], "Registered title")
        self.assertEqual([p["key"] for p in data["phases"]][-2:], ["release", "uat"])  # flow staging
        impl = next(p for p in data["phases"] if p["key"] == "implementation")
        self.assertEqual((impl["state"], impl["passes"]), ("active", 2))
        self.assertNotIn("waiting", impl)  # actor claude
        self.assertEqual((data["done"], data["total"]), (3, 9))
        self.assertEqual(data["badges"], ["KO: Local validation"])
        self.assertEqual(data["next"], "write it")
        self.assertEqual(data["prUrl"], "https://github.com/odoo-ps/acme/pull/12")

    def test_badges_and_waits(self):
        self.new("odoo/acme/1", "odoo-ps")
        self.assertEqual(self.pane("odoo/acme/1")["badges"], ["Not started"])
        self.set("odoo/acme/1", "brain=ok", "analysis=active")
        self.assertEqual(self.pane("odoo/acme/1")["badges"], ["Analysis"])  # actor both: no wait
        self.set("odoo/acme/1", "analysis=ok", "impl=ok", "quality=ok", "local=active")
        data = self.pane("odoo/acme/1")
        self.assertEqual(data["badges"], ["Your turn"])  # actor me
        self.assertEqual(next(p for p in data["phases"] if p["key"] == "local-validation")["waiting"], "Your turn")
        self.set("odoo/acme/1", "local=ok", "pr=ok", "uat=active", "review=active")
        data = self.pane("odoo/acme/1")
        self.assertEqual(data["badges"], ["Waiting BA / client", "Waiting reviewer"])
        self.set("odoo/acme/1", "waiting=time", "due=2026-12-10")  # explicit: on the first active phase only
        data = self.pane("odoo/acme/1")
        self.assertEqual(data["badges"], ["Waiting until 2026-12-10"])
        self.assertEqual({p["key"]: p["waiting"] for p in data["phases"] if "waiting" in p},
                         {"uat": "Waiting until 2026-12-10"})
        self.set("odoo/acme/1", "waiting=", "uat=ok", "review=ok", "release=skip")
        self.assertEqual(self.pane("odoo/acme/1")["badges"], ["Done"])

    def test_without_phases_or_file(self):
        os.makedirs(f"{self.tmp.name}/config/profiles")
        with open(f"{self.tmp.name}/config/profiles/bare.yaml", "w") as f:
            f.write("phases: []\n")
        self.new("shared/bare", "bare")
        data = self.pane("shared/bare")
        self.assertEqual((data["title"], data["phases"], data["total"], data["description"]),
                         ("shared/bare", [], 0, ""))

    def test_cli_pane(self):
        path = self.write("shared/y.md", "# Y\n")
        self.assertEqual(self.run_cli("new", "--file", path, session="s1").returncode, 0)
        out = self.run_cli("pane", "--json", session="s1")
        self.assertEqual(json.loads(out.stdout)["task"], "shared/y")
        self.assertEqual(json.loads(self.run_cli("pane", "--task", "shared/y").stdout)["title"], "Y")

    def test_done_next_of_profile(self):
        os.makedirs(f"{self.tmp.name}/config/profiles")
        with open(f"{self.tmp.name}/config/profiles/default.yaml", "w") as f:
            f.write("phases:\n  - key: a\n  - key: b\ndone_next: clean {client} up\n")
        self.new("shared/x")
        out = self.run_cli("set", "--task", "shared/x", "a=ok", "b=skip")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(ts.state(self.conn, "shared/x")["fields"]["next"], "clean up")
        self.run_cli("set", "--task", "shared/x", "b=active", "next=redo b")
        self.run_cli("set", "--task", "shared/x", "b=ok", "next=")  # next given: kept as given
        self.assertNotIn("next", ts.state(self.conn, "shared/x")["fields"])

    def test_profile_names_no_tool(self):
        profile = ts.load_profile("odoo-ps")
        self.assertEqual(profile["done_next"], "my-clean {project} (drops the DB)")
        self.assertEqual(profile["skills"], {"my-analysis": "brainstorming", "my-review": "quality"})
        self.assertEqual(ts.profile_conf("default"), ("", {}))
        os.remove(f"{self.tmp.name}/config/keys.conf")  # published profile alone: no command, no skill
        profile = ts.load_profile("odoo-ps")
        self.assertFalse({"done_next", "skills"} & set(profile))

    def test_title_without_key_prefix_and_flow(self):
        path = self.write("odoo/acme/4321-x.md", "# 4321 (v2) - Change recurring tasks\n")
        self.new("odoo/acme/4321", "odoo-ps", path=path)
        self.set("odoo/acme/4321", "flow=staging")
        data = self.pane("odoo/acme/4321")
        self.assertEqual((data["title"], data["flow"]), ("Change recurring tasks", "staging"))

    def test_done_next_from_key(self):
        os.makedirs(f"{self.tmp.name}/config/profiles")
        with open(f"{self.tmp.name}/config/profiles/p.yaml", "w") as f:
            f.write("phases:\n  - key: a\ndone_next: clean {client} {id} {other}\n")
        self.new("odoo/acme/4321", "p")
        self.assertEqual(ts.key_vars("odoo/acme/4321"), {"area": "odoo", "project": "acme", "item": "4321",
                                                           "client": "acme", "id": "4321"})
        self.assertEqual(ts.key_vars("shared/a/b"), {"area": "shared", "project": "a", "item": "b", "path": "a/b"})
        conf = ([], [])  # no file line: placeholders of the layout key
        self.assertEqual(ts.key_vars("odoo/acme/4321", conf), {"area": "odoo", "project": "acme", "item": "4321"})
        self.assertEqual(ts.key_vars("odoo/acme", conf), {})
        self.assertEqual(self.run_cli("set", "--task", "odoo/acme/4321", "a=ok").returncode, 0)
        self.assertEqual(ts.state(self.conn, "odoo/acme/4321")["fields"]["next"], "clean acme 4321")


class TestCascade(Base):
    """Phases changed by the flow with a set: earlier todo phases closed, next step activated (origin task-status)."""
    K = "odoo/acme/4321"

    def phases(self, key=None):
        return ts.state(self.conn, key or self.K)["phases"]

    def origins(self, key=None):
        return {r[0][6:]: r[1] for r in self.conn.execute(
            "SELECT name, origin FROM events WHERE task = ? AND name LIKE 'phase:%' ORDER BY ts, rowid", (key or self.K,))}

    def branch(self):
        self.new(self.K, "odoo-ps")
        self.set(self.K, "flow=branch")

    def test_parse_nested_flow(self):
        self.assertEqual(ts.parse_yaml("flows:\n  f: [a, [b, c], d]\n"), {"flows": {"f": ["a", ["b", "c"], "d"]}})
        profile = {"phases": [{"key": k} for k in "abcdx"], "flows": {"f": ["a", ["b", "c"], "d", "gone"]}}
        self.assertEqual(ts.flow_steps(profile, "f"), [["a"], ["b", "c"], ["d"]])
        self.assertEqual(ts.order_of(profile, "f"), ["a", "b", "c", "d", "x"])  # left out of the flow: at the end
        self.assertEqual(ts.flow_steps(profile, "other"), [[k] for k in "abcdx"])  # no such flow: profile order

    def test_active_closes_earlier_todo_and_active(self):
        self.new("shared/x")
        self.set("shared/x", "analysis=skip")
        self.assertEqual(self.set("shared/x", "implementation=active"), ["implementation", "brainstorming"])
        self.assertEqual(self.phases("shared/x"), {"brainstorming": "done", "analysis": "skipped",
                                                    "implementation": "active", "validation": "todo"})
        origins = self.origins("shared/x")
        self.assertEqual((origins["brainstorming"], origins["implementation"]), ("task-status", "claude"))
        self.set("shared/x", "validation=active")  # implementation left active: closed too
        self.assertEqual(self.phases("shared/x")["implementation"], "done")
        self.assertEqual(self.origins("shared/x")["implementation"], "task-status")

    def test_done_activates_next_step(self):
        self.new("shared/x")
        self.set("shared/x", "analysis=done")  # brainstorming closed, implementation active
        self.assertEqual(self.phases("shared/x"), {"brainstorming": "done", "analysis": "done",
                                                    "implementation": "active", "validation": "todo"})
        self.set("shared/x", "validation=active")  # implementation closed
        self.assertEqual(self.phases("shared/x")["implementation"], "done")
        self.assertEqual(self.phases("shared/x")["validation"], "active")
        self.set("shared/x", "validation=done")  # finished: nothing to activate
        self.assertTrue(ts.finished(self.phases("shared/x")))

    def test_group_siblings_and_next_step(self):
        self.branch()
        self.set(self.K, "review=active")  # pr and earlier closed, sibling uat untouched
        phases = self.phases()
        self.assertEqual((phases["pr"], phases["local-validation"], phases["uat"]), ("done", "done", "todo"))
        self.set(self.K, "uat=active")
        self.set(self.K, "review=done")  # uat still active: release stays todo
        self.assertEqual((self.phases()["uat"], self.phases()["release"]), ("active", "todo"))
        self.set(self.K, "uat=done")
        self.assertEqual(self.phases()["release"], "active")

    def test_no_flow_is_the_first_flow(self):
        self.new(self.K, "odoo-ps")  # no flow field: flow branch (and none written)
        self.set(self.K, "pr=done")
        phases = self.phases()
        self.assertEqual((phases["uat"], phases["review"], phases["release"]), ("active", "active", "todo"))
        self.set(self.K, "review=done")  # uat still active: release not active
        self.assertEqual((self.phases()["uat"], self.phases()["release"]), ("active", "todo"))
        self.assertNotIn("flow", ts.state(self.conn, self.K)["fields"])

    def test_no_flow_without_flows_or_unknown_flow(self):
        profile = {"phases": [{"key": k} for k in "abc"]}
        self.assertEqual(ts.flow_steps(profile, ""), [["a"], ["b"], ["c"]])  # no flows: profile order
        profile["flows"] = {"f": ["c", "a"], "g": ["b"]}
        self.assertEqual(ts.flow_steps(profile, ""), [["c"], ["a"]])
        self.assertEqual(ts.order_of(profile, ""), ["c", "a", "b"])
        self.assertEqual(ts.flow_steps(profile, "nope"), [["a"], ["b"], ["c"]])  # unknown flow: profile order

    def test_pr_done_activates_the_group(self):
        self.branch()
        self.set(self.K, "local-validation=active")
        self.set(self.K, "local-validation=done", "pr=done")
        phases = self.phases()
        self.assertEqual((phases["uat"], phases["review"], phases["release"]), ("active", "active", "todo"))

    def test_next_step_skips_finished_steps(self):
        # odoo/bozar/6523511: pr and review done, uat todo, nothing active
        self.branch()
        self.set(self.K, "pr=done", "uat=todo", "review=done")
        self.assertEqual(self.phases()["uat"], "todo")  # explicit todo wins
        self.set(self.K, "review=done")  # done again, nothing active: uat active
        self.assertEqual(self.phases()["uat"], "active")
        self.new("shared/x")
        self.set("shared/x", "brainstorming=active", "implementation=skip")
        self.set("shared/x", "brainstorming=done", "analysis=done")  # implementation skipped: validation active
        self.assertEqual(self.phases("shared/x")["validation"], "active")

    def test_ko_flow(self):
        self.branch()
        self.set(self.K, "pr=done")  # uat, review active
        self.set(self.K, "review=done")
        self.set(self.K, "uat=ko", "implementation=active", "quality=todo", "local-validation=todo")
        phases = self.phases()
        self.assertEqual([phases[k] for k in ("implementation", "quality", "local-validation", "pr", "uat", "review")],
                         ["active", "todo", "todo", "done", "ko", "done"])  # later phases not closed again
        self.assertEqual(ts.state(self.conn, self.K)["reprises"]["implementation"], ["uat"])
        self.set(self.K, "implementation=done")  # quality active again: second pass, written by task-status
        self.assertEqual(self.phases()["quality"], "active")
        self.assertEqual(ts.state(self.conn, self.K)["passes"]["quality"], 2)
        origin = self.conn.execute("SELECT origin FROM events WHERE name = 'pass:quality'").fetchone()
        self.assertEqual(origin, ("task-status",))
        self.set(self.K, "quality=done")
        self.set(self.K, "local-validation=done")  # pr done, [uat ko, review done]: uat ko redone
        phases = self.phases()
        self.assertEqual((phases["uat"], phases["review"], phases["release"]), ("active", "done", "todo"))
        self.assertEqual(ts.state(self.conn, self.K)["passes"]["uat"], 2)

    def test_explicit_values_win(self):
        self.new("shared/x")
        self.set("shared/x", "implementation=active", "brainstorming=skip")
        self.assertEqual(self.phases("shared/x")["brainstorming"], "skipped")
        self.assertEqual(self.phases("shared/x")["analysis"], "done")
        self.set("shared/x", "implementation=done", "validation=todo")  # not activated
        self.assertEqual(self.phases("shared/x")["validation"], "todo")

    def test_phase_out_of_the_flow(self):
        os.makedirs(f"{self.tmp.name}/config/profiles")
        with open(f"{self.tmp.name}/config/profiles/flowed.yaml", "w") as f:
            f.write("phases:\n  - key: a\n  - key: x\n  - key: b\n  - key: c\n  - key: d\n"
                    "flows:\n  main: [a, [b, c], d]\nfields: [flow]\n")
        self.new("shared/x", "flowed")
        self.set("shared/x", "flow=main")
        self.set("shared/x", "d=active")
        self.assertEqual(self.phases("shared/x"), {"a": "done", "b": "done", "c": "done", "d": "active", "x": "todo"})
        self.set("shared/x", "x=done")  # not in the flow: closes and activates nothing
        self.assertEqual(self.phases("shared/x")["d"], "active")

    def test_done_next_when_the_cascade_finishes(self):
        self.branch()
        self.set(self.K, "pr=done", "review=done")  # sibling uat todo -> active
        self.assertEqual((self.phases()["uat"], self.phases()["release"]), ("active", "todo"))
        out = self.run_cli("set", "--task", self.K, "release=done")  # uat active closed -> finished
        self.assertEqual(out.returncode, 0, out.stderr)
        st = ts.state(self.conn, self.K)
        self.assertTrue(ts.finished(st["phases"]))
        self.assertTrue(st["fields"]["next"].startswith("my-clean acme"))

    def test_github_origin(self):
        self.branch()
        out = self.run_cli("github", "--task", self.K, "--json", json.dumps(TestGithub.PR))
        self.assertEqual(out.returncode, 0, out.stderr)
        origins = self.origins()
        self.assertEqual(origins["pr"], "github")
        self.assertEqual({origins[k] for k in ("brainstorming", "local-validation", "uat", "review")}, {"task-status"})
        phases = self.phases()
        self.assertEqual((phases["analysis"], phases["uat"], phases["review"]), ("done", "active", "active"))


class TestSkills(Base):
    """A skill launched turns active the phase given by `skills` of the profile, forward only."""
    K = "odoo/acme/4321"

    def setUp(self):
        super().setUp()
        self.new(self.K, "odoo-ps")  # no flow field: flow branch
        ts.bind(self.conn, "s1", self.K, "")

    def phases(self, key=None):
        return ts.state(self.conn, key or self.K)["phases"]

    def launch(self, skill, session="s1", typed=False):
        payload = {"hook_event_name": "UserPromptExpansion", "expansion_type": "slash_command", "command_name": skill,
                   "command_args": ""} if typed else {"hook_event_name": "PostToolUse", "tool_name": "Skill",
                                                      "tool_input": {"skill": skill, "args": "x"}}
        out = self.run_cli("hook", stdin=json.dumps({"session_id": session, **payload}))
        self.assertEqual((out.returncode, out.stdout, out.stderr), (0, "", ""))

    def unchanged(self, *args, **kw):
        dump = list(self.conn.iterdump())
        self.launch(*args, **kw)
        self.assertEqual(list(self.conn.iterdump()), dump)

    def test_forward_with_cascade(self):
        self.launch("my-analysis")
        self.assertEqual(self.phases()["brainstorming"], "active")
        self.set(self.K, "implementation=active")
        self.launch("my-review")
        phases = self.phases()
        self.assertEqual([phases[k] for k in ("brainstorming", "analysis", "implementation", "quality", "local-validation")],
                         ["done", "done", "done", "active", "todo"])
        self.assertEqual(self.conn.execute("SELECT session, origin FROM events WHERE name = 'phase:quality'").fetchall(),
                         [("s1", "task-status")])

    def test_typed_and_prefixed(self):
        for name, typed in (("plugin:my-review", False), ("apps/web:my-review", False),
                            ("my-review", True), ("plugin:my-review", True)):
            with self.subTest(name=name, typed=typed):
                self.set(self.K, "quality=todo", "implementation=active")
                self.launch(name, typed=typed)
                self.assertEqual(self.phases()["quality"], "active")

    def test_flow_field_and_skipped_later(self):
        self.set(self.K, "flow=staging", "implementation=active", "uat=skip")
        self.launch("my-review")  # a later phase skipped is not started
        self.assertEqual((self.phases()["quality"], self.phases()["uat"]), ("active", "skipped"))

    def test_never_back(self):
        for pairs in (["quality=active"], ["quality=done", "local-validation=todo"], ["quality=skip"], ["quality=ko"],
                      ["quality=todo", "local-validation=active"], ["quality=todo", "pr=ko"],
                      ["quality=todo", "pr=done", "uat=active"]):
            with self.subTest(pairs=pairs):
                self.set(self.K, *(f"{k}=todo" for k in self.phases()))
                self.set(self.K, *pairs)
                self.unchanged("my-review")
                self.unchanged("my-review", typed=True)

    def test_nothing(self):
        self.unchanged("other-skill")
        self.unchanged("my-review-x")
        self.unchanged("")
        self.unchanged("my-review", session="s2")  # no task
        self.new("shared/x")
        ts.bind(self.conn, "s3", "shared/x", "")
        self.unchanged("my-review", session="s3")  # profile without skills
        os.makedirs(f"{self.tmp.name}/config/profiles")
        with open(f"{self.tmp.name}/config/profiles/p.yaml", "w") as f:
            f.write("phases:\n  - key: a\n  - key: b\nflows:\n  main: [a]\nskills:\n  out: b\n  typo: nope\n")
        self.new("shared/y", "p")
        ts.bind(self.conn, "s4", "shared/y", "")
        self.unchanged("out", session="s4")  # phase out of the flow
        self.unchanged("typo", session="s4")  # unknown phase


class TestMissingProfile(Base):
    def test_profile_gone(self):
        # the plugin giving odoo-ps is uninstalled: the task keeps its phases, a warning everywhere, nothing silent
        self.new("odoo/acme/1", "odoo-ps")
        self.set("odoo/acme/1", "analysis=done", "implementation=active")
        stored = sorted(r[0] for r in self.conn.execute("SELECT phase FROM phases WHERE task = 'odoo/acme/1'"))
        ts.give_dirs(self.conn, "task-status-odoo-ps", "")
        ts._STANDINS.clear()
        err = io.StringIO()
        with unittest.mock.patch("sys.stderr", err):
            st = ts.state(self.conn, "odoo/acme/1")
            out = ts.pane(st)
            ts.state(self.conn, "odoo/acme/1")
        self.assertEqual(st["profile"], "odoo-ps")
        self.assertEqual(sorted(st["phases"]), stored)  # no phase of default instead
        self.assertEqual(st["phases"]["implementation"], "active")
        self.assertIn("profile odoo-ps not found", st["warning"])
        self.assertEqual(out["warning"], st["warning"])
        self.assertEqual(out["profile"], "odoo-ps")
        self.assertEqual(err.getvalue().count("profile odoo-ps not found"), 1)  # once per process
        self.assertIn("warning: profile odoo-ps not found", ts.show_text(st))
        self.assertIn("warning: profile odoo-ps not found", ts.summary(st))
        # set still works on the stored phases, nothing added
        with unittest.mock.patch("sys.stderr", io.StringIO()):
            phases, fields = ts.parse_pairs(ts.task_profile(self.conn, ts.get_task(self.conn, "odoo/acme/1")),
                                            ["implementation=done"])
            with ts.transaction(self.conn):
                ts.apply_set(self.conn, "odoo/acme/1", phases, fields)
        after = sorted(r[0] for r in self.conn.execute("SELECT phase FROM phases WHERE task = 'odoo/acme/1'"))
        self.assertEqual(after, stored)

    def test_cli_shows_the_error(self):
        self.new("odoo/acme/2", "odoo-ps")
        ts.give_dirs(self.conn, "task-status-odoo-ps", "")
        out = self.run_cli("pane", "--json", "--task", "odoo/acme/2")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("profile odoo-ps not found", out.stderr)
        self.assertIn("profile odoo-ps not found", json.loads(out.stdout)["warning"])
        shown = self.run_cli("show", "--task", "odoo/acme/2")
        self.assertIn("warning: profile odoo-ps not found", shown.stdout)

    def test_new_with_unknown_profile_warns(self):
        err = io.StringIO()
        with unittest.mock.patch("sys.stderr", err):
            self.new("shared/y", "nope")
        self.assertEqual(ts.get_task(self.conn, "shared/y")["profile"], "default")
        self.assertIn("profile nope not found", err.getvalue())


class TestGithub(Base):
    PR = {"ref": "odoo-ps/acme#12", "number": 12, "url": "https://github.com/odoo-ps/acme/pull/12", "state": "OPEN",
          "reviewDecision": ""}

    def setUp(self):
        super().setUp()
        self.new("odoo/acme/4321", "odoo-ps")
        self.set("odoo/acme/4321", "brain=ok", "analysis=ok", "impl=ok", "quality=ok", "local=ok", "pr=active")

    def github(self, **pr):
        out = self.run_cli("github", "--task", "odoo/acme/4321", "--json", json.dumps({**self.PR, **pr}))
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout.strip()

    def st(self):
        return ts.state(self.conn, "odoo/acme/4321")

    def test_open_approved_merged(self):
        self.assertEqual(self.github(), "changed: pr uat review pr")  # pr done -> uat, review active (no flow: first of the profile), field pr
        st = self.st()
        self.assertEqual((st["phases"]["pr"], st["fields"]["pr"]), ("done", "odoo-ps/acme#12"))
        self.assertEqual(self.github(), "unchanged")  # same PR state: nothing to apply
        self.assertEqual(self.github(reviewDecision="CHANGES_REQUESTED"), "changed: review")
        self.assertEqual(self.st()["phases"]["review"], "ko")
        self.set("odoo/acme/4321", "review=active")  # by hand after GitHub: kept while the PR does not change
        self.assertEqual(self.github(reviewDecision="CHANGES_REQUESTED"), "unchanged")
        self.assertEqual(self.st()["phases"]["review"], "active")
        self.set("odoo/acme/4321", "uat=ok")
        self.assertEqual(self.github(reviewDecision="APPROVED", state="MERGED"), "changed: review release next")
        st = self.st()
        self.assertEqual((st["phases"]["review"], st["phases"]["release"]), ("done", "done"))
        self.assertTrue(st["fields"]["next"].startswith("my-clean acme "))
        origins = {r[0] for r in self.conn.execute("SELECT origin FROM events WHERE name LIKE 'phase:%' AND "
                                                    "session = '' AND value = 'ko'")}
        self.assertEqual(origins, {"github"})

    def test_review_from_github_keeps_uat_active(self):
        self.github()
        self.assertEqual(self.github(reviewDecision="APPROVED"), "changed: review")  # sibling uat never closed
        st = self.st()["phases"]
        self.assertEqual((st["uat"], st["review"], st["release"]), ("active", "done", "todo"))

    def test_new_pr_replaces_the_field(self):
        self.github()
        self.assertEqual(self.github(ref="odoo-ps/acme#13", number=13), "changed: pr")
        self.assertEqual(self.st()["fields"]["pr"], "odoo-ps/acme#13")

    def test_back_before_pr_drops_a_merged_pr(self):
        self.github(state="MERGED")
        self.set("odoo/acme/4321", "review=active")  # after the pr phase: field kept
        self.assertEqual(self.st()["fields"]["pr"], "odoo-ps/acme#12")
        self.set("odoo/acme/4321", "impl=active")  # back before pr (UAT feedback, reopening): a new PR will come
        self.assertNotIn("pr", self.st()["fields"])
        origin = self.conn.execute("SELECT origin FROM events WHERE name = 'pr' AND value = ''").fetchone()
        self.assertEqual(origin, ("task-status",))
        self.assertEqual(self.github(state="MERGED"), "unchanged")  # same old PR seen again from the branch
        self.assertEqual(self.github(state="MERGED", reviewDecision="APPROVED"), "unchanged")  # set aside
        self.assertEqual(self.st()["phases"]["release"], "done")  # untouched by the old PR (set by its merge)
        self.assertEqual(self.github(ref="odoo-ps/acme#13", number=13), "changed: pr")
        self.assertEqual(self.st()["fields"]["pr"], "odoo-ps/acme#13")

    def test_back_before_pr_after_a_release_without_github_event(self):
        # task migrated done: field pr and release done, no github event yet
        self.set("odoo/acme/4321", "pr=ok", "uat=ok", "review=ok", "release=ok", "pr=odoo-ps/acme#12")
        self.set("odoo/acme/4321", "analysis=active", "impl=todo", "pr=todo", "release=todo")
        self.assertNotIn("pr", self.st()["fields"])
        self.assertEqual(self.github(state="MERGED"), "unchanged")  # old PR, head of the reused branch
        st = self.st()
        self.assertEqual((st["phases"]["pr"], st["phases"]["release"]), ("todo", "todo"))
        # pr done closes analysis (active) and implementation (todo); nothing active: release (next unfinished) active
        self.assertEqual(self.github(ref="odoo-ps/acme#13", number=13), "changed: pr analysis implementation release pr")
        self.assertEqual(self.st()["phases"]["release"], "active")
        self.assertEqual(self.st()["fields"]["pr"], "odoo-ps/acme#13")

    def test_back_before_pr_keeps_an_open_pr(self):
        self.github(reviewDecision="CHANGES_REQUESTED")
        self.set("odoo/acme/4321", "impl=active")  # fix of a review: same PR
        self.assertEqual(self.st()["fields"]["pr"], "odoo-ps/acme#12")

    def test_without_mapping_or_pr(self):
        self.new("shared/x")
        out = self.run_cli("github", "--task", "shared/x", "--json", json.dumps(self.PR))
        self.assertEqual(out.stdout.strip(), "unchanged")  # profile default: no github mapping
        self.assertEqual(self.run_cli("github", "--task", "odoo/acme/4321", "--json", "null").stdout.strip(), "unchanged")
        self.assertEqual(self.run_cli("github", "--json", "{}", session="nobody").stdout.strip(), "no task")


class TestSession(Base):
    def setUp(self):
        super().setUp()
        self.ctx("resolvers", "--source", "task-status", "--path", CLI, "--priority", "10")

    def labels(self, session):
        """Labels of a session valid now, with their origin."""
        return ts.session_labels(self.conn, session, origins=True)

    def test_task_from_label_task_or_file(self):
        path = self.write("shared/x.md", "# X\n")
        self.new("shared/x", path=path)
        self.assertIsNone(ts.session_task(self.conn, "s1"))
        self.ctx("set", f"file={path}", "--session", "s1", "--origin", "session-name")
        self.assertEqual(ts.session_task(self.conn, "s1"), "shared/x")
        self.assertNotIn("task", ts.session_labels(self.conn, "s1"))  # read only: no label written
        self.ctx("set", "task=odoo/unknown/1", "--session", "s2", "--origin", "odoo")
        self.assertIsNone(ts.session_task(self.conn, "s2"))  # unknown key: no task created
        self.ctx("set", "task=shared/x", "--session", "s3", "--origin", "odoo")
        self.assertEqual(ts.session_task(self.conn, "s3"), "shared/x")
        ts.bind(self.conn, "s3", "", "")  # bound to none: no task, whatever the labels
        self.assertIsNone(ts.session_task(self.conn, "s3"))

    def test_labels_through_view(self):
        """Labels read through the view labels_v1 of session-labels: value at ts, ended left out; a base without the
        view (older session-labels) -> no labels, no error."""
        self.ctx("set", "phase=analysis", "--session", "s1", "--from", "2026-12-04T10:00:00.000Z")
        self.ctx("set", "phase=", "--session", "s1", "--from", "2026-12-04T11:00:00.000Z")
        self.assertEqual(ts.session_labels(self.conn, "s1", "2026-12-04T09:00:00.000Z"), {})
        self.assertEqual(ts.session_labels(self.conn, "s1", "2026-12-04T10:30:00.000Z"), {"phase": "analysis"})
        self.assertEqual(ts.session_labels(self.conn, "s1"), {})
        self.assertEqual(ts.bind_start(self.conn, "s1"), "")  # never had a label task / file: from its start
        self.ctx("set", "task=x", "--session", "s1", "--from", "2026-12-04T12:00:00.000Z")
        self.ctx("set", "task=", "--session", "s1", "--from", "2026-12-04T12:30:00.000Z")
        self.assertIsNone(ts.bind_start(self.conn, "s1"))  # had one, even ended: from now
        base = sqlite3.connect(ts.context_db(self.conn))
        base.execute("DROP VIEW labels_v1")
        base.close()
        self.assertEqual(ts.session_labels(self.conn, "s1", "2026-12-04T10:30:00.000Z"), {})

    def test_new_key(self):
        self.ctx("set", "project=shared/cl-clean", "subject=Purge des DB", "--session", "s1", "--origin", "x")
        self.assertEqual(ts.new_key(self.conn, "s1", ""), "shared/cl-clean/purge-des-db")
        self.ctx("set", "task=odoo/acme/4321", "--session", "s2", "--origin", "odoo")
        self.assertEqual(ts.new_key(self.conn, "s2", ""), "odoo/acme/4321")
        self.assertEqual(ts.new_key(self.conn, "s3", ""), "session/s3")
        path = self.write("shared/plan-abc.md", "")
        self.assertEqual(ts.new_key(self.conn, "s3", path), "shared/abc")
        with self.assertRaisesRegex(ValueError, "no key for"):
            ts.new_key(self.conn, "s2", self.write("elsewhere/z.md", ""))

    def test_cli_new_use_set(self):
        path = self.write("odoo/acme/4321-thing.md", "# Thing to do\n")
        out = self.run_cli("new", "--file", path, session="s1")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("odoo/acme/4321  [odoo-ps]  Thing to do", out.stdout)
        out = self.run_cli("set", "brain=ok", "analysis=active", "next=ask the client", session="s1")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("changed: brainstorming analysis next", out.stdout)
        out = self.run_cli("show", "--json", session="s1")
        self.assertEqual(json.loads(out.stdout)["fields"]["next"], "ask the client")
        self.assertEqual(self.run_cli("use", "4321", session="s2").returncode, 0)
        self.assertEqual(self.labels("s2"), {"task": ("odoo/acme/4321", "task-status"), "file": (path, "task-status"),
                                             "phase": ("analysis", "task-status"), "pass": ("1", "task-status")})
        self.assertEqual(self.run_cli("use", "none", session="s2").returncode, 0)
        self.assertIsNone(ts.session_task(self.conn, "s2"))
        self.assertEqual(ts.session_labels(self.conn, "s2"), {})
        out = self.run_cli("show", "--json", session="s9")
        self.assertEqual((out.returncode, out.stdout.strip()), (0, "{}"))  # no task: {} for the pane
        out = self.run_cli("show", "--json", "--session", "s1")
        data = json.loads(out.stdout)
        self.assertEqual(data["profile_def"]["name"], "odoo-ps")
        self.assertIn("github", data["profile_def"])
        out = self.run_cli("set", "foo=1", session="s1")
        self.assertEqual(out.returncode, 2)
        self.assertIn("unknown phase or field foo", out.stderr)
        out = self.run_cli("show", session="s9")
        self.assertIn("no task for this session", out.stderr)
        self.assertIn("odoo/acme/4321", self.run_cli("list", "--open").stdout)
        self.assertIn("closed", self.run_cli("close", "--task", "4321").stdout)
        self.assertEqual(self.run_cli("list", "--open").stdout, "")

    def test_set_next_reminds_phase(self):
        self.assertEqual(self.run_cli("new", "odoo/acme/7", session="s1").returncode, 0)
        out = self.run_cli("set", "implementation=active", "next=push", session="s1").stdout
        self.assertNotIn("Active phase", out)  # a phase is given
        out = self.run_cli("set", "next=open the PR", session="s1").stdout
        self.assertTrue(out.endswith("Active phase: Implementation (done: implementation commit (worktree, task DB)). "
                                     "If next goes beyond it: task-status set implementation=done\n"), out)
        out = self.run_cli("set", "analysis=active", "next=x", session="s1").stdout
        self.assertNotIn("Active phase", out)
        out = self.run_cli("set", "waiting=me", session="s1").stdout
        self.assertNotIn("Active phase", out)  # no next
        out = self.run_cli("set", "next=", session="s1").stdout
        self.assertNotIn("Active phase", out)  # empty next
        out = self.run_cli("set", "next=y", "--origin", "me", session="s1").stdout
        self.assertNotIn("Active phase", out)  # not the agent
        out = self.run_cli("set", "next=z", session="s1").stdout
        self.assertRegex(out, r"Active phase: Analysis \(done: .+\), Implementation \(done: ")
        self.assertTrue(out.endswith("task-status set <phase>=done\n"), out)

    def test_set_next_reminder_no_active_or_finished(self):
        self.assertEqual(self.run_cli("new", "shared/x", "--profile", "default", session="s1").returncode, 0)
        out = self.run_cli("set", "next=start", session="s1").stdout
        self.assertTrue(out.endswith("\nNo active phase: set the current phase active (task-status set <phase>=active)\n"),
                        out)
        self.write("../config/profiles/bare.yaml", "label: Bare\nphases:\n  - key: a\n    label: A\n    actor: me\n"
                   "fields: [next]\n")
        self.assertEqual(self.run_cli("new", "shared/y", "--profile", "bare", session="s2").returncode, 0)
        self.run_cli("set", "a=active", session="s2")
        out = self.run_cli("set", "next=go", session="s2").stdout
        self.assertTrue(out.endswith("Active phase: A. If next goes beyond it: task-status set a=done\n"), out)
        out = self.run_cli("set", "a=done", "next=wrap up", session="s2").stdout
        self.assertNotIn("Active phase", out)  # finished

    def resolve(self, session, labels=None):
        """Answer of the resolver, by the CLI as session-labels calls it."""
        out = self.run_cli("resolve", stdin=json.dumps({"session": session, "cwd": "/", "title": "", "transcript": "",
                                                         "labels": labels or {}}))
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_resolver(self):
        path = self.write("shared/x.md", "# X\n")
        self.new("shared/x", path=path)
        self.new("shared/nofile")
        # by the label file, or the label task when it is registered; nothing else. A label given in input is not
        # answered again (session-labels asks once more without the labels this resolver gave)
        self.assertEqual(self.resolve("s1", {"file": path}),
                         {"labels": {"task": "shared/x", "phase": "brainstorming", "pass": "1"}})
        self.assertEqual(self.resolve("s1", {"task": "shared/nofile", "file": path}),
                         {"labels": {"phase": "brainstorming", "pass": "1"}})
        self.assertEqual(self.resolve("s1", {"task": "shared/x"}),
                         {"labels": {"file": path, "phase": "brainstorming", "pass": "1"}})
        self.assertEqual(self.resolve("s1", {"task": "odoo/unknown/1", "file": path})["labels"]["task"], "shared/x")
        self.assertEqual(self.resolve("s1", {"task": "odoo/unknown/1"}), {"labels": {}})
        self.assertEqual(self.resolve("s1"), {"labels": {}})
        # phase / pass: current phase of the task (first active, else last reached) and its pass
        self.set("shared/x", "brainstorming=ok", "analysis=active")
        self.set("shared/x", "analysis=ko", "brainstorming=active")  # rework: second pass of brainstorming
        answer = self.resolve("s1", {"file": path})["labels"]
        self.assertEqual((answer["phase"], answer["pass"]), ("brainstorming", "2"))
        self.set("shared/x", "brainstorming=ok", "analysis=ok", "implementation=todo")  # explicit: not activated
        self.assertEqual(ts.current_phase(ts.state(self.conn, "shared/x")), ("analysis", 1))  # last reached
        self.assertEqual(ts.state(self.conn, "shared/x")["reprises"], {"brainstorming": ["analysis"]})
        # binding first (since = its start), over the labels; bound to none -> ''
        ts.bind(self.conn, "s2", "shared/nofile", "2026-12-04T10:00:00.000Z")
        self.assertEqual(self.resolve("s2", {"file": path}),
                         {"labels": {"task": "shared/nofile", "phase": "brainstorming", "pass": "1"},
                          "since": "2026-12-04T10:00:00.000Z"})
        ts.bind(self.conn, "s3", "shared/x", "")  # from the start of the session: no since
        self.assertNotIn("since", self.resolve("s3"))
        ts.bind(self.conn, "s4", "", "2026-12-04T11:00:00.000Z")
        self.assertEqual(self.resolve("s4", {"file": path}),
                         {"labels": {"task": "", "file": "", "phase": "", "pass": ""},
                          "since": "2026-12-04T11:00:00.000Z"})
        # project: field `project` of the task, when it has one (whatever the labels hold)
        self.set("shared/x", "project=shared/composants")
        self.assertEqual(self.resolve("s1", {"file": path})["labels"]["project"], "shared/composants")
        self.assertEqual(self.resolve("s3")["labels"]["project"], "shared/composants")
        self.assertNotIn("project", self.resolve("s2")["labels"])  # its task has no project
        self.assertNotIn("project", self.resolve("s4")["labels"])  # none
        # errors: exit code != 0 (session-labels keeps the labels as they are)
        self.assertNotEqual(self.run_cli("resolve", stdin="{not json").returncode, 0)
        self.assertNotEqual(self.run_cli("resolve", stdin="[1]").returncode, 0)

    def test_seed_from_labels(self):
        """Bindings filled once from the labels task of session-labels (view labels_v1): origin task-status or
        manual, a manual one ended -> none; the other origins are not bindings."""
        self.ctx("set", "task=shared/a", "--session", "s1", "--from", "2026-12-04T10:00:00.000Z", "--origin", "task-status")
        self.ctx("set", "task=shared/b", "--session", "s2")  # manual, from now
        self.ctx("set", "task=shared/c", "--session", "s3", "--origin", "odoo")
        self.ctx("set", "task=shared/d", "--session", "s4", "--from", "2026-12-04T10:00:00.000Z")
        self.ctx("unset", "task", "--session", "s4")  # use none of the old task-status
        self.ctx("set", "task=shared/e", "--session", "s5", "--from", "2026-12-04T10:00:00.000Z", "--origin", "task-status")
        self.ctx("set", "task=shared/f", "--session", "s5", "--from", "2026-12-04T11:00:00.000Z", "--origin", "odoo")
        before = self.label_rows()
        rows = lambda: dict((s, (t, ts_)) for s, t, ts_ in self.conn.execute("SELECT * FROM bindings"))  # noqa: E731
        self.assertEqual(ts.binding(self.conn, "s1"), ("shared/a", "2026-12-04T10:00:00.000Z"))
        found = rows()
        self.assertEqual(set(found), {"s1", "s2", "s4"})
        self.assertEqual(found["s2"][0], "shared/b")
        self.assertEqual(found["s4"][0], "")
        self.assertTrue(ts.get_meta(self.conn, ts.SEEDED))
        self.ctx("set", "task=shared/g", "--session", "s6")
        ts.bind(self.conn, "s7", "shared/a", "")
        self.assertNotIn("s6", rows())  # once only
        self.assertEqual(self.label_rows(), before + [("s6", "task", "shared/g", "manual")])  # read only

    def label_rows(self):
        base = sqlite3.connect(ts.context_db(self.conn))
        try:
            return base.execute("SELECT session, key, value, origin FROM labels ORDER BY session, key, ts_from").fetchall()
        finally:
            base.close()

    def test_binding_inherited_after_clear(self):
        """/clear: a new session of the same title takes, once and from its start, the binding (even none) of the
        most recent other session of that title (none if it has no binding); no title -> nothing."""
        base = sqlite3.connect(ts.context_db(self.conn))
        for sid, title, seen in (("s1", "foo", "1"), ("s2", "foo", "2"), ("s3", "foo", "3"), ("s4", "", "4"),
                                 ("s5", "", "5")):
            base.execute("INSERT INTO sessions (session, first_seen, last_seen) VALUES (?, ?, ?)", (sid, seen, seen))
            if title:
                base.execute("INSERT INTO titles VALUES (?, ?, ?)", (sid, seen, title))
        base.commit()
        base.close()
        self.new("t1")
        ts.bind(self.conn, "s1", "t1", "2026-12-04T10:00:00.000Z")
        ts.bind(self.conn, "s2", "", "2026-12-04T11:00:00.000Z")  # most recent with a binding: none
        ts.bind(self.conn, "s4", "t1", "")
        self.assertEqual(ts.binding(self.conn, "s3", ask=False), ("", ""))
        ts.bind(self.conn, "s2", "t1", "2026-12-04T12:00:00.000Z")
        self.assertEqual(ts.binding(self.conn, "s3", ask=False), ("", ""))  # once only
        base = sqlite3.connect(ts.context_db(self.conn))
        base.execute("INSERT INTO sessions (session, first_seen, last_seen) VALUES ('s7', '6', '6')")
        base.execute("INSERT INTO titles VALUES ('s7', '6', 'foo')")  # most recent, without binding
        base.commit()
        base.close()
        self.assertIsNone(ts.binding(self.conn, "s8", ask=False))  # unknown session: no title
        ts.bind(self.conn, "s7", "t1", "")
        base = sqlite3.connect(ts.context_db(self.conn))
        base.execute("INSERT INTO sessions (session, first_seen, last_seen) VALUES ('s6', '7', '7')")
        base.execute("INSERT INTO titles VALUES ('s6', '7', 'foo')")
        base.commit()
        base.close()  # s6 follows the most recent one: s7
        self.assertEqual(ts.choose_task(self.conn, "s6", {}, ask=False), ("t1", ""))
        self.assertIsNone(ts.binding(self.conn, "s5", ask=False))  # no title
        self.assertIsNone(ts.binding(self.conn, "unknown", ask=False))
        out = self.run_cli("show", "--session", "s6")
        self.assertIn("t1", out.stdout, out.stderr)

    def test_seed_waits_for_the_view(self):
        base = sqlite3.connect(ts.context_db(self.conn))
        base.execute("DROP VIEW labels_v1")
        base.close()
        self.assertIsNone(ts.binding(self.conn, "s1"))
        self.assertEqual(ts.get_meta(self.conn, ts.SEEDED), "")  # tried again later

    def test_resolver_seeds_without_cli(self):
        # in the resolver: the base kept in meta only, never `session-labels db`
        self.conn.execute("DELETE FROM meta WHERE key = 'context.db'")
        with unittest.mock.patch.object(ts, "context", side_effect=AssertionError("CLI called")):
            self.assertEqual(ts.resolver_answer(self.conn, {"session": "s1", "labels": {}}), {"labels": {}})
        self.assertEqual(ts.get_meta(self.conn, ts.SEEDED), "")

    def test_set_asks_resolve(self):
        path = self.write("shared/y.md", "# Y\n")
        self.assertEqual(self.run_cli("new", "--file", path, session="s1").returncode, 0)
        self.assertEqual(ts.session_labels(self.conn, "s1")["phase"], "brainstorming")
        self.assertEqual(self.run_cli("set", "brain=ok", "analysis=start", session="s1").returncode, 0)
        self.assertEqual(ts.session_labels(self.conn, "s1")["phase"], "analysis")
        self.assertEqual(self.run_cli("set", "--task", "shared/y", "analysis=ok", session="s2").returncode, 0)
        self.assertEqual(ts.session_labels(self.conn, "s2"), {})  # another task than its own: labels untouched

    def test_use_over_old_manual(self):
        """An explicit `use` wins over a manual label of another task / file (an old /task use): given to
        session-labels as manual input; without such a label, the binding alone (resolver)."""
        old = self.write("shared/old.md", "# Old\n")
        new = self.write("shared/new.md", "# New\n")
        self.new("shared/old", path=old)
        self.new("shared/new", path=new)
        self.new("shared/bare")
        self.ctx("set", "task=shared/old", f"file={old}", "--session", "s1")  # manual
        self.assertEqual(self.run_cli("use", "shared/new", session="s1").returncode, 0)
        labels = self.labels("s1")
        self.assertEqual((labels["task"], labels["file"]), (("shared/new", "manual"), (new, "manual")))
        self.assertEqual(labels["phase"], ("brainstorming", "task-status"))
        self.assertEqual(self.run_cli("use", "shared/bare", session="s1").returncode, 0)  # no file: manual one ended
        self.assertEqual(ts.session_labels(self.conn, "s1"), {"task": "shared/bare", "phase": "brainstorming",
                                                              "pass": "1"})
        self.assertEqual(self.run_cli("use", "none", session="s1").returncode, 0)
        self.assertEqual(ts.session_labels(self.conn, "s1"), {})
        self.assertEqual(self.run_cli("use", "shared/new", session="s2").returncode, 0)  # no manual label
        self.assertEqual(self.labels("s2")["task"], ("shared/new", "task-status"))

    def test_use_from_start(self):
        # a session that never had a task: from its start; after `use none`, from now
        self.new("shared/u")
        self.assertEqual(self.run_cli("use", "shared/u", session="s3").returncode, 0)
        self.assertEqual(ts.session_labels(self.conn, "s3", starts=True)["task"], ("shared/u", ""))
        self.assertEqual(self.run_cli("use", "none", session="s3").returncode, 0)
        self.assertEqual(ts.session_labels(self.conn, "s3"), {})
        self.assertEqual(self.run_cli("use", "shared/u", session="s3").returncode, 0)
        self.assertGreater(ts.session_labels(self.conn, "s3", starts=True)["task"][1], "")

    def test_rename(self):
        self.new("shared/old")
        self.set("shared/old", "analysis=active", "next=x")
        self.ctx("set", "task=shared/old", "--session", "s1")
        ts.bind(self.conn, "s2", "shared/old", "")
        out = self.run_cli("rename", "shared/old", "shared/new")
        self.assertIn("1 session labels", out.stdout)
        st = ts.state(self.conn, "shared/new")
        self.assertEqual((st["phases"]["analysis"], st["fields"]["next"]), ("active", "x"))
        self.assertIsNone(ts.get_task(self.conn, "shared/old"))
        self.assertEqual(ts.session_task(self.conn, "s1"), "shared/new")
        self.assertEqual(ts.binding(self.conn, "s2"), ("shared/new", ""))

    def test_file(self):
        # attach a file to a task created without one, then follow its move (archive)
        self.new("odoo/acme/4321", "odoo-ps")
        self.ctx("set", "task=odoo/acme/4321", "--session", "s1", "--from", "2026-12-04T10:00:00.000Z",
                 "--origin", "odoo")
        path = self.write("odoo/acme/4321-thing.md", "# Thing\n")
        out = self.run_cli("file", path, session="s1")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(ts.get_task(self.conn, "odoo/acme/4321")["file"], path)
        self.assertEqual(self.labels("s1")["file"], (path, "task-status"))  # by the resolver, after a resolve asked
        self.assertEqual(self.run_cli("file", path, session="s1").stdout.strip(), f"odoo/acme/4321: {path}")
        self.new("shared/other")
        out = self.run_cli("file", path, "--task", "shared/other")
        self.assertIn("already the file of task odoo/acme/4321", out.stderr)
        self.assertIn("no file", self.run_cli("file", path + ".x", "--task", "4321").stderr)
        self.ctx("set", f"file={path}", "--session", "s2", "--origin", "session-name")  # only a label file
        archived = os.path.join(self.files, "odoo/acme/archive/4321-thing.md")
        os.makedirs(os.path.dirname(archived))
        os.rename(path, archived)
        out = self.run_cli("file", archived, "--task", "odoo/acme/4321")
        self.assertIn(f"was {path}, 2 session labels", out.stdout)
        self.assertEqual(ts.session_task(self.conn, "s2"), "odoo/acme/4321")
        self.assertEqual(ts.session_labels(self.conn, "s1")["file"], archived)
        self.assertEqual([e[0] for e in self.conn.execute("SELECT value FROM events WHERE name = 'file'")],
                         [path, archived])

    def test_hook(self):
        path = self.write("shared/x.md", "# X\n")
        self.new("shared/x", path=path, title="The X")
        self.set("shared/x", "analysis=active", "next=decide", "waiting=me")
        self.ctx("set", f"file={path}", "--session", "s1", "--origin", "session-name")
        out = self.run_cli("hook", stdin=json.dumps({"session_id": "s1", "cwd": "/", "source": "startup"}))
        context = json.loads(out.stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("shared/x - The X", context)
        self.assertIn("◆ Analysis", context)
        self.assertIn("waiting: me; next: decide", context)
        self.assertEqual(self.run_cli("hook", stdin=json.dumps({"session_id": "s2"})).stdout, "")
        bad = self.run_cli("hook", stdin="{not json")
        self.assertEqual((bad.returncode, bad.stdout), (0, ""))

    def test_written(self):
        def write(path, session="s1"):
            out = self.run_cli("hook", stdin=json.dumps({"hook_event_name": "PostToolUse", "session_id": session,
                                                         "tool_name": "Write", "tool_input": {"file_path": path}}))
            self.assertEqual(out.returncode, 0, out.stderr)
            return json.loads(out.stdout)["hookSpecificOutput"]["additionalContext"] if out.stdout else ""

        # track pattern, no task -> created, session bound
        plan = self.write("shared/plan-abc.md", "# Abc plan\n")
        self.assertIn("task shared/abc created (profile default)", write(plan))
        self.assertEqual((ts.get_task(self.conn, "shared/abc")["file"], ts.get_task(self.conn, "shared/abc")["title"]),
                         (plan, "Abc plan"))
        self.assertEqual(ts.session_task(self.conn, "s1"), "shared/abc")
        self.assertEqual(write(plan), "")  # already its file
        # pattern without track -> nothing
        self.assertEqual(write(self.write("shared/notes.md", "x\n")), "")
        self.assertIsNone(ts.get_task(self.conn, "shared/notes"))
        # task created before its file -> attached; renamed file -> followed
        self.new("odoo/acme/4321", "odoo-ps")
        short = self.write("odoo/acme/4321-a.md", "# A\n")
        self.assertIn(f"task odoo/acme/4321: file {short}", write(short, "s2"))
        long = self.write("odoo/acme/4321-a-b.md", "# A B\n")
        self.assertEqual(write(long, "s2"), "")  # the task has an existing file
        os.remove(short)
        self.assertIn("file", write(long, "s2"))
        self.assertEqual(ts.get_task(self.conn, "odoo/acme/4321")["file"], long)
        # archive, file outside keys.conf, missing file -> nothing
        self.assertEqual(write(self.write("odoo/acme/archive/9999-x.md", "x\n")), "")
        self.assertEqual(write(self.write("other/x.md", "x\n")), "")
        self.assertEqual(write(self.files + "/shared/plan-gone.md"), "")

    def test_hook_runs_observe(self):
        # new session: no label yet -> the hook runs the resolvers of session-labels itself (session-name here)
        path = self.write("tools/tasks/abc-plan.md", "---\nphases:\n---\n# Abc\n")
        with open(f"{self.tmp.name}/sc/layout.conf", "w") as f:
            f.write(f"project outils/tools {self.files}/tools\nitem outils/tools [a-z]+\n")
        self.new("outils/tools/abc", path=path)
        title = "outils/tools/abc : analysis - abc plan"
        transcript = self.write("t/s1.jsonl", json.dumps({"type": "custom-title", "customTitle": title},
                                                       separators=(",", ":"))
                                + "\n")
        out = self.run_cli("hook", stdin=json.dumps({"session_id": "s1", "transcript_path": transcript,
                                                     "cwd": self.files, "source": "startup"}))
        self.assertIn("outils/tools/abc", out.stdout, out.stderr)


class TestNoLabelWrite(Base):
    """task-status never writes the base of session-labels: it only asks its CLI (resolve, relabel, set / unset by
    hand) and reads its view labels_v1."""

    def test_source_has_no_label_write(self):
        source = ts.read(os.path.join(HERE, "task_status.py"))
        for forbidden in ("UPDATE labels", "INSERT INTO labels", "INSERT OR REPLACE INTO labels", "DELETE FROM labels",
                          "set_labels", "write_labels"):
            self.assertNotIn(forbidden, source)

    def test_requests_only(self):
        # a fake session-labels CLI: logs every request, gives the real base for `db` (labels read by the view)
        log = f"{self.tmp.name}/requests.log"
        fake = f"{self.tmp.name}/session-labels"
        real = SESSION_LABELS
        with open(fake, "w") as f:
            f.write(f'#!/bin/sh\necho "$*" >> {log}\n[ "$1" = db ] && exec {real} db\nexit 0\n')
        os.chmod(fake, 0o755)
        os.environ["SESSION_LABELS_CLI"] = fake
        base = ts.context_db(self.conn)
        path = self.write("shared/plan-x.md", "# X\n")

        def requests(*args, session="s1"):
            open(log, "w").close()
            out = self.run_cli(*args, session=session)
            self.assertEqual(out.returncode, 0, out.stderr)
            return [line for line in ts.read(log).splitlines() if line != "db" and not line.startswith("key-of ")]

        self.assertEqual(requests("new", "--file", path), ["resolve --session s1"])
        self.assertEqual(requests("set", "brain=ok", "analysis=active"), ["resolve --session s1"])
        self.assertEqual(requests("set", "next=go"), [])  # no phase changed: same answers
        self.assertEqual(requests("show"), [])
        self.assertEqual(requests("pane", "--json"), [])
        self.assertEqual(requests("use", "none"), ["resolve --session s1"])
        moved = self.write("shared/archive/plan-x.md", "# X\n")
        self.assertEqual(requests("file", moved, "--task", "shared/x", session="s2"),
                         [f"relabel file {path} {moved}"])  # s2 does not work on it: no resolve
        self.assertEqual(requests("rename", "shared/x", "shared/y", session="s2"), ["relabel task shared/x shared/y"])
        rows = sqlite3.connect(base).execute("SELECT COUNT(*) FROM labels").fetchone()[0]
        self.assertEqual(rows, 0)
        self.assertEqual(ts.binding(self.conn, "s1"), ("", ts.binding(self.conn, "s1")[1]))


class TestExport(Base):
    def setUp(self):
        super().setUp()
        self.out = f"{self.tmp.name}/out"

    def run_cli(self, *args):
        out = io.StringIO()
        ts.main(list(args), out=out)
        return out.getvalue().splitlines()

    def test_bindings_round_trip_and_idempotent(self):
        self.new("shared/x")
        ts.bind(self.conn, "s1", "shared/x", "")
        ts.bind(self.conn, "s2", "", "2026-01-01T00:00:00.000Z")
        ts.export(self.conn, self.out)
        self.assertEqual(read_text(f"{self.out}/bindings.tsv").splitlines()[0], "session\ttask\tts")
        other = ts.connect(f"{self.tmp.name}/other.db")
        try:
            ts.bind(other, "s2", "shared/y", "T")  # already bound: never overwritten
            added = ts.import_tsv(other, self.out, apply=True)
            self.assertEqual(added["bindings"], 1)
            self.assertEqual(ts.binding(other, "s1"), ("shared/x", ""))
            self.assertEqual(ts.binding(other, "s2"), ("shared/y", "T"))
            self.assertEqual(sum(ts.import_tsv(other, self.out, apply=True).values()), 0)
        finally:
            other.close()

    def test_old_export_without_bindings_imports(self):
        self.new("shared/x")
        ts.export(self.conn, self.out)
        os.remove(f"{self.out}/bindings.tsv")
        other = ts.connect(f"{self.tmp.name}/other.db")
        try:
            self.assertEqual(ts.import_tsv(other, self.out, apply=True)["bindings"], 0)
            self.assertIsNotNone(ts.get_task(other, "shared/x"))
        finally:
            other.close()

    def test_write_only_on_change(self):
        self.new("shared/x")
        self.assertIn("tasks.tsv: 1 rows written", ts.export(self.conn, self.out))
        before = {t: os.stat(f"{self.out}/{t}.tsv").st_mtime_ns for t in ts.TABLES}
        self.assertEqual(ts.export(self.conn, self.out), ["nothing to write"])
        self.assertEqual(before, {t: os.stat(f"{self.out}/{t}.tsv").st_mtime_ns for t in ts.TABLES})
        self.set("shared/x", "next=go")
        report = ts.export(self.conn, self.out)
        self.assertIn("fields.tsv: 1 rows written", report)
        self.assertNotIn("tasks.tsv: 1 rows written", report)
        self.assertFalse([n for n in os.listdir(self.out) if n.endswith(".tmp")])

    def test_export_needs_a_dir(self):
        with self.assertRaises(ValueError) as caught:
            self.run_cli("export")
        self.assertIn("usage: export <dir>", str(caught.exception))
        self.run_cli("export", self.out)
        self.assertTrue(os.path.isdir(self.out))

    def test_round_trip(self):
        self.new("shared/x", title="tab\there\nnew line")
        self.set("shared/x", "analysis=active", "next=a\\b")
        folder = f"{self.tmp.name}/export"
        self.assertEqual(ts.export(self.conn, folder)[0], "tasks.tsv: 1 rows written")
        counts = {table: len(read_text(f"{folder}/{table}.tsv").splitlines()) - 1 for table in ts.TABLES}
        self.assertEqual(counts["tasks"], 1)
        other = ts.connect(f"{self.tmp.name}/other.db")
        try:
            self.assertEqual(ts.import_tsv(other, folder)["tasks"], 1)
            self.assertIsNone(ts.get_task(other, "shared/x"))  # without apply: rolled back
            added = ts.import_tsv(other, folder, apply=True)
            self.assertEqual(added, counts)
            self.assertEqual(ts.state(other, "shared/x"), ts.state(self.conn, "shared/x"))
            self.assertEqual(sum(ts.import_tsv(other, folder, apply=True).values()), 0)
        finally:
            other.close()

    def test_crlf_lines(self):
        # an export edited / copied on Windows: \r\n line ends, values unchanged; a \r inside a value round trips
        self.new("shared/x", title="carriage\rreturn")
        self.set("shared/x", "analysis=active", "next=go")
        folder = f"{self.tmp.name}/export"
        ts.export(self.conn, folder)
        counts = {table: len(read_text(f"{folder}/{table}.tsv").splitlines()) - 1 for table in ts.TABLES}
        for table in ts.TABLES:
            path = f"{folder}/{table}.tsv"
            with open(path, encoding="utf-8", newline="") as f:
                text = f.read()
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(text.replace("\n", "\r\n"))
        other = ts.connect(f"{self.tmp.name}/other.db")
        try:
            self.assertEqual(ts.import_tsv(other, folder, apply=True), counts)
            self.assertEqual(ts.state(other, "shared/x"), ts.state(self.conn, "shared/x"))
            self.assertEqual(ts.get_task(other, "shared/x")["title"], "carriage\rreturn")
            self.assertEqual(ts.get_task(other, "shared/x")["closed"], "")
        finally:
            other.close()


class TestLink(Base):
    FIXTURE = [
        {"id": "task-status@local", "enabled": False, "installPath": "/nonexistent"},
        {"id": "task-status@local", "enabled": True, "readFromFolder": HERE},
        {"id": "builtin", "enabled": True},
    ]

    def shim(self, **kw):
        d = f"{self.tmp.name}/bin"
        r = self.run_cli("link", "--dir", d, **kw)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), f"{d}/task-status")
        return f"{d}/task-status"

    def test_writes_executable_shim(self):
        path = self.shim()
        self.assertTrue(os.access(path, os.X_OK))
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o755)
        self.assertEqual(read_text(path).splitlines()[1], ts.SHIM_MARK)
        self.assertEqual(os.listdir(os.path.dirname(path)), ["task-status"])
        self.shim()  # an earlier shim is replaced

    def test_env_dir(self):
        d = f"{self.tmp.name}/envbin"
        os.environ["TASK_STATUS_LINK_DIR"] = d
        r = self.run_cli("link")
        self.assertEqual(r.stdout.strip(), f"{d}/task-status")

    def test_shim_runs_plugin_through_cache(self):
        path = self.shim()
        root = self.tmp.name
        for d in ("home", "cache", "fakebin"):
            os.makedirs(f"{root}/{d}")
        log = f"{root}/claude.log"
        with open(f"{root}/fakebin/claude", "w") as f:
            f.write(f"#!/bin/sh\necho call >> {log}\ncat <<'EOF'\n{json.dumps(self.FIXTURE)}\nEOF\n")
        os.chmod(f"{root}/fakebin/claude", 0o755)
        env = dict(os.environ, HOME=f"{root}/home", XDG_CACHE_HOME=f"{root}/cache",
                   PATH=f"{root}/fakebin:{os.environ['PATH']}", CLAUDE_CODE_SESSION_ID="")

        def call():
            return subprocess.run([path, "profiles"], capture_output=True, text=True, env=env)

        first = call()
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn("default", first.stdout)
        self.assertEqual(read_text(log).count("call"), 1)
        self.assertEqual(read_text(f"{root}/cache/task-status/cli"), f"{HERE}/bin/task-status")
        self.assertEqual(call().returncode, 0)
        self.assertEqual(read_text(log).count("call"), 1)
        os.unlink(f"{root}/cache/task-status/cli")  # plugin absent
        with open(f"{root}/fakebin/claude", "w") as f:
            f.write("#!/bin/sh\necho '[]'\n")
        missing = call()
        self.assertEqual(missing.returncode, 127)
        self.assertIn("plugin not installed", missing.stderr)

    def test_other_file_needs_force(self):
        d = f"{self.tmp.name}/bin"
        os.makedirs(d)
        with open(f"{d}/task-status", "w") as f:
            f.write("#!/bin/sh\necho mine\n")
        r = self.run_cli("link", "--dir", d)
        self.assertEqual(r.returncode, 2)
        self.assertIn("--force", r.stderr)
        self.assertIn("echo mine", read_text(f"{d}/task-status"))
        self.assertEqual(self.run_cli("link", "--dir", d, "--force").returncode, 0)
        self.assertEqual(read_text(f"{d}/task-status"), ts.SHIM)

    def test_symlink_replaced(self):
        d = f"{self.tmp.name}/bin"
        os.makedirs(d)
        os.symlink(CLI, f"{d}/task-status")
        self.shim()
        self.assertFalse(os.path.islink(f"{d}/task-status"))
        self.assertEqual(read_text(f"{d}/task-status"), ts.SHIM)
        self.assertTrue(os.path.exists(CLI))


class TestPeerCli(unittest.TestCase):
    """peer_cli: env var, meta cache, `claude plugin list --json` (fake claude first in the PATH, logging its calls)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = dict(os.environ)
        root = self.tmp.name
        for name in ("state", "config", "bin", "home"):
            os.makedirs(f"{root}/{name}")
        os.environ.pop("SESSION_LABELS_CLI", None)
        os.environ.update(TASK_STATUS_DIR=f"{root}/state", TASK_STATUS_CONFIG=f"{root}/config", HOME=f"{root}/home",
                          PATH=f"{root}/bin:" + os.environ["PATH"])
        self.log = f"{root}/claude.log"
        self.listing = f"{root}/list.json"
        with open(f"{root}/bin/claude", "w") as f:
            f.write(f'#!/bin/sh\necho "$*" >> {self.log}\ncat {self.listing}\n')
        os.chmod(f"{root}/bin/claude", 0o755)
        self.conn = ts.connect()

    def tearDown(self):
        self.conn.close()
        os.environ.clear()
        os.environ.update(self.env)
        self.tmp.cleanup()

    def plugin(self, name, executable=True):
        """Create <root>/<name>/bin/session-labels; return its root."""
        root = f"{self.tmp.name}/{name}"
        os.makedirs(f"{root}/bin")
        with open(f"{root}/bin/session-labels", "w") as f:
            f.write("#!/bin/sh\n")
        os.chmod(f"{root}/bin/session-labels", 0o755 if executable else 0o644)
        return root

    def entries(self, *entries):
        with open(self.listing, "w") as f:
            json.dump(list(entries), f)

    def lookup(self):
        return ts.peer_cli(self.conn, "session-labels", "session-labels", "SESSION_LABELS_CLI")

    def calls(self):
        return len(ts.read(self.log).splitlines())

    def test_read_from_folder_preferred(self):
        installed, source = self.plugin("cache"), self.plugin("src")
        self.entries({"id": "session-labels@mods", "enabled": True, "installPath": installed,
                      "readFromFolder": source})
        self.assertEqual(self.lookup(), f"{source}/bin/session-labels")
        self.assertEqual(self.calls(), 1)

    def test_install_path_without_read_from_folder(self):
        installed = self.plugin("cache")
        self.entries({"id": "session-labels@mods", "enabled": True, "installPath": installed})
        self.assertEqual(self.lookup(), f"{installed}/bin/session-labels")

    def test_disabled_skipped(self):
        off, on = self.plugin("off"), self.plugin("on")
        self.entries({"id": "session-labels@a", "enabled": False, "installPath": off},
                     {"id": "other@a", "enabled": True, "installPath": off},
                     {"id": "session-labels@b", "enabled": True, "installPath": on})
        self.assertEqual(self.lookup(), f"{on}/bin/session-labels")

    def test_missing_cached_failure(self):
        self.entries({"id": "other@a", "enabled": True, "installPath": self.plugin("other")})
        self.assertEqual(self.lookup(), "")
        self.assertEqual(self.calls(), 1)
        self.assertEqual(self.lookup(), "")
        self.assertEqual(self.calls(), 1)
        kept = json.loads(ts.get_meta(self.conn, "cli.session-labels"))
        self.assertEqual(kept["path"], "")
        kept["at"] -= ts.FAILURE_TTL + 1  # failure expired
        self.conn.execute("INSERT OR REPLACE INTO meta VALUES ('cli.session-labels', ?)", (json.dumps(kept),))
        self.assertEqual(self.lookup(), "")
        self.assertEqual(self.calls(), 2)

    def test_bad_json_is_failure(self):
        with open(self.listing, "w") as f:
            f.write("not json")
        self.assertEqual(self.lookup(), "")

    def test_cache_hit_no_call(self):
        root = self.plugin("p")
        self.entries({"id": "session-labels@a", "enabled": True, "installPath": root})
        self.assertEqual(self.lookup(), f"{root}/bin/session-labels")
        self.assertEqual(self.lookup(), f"{root}/bin/session-labels")
        self.assertEqual(self.calls(), 1)

    def test_vanished_path_new_lookup(self):
        old, new = self.plugin("old"), self.plugin("new")
        self.entries({"id": "session-labels@a", "enabled": True, "installPath": old})
        self.lookup()
        os.remove(f"{old}/bin/session-labels")
        self.entries({"id": "session-labels@a", "enabled": True, "installPath": new})
        self.assertEqual(self.lookup(), f"{new}/bin/session-labels")
        self.assertEqual(self.calls(), 2)

    def test_newer_plugins_file_new_lookup(self):
        old, new = self.plugin("old"), self.plugin("new")
        self.entries({"id": "session-labels@a", "enabled": True, "installPath": old})
        self.lookup()
        plugins = f"{self.tmp.name}/home/.claude/plugins/installed_plugins.json"
        os.makedirs(os.path.dirname(plugins))
        with open(plugins, "w") as f:
            f.write("{}")
        self.entries({"id": "session-labels@a", "enabled": True, "installPath": new})
        self.assertEqual(self.lookup(), f"{new}/bin/session-labels")  # file written after `at`
        self.assertEqual(self.calls(), 2)
        self.assertEqual(self.lookup(), f"{new}/bin/session-labels")  # `at` now after the file
        self.assertEqual(self.calls(), 2)

    def test_env_empty_no_lookup(self):
        os.environ["SESSION_LABELS_CLI"] = ""
        self.entries({"id": "session-labels@a", "enabled": True, "installPath": self.plugin("p")})
        self.assertEqual(self.lookup(), "")
        self.assertEqual(self.calls(), 0)

    def test_env_path(self):
        os.environ["SESSION_LABELS_CLI"] = "/some/where/session-labels"
        self.assertEqual(self.lookup(), "/some/where/session-labels")
        self.assertEqual(self.calls(), 0)


if __name__ == "__main__":
    unittest.main()
