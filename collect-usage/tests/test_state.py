"""Machine state on the SQLite base: creation and schema check, usage journal and labels, quota ratio, cost of the
pane, estimate of _unknown, report, export.

Run: python3 -m unittest discover -s tests (from the mod folder). Everything happens in a temporary folder;
session-labels and task-status: $SESSION_LABELS_CLI / $TASK_STATUS_CLI, else the plugins next to this one (the
cross-plugin tests are skipped without them).
"""
import datetime
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))

import collect_usage  # noqa: E402
import dispatch  # noqa: E402
import export  # noqa: E402
import quota  # noqa: E402
import report  # noqa: E402
import status  # noqa: E402
import store  # noqa: E402
import usage  # noqa: E402

ORDER = ["brainstorming", "analysis", "implementation", "validation"]
KEY = "shared/task"  # key of the task of self.task, once registered
# CLIs of session-labels and task-status: $SESSION_LABELS_CLI / $TASK_STATUS_CLI, else the plugins next to this one
# if present (set explicitly for the cross-plugin tests: the code never looks beside itself)
MODS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
CONTEXT_CLI = os.environ.get("SESSION_LABELS_CLI") or os.path.join(MODS, "session-labels", "bin", "session-labels")
STATUS_CLI = os.environ.get("TASK_STATUS_CLI") or os.path.join(MODS, "task-status", "bin", "task-status")
PEERS = os.path.isfile(CONTEXT_CLI) and os.path.isfile(STATUS_CLI)


class Context:
    """Labels base of session-labels in a folder of its own, used through its CLI (environment of the process)."""

    def __init__(self, folder):
        self.folder, self.saved = folder, {}

    def __enter__(self):
        os.makedirs(self.folder, exist_ok=True)
        env = {"SESSION_LABELS_DIR": self.folder, "SESSION_LABELS_CLI": CONTEXT_CLI, "TASK_STATUS_CLI": STATUS_CLI,
               "TASK_STATUS_DIR": f"{self.folder}/task-status", "TASK_STATUS_CONFIG": f"{self.folder}/task-status"}
        for key, value in env.items():
            self.saved[key] = os.environ.get(key)
            os.environ[key] = value
        return self

    def __exit__(self, *_):
        for key, value in self.saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
MODEL = "claude-opus-5-5"


def runs(entries):
    """Return the labels [(session, ts_from, key, value)] of journal entries {ts, session, task?, file, phase, pass}:
    per session, one label at each change of value in ts order (the first ones from the start of the session)."""
    rows, last = [], {}
    for entry in sorted(entries, key=lambda e: (e.get("session", ""), store.utc(e.get("ts", "")))):
        session = entry.get("session", "")
        values = {**({"task": entry["task"]} if "task" in entry else {}), "file": entry.get("file", ""),
                  "phase": entry.get("phase", ""), "pass": str(entry.get("pass", 1))}
        before = last.get(session)
        for key, value in values.items():
            if before is None or before.get(key) != value:
                rows.append((session, "" if before is None else store.utc(entry.get("ts", "")), key, value))
        last[session] = values
    return rows


def assistant(msg_id, ts, out=10, cache_read=100):
    return {"type": "assistant", "timestamp": ts, "message": {"id": msg_id, "model": MODEL, "usage": {
        "input_tokens": 1, "cache_creation_input_tokens": 0, "cache_read_input_tokens": cache_read,
        "output_tokens": out}}}


def append(path, *entries):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write("".join(json.dumps(e) + "\n" for e in entries))


def stamp():
    """Return the current ts, later than the previous one and than the earlier ones (labels written by the pane start
    at the current ts: never in the same ms as a call)."""
    time.sleep(0.002)
    ts = store.now()
    time.sleep(0.002)
    return ts


def phases(**states):
    return {key: states.get(key, "todo") for key in ORDER}


@unittest.skipUnless(PEERS, "session-labels / task-status not found")
class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.state = f"{self.dir}/state"
        os.makedirs(self.state)
        self.context = Context(f"{self.dir}/context").__enter__()
        options_env = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": f"{self.dir}/claude", "COLLECT_USAGE_DIR": self.state})  # no saved option
        options_env.start()
        self.addCleanup(options_env.stop)
        self.saved = (store._DB, usage.PROJECTS)
        store._DB = None
        usage.PROJECTS = f"{self.dir}/projects"
        status._TASKS = None
        self.conn = store.db()
        self.task = f"{self.dir}/task.md"
        with open(self.task, "w", encoding="utf-8") as f:
            f.write("# Task\n")
        self.transcript = f"{self.dir}/projects/p/s1.jsonl"

    def register(self, *pairs, session=""):
        """Register self.task as task KEY (default profile), with phases / fields set (analysis active by default)."""
        status.run("new", KEY, "--file", self.task, *(["--session", session] if session else []))
        status.run("set", *(pairs or ["analysis=active"]), "--task", KEY)
        status._TASKS = None

    def seed_calls(self, entries):
        """Insert journal entries {ts, session, agent, model, usage, task?, file, phase, pass} of sessions without
        labels yet, with their labels (runs)."""
        store.insert_calls(self.conn, entries)
        self.seed_labels(runs(entries), "test")

    def seed_labels(self, rows, origin):
        """Write labels [(session, ts_from, key, value)] straight into the (temp) session-labels base."""
        self.seed("INSERT OR IGNORE INTO labels VALUES (?, ?, ?, ?, ?)",
                  [(s, ts, key, str(value), origin) for s, ts, key, value in rows])

    def seed(self, sql, rows=()):
        """Run a write on the labels base through a separate connection (the plugin attaches it read-only)."""
        path = next(path for _seq, name, path in self.conn.execute("PRAGMA database_list") if name == "ctx")
        base = sqlite3.connect(path)
        try:
            base.executemany(sql, rows) if rows else base.execute(sql)
            base.commit()
        finally:
            base.close()

    def label(self, ts, session="s1", **values):
        """Give a session labels through the session-labels CLI, as task-status does."""
        store.context(self.conn, "set", *(f"{k}={v}" for k, v in values.items()), "--session", session, "--from", ts or "start",
                      "--origin", "task-status")

    def tearDown(self):
        store._DB.close()
        store._DB, usage.PROJECTS = self.saved
        self.context.__exit__()
        self.tmp.cleanup()

    def count(self, sql, *args):
        return self.conn.execute(sql, args).fetchone()[0]


class FakeClaude(unittest.TestCase):
    """peer_cli with a fake `claude` first in the PATH (prints the listing, logs each call), HOME in a temp dir."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.log = f"{self.dir}/calls.log"
        self.listing = []
        os.makedirs(f"{self.dir}/bin")
        os.makedirs(f"{self.dir}/state")
        with open(f"{self.dir}/bin/claude", "w") as f:
            f.write(f"#!/bin/sh\necho call >> {self.log}\ncat {self.dir}/listing.json\n")
        os.chmod(f"{self.dir}/bin/claude", 0o755)
        env = mock.patch.dict(os.environ, {"HOME": f"{self.dir}/home", "PATH": f"{self.dir}/bin:{os.environ['PATH']}"})
        env.start()
        self.addCleanup(env.stop)
        for var in ("SESSION_LABELS_CLI", "TASK_STATUS_CLI", "PEER_CLI"):
            os.environ.pop(var, None)
        self.conn = store.connect(f"{self.dir}/state", hook=True)
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.conn.close)

    def plugin(self, name="peer", folder="inst", enabled=True, **extra):
        """Declare a plugin with an executable bin/<name> in its folder; return that path."""
        root = f"{self.dir}/{name}-{folder}"
        os.makedirs(f"{root}/bin", exist_ok=True)
        path = f"{root}/bin/{name}"
        with open(path, "w") as f:
            f.write("#!/bin/sh\n")
        os.chmod(path, 0o755)
        self.listing.append({"id": f"{name}@market", "enabled": enabled, "installPath": root, **extra})
        return path

    def lookup(self):
        with open(f"{self.dir}/listing.json", "w") as f:
            json.dump(self.listing, f)
        return store.peer_cli(self.conn, "peer", "peer", "PEER_CLI")

    def calls(self):
        if not os.path.exists(self.log):
            return 0
        with open(self.log) as f:
            return f.read().count("call")


class TestPeerCli(FakeClaude):
    def test_read_from_folder_preferred(self):
        self.plugin("peer", "inst")
        wanted = self.plugin("peer", "dev")
        self.listing = [dict(self.listing[0], readFromFolder=f"{self.dir}/peer-dev")]
        self.assertEqual(self.lookup(), wanted)

    def test_disabled_skipped(self):
        self.plugin(enabled=False)
        self.assertEqual(self.lookup(), "")

    def test_missing_peer_failure_cached(self):
        self.assertEqual(self.lookup(), "")
        self.assertEqual(self.lookup(), "")
        self.assertEqual(self.calls(), 1)
        self.assertEqual(store.get_meta(self.conn, "cli.peer")["path"], "")
        store.set_meta(self.conn, "cli.peer", {"path": "", "at": time.time() - store.PEER_FAIL_TTL - 1})
        self.lookup()
        self.assertEqual(self.calls(), 2)

    def test_cache_hit_no_call(self):
        path = self.plugin()
        self.assertEqual(self.lookup(), path)
        self.assertEqual(self.lookup(), path)
        self.assertEqual(self.calls(), 1)

    def test_stale_path_new_lookup(self):
        path = self.plugin()
        self.lookup()
        os.remove(path)
        self.assertEqual(self.lookup(), "")
        self.assertEqual(self.calls(), 2)

    def test_installed_plugins_newer_new_lookup(self):
        path = self.plugin()
        self.lookup()
        installed = os.path.expanduser(store.PLUGINS_FILE)
        os.makedirs(os.path.dirname(installed))
        with open(installed, "w") as f:
            f.write("{}")
        os.utime(installed, (time.time() + 60, time.time() + 60))
        self.assertEqual(self.lookup(), path)
        self.assertEqual(self.calls(), 2)

    def test_env_empty_no_lookup(self):
        self.plugin()
        with mock.patch.dict(os.environ, {"PEER_CLI": ""}):
            self.assertEqual(self.lookup(), "")
        self.assertEqual(self.calls(), 0)

    def test_hook_calls_no_peer(self):
        """collect --hook: no `claude plugin list` and no peer CLI, even with no cached path."""
        transcript = f"{self.dir}/t.jsonl"
        open(transcript, "w").close()
        self.plugin("session-labels")
        with open(f"{self.dir}/listing.json", "w") as f:
            json.dump(self.listing, f)
        saved, store._DB = store._DB, None
        os.makedirs(f"{self.dir}/state2")
        try:
            with mock.patch.object(store, "state_dir", return_value=f"{self.dir}/state2"), \
                    mock.patch("sys.stdin", io.StringIO(json.dumps({"transcript_path": transcript}))), \
                    mock.patch("subprocess.run") as run:
                collect_usage.collect(["--hook"])
            run.assert_not_called()
        finally:
            if store._DB:
                store._DB.close()
            store._DB = saved
        self.assertEqual(self.calls(), 0)


@unittest.skipUnless(PEERS, "session-labels / task-status not found")
class TestContextDb(unittest.TestCase):
    """Path of the session-labels base kept in meta: asked again when the installed plugins changed."""

    def test_asked_again_after_install(self):
        with tempfile.TemporaryDirectory() as tmp:
            kept, moved, installed = f"{tmp}/old.db", f"{tmp}/new.db", f"{tmp}/installed_plugins.json"
            for name in (kept, moved, installed):
                open(name, "w").close()
            conn = sqlite3.connect(":memory:")
            conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
            store.set_meta(conn, "context.db", kept)
            store.set_meta(conn, "context.db.at", time.time() - 60)
            with mock.patch.object(store, "PLUGINS_FILE", installed), \
                    mock.patch.object(store, "context", return_value=moved + "\n") as ask:
                self.assertEqual(store.context_db(conn, hook=True), kept)
                self.assertEqual(store.context_db(conn), moved)
                self.assertEqual(store.context_db(conn), moved)
            self.assertEqual(ask.call_count, 1)


class TestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.context = Context(f"{self.tmp.name}/context").__enter__()
        self.projects = mock.patch.object(usage, "PROJECTS", f"{self.tmp.name}/projects")
        self.projects.start()

    def tearDown(self):
        self.projects.stop()
        self.context.__exit__()
        self.tmp.cleanup()

    def test_without_session_labels(self):
        """No session-labels: empty labels in memory, calls counted, no label written."""
        with tempfile.TemporaryDirectory() as folder:
            os.environ["SESSION_LABELS_CLI"] = f"{folder}/none"
            os.environ.pop("SESSION_LABELS_DIR")
            path = os.environ.pop("PATH")
            try:
                conn = store.connect(folder)
                self.assertFalse(store.attached(conn))
                store.insert_calls(conn, [{"ts": "2026-12-01T10:00:00Z", "session": "s", "model": MODEL,
                                           "usage": [1, 0, 0, 0, 0]}])
                self.assertEqual(conn.execute("SELECT file FROM attributed").fetchone()[0], "")
                with self.assertRaises(OSError):
                    store.context(conn, "set", "file=/t.md", "--session", "s")
                conn.close()
            finally:
                os.environ["PATH"] = path

    def test_new_base(self):
        """A new base is created at the current schema, nothing else in the folder."""
        with tempfile.TemporaryDirectory() as folder:
            conn = store.connect(folder)
            self.assertEqual(store.get_meta(conn, "version"), store.VERSION)
            self.assertIn("msg", [r[1] for r in conn.execute("PRAGMA table_info(calls)")])
            conn.close()
            self.assertEqual(sorted(n for n in os.listdir(folder) if not n.startswith(store.DB)), [])
            store.connect(folder).close()  # opened again: nothing changes

    def test_older_schema_refused(self):
        """A base of an older schema is refused, left as it is."""
        with tempfile.TemporaryDirectory() as folder:
            conn = sqlite3.connect(f"{folder}/{store.DB}")
            conn.executescript("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT) WITHOUT ROWID;"
                               "CREATE TABLE calls (id INTEGER PRIMARY KEY, ts TEXT NOT NULL);"
                               "INSERT INTO meta VALUES ('version', '5');")
            conn.close()
            with self.assertRaisesRegex(RuntimeError, "older version of the plugin"):
                store.connect(folder)
            conn = sqlite3.connect(f"{folder}/{store.DB}")
            self.assertEqual([r[1] for r in conn.execute("PRAGMA table_info(calls)")], ["id", "ts"])
            self.assertEqual(conn.execute("SELECT value FROM meta").fetchall(), [("5",)])
            conn.close()

    def test_migrate_6(self):
        """A base at version 6 gets the cursors columns ino / size in place, rows kept, and collects."""
        with tempfile.TemporaryDirectory() as folder:
            path = f"{folder}/p/s1.jsonl"
            append(path, assistant("m1", "2026-12-01T10:00:00Z"))
            conn = sqlite3.connect(f"{folder}/{store.DB}")
            conn.executescript("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT) WITHOUT ROWID;"
                               "INSERT INTO meta VALUES ('version', '6');"
                               "CREATE TABLE cursors (path TEXT PRIMARY KEY, \"offset\" INTEGER NOT NULL DEFAULT 0, "
                               "last TEXT NOT NULL DEFAULT '', sums TEXT NOT NULL DEFAULT '{}', "
                               "hidden TEXT NOT NULL DEFAULT '{}') WITHOUT ROWID;"
                               "INSERT INTO cursors VALUES ('/a.jsonl', 5, 'x', '{}', '{}');"
                               "INSERT INTO cursors VALUES ('/b.jsonl', 7, 'y', '{}', '{}');")
            conn.close()
            conn = store.connect(folder)
            self.assertEqual(store.get_meta(conn, "version"), store.VERSION)
            self.assertEqual([r[1] for r in conn.execute("PRAGMA table_info(cursors)")],
                             ["path", "offset", "last", "sums", "hidden", "ino", "size"])
            self.assertEqual(conn.execute("SELECT path, \"offset\", last, ino, size FROM cursors ORDER BY path").fetchall(),
                             [("/a.jsonl", 5, "x", 0, 0), ("/b.jsonl", 7, "y", 0, 0)])
            saved = usage.PROJECTS
            try:
                usage.collect(conn, [path])
            finally:
                usage.PROJECTS = saved
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM calls").fetchone()[0], 1)
            cursor = store.load_cursors(conn, [path])[path]
            self.assertEqual((cursor["ino"], cursor["size"]), (os.stat(path).st_ino, os.path.getsize(path)))
            conn.close()
            store.connect(folder).close()  # opened again: nothing changes



@unittest.skipUnless(PEERS, "session-labels / task-status not found")
class TestStandInContract(unittest.TestCase):
    """The in-memory stand-in (MEMORY_LABELS) answers like the views published by session-labels."""

    QUERIES = [
        "SELECT * FROM {}.labels_v1 ORDER BY session, key, ts_from",
        "SELECT value FROM {}.labels_v1 WHERE session = 's1' AND key = 'phase' AND ts_from <= '2026-12-01T10:30:00.000Z' "
        "ORDER BY ts_from DESC LIMIT 1",
        "SELECT session, value FROM {}.labels_v1 WHERE key = 'task' AND ts_to IS NULL ORDER BY session",
        "SELECT * FROM {}.sessions_v1 ORDER BY session",
        "SELECT cwd, title FROM {}.sessions_v1 WHERE session = 's2'",
    ]

    def test_views_match_contract(self):
        sys.path.insert(0, os.path.join(MODS, "session-labels"))
        try:
            import session_labels
        finally:
            sys.path.pop(0)
        t = ["2026-12-01T10:00:00.000Z", "2026-12-01T11:00:00.000Z", "2026-12-01T12:00:00.000Z"]
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {"SESSION_LABELS_DIR": folder}):
            real = session_labels.connect()
            standin = sqlite3.connect(":memory:", isolation_level=None)
            standin.execute("ATTACH DATABASE ':memory:' AS ctx")
            for statement in store.MEMORY_LABELS:
                standin.execute(statement)
            rows = [
                ("INSERT INTO {}labels (session, ts_from, key, value) VALUES (?, ?, ?, ?)",
                 [("s1", "", "project", "p"), ("s1", t[0], "phase", "analysis"), ("s1", t[1], "phase", ""),
                  ("s1", t[2], "phase", "validation"), ("s2", t[0], "task", "x"), ("s3", t[1], "task", "y")]),
                ("INSERT INTO {}sessions (session, cwd, first_seen, last_seen) VALUES (?, ?, ?, ?)",
                 [("s1", "/a", t[0], t[2]), ("s2", "/b", t[1], t[1]), ("s3", "", t[0], t[0])]),
                ("INSERT INTO {}titles (session, ts, title) VALUES (?, ?, ?)",
                 [("s1", t[0], "old"), ("s1", t[2], "new"), ("s2", t[1], "only")]),
            ]
            for sql, values in rows:
                real.executemany(sql.format(""), values)
                standin.executemany(sql.format("ctx."), values)
            for query in self.QUERIES:
                expected = real.execute(query.format("main")).fetchall()
                self.assertTrue(expected, query)
                self.assertEqual(standin.execute(query.format("ctx")).fetchall(), expected, query)
            real.close()
            standin.close()


class TestUsage(Base):
    def track(self, transcript=None):
        return usage.track(self.conn, transcript or self.transcript, KEY)

    def test_incremental(self):
        self.label("", task=KEY, phase="analysis", **{"pass": "1"})
        append(self.transcript, assistant("m1", stamp()), assistant("m1", stamp()))
        tracked = self.track()
        self.assertEqual(tracked["usage"], {"analysis": {MODEL: [1, 0, 0, 100, 10]}})
        self.track()  # nothing new: no double count
        self.assertEqual(self.count("SELECT COUNT(*) FROM calls"), 1)
        append(self.transcript, assistant("m2", stamp(), out=5))
        self.label(stamp(), phase="implementation")  # by task-status: calls made before stay in analysis
        append(self.transcript, assistant("m3", stamp()))
        tracked = self.track()
        self.assertEqual(tracked["usage"]["analysis"][MODEL], [2, 0, 0, 200, 15])
        self.assertEqual(list(tracked["usage"]), ["analysis", "implementation"])
        cursor = store.load_cursors(self.conn)[self.transcript]
        self.assertEqual((cursor["last"], cursor["offset"]), ("m3", os.path.getsize(self.transcript)))

    def test_rework(self):
        self.label("", task=KEY, phase="implementation", **{"pass": "1"})
        append(self.transcript, assistant("m1", stamp()))
        self.label(stamp(), **{"pass": "2"})
        append(self.transcript, assistant("m2", stamp()))
        tracked = self.track()
        self.assertEqual(tracked["rework"], {"implementation": {MODEL: [1, 0, 0, 100, 10]}})
        self.assertEqual(self.count("SELECT pass FROM attributed WHERE id = 2"), 2)

    def test_other_task_left_out(self):
        self.label("", task=KEY, phase="analysis")
        append(self.transcript, assistant("m1", stamp()))
        self.label(stamp(), task="shared/other")
        append(self.transcript, assistant("m2", stamp()))
        self.assertEqual(self.track()["usage"], {"analysis": {MODEL: [1, 0, 0, 100, 10]}})

    def test_subagent_and_hidden(self):
        self.label("", task=KEY, phase="analysis")
        append(self.transcript, assistant("m1", "2026-12-01T10:00:00Z"))
        sub = f"{self.transcript[:-6]}/subagents/agent-a1.jsonl"
        append(sub, assistant("x1", "2026-12-01T10:00:30Z", out=3))
        with open(sub[:-6] + ".meta.json", "w") as f:
            json.dump({"agentType": "Explore"}, f)
        append(self.transcript, {"type": "cost-state", "modelUsage": {MODEL: {
            "inputTokens": 5, "cacheReadInputTokens": 200, "outputTokens": 13}}})
        tracked = self.track()
        agents = dict(self.conn.execute("SELECT agent, output FROM calls"))
        self.assertEqual(agents, {"": 10, "Explore:a1": 3, "_hidden": 0})
        self.assertEqual(tracked["usage"]["analysis"][MODEL], [5, 0, 0, 200, 13])
        self.track()  # same cost-state: nothing more
        self.assertEqual(self.count("SELECT SUM(input) FROM calls"), 5)

    def test_earlier_session_grows(self):
        self.label("", task=KEY, phase="analysis")
        append(self.transcript, assistant("m1", "2026-12-01T10:00:00Z"))
        self.track()
        second = f"{self.dir}/projects/p/s2.jsonl"
        self.label("", session="s2", task=KEY, phase="analysis")
        append(second, assistant("n1", "2026-12-01T11:00:00Z"))
        append(self.transcript, {"type": "cost-state", "modelUsage": {MODEL: {"inputTokens": 3}}})
        self.track(second)
        self.assertEqual(self.count("SELECT SUM(input) FROM calls"), 4)  # 1 + 1 + hidden 2

    def test_collect_every_session(self):
        append(self.transcript, assistant("m1", "2026-12-01T10:00:00Z"))
        append(f"{self.dir}/projects/q/free.jsonl", assistant("f1", "2026-12-01T10:30:00Z"),
               {"type": "cost-state", "modelUsage": {MODEL: {"inputTokens": 4}}})
        self.assertTrue(usage.collect(self.conn))
        self.assertEqual(dict(self.conn.execute("SELECT session, SUM(input) FROM calls GROUP BY session")),
                         {"s1": 1, "free": 4})
        self.assertEqual(self.count("SELECT COUNT(*) FROM labels"), 0)  # measured, not attributed
        usage.collect(self.conn)  # nothing new
        self.assertEqual(self.count("SELECT COUNT(*) FROM calls"), 3)
        self.label("", task=KEY, phase="analysis")  # labelled afterwards: no read again
        self.assertEqual(self.count("SELECT COUNT(*) FROM attributed WHERE task = ?", KEY), 1)

    def test_collect_concurrent(self):
        """Two collectors at once (hook, timer, pane): each call journaled once."""
        for n in range(20):
            append(f"{self.dir}/projects/q/c{n}.jsonl",
                   *[assistant(f"c{n}-{i}", f"2026-12-01T10:{i:02d}:00Z") for i in range(50)])
        script = ("import sys; sys.path.insert(0, sys.argv[1]); import store, usage; "
                  "usage.PROJECTS = sys.argv[3]; usage.collect(store.db())")
        root = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
        procs = [subprocess.Popen([sys.executable, "-c", script, root, self.state, usage.PROJECTS])
                 for _ in range(2)]
        self.assertEqual([p.wait() for p in procs], [0, 0])
        self.assertEqual(self.count("SELECT COUNT(*) FROM calls"), 1000)
        self.assertEqual(self.count("SELECT COUNT(DISTINCT session) FROM calls"), 20)

    def test_collect_command(self):
        append(self.transcript, assistant("m1", "2026-12-01T10:00:00Z"))
        stdin = sys.stdin
        try:
            sys.stdin = __import__("io").StringIO(json.dumps({"transcript_path": self.transcript}))
            self.assertEqual(collect_usage.collect(["--hook"]), "")
        finally:
            sys.stdin = stdin
        self.assertEqual(self.count("SELECT COUNT(*) FROM calls"), 1)
        append(f"{self.dir}/projects/q/free.jsonl", assistant("f1", "2026-12-01T10:30:00Z"))
        self.assertEqual(collect_usage.collect([]), "1 new calls")

    def test_ended_labels(self):
        self.label("", task=KEY, file=self.task, phase="analysis")
        append(self.transcript, assistant("m1", "2026-12-01T10:00:00Z"))
        self.label("2026-12-02T00:00:00.000Z", task="", file="", phase="")  # use none
        append(self.transcript, assistant("m2", "2099-01-01T10:00:00Z"))
        usage.collect(self.conn, [self.transcript])
        self.assertEqual([tuple(r) for r in self.conn.execute("SELECT task, file, phase FROM attributed ORDER BY id")],
                         [(KEY, self.task, "analysis"), ("", "", "")])


class TestDedup(Base):
    """A call is journaled once, whatever the number of transcripts holding it (message id unique)."""

    def rows(self):
        return [tuple(r) for r in self.conn.execute("SELECT session, agent, input, cache_read, output FROM calls "
                                                    "ORDER BY id")]

    def test_fork_copy(self):
        """A forked session copies the calls of its parent: kept by the parent, counted in the sums of the fork (its
        cost-state includes them)."""
        append(self.transcript, assistant("m1", "2026-12-01T10:00:00Z"), assistant("m2", "2026-12-01T10:01:00Z"),
               {"type": "cost-state", "modelUsage": {MODEL: {"inputTokens": 2, "cacheReadInputTokens": 200,
                                                             "outputTokens": 20}}})
        usage.collect(self.conn, [self.transcript])
        fork = f"{self.dir}/projects/p/s2.jsonl"
        append(fork, assistant("m1", "2026-12-01T10:00:00Z"), assistant("m2", "2026-12-01T10:01:00Z"),
               assistant("m3", "2026-12-01T11:00:00Z"),
               {"type": "cost-state", "modelUsage": {MODEL: {"inputTokens": 7, "cacheReadInputTokens": 300,
                                                             "outputTokens": 30}}})
        usage.collect(self.conn, [fork])
        self.assertEqual(self.rows(), [("s1", "", 1, 100, 10), ("s1", "", 1, 100, 10), ("s2", "", 1, 100, 10),
                                       ("s2", "_hidden", 4, 0, 0)])  # hidden: 7 - 3 calls read, not 7 - 1
        self.assertEqual(store.load_cursors(self.conn)[fork]["sums"], {MODEL: [3, 0, 0, 300, 30]})

    def test_fork_subagent(self):
        """A fork subagent starts with the call of its parent: kept on the main agent, not counted twice in the
        sums."""
        append(self.transcript, assistant("m1", "2026-12-01T10:00:00Z"))
        sub = f"{self.transcript[:-6]}/subagents/agent-f1.jsonl"
        append(sub, {"type": "fork-context-ref"}, assistant("m1", "2026-12-01T10:00:00Z"),
               assistant("f2", "2026-12-01T10:02:00Z", out=3))
        with open(sub[:-6] + ".meta.json", "w") as f:
            json.dump({"agentType": "fork"}, f)
        append(self.transcript, {"type": "cost-state", "modelUsage": {MODEL: {
            "inputTokens": 2, "cacheReadInputTokens": 200, "outputTokens": 13}}})
        usage.collect(self.conn, [self.transcript])
        self.assertEqual(self.rows(), [("s1", "", 1, 100, 10), ("s1", "fork:f1", 1, 100, 3)])  # no hidden call
        self.assertEqual(store.load_cursors(self.conn)[self.transcript]["sums"], {MODEL: [2, 0, 0, 200, 13]})

    def test_rewritten_transcript(self):
        """A transcript smaller than its cursor is read again from its start: its calls are not journaled again."""
        append(self.transcript, assistant("m1", "2026-12-01T10:00:00Z"), assistant("m2", "2026-12-01T10:01:00Z"))
        usage.collect(self.conn, [self.transcript])
        with open(self.transcript, "w", encoding="utf-8") as f:
            f.write(json.dumps(assistant("m1", "2026-12-01T10:00:00Z")) + "\n")
        usage.collect(self.conn, [self.transcript])
        append(self.transcript, assistant("m3", "2026-12-01T10:02:00Z"),
               {"type": "cost-state", "modelUsage": {MODEL: {"inputTokens": 3, "cacheReadInputTokens": 300,
                                                             "outputTokens": 30}}})
        usage.collect(self.conn, [self.transcript])
        self.assertEqual(self.count("SELECT COUNT(*) FROM calls"), 3)  # m1, m2, m3; no hidden call
        self.assertEqual(store.load_cursors(self.conn)[self.transcript]["sums"], {MODEL: [3, 0, 0, 300, 30]})

    def test_replaced_transcript(self):
        """A longer file with a new inode is read again from its start: every call counted once."""
        append(self.transcript, assistant("m1", "2026-12-01T10:00:00Z"), assistant("m2", "2026-12-01T10:01:00Z"))
        usage.collect(self.conn, [self.transcript])
        ino = os.stat(self.transcript).st_ino
        new = f"{self.transcript}.new"
        append(new, assistant("m0", "2026-12-01T09:00:00Z"), assistant("m1", "2026-12-01T10:00:00Z"),
               assistant("m2", "2026-12-01T10:01:00Z"), assistant("m3", "2026-12-01T10:02:00Z"))
        os.replace(new, self.transcript)
        self.assertNotEqual(os.stat(self.transcript).st_ino, ino)
        self.assertTrue(usage.grew(self.transcript, store.load_cursors(self.conn)))
        usage.collect(self.conn, [self.transcript])
        self.assertEqual(sorted(r[0] for r in self.conn.execute("SELECT msg FROM calls")), ["m0", "m1", "m2", "m3"])
        cursor = store.load_cursors(self.conn)[self.transcript]
        self.assertEqual((cursor["ino"], cursor["size"]), (os.stat(self.transcript).st_ino,
                                                           os.path.getsize(self.transcript)))
        self.assertEqual(cursor["sums"], {MODEL: [4, 0, 0, 400, 40]})  # m1, m2 held by the session: not counted twice
        self.assertFalse(usage.grew(self.transcript, store.load_cursors(self.conn)))

    def test_partial_last_line(self):
        """A last line that never ends is not seen as growth once collected: no write at the next collect."""
        append(self.transcript, assistant("m1", "2026-12-01T10:00:00Z"))
        with open(self.transcript, "a", encoding="utf-8") as f:
            f.write('{"type": "assistant", "message": {"id": "m')
        self.assertTrue(usage.grew(self.transcript, store.load_cursors(self.conn)))
        usage.collect(self.conn, [self.transcript])
        cursor = store.load_cursors(self.conn)[self.transcript]
        self.assertLess(cursor["offset"], cursor["size"])
        self.assertEqual(cursor["size"], os.path.getsize(self.transcript))
        self.assertFalse(usage.grew(self.transcript, store.load_cursors(self.conn)))
        self.assertEqual(self.count("SELECT COUNT(*) FROM calls"), 1)
        with open(self.transcript, "a", encoding="utf-8") as f:
            f.write("x")
        self.assertTrue(usage.grew(self.transcript, store.load_cursors(self.conn)))

    def test_insert_calls(self):
        """Rows without msg (hidden calls, imports) are never merged; a msg already there is skipped."""
        entry = {"ts": "2026-12-01T10:00:00Z", "session": "a", "model": MODEL, "usage": [1, 0, 0, 0, 0]}
        self.assertEqual(store.insert_calls(self.conn, [entry, entry, {**entry, "msg": "x"},
                                                        {**entry, "session": "b", "msg": "x"}]),
                         [(True, "a"), (True, "a"), (True, "a"), (False, "a")])
        self.assertEqual(self.count("SELECT COUNT(*) FROM calls"), 3)


class TestQuota(Base):
    def test_ratio_and_lease(self):
        now = time.time()
        ts = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))  # noqa: E731
        append(f"{self.dir}/projects/p/q.jsonl", assistant("a", ts(now - 3000), out=1000),
               assistant("b", ts(now - 1500), out=1000))
        reset = int(now) + 86400
        quota.sample(self.conn, quota.parse(f"10 {reset}"), now - 3600)
        quota.sample(self.conn, quota.parse(f"10.0 {reset + 5}"), now - 2000)  # same %: not kept
        quota.sample(self.conn, quota.parse(f"16 {reset + 5}"), now - 1000)  # reset moved by 5 s: same window
        self.assertEqual(self.count("SELECT COUNT(DISTINCT reset) FROM samples"), 1)
        price = lambda sums: sum(c[4] for c in sums.values()) / 1000  # noqa: E731  ($1 per 1000 output tokens)
        store.set_meta(self.conn, "quota.lease", now + 30)
        self.assertIsNone(quota.refresh(self.conn, price, now))  # another session reads
        store.set_meta(self.conn, "quota.lease", now - 1)  # expired lease
        ratio = quota.refresh(self.conn, price, now)
        self.assertEqual((ratio["pct"], ratio["usd"]), (6, 2.0))
        self.assertIsNone(store.get_meta(self.conn, "quota.lease"))
        self.assertEqual(store.get_meta(self.conn, "quota.ratio"), ratio)
        append(f"{self.dir}/projects/p/q.jsonl", assistant("c", ts(now - 1200), out=1000))
        self.assertEqual(quota.refresh(self.conn, price, now + 10), ratio)  # recent: not read again
        quota.refresh(self.conn, price, now + quota.REFRESH_S + 1)
        self.assertAlmostEqual(sum(quota.spend(self.conn, price, now - quota.KEEP_S).values()), 3.0)
        self.assertEqual(self.count("SELECT COUNT(*) FROM samples"), 2)

    def test_sample(self):
        self.assertIsNone(quota.parse(""))
        self.assertIsNone(quota.parse("12.3"))
        self.assertEqual(quota.parse("12.34 1800000000"), (12.3, 1800000000))
        quota.sample(self.conn, None)
        quota.sample(self.conn, (12.3, 1800000000), 1000)
        quota.sample(self.conn, (12.4, 1800000000), 1030)  # tenths kept
        quota.sample(self.conn, (12.3, 1800000000), 1045)  # lower: stale session, ignored
        quota.sample(self.conn, (0.5, 1800604800), 1060)  # weekly reset: new window
        rows = [list(r) for r in self.conn.execute("SELECT ts, pct, reset FROM samples ORDER BY ts")]
        self.assertEqual(rows, [[1000, 12.3, 1800000000], [1030, 12.4, 1800000000], [1060, 0.5, 1800604800]])


class TestUsagePane(Base):
    def test_without_task(self):
        store.insert_calls(self.conn, [
            {"ts": "2026-12-01T10:00:00Z", "session": "s1", "model": MODEL, "usage": [0, 0, 0, 0, 1_000_000]},
            {"ts": "2026-12-01T10:00:00Z", "session": "s1", "model": "mystery", "usage": [0, 0, 0, 0, 5]},
            {"ts": "2026-12-01T10:00:00Z", "session": "other", "model": MODEL, "usage": [0, 0, 0, 0, 1_000_000]}])
        eur = collect_usage.load_prices()[1]
        data = collect_usage.pane("s1", self.transcript, (7.5, 1800000000))
        self.assertEqual(data, {"currency": "$", "rate": 1.0, "session": {"api": round(20 * eur, 2)}, "unknown": ["mystery"]})
        self.assertEqual(self.count("SELECT pct FROM samples"), 7.5)  # quota point of every session

    def test_task(self):
        self.register()  # analysis active
        call = {"session": "s1", "task": KEY, "file": self.task, "model": MODEL}
        self.seed_calls([
            {**call, "ts": "2026-12-01T10:00:00Z", "phase": "implementation", "usage": [0, 0, 0, 0, 250_000]},
            {**call, "ts": "2026-12-01T10:01:00Z", "phase": "analysis", "usage": [0, 0, 0, 0, 1_000_000]},
            {**call, "ts": "2026-12-01T10:02:00Z", "phase": "analysis", "agent": "Explore:a1",
             "usage": [0, 0, 0, 0, 500_000]},
            {**call, "ts": "2026-12-01T10:03:00Z", "phase": "analysis", "agent": "_hidden", "usage": [0, 0, 0, 0, 50_000]},
            {**call, "ts": "2026-12-01T10:04:00Z", "phase": "_unknown", "agent": "Plan:a2",
             "usage": [0, 0, 0, 0, 1_000_000]},
            {**call, "ts": "2026-12-01T10:05:00Z", "phase": "_none", "usage": [0, 0, 0, 0, 100_000]}])
        store.set_meta(self.conn, "quota.ratio", {"usdPerPct": 2.0, "pct": 30, "usd": 60, "at": 1_764_000_000})
        store.set_meta(self.conn, "quota.at", time.time())  # recent: not computed again
        eur = collect_usage.load_prices()[1]
        data = collect_usage.pane("s1", self.transcript)
        task_ = data["task"]
        self.assertEqual(task_["key"], KEY)
        self.assertEqual([(p["key"], p["label"], p.get("extra", False)) for p in task_["phases"]],
                         [("analysis", "Analysis", False), ("implementation", "Implementation", False),
                          ("_none", "No active phase", True)])  # profile order, then the others
        analysis = task_["phases"][0]  # 20 + 10 + 1 $, and the subagent call of _unknown (20 $, reached phase)
        self.assertEqual((analysis["api"], analysis["pct"]), (round(51 * eur, 2), 25.5))
        self.assertEqual((analysis["orchestrator"], analysis["agents"]), (round(21 * eur, 2), round(30 * eur, 2)))
        self.assertEqual((task_["total"]["api"], task_["agents"]), (round(58 * eur, 2), round(30 * eur, 2)))
        self.assertEqual(data["ratio"], {"usdPerPct": 2.0, "pct": 30})
        self.assertEqual(data["session"]["api"], round(58 * eur, 2))

    def test_task_without_phase_label(self):
        self.register()
        store.insert_calls(self.conn, [{"ts": "2026-12-01T10:00:00Z", "session": "s1", "model": MODEL,
                                        "usage": [0, 0, 0, 0, 1_000_000]}])
        self.seed_labels([("s1", "", "task", KEY)], "test")  # a task, no phase label (older sessions)
        phases = collect_usage.pane("s1", self.transcript)["task"]["phases"]
        self.assertEqual([(p["key"], p["label"], p.get("extra")) for p in phases], [("_none", "No active phase", True)])

    def test_command(self):
        out = subprocess.run([sys.executable, os.path.join(store.HERE, "collect_usage.py"),
                              "pane", "--transcript", self.transcript, "--json"], capture_output=True, text=True,
                             env={**os.environ, "HOME": self.dir})
        self.assertIn('"session"', out.stdout)


class TestDispatch(Base):
    def test_spread_unknown(self):
        self.register()
        self.seed_calls([{"ts": "2026-11-20T10:00:00Z", "session": "s", "task": KEY,
                                             "file": self.task, "phase": "_unknown", "model": MODEL,
                                             "usage": [100, 0, 0, 0, 10]}])
        totals = store.totals(self.conn, KEY)[0]
        self.assertEqual(list(totals), ["_unknown"])  # the journal keeps _unknown
        # reached phases: analysis only (active) -> everything on it
        self.assertEqual(dispatch.spread(totals, dispatch.targets(self.task)),
                         {"analysis": {MODEL: [100, 0, 0, 0, 10]}})
        self.assertEqual(dispatch.spread(totals, None), totals)
        self.assertIsNone(dispatch.targets(f"{self.dir}/gone.md"))

    def test_weights(self):
        profile = {"phases": [{"key": k} for k in ORDER], "weights": {"analysis": 30, "implementation": 20}}
        self.assertEqual(dispatch.weights(profile, phases(analysis="done", implementation="active")),
                         {"analysis": 30, "implementation": 20})
        self.assertEqual(dispatch.weights(profile, phases(validation="active")),
                         {"analysis": 30, "implementation": 20})  # no weighted phase reached: all of them
        self.assertEqual(dispatch.weights({"phases": profile["phases"]}, phases(implementation="active")),
                         {"implementation": 1})

    def test_split_weights(self):
        self.assertEqual(dispatch.split([100, 7], {"a": 30, "b": 20}), {"a": [60, 5], "b": [40, 2]})


class TestReport(Base):
    def setUp(self):
        super().setUp()
        other = f"{self.dir}/other.md"
        # $ per call: 1e6 output tokens of opus = 20 $; local days, ts at noon UTC
        self.seed_calls([
            {"ts": "2026-11-23T12:00:00Z", "session": "r1", "file": self.task, "phase": "analysis", "model": MODEL,
             "usage": [0, 0, 0, 0, 1_000_000]},
            {"ts": "2026-11-30T12:00:00Z", "session": "r1", "file": self.task, "phase": "analysis", "pass": 2,
             "model": MODEL, "usage": [0, 0, 0, 0, 1_000_000]},
            {"ts": "2026-12-01T12:00:00Z", "session": "r2", "file": other, "phase": "validation", "model": MODEL,
             "usage": [0, 0, 0, 0, 2_000_000]},
            {"ts": "2026-12-01T12:00:00Z", "session": "r2", "file": other, "phase": "validation",
             "model": "mystery", "usage": [0, 0, 0, 0, 5]}])
        self.seed_labels([("r1", "", "project", "a/b"), ("r1", "", "task", "a/b/c/t1")], "test")
        self.today = datetime.date(2026, 12, 2)
        self.eur = collect_usage.load_prices()[1]

    def data(self, *argv):
        return json.loads(report.run(self.conn, [*argv, "--json"], self.today))

    def test_period(self):
        default = self.data()
        self.assertEqual((default["since"], default["until"]), ("2026-11-23", "2026-12-02"))
        self.assertEqual(default["total"]["api"], round(80 * self.eur, 2))
        current = self.data("--month")
        self.assertEqual((current["since"], current["until"]), ("2026-12-01", "2026-12-31"))
        month = self.data("--month", "2026-11")
        self.assertEqual((month["since"], month["until"]), ("2026-11-01", "2026-11-30"))
        self.assertEqual(month["rows"][0]["api"], round(40 * self.eur, 2))
        week = self.data("--week", "2026-11-26")  # monday 23 .. sunday 29
        self.assertEqual((week["since"], week["until"]), ("2026-11-23", "2026-11-29"))
        self.assertEqual(week["total"]["api"], round(20 * self.eur, 2))
        self.assertEqual(self.data("--since", "2026-11-30")["total"]["api"], round(60 * self.eur, 2))
        everything = self.data("--until", "2026-12-01")
        self.assertEqual(everything["since"], "2026-11-23")
        self.assertEqual(everything["total"]["api"], round(80 * self.eur, 2))
        self.assertEqual(everything["total"]["reworkApi"], round(20 * self.eur, 2))
        self.assertEqual(everything["unknown"], ["mystery"])
        with self.assertRaises(ValueError):
            report.run(self.conn, ["--since", "2026-12-05", "--until", "2026-12-01"], self.today)
        compact = self.data("--since", "20261123", "--until", "20261130")
        self.assertEqual((compact["since"], compact["until"]), ("2026-11-23", "2026-11-30"))
        self.assertEqual(self.data("--month", "202611")["since"], "2026-11-01")
        self.assertEqual(self.data("--week", "20261126")["since"], "2026-11-23")
        for bad in (["--since", "2026113"], ["--month", "2026-1"], ["--month", "202613"]):
            with self.assertRaises(ValueError):
                report.run(self.conn, bad, self.today)

    def test_group_keys(self):
        rows = self.data("--since", "2026-11-01", "--by", "project:2")["rows"]
        self.assertEqual([(r["keys"]["project"], r["share"]) for r in rows], [("(none)", 50.0), ("a/b", 50.0)])  # tie: by key
        rows = self.data("--since", "2026-11-01", "--by", "week,phase")["rows"]
        self.assertEqual([tuple(r["keys"].values()) for r in rows],
                         [("2026-W48", "analysis"), ("2026-W49", "validation"), ("2026-W49", "analysis")])
        rows = self.data("--since", "2026-11-01", "--by", "file,model")["rows"]
        self.assertIn({"file": export.short(self.task), "model": MODEL}, [r["keys"] for r in rows])
        store.insert_calls(self.conn, [
            {"ts": "2026-12-01T12:00:00Z", "session": "r2", "agent": a, "model": MODEL, "usage": [0, 0, 0, 0, 1_000_000]}
            for a in ("Explore:a1", "Explore:a2", "_hidden", "x9")])
        rows = {r["keys"]["agent"]: r["api"] for r in self.data("--since", "2026-11-01", "--by", "agent")["rows"]}
        self.assertEqual(rows, {"main": round(80 * self.eur, 2), "Explore": round(40 * self.eur, 2),
                                "_hidden": round(20 * self.eur, 2), "agent": round(20 * self.eur, 2)})
        rows = self.data("--since", "2026-11-01", "--by", "task")["rows"]
        self.assertEqual([r["keys"]["task"] for r in rows], ["(none)", "a/b/c/t1"])
        self.assertEqual(report.project_of("shared/x", "shared/y"), "shared/x")  # parent coarser: the project
        self.assertEqual(report.project_of("", "odoo/acme/42"), "odoo/acme")
        for bad in ("nope", "phase:2", "project:0", "task:1", ""):
            with self.assertRaises(ValueError):
                report.parse_by(bad)

    def test_unlabelled_and_unknown(self):
        self.register()  # state of the task (analysis active): split of _unknown
        store.insert_calls(self.conn, [{"ts": "2026-12-01T13:00:00Z", "session": "free", "model": MODEL,
                                        "usage": [0, 0, 0, 0, 1_000_000]}])
        self.seed_calls([{"ts": "2026-12-01T14:00:00Z", "session": "r3", "file": self.task,
                                             "phase": "_unknown", "model": MODEL, "usage": [0, 0, 0, 0, 1_000_000]}])
        rows = self.data("--month", "--by", "file,phase")["rows"]
        keys = [tuple(r["keys"].values()) for r in rows]
        self.assertIn(("(none)", "(none)"), keys)  # session without task file: counted anyway
        self.assertIn((export.short(self.task), "analysis"), keys)  # _unknown split on the reached phases
        self.assertFalse(any("_unknown" in k for k in keys))

    def test_project_label(self):
        store.insert_calls(self.conn, [
            {"ts": "2026-12-01T13:00:00Z", "session": "free", "model": MODEL, "usage": [0, 0, 0, 0, 1_000_000]},
            {"ts": "2026-12-01T13:00:00Z", "session": "r4", "model": MODEL, "usage": [0, 0, 0, 0, 1_000_000]}])
        self.seed_labels([("free", "", "project", "perso/x"), ("r1", "", "project", "label/lost")],
                            "session-name")
        rows = {r["keys"]["project"]: r["api"] for r in self.data("--since", "2026-11-01", "--by", "project")["rows"]}
        self.assertEqual(rows, {"a/b/c": round(40 * self.eur, 2), "perso/x": round(20 * self.eur, 2),
                                "(none)": round(60 * self.eur, 2)})  # parent of the task: finer than the project
        self.assertEqual(self.data("--project", "perso")["total"]["api"], round(20 * self.eur, 2))

    def test_unassigned(self):
        transcript = f"{self.dir}/projects/p/r4.jsonl"
        append(transcript, {"type": "user", "cwd": os.path.expanduser("~/x")},
               {"type": "custom-title", "customTitle": "old one"})
        self.conn.execute("INSERT INTO cursors (path) VALUES (?)", (transcript,))
        store.insert_calls(self.conn, [
            {"ts": "2026-12-01T13:00:00Z", "session": "r4", "model": MODEL, "usage": [0, 0, 0, 0, 1_000_000]},
            {"ts": "2026-12-01T15:00:00Z", "session": "r4", "model": MODEL, "usage": [0, 0, 0, 0, 1_000_000]},
            {"ts": "2026-12-01T13:00:00Z", "session": "free", "model": MODEL, "usage": [0, 0, 0, 0, 500_000]},
            {"ts": "2026-12-01T14:00:00Z", "session": "named", "model": MODEL, "usage": [0, 0, 0, 0, 1_000_000]}])
        self.seed_labels([("named", "", "project", "perso/x")], "session-name")
        data = self.data("--month", "--unassigned")
        self.assertEqual([(r["session"], r["title"], r["cwd"]) for r in data["rows"]],
                         [("r4", "old one", "~/x"), ("free", "", "")])  # r2: file; named: project
        self.assertEqual(data["rows"][0]["api"], round(40 * self.eur, 2))
        self.assertEqual(data["total"]["api"], round(50 * self.eur, 2))
        self.assertLess(data["rows"][0]["first"], data["rows"][0]["last"])
        out = report.run(self.conn, ["--month", "--unassigned"], self.today)
        self.assertIn("old one", out)
        self.assertIn("2 sessions", out)

    def test_project_filter(self):
        self.seed_labels([("r2", "", "project", "a/bc")], "test")
        only = self.data("--since", "2026-11-01", "--project", "a/b", "--by", "project")  # a/b/c in, a/bc out
        self.assertEqual([(r["keys"]["project"], r["share"]) for r in only["rows"]], [("a/b/c", 100.0)])
        self.assertEqual(only["total"]["api"], round(40 * self.eur, 2))
        self.assertEqual(only["projects"], ["a/b"])
        both = self.data("--since", "2026-11-01", "--project", "a/b/, a/bc", "--by", "project:1")
        self.assertEqual([r["keys"]["project"] for r in both["rows"]], ["a"])
        self.assertEqual(both["total"]["api"], round(80 * self.eur, 2))
        self.assertIn("projects a/b", report.run(self.conn, ["--month", "--project", "a/b"], self.today))

    def test_item(self):
        def items(*argv):
            return [(r["keys"]["item"], r["api"]) for r in self.data("--since", "2026-11-01", *argv)["rows"]]
        half = round(40 * self.eur, 2)
        self.assertEqual(items(), [("(none)", half), ("a/", half)])  # root: families
        self.assertEqual(items("a"), [("a/b/", half)])
        self.assertEqual(items("a/b/c"), [("a/b/c/t1", half)])  # no sub-project: the tasks
        self.seed_labels([("r2", "", "project", "a/b")], "test")
        self.assertEqual(items("a/b"), [("a/b (direct)", half), ("a/b/c/", half)])  # mixed level
        self.assertEqual(items("a/b/c", "a/b"), [("a/b (direct)", half), ("a/b/c/t1", half)])  # several: deepest wins
        rows = self.data("--since", "2026-11-01", "a", "--by", "project")["rows"]  # with --by: filter only
        self.assertEqual([r["keys"] for r in rows], [{"project": "a/b"}, {"project": "a/b/c"}])

    def test_item_title(self):
        title = "Rapport de suivi des PO : clôture de facturation"  # 49 characters
        status.run("new", "a/b/c/t1", "--title", title)
        status._TASKS = None
        rows = self.data("--since", "2026-11-01", "a/b/c")["rows"]
        self.assertEqual(rows[0]["title"], title)  # JSON: full title
        out = report.run(self.conn, ["--since", "2026-11-01", "a/b/c"], self.today)
        self.assertIn("title", out.splitlines()[1])
        self.assertIn("a/b/c/t1  Rapport de suivi des PO : clôture de fa…  ", out)  # 40 characters
        self.assertNotIn("title", report.run(self.conn, ["--since", "2026-11-01", "a"], self.today))  # no task row
        self.assertIn("title", report.run(self.conn, ["--since", "2026-11-01", "--by", "task,phase"], self.today))

    def test_item_resolve(self):
        self.seed_labels([("r2", "", "project", "z/c")], "test")
        self.assertEqual(report.resolve(self.conn, ["b", "a/b/c/", "z"]), ["a/b", "a/b/c", "z"])  # shortened, as is
        with self.assertRaisesRegex(ValueError, "ambiguous project 'c': a/b/c, z/c"):
            report.resolve(self.conn, ["c"])
        with self.assertRaisesRegex(ValueError, "unknown project 'x'"):
            report.resolve(self.conn, ["x"])
        week = self.data("--week", "b")  # not a day: the project
        self.assertEqual((week["since"], week["projects"]), ("2026-11-30", ["a/b"]))
        self.assertEqual(self.data("b", "--month", "2026-11")["projects"], ["a/b"])
        with self.assertRaisesRegex(ValueError, "unknown arguments: --nope"):
            report.run(self.conn, ["a", "--nope"], self.today)

    def test_item_dispatch(self):
        for argv, expected in ((["a/b", "--week"], ["a/b", "--week"]), ([], []), (["report", "a"], ["a"])):
            with mock.patch.object(report, "run", return_value="") as run, mock.patch.object(store, "db"):
                collect_usage.main(argv)
            self.assertEqual(run.call_args.args[1], expected)

    def test_quota_columns(self):
        out = report.run(self.conn, ["--month"], self.today)
        self.assertIn("not calibrated", out)
        self.assertNotIn("% weekly", out)
        store.set_meta(self.conn, "quota.ratio", {"usdPerPct": 2.0, "pct": 30, "usd": 60, "at": 1_764_000_000})
        total = self.data("--month")["total"]
        self.assertEqual(total["pct"], 20.0)  # 40 $ / 2 $ per %
        self.assertEqual(total["sub"], round(20 / 100 * collect_usage.load_prices()[2] / quota.WEEKS_PER_MONTH, 4))
        out = report.run(self.conn, ["--month", "--by", "project"], self.today)
        self.assertIn("$ API  $ sub  % weekly  distribution", out)
        self.assertIn("1 % of weekly quota ≈ 2.00 $ API (measured over 30 %", out)


class TestExport(Base):
    def fill(self):
        self.seed_calls([
            {"ts": "2026-11-30T10:00:00Z", "session": "e1", "task": KEY, "file": self.task, "phase": "analysis", "model": MODEL,
             "usage": [1, 2, 3, 4, 5]},
            {"ts": "2026-11-30T11:00:00Z", "session": "e1", "task": KEY, "file": self.task, "phase": "analysis", "model": MODEL,
             "usage": [1, 1, 1, 1, 1]},
            {"ts": "2026-12-01T10:00:00Z", "session": "e1", "task": KEY, "file": self.task, "phase": "analysis", "pass": 2,
             "model": MODEL, "usage": [0, 0, 0, 10, 1]}])

    def test_export_import(self):
        self.fill()
        out = f"{self.dir}/out"
        self.assertEqual(len(export.export(self.conn, out)), 2)  # 2 months, no labels.tsv
        self.assertEqual(export.export(self.conn, out), ["nothing to write"])
        self.assertFalse(os.path.exists(f"{out}/labels.tsv"))  # session-labels exports its own labels
        nov = export.read(f"{out}/usage-2026-11.tsv")[1]
        self.assertEqual(nov, [["2026-11-30", "e1", "2026-11-30T10:00:00.000Z", MODEL, 2, 3, 4, 5, 6]])
        # new machine (labels already imported by session-labels): empty journal, the export must not shrink the
        # files, import restores the totals
        self.conn.execute("DELETE FROM calls")
        self.assertEqual(export.export(self.conn, out), ["nothing to write"])  # empty base: files kept
        self.assertEqual(export.read(f"{out}/usage-2026-11.tsv")[1], nov)
        self.assertIn("2 rows to add", export.import_(self.conn, [out])[0])
        self.assertEqual(self.count("SELECT COUNT(*) FROM calls"), 0)
        export.import_(self.conn, [out], apply=True)
        usage_, rework, _agents = store.totals(self.conn, KEY)
        self.assertEqual(usage_, {"analysis": {MODEL: [2, 3, 4, 15, 7]}})
        self.assertEqual(rework, {"analysis": {MODEL: [0, 0, 0, 10, 1]}})
        self.assertEqual(export.import_(self.conn, [out], apply=True), ["2 files read, 0 rows to add"])
        self.assertEqual(export.export(self.conn, out), ["nothing to write"])  # same days after the import

    def test_import_skips_labels_file(self):
        """A labels.tsv (folder or file given) is not read: one report line, labels untouched, usage still imported."""
        self.fill()
        out = f"{self.dir}/out"
        export.export(self.conn, out)
        labels = f"{out}/labels.tsv"
        with open(labels, "w", encoding="utf-8") as f:
            f.write("session\tts_from\tkey\tvalue\torigin\nz9\t\tphase\tanalysis\ttest\n")
        self.conn.execute("DELETE FROM calls")
        for paths in ([out], [labels, f"{out}/usage-2026-11.tsv"]):
            lines = export.import_(self.conn, paths)
            self.assertEqual(len([line for line in lines if "labels.tsv" in line and "session-labels import" in line]), 1)
            self.assertTrue(lines[0].startswith(labels))
        self.assertIn("1 files read, 1 rows to add", export.import_(self.conn, [labels, f"{out}/usage-2026-11.tsv"])[1])
        export.import_(self.conn, [out], apply=True)
        self.assertEqual(store.labels_at(self.conn, "z9"), {})  # never written into the labels base
        self.assertEqual(store.totals(self.conn, KEY)[0], {"analysis": {MODEL: [2, 3, 4, 15, 7]}})

    def test_partial_base_and_home(self):
        self.fill()
        out = f"{self.dir}/out"
        export.export(self.conn, out)
        self.conn.execute("DELETE FROM calls WHERE ts LIKE '2026-12-01%'")
        self.conn.execute("DELETE FROM calls WHERE ts LIKE '2026-11-30T11%'")
        self.assertIn("skipped", export.export(self.conn, out)[0])  # partial month: file kept
        self.assertIn("2026-11: 1 rows written", export.export(self.conn, f"{self.dir}/other"))
        export.import_(self.conn, [out], apply=True)
        self.assertEqual(self.count("SELECT COUNT(*) FROM calls WHERE agent = '_import'"), 2)
        self.assertEqual(store.totals(self.conn, KEY)[0], {"analysis": {MODEL: [2, 3, 4, 15, 7]}})
        self.assertEqual(export.short(os.path.expanduser("~/x.md")), "~/x.md")

    def run_cli(self, *args):
        return subprocess.run([sys.executable, os.path.join(store.HERE, "collect_usage.py"), *args],
                              capture_output=True, text=True,
                              env={**os.environ, "HOME": self.dir, "CLAUDE_CONFIG_DIR": f"{self.dir}/claude",
                                   "COLLECT_USAGE_DIR": self.state})

    def test_cli_dir_mandatory(self):
        for command in ("export", "import"):
            out = self.run_cli(command)
            self.assertEqual(out.returncode, 2, out.stderr)
            self.assertIn("dir", out.stderr)
        self.assertEqual(self.run_cli("import", "--apply").returncode, 2)

    def test_cli_export_collects_first(self):
        append(f"{self.dir}/claude/projects/p/s9.jsonl", assistant("m1", "2026-11-30T10:00:00.000Z"))
        out = f"{self.dir}/out"
        done = self.run_cli("export", out)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip(), "2026-11: 1 rows written")
        self.assertEqual(export.read(f"{out}/usage-2026-11.tsv")[1][0][1], "s9")
        self.assertNotEqual(self.run_cli("export", f"{self.dir}/claude/projects/p/s9.jsonl/x").returncode, 0)


class TestContextAttach(Base):
    def ctx_path(self):
        return next(path for _seq, name, path in self.conn.execute("PRAGMA database_list") if name == "ctx")

    def test_read_only(self):
        self.label("", phase="analysis")
        self.assertTrue(store.attached(self.conn))
        self.assertEqual(store.labels_at(self.conn, "s1"), {"phase": "analysis"})
        with self.assertRaisesRegex(sqlite3.OperationalError, "readonly"):
            self.conn.execute("INSERT INTO ctx.labels VALUES ('s1', '', 'file', '/t.md', 'test')")
        with self.assertRaisesRegex(sqlite3.OperationalError, "readonly"):
            self.conn.execute("DELETE FROM ctx.labels")
        self.assertEqual(store.labels_at(self.conn, "s1"), {"phase": "analysis"})

    def test_unreadable_base_in_memory(self):
        for name, content in [("missing.db", None), ("garbage.db", b"not a sqlite base" * 100), ("empty.db", b"")]:
            path = f"{self.dir}/{name}"
            if content is not None:
                with open(path, "wb") as f:
                    f.write(content)
            with mock.patch.object(store, "context_db", return_value=path):
                store.attach(self.conn)
            self.assertFalse(store.attached(self.conn), name)
            self.assertEqual(store.labels_at(self.conn, "s1"), {})
            self.assertFalse(os.path.exists(path) and content is None, name)  # not created
            self.conn.execute("INSERT INTO ctx.labels VALUES ('s1', '', 'phase', 'x', 'test')")  # memory base: writable
            self.assertEqual(store.labels_at(self.conn, "s1"), {"phase": "x"})  # read through the stand-in view
        store.attach(self.conn)
        self.assertTrue(store.attached(self.conn))

    def drop_view(self):
        """Make the session-labels base look older: no view labels_v1 (its tables untouched)."""
        base = sqlite3.connect(self.ctx_path())
        base.execute("DROP VIEW labels_v1")
        base.close()

    def test_base_without_view_opened_by_its_cli(self):
        """A base without the view: opened once by `session-labels db`, which adds it; then read through it."""
        self.label("", phase="analysis")
        self.drop_view()
        store.attach(self.conn)
        self.assertTrue(store.attached(self.conn))
        self.assertIn("labels_v1", store.tables(self.conn, "ctx", "view"))
        self.assertEqual(store.labels_at(self.conn, "s1"), {"phase": "analysis"})

    def test_base_without_sessions_view_opened_by_its_cli(self):
        """A base that has labels_v1 but not sessions_v1 (older session-labels): opened once by its CLI too."""
        self.label("", phase="analysis")
        base = sqlite3.connect(self.ctx_path())
        base.execute("DROP VIEW sessions_v1")
        base.close()
        store.attach(self.conn)
        self.assertTrue(store.attached(self.conn))
        self.assertIn("sessions_v1", store.tables(self.conn, "ctx", "view"))

    def test_base_without_view_in_memory(self):
        """A base without the view and no CLI to add it: empty stand-in in memory, its tables never read, the
        queries still work."""
        self.label("", phase="analysis", task=KEY)
        store.insert_calls(self.conn, [{"ts": "2026-12-01T10:00:00Z", "session": "s1", "model": MODEL,
                                        "usage": [1, 0, 0, 0, 0]}])
        self.drop_view()
        with mock.patch.dict(os.environ, {"SESSION_LABELS_CLI": f"{self.dir}/none"}):
            store.attach(self.conn)
        self.assertFalse(store.attached(self.conn))
        self.assertEqual(store.labels_at(self.conn, "s1"), {})
        self.assertEqual(store.labels_at(self.conn, "s1", "2026-12-01T10:00:00.000Z"), {})
        self.assertEqual(store.sessions_of(self.conn, KEY), [])
        self.assertEqual(self.conn.execute("SELECT task, phase, pass FROM attributed").fetchall(), [("", "", 1)])
        self.assertEqual(store.totals(self.conn, KEY), ({}, {}, {}))

    def test_labels_at_ranges(self):
        """labels_at through the view: before the first label, at T, after an end, from the start ('')."""
        t1, t2, t3 = "2026-12-01T10:00:00.000Z", "2026-12-01T11:00:00.000Z", "2026-12-01T12:00:00.000Z"
        self.seed_labels([("s1", "", "project", "p"), ("s1", t1, "phase", "analysis"), ("s1", t2, "phase", ""),
                          ("s1", t3, "phase", "validation")], "test")
        self.assertEqual(store.labels_at(self.conn, "s1", "2026-12-01T09:00:00.000Z"), {"project": "p"})
        self.assertEqual(store.labels_at(self.conn, "s1", t1), {"project": "p", "phase": "analysis"})
        self.assertEqual(store.labels_at(self.conn, "s1", "2026-12-01T11:30:00.000Z"), {"project": "p", "phase": ""})
        self.assertEqual(store.labels_at(self.conn, "s1"), {"project": "p", "phase": "validation"})
        store.insert_calls(self.conn, [{"ts": ts, "session": "s1", "model": MODEL, "usage": [1, 0, 0, 0, 0]}
                                       for ts in ["2026-12-01T09:00:00Z", t1, "2026-12-01T11:30:00Z", t3]])
        self.assertEqual(self.conn.execute("SELECT phase, project FROM attributed ORDER BY ts").fetchall(),
                         [("", "p"), ("analysis", "p"), ("", "p"), ("validation", "p")])


if __name__ == "__main__":
    unittest.main()
