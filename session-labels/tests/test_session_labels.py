"""Labels per time range, manual priority, observe (titles, /clear), CLI, hook.

Run: python3 -m unittest discover -s tests (from the plugin folder). Everything happens in a temporary folder.
"""
import io
import json
import sqlite3
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, HERE)

import session_labels as sc  # noqa: E402

T1, T2, T3 = "2026-12-04T10:00:00.000Z", "2026-12-04T11:00:00.000Z", "2026-12-04T12:00:00.000Z"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = dict(os.environ)
        os.environ["SESSION_LABELS_DIR"] = self.tmp.name
        os.environ["SESSION_LABELS_CONFIG"] = self.tmp.name  # no resolvers.conf nor names.conf
        os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
        self.conn = sc.connect()

    def tearDown(self):
        self.conn.close()
        os.environ.clear()
        os.environ.update(self.env)
        self.tmp.cleanup()

    def set(self, session, ts, values, origin=sc.MANUAL):
        with sc.transaction(self.conn):
            return sc.set_labels(self.conn, session, ts, values, origin)

    def cli(self, *args, stdin=""):
        out = io.StringIO()
        sc.main(list(args), out=out, stdin=io.StringIO(stdin))
        return out.getvalue().strip()


class TestLabels(Base):
    def test_ranges(self):
        self.set("s1", "", {"project": "shared/composants", "phase": "analysis"}, "task-status")
        self.set("s1", T2, {"phase": "implementation"}, "task-status")
        self.assertEqual(sc.values_at(self.conn, "s1", T1), {"project": "shared/composants", "phase": "analysis"})
        self.assertEqual(sc.values_at(self.conn, "s1", T3)["phase"], "implementation")
        self.assertEqual(sc.values_at(self.conn, "s1")["phase"], "implementation")

    def test_unchanged_and_end(self):
        self.assertEqual(self.set("s1", "", {"file": "/a.md"}), ["file"])
        self.assertEqual(self.set("s1", T1, {"file": "/a.md"}), [])  # same value: nothing written
        self.assertEqual(self.set("s1", T1, {"other": ""}), [])  # ending a missing label: nothing
        with sc.transaction(self.conn):
            self.assertEqual(sc.unset_labels(self.conn, "s1", ["file", "missing"], ts=T2), ["file"])
        self.assertEqual(sc.values_at(self.conn, "s1", T1), {"file": "/a.md"})
        self.assertEqual(sc.values_at(self.conn, "s1", T3), {})
        self.assertEqual(sc.labels_at(self.conn, "s1")["file"], ("", sc.MANUAL))

    def test_manual_wins(self):
        self.set("s1", T1, {"project": "perso/ha"})
        self.assertEqual(self.set("s1", T2, {"project": "shared/x", "cwd": "/x"}, "session-name"), ["cwd"])
        self.assertEqual(self.set("s1", "", {"project": "shared/x"}, "session-name"), [])  # manual one starts later
        self.assertEqual(self.set("s1", T3, {"project": "perso/other"}), ["project"])  # manual replaces manual
        self.assertEqual(sc.values_at(self.conn, "s1")["project"], "perso/other")
        with sc.transaction(self.conn):
            sc.unset_labels(self.conn, "s1", ["project"], ts="2026-12-04T13:00:00.000Z")
        # an ended manual label no longer protects the key from then on
        self.assertEqual(self.set("s1", "2026-12-04T14:00:00.000Z", {"project": "shared/y"}, "session-name"),
                         ["project"])

    def test_history(self):
        self.set("s1", "", {"file": "/a.md"})
        self.set("s1", T1, {"phase": "analysis"}, "task-status")
        self.assertEqual(sc.history(self.conn, "s1"),
                         [("", "file", "/a.md", "manual"), (T1, "phase", "analysis", "task-status")])

    def test_utc(self):
        self.assertEqual(sc.utc("2026-12-04T11:00:00+01:00"), T1)
        self.assertEqual(sc.utc("2026-12-04T10:00:00Z"), T1)
        self.assertEqual(sc.utc(""), "")
        with self.assertRaises(ValueError):
            sc.utc("hier")


class TestBase(Base):
    def test_version_written_once(self):
        """meta.version is written when the base is created; opening it again takes no write lock."""
        self.assertEqual(self.conn.execute("SELECT value FROM meta WHERE key = 'version'").fetchone(),
                         (str(sc.VERSION),))
        self.set("s1", "", {"project": "p"})
        locker = sqlite3.connect(sc.db_path(), isolation_level=None)
        real = sqlite3.connect
        try:
            locker.execute("BEGIN IMMEDIATE")  # another writer holds the lock
            with mock.patch.object(sqlite3, "connect", lambda *a, **k: real(*a, **{**k, "timeout": 0.2})):
                conn = sc.connect()
                try:
                    self.assertEqual(sc.values_at(conn, "s1"), {"project": "p"})
                finally:
                    conn.close()
        finally:
            locker.execute("ROLLBACK")
            locker.close()

    def test_older_schema_refused(self):
        """A base of an older schema is refused, left as it is."""
        path = f"{self.tmp.name}/old.db"
        old = sqlite3.connect(path)
        old.executescript("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT) WITHOUT ROWID;"
                          "INSERT INTO meta VALUES ('version', '0');")
        old.close()
        with self.assertRaisesRegex(RuntimeError, "older version of the plugin"):
            sc.connect(path)
        old = sqlite3.connect(path)
        self.assertEqual([r[0] for r in old.execute("SELECT name FROM sqlite_master")], ["meta"])
        old.close()



class TestContractView(Base):
    """View labels_v1: the contract read by the other plugins, through a read-only attach."""
    T0, T4 = "2026-12-04T09:00:00.000Z", "2026-12-04T13:00:00.000Z"

    def setUp(self):
        super().setUp()
        self.set("s1", "", {"project": "p"}, "session-name")  # from the start of the session
        self.set("s1", T1, {"phase": "analysis"}, "task-status")  # first label at T1
        self.set("s1", T2, {"phase": "implementation"}, "task-status")
        with sc.transaction(self.conn):
            sc.unset_labels(self.conn, "s1", ["phase"], origin="task-status", ts=T3)  # ended at T3
        self.reader = sqlite3.connect(":memory:")
        self.reader.execute("ATTACH DATABASE ? AS ctx", (f"file:{sc.db_path()}?mode=ro",))
        self.reader.execute("PRAGMA query_only = 1")

    def tearDown(self):
        self.reader.close()
        super().tearDown()

    def at(self, key, ts):
        """Value at ts, the two documented queries (latest row, range); None = no label."""
        latest = self.reader.execute("SELECT value FROM ctx.labels_v1 WHERE session = 's1' AND key = ? AND "
                                     "ts_from <= ? ORDER BY ts_from DESC LIMIT 1", (key, ts)).fetchall()
        ranged = self.reader.execute("SELECT value FROM ctx.labels_v1 WHERE session = 's1' AND key = ? AND "
                                     "ts_from <= ? AND (ts_to IS NULL OR ? < ts_to)", (key, ts, ts)).fetchall()
        self.assertEqual(latest, ranged)
        self.assertLessEqual(len(ranged), 1)
        return (ranged[0][0] or None) if ranged else None

    def test_rows(self):
        rows = self.reader.execute("SELECT session, key, value, ts_from, ts_to, origin FROM ctx.labels_v1 "
                                   "ORDER BY key, ts_from").fetchall()
        self.assertEqual(rows, [("s1", "phase", "analysis", T1, T2, "task-status"),
                                ("s1", "phase", "implementation", T2, T3, "task-status"),
                                ("s1", "phase", "", T3, None, "task-status"),
                                ("s1", "project", "p", "", None, "session-name")])

    def test_value_at(self):
        self.assertIsNone(self.at("phase", self.T0))  # before the first label
        self.assertEqual(self.at("phase", T1), "analysis")  # ts_from included
        self.assertEqual(self.at("phase", "2026-12-04T10:30:00.000Z"), "analysis")
        self.assertEqual(self.at("phase", T2), "implementation")  # ts_to excluded
        self.assertIsNone(self.at("phase", T3))  # ended
        self.assertIsNone(self.at("phase", self.T4))  # after the end
        self.assertEqual(self.at("project", self.T0), "p")  # label from '' (start of the session)
        self.assertEqual(self.at("project", self.T4), "p")
        self.assertIsNone(self.at("missing", self.T4))

    def test_created_on_older_base(self):
        """A base made before the view gets it when opened (opened again: no write lock, test_version_written_once)."""
        self.conn.execute("DROP VIEW labels_v1")
        self.conn.close()
        with self.assertRaises(sqlite3.OperationalError):
            self.at("phase", T1)
        self.conn = sc.connect()
        self.assertEqual(self.at("phase", T1), "analysis")

    def test_primary_key_seek(self):
        plan = " ".join(str(r[-1]) for r in self.reader.execute(
            "EXPLAIN QUERY PLAN SELECT value FROM ctx.labels_v1 WHERE session = 's1' AND key = 'phase' AND "
            "ts_from <= ? ORDER BY ts_from DESC LIMIT 1", (T2,)))
        self.assertIn("PRIMARY KEY", plan)
        self.assertNotIn("SCAN", plan)

    def test_sessions_view(self):
        """View sessions_v1: one row per session, its cwd and last title ('' before the first)."""
        sc.observe(self.conn, {"session_id": "s1", "transcript_path": "/t.jsonl", "cwd": "/w"}, "first", ts=T1,
                   run_resolvers=False)
        sc.observe(self.conn, {"session_id": "s1", "transcript_path": "/t.jsonl", "cwd": "/w2"}, "second", ts=T2,
                   run_resolvers=False)
        sc.observe(self.conn, {"session_id": "s2", "transcript_path": "", "cwd": "/x"}, "", ts=T3, run_resolvers=False)
        rows = self.reader.execute("SELECT session, cwd, title, first_seen, last_seen FROM ctx.sessions_v1 "
                                   "ORDER BY session").fetchall()
        self.assertEqual(rows, [("s1", "/w2", "second", T1, T2), ("s2", "/x", "", T3, T3)])
        self.conn.execute("DROP VIEW sessions_v1")  # a base made before it gets it when opened
        self.conn.close()
        self.conn = sc.connect()
        self.assertEqual(len(self.reader.execute("SELECT * FROM ctx.sessions_v1").fetchall()), 2)


class TestObserve(Base):
    def observe(self, session, title, ts, cwd="/home/x"):
        return sc.observe(self.conn, {"session_id": session, "transcript_path": f"/t/{session}.jsonl", "cwd": cwd},
                          title, ts=ts)

    def test_session_and_titles(self):
        self.observe("s1", "", T1)
        self.observe("s1", "outils : a", T2)
        self.observe("s1", "outils : a", T3)  # same title: no new row
        self.observe("s1", "outils : b", "2026-12-04T13:00:00.000Z", cwd="/home/y")
        rows = self.conn.execute("SELECT ts, title FROM titles WHERE session = 's1' ORDER BY ts").fetchall()
        self.assertEqual(rows, [(T2, "outils : a"), ("2026-12-04T13:00:00.000Z", "outils : b")])
        self.assertEqual(self.conn.execute("SELECT cwd, first_seen, last_seen FROM sessions").fetchall(),
                         [("/home/y", T1, "2026-12-04T13:00:00.000Z")])

    def test_clear_inherits_manual_labels(self):
        self.observe("old", "outils : composants usage", T1)
        self.set("old", T1, {"file": "/plan.md", "task": "shared/composants-usage"})
        self.set("old", T1, {"phase": "analysis"}, "task-status")  # not manual: not inherited
        self.set("old", T1, {"gone": "x"})
        with sc.transaction(self.conn):
            sc.unset_labels(self.conn, "old", ["gone"], ts=T2)
        self.observe("other", "outils : autre", T2)
        self.set("other", T2, {"file": "/other.md"})
        result = self.observe("new", "outils : composants usage", T3)
        self.assertEqual(sorted(result["inherited"]), ["file", "task"])
        self.assertEqual(sc.values_at(self.conn, "new", ""), {"file": "/plan.md", "task": "shared/composants-usage"})
        # already has manual labels: nothing inherited again, even after an /unset
        with sc.transaction(self.conn):
            sc.unset_labels(self.conn, "new", ["file", "task"])
        self.assertEqual(self.observe("new", "outils : composants usage", "2026-12-04T13:00:00.000Z")["inherited"], [])

    def test_inherit_most_recent(self):
        self.observe("a", "perso : x", T1)
        self.set("a", T1, {"file": "/a.md"})
        self.observe("b", "perso : x", T2)  # inherits /a.md, then changes it
        self.set("b", T2, {"file": "/b.md"})
        self.observe("c", "perso : x", T3)
        self.assertEqual(sc.values_at(self.conn, "c"), {"file": "/b.md"})

    def test_no_title_no_inherit(self):
        self.observe("a", "", T1)
        self.set("a", T1, {"file": "/a.md"})
        self.assertEqual(self.observe("b", "", T2)["inherited"], [])


class TestCli(Base):
    def test_set_get_unset_list(self):
        os.environ["CLAUDE_CODE_SESSION_ID"] = "0eccbc0a-1111"
        self.assertEqual(self.cli("set", "project=shared/composants", "file=/p.md", "--from", "start"),
                         "project file")
        self.assertEqual(self.cli("set", "project=shared/composants"), "unchanged")
        self.assertEqual(self.cli("get"), "file=/p.md\nproject=shared/composants")
        self.assertEqual(json.loads(self.cli("get", "file", "--json")), {"file": "/p.md"})
        self.assertEqual(self.cli("set", "phase=analysis", "--origin", "task-status"), "phase")
        self.assertEqual(self.cli("unset", "file"), "file")
        self.assertEqual(self.cli("get"), "phase=analysis\nproject=shared/composants")
        listing = self.cli("list")
        self.assertIn("file=(ended)  [manual]", listing)
        self.assertIn("phase=analysis  [task-status]", listing)
        data = json.loads(self.cli("list", "--json"))
        self.assertEqual(len(data["labels"]), 4)

    def test_now(self):
        sc.observe(self.conn, {"session_id": "n1", "transcript_path": "/t/n1.jsonl", "cwd": "/x"}, "outils : abc", ts=T1)
        self.set("n1", "", {"project": "shared/abc"})
        self.assertEqual(json.loads(self.cli("now", "--json", "--session", "n1")),
                         {"session": "n1", "title": "outils : abc", "labels": {"project": "shared/abc"}})
        self.set("n2", "", {"file": "/a.md"})  # no title yet
        self.assertEqual(json.loads(self.cli("now", "--json", "--session", "n2"))["title"], "")

    def test_session_option_and_prefix(self):
        self.set("abcdef-1", "", {"file": "/a.md"})
        self.set("abcxyz-2", "", {"file": "/b.md"})
        self.assertEqual(self.cli("get", "--session", "abcd"), "file=/a.md")
        with self.assertRaises(ValueError):
            self.cli("get", "--session", "abc")
        with self.assertRaises(ValueError):
            self.cli("get")  # no session

    def test_at_and_from(self):
        self.cli("set", "phase=analysis", "--session", "s1", "--from", "2026-12-04T11:00:00+01:00")
        self.cli("set", "phase=impl", "--session", "s1", "--from", T2)
        self.assertEqual(self.cli("get", "--session", "s1", "--at", "2026-12-04T10:30:00Z"), "phase=analysis")
        self.assertEqual(self.cli("get", "--session", "s1", "--at", "2026-12-04T09:00:00Z"), "")

    def test_bad_usage(self):
        for args in (["set", "--session", "s1"], ["set", "novalue", "--session", "s1"], ["unset", "--session", "s1"],
                     ["nope", "--session", "s1"], ["get", "--session"]):
            with self.assertRaises(ValueError):
                self.cli(*args)

    def test_hook(self):
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False, dir=self.tmp.name) as f:
            title = {"type": "custom-title", "customTitle": "outils : t", "sessionId": "h1"}
            f.write(json.dumps(title, separators=(",", ":")) + "\n")  # compact, like the transcripts
        payload = json.dumps({"session_id": "h1", "transcript_path": f.name, "cwd": "/w",
                              "hook_event_name": "UserPromptSubmit"})
        self.assertEqual(self.cli("observe", "--hook", stdin=payload), "")
        self.assertEqual(sc.title_of(self.conn, "h1"), "outils : t")
        self.assertEqual(self.cli("observe", "--hook", stdin="not json"), "")  # ignored, never fails

    def test_hook_process_never_fails(self):
        script = os.path.join(HERE, "session_labels.py")
        env = {**os.environ, "SESSION_LABELS_DIR": "/proc/forbidden"}  # base impossible to create
        out = subprocess.run([sys.executable, script, "observe", "--hook"], input='{"session_id": "x"}', env=env,
                             capture_output=True, text=True)
        self.assertEqual(out.returncode, 0)
        out = subprocess.run([os.path.join(HERE, "bin", "session-labels"), "get", "--session", "zz"],
                             env={**os.environ}, capture_output=True, text=True)
        self.assertEqual((out.returncode, out.stdout.strip()), (0, ""))


class TestLink(Base):
    def run_link(self, *args):
        return subprocess.run([sys.executable, os.path.join(HERE, "session_labels.py"), "link", *args],
                              env={**os.environ}, capture_output=True, text=True)

    def test_writes_executable_shim(self):
        d = os.path.join(self.tmp.name, "d")
        out = self.run_link("--dir", d)
        target = os.path.join(d, "session-labels")
        self.assertEqual((out.returncode, out.stdout.strip()), (0, target))
        self.assertTrue(os.access(target, os.X_OK))
        self.assertEqual(os.stat(target).st_mode & 0o777, 0o755)
        self.assertEqual(open(target).read().splitlines()[1], sc.SHIM_MARKER)
        self.assertEqual(os.listdir(d), ["session-labels"])  # no temp file left
        self.assertEqual(self.run_link("--dir", d).returncode, 0)  # a shim is replaced

    def test_env_dir(self):
        with mock.patch.dict(os.environ, {"SESSION_LABELS_LINK_DIR": self.tmp.name}):
            self.assertEqual(self.run_link().returncode, 0)
        self.assertTrue(os.path.exists(os.path.join(self.tmp.name, "session-labels")))

    def test_existing_file_and_symlink(self):
        target = os.path.join(self.tmp.name, "session-labels")
        with open(target, "w") as f:
            f.write("#!/bin/sh\necho mine\n")
        out = self.run_link("--dir", self.tmp.name)
        self.assertEqual(out.returncode, 1)
        self.assertIn("--force", out.stderr)
        self.assertIn("mine", open(target).read())
        self.assertEqual(self.run_link("--dir", self.tmp.name, "--force").returncode, 0)
        self.assertNotIn("mine", open(target).read())
        os.unlink(target)
        os.symlink(os.path.join(HERE, "bin", "session-labels"), target)
        self.assertEqual(self.run_link("--dir", self.tmp.name).returncode, 0)
        self.assertFalse(os.path.islink(target))
        self.assertEqual(open(os.path.join(HERE, "bin", "session-labels")).readline(), "#!/bin/sh\n")  # link target intact

    def test_shim_finds_plugin_and_caches(self):
        root = self.tmp.name
        d, tmpbin, home, cache = (os.path.join(root, n) for n in ("d", "bin", "home", "cache"))
        for p in (d, tmpbin, home):
            os.makedirs(p)
        self.assertEqual(self.run_link("--dir", d).returncode, 0)
        log = os.path.join(root, "claude.log")
        fixture = os.path.join(root, "list.json")

        def write_list(entries):
            with open(fixture, "w") as f:
                json.dump(entries, f)

        write_list([
            {"id": "session-labels@odoo-ps-mods", "enabled": False, "readFromFolder": "/nowhere"},
            {"id": "session-labels@odoo-ps-mods", "enabled": True, "readFromFolder": HERE},
            {"id": "builtin", "enabled": True},
        ])
        fake = os.path.join(tmpbin, "claude")
        with open(fake, "w") as f:
            f.write(f'#!/bin/sh\necho "$@" >>"{log}"\ncat "{fixture}"\n')
        os.chmod(fake, 0o755)
        env = {**os.environ, "HOME": home, "XDG_CACHE_HOME": cache, "PATH": tmpbin + os.pathsep + os.environ["PATH"],
               "SESSION_LABELS_DIR": os.path.join(root, "db")}
        shim = os.path.join(d, "session-labels")

        def run():
            return subprocess.run([shim, "db"], env=env, capture_output=True, text=True)

        first = run()
        self.assertEqual((first.returncode, first.stdout.strip()), (0, os.path.join(root, "db", "session-labels.db")))
        self.assertEqual(open(log).read().splitlines(), ["plugin list --json"])
        self.assertEqual(open(os.path.join(cache, "session-labels", "cli")).read(), os.path.join(HERE, "bin", "session-labels"))
        self.assertEqual(run().returncode, 0)
        self.assertEqual(len(open(log).read().splitlines()), 1)  # cache used
        os.remove(os.path.join(cache, "session-labels", "cli"))
        write_list([{"id": "other@x", "enabled": True, "readFromFolder": HERE}])
        absent = run()
        self.assertEqual(absent.returncode, 127)
        self.assertIn("plugin not installed", absent.stderr)


class TestExport(Base):
    FAKE_HOME = "/home/fake"

    def setUp(self):
        super().setUp()
        home = mock.patch.object(sc, "HOME", self.FAKE_HOME)
        home.start()
        self.addCleanup(home.stop)
        self.out = os.path.join(self.tmp.name, "out")
        self.fill()

    def fill(self, conn=None):
        conn = conn or self.conn
        with sc.transaction(conn):
            sc.set_labels(conn, "s1", "", {"project": "shared/abc", "file": f"{self.FAKE_HOME}/dev/plan.md"}, "task-status")
            sc.set_labels(conn, "s1", T2, {"phase": "tab\there\nnew\\line\r"})
            sc.set_labels(conn, "s2", T1, {"file": "/elsewhere/b.md"})
            conn.execute("INSERT INTO titles VALUES ('s1', ?, 'outils : abc')", (T1,))
            conn.execute("INSERT INTO sessions VALUES ('s1', ?, ?, 4242, ?, ?)",
                         (f"{self.FAKE_HOME}/.claude/s1.jsonl", f"{self.FAKE_HOME}/dev", T1, T2))

    def read(self, name):
        with open(os.path.join(self.out, name), encoding="utf-8", newline="") as f:
            return f.read()

    def other(self):
        conn = sc.connect(os.path.join(self.tmp.name, "other.db"))
        self.addCleanup(conn.close)
        return conn

    def use_base(self, name):
        """Make the CLI work on another base (a temp one) from now on."""
        os.environ["SESSION_LABELS_DIR"] = os.path.join(self.tmp.name, "base-" + name)

    def cli_base(self):
        conn = sc.connect()
        self.addCleanup(conn.close)
        return conn

    def dump(self, conn):
        return {t: sorted(conn.execute(f"SELECT {', '.join(c)} FROM {t}").fetchall()) for t, c in sc.EXPORT.items()}

    def test_files_format(self):
        self.assertIn("labels.tsv: 4 rows written", self.cli("export", self.out))
        self.assertEqual(self.read("labels.tsv").splitlines()[0], "session\tts_from\tkey\tvalue\torigin")
        labels = self.read("labels.tsv")
        self.assertIn("s1\t\tfile\t~/dev/plan.md\ttask-status\n", labels)  # home written ~, key file
        self.assertIn("s2\t" + T1 + "\tfile\t/elsewhere/b.md\tmanual\n", labels)
        self.assertIn("tab\\there\\nnew\\\\line\\r", labels)  # escaped
        self.assertEqual(self.read("titles.tsv"), f"session\tts\ttitle\ns1\t{T1}\toutils : abc\n")
        self.assertEqual(self.read("sessions.tsv"),
                         f"session\ttranscript\tcwd\tfirst_seen\tlast_seen\ns1\t~/.claude/s1.jsonl\t~/dev\t{T1}\t{T2}\n")
        self.assertNotIn("pid", self.read("sessions.tsv"))
        self.assertEqual(sorted(os.listdir(self.out)), ["labels.tsv", "sessions.tsv", "titles.tsv"])  # no resolvers / meta
        rows = labels.splitlines()[1:]
        self.assertEqual(rows, sorted(rows, key=lambda r: (r.split("\t")[0], r.split("\t")[2], r.split("\t")[1])))

    def test_round_trip_and_idempotent(self):
        self.cli("export", self.out)
        fresh = self.other()
        with mock.patch.object(sc, "HOME", "/home/elsewhere"):  # another account: ~ expands there
            self.assertEqual(sc.import_tsv(fresh, self.out, apply=True), {"labels": 4, "titles": 1, "sessions": 1})
            self.assertEqual(sc.import_tsv(fresh, self.out, apply=True), {"labels": 0, "titles": 0, "sessions": 0})
        self.assertEqual(sc.values_at(fresh, "s1")["file"], "/home/elsewhere/dev/plan.md")
        self.assertEqual(sc.values_at(fresh, "s1")["phase"], "tab\there\nnew\\line\r")
        self.assertEqual(fresh.execute("SELECT transcript, cwd, pid FROM sessions").fetchall(),
                         [("/home/elsewhere/.claude/s1.jsonl", "/home/elsewhere/dev", 0)])
        # same account: identical base content
        same = sc.connect(os.path.join(self.tmp.name, "same.db"))
        self.addCleanup(same.close)
        sc.import_tsv(same, self.out, apply=True)
        self.assertEqual(self.dump(same)["labels"], self.dump(self.conn)["labels"])
        self.assertEqual(self.dump(same)["titles"], self.dump(self.conn)["titles"])

    def test_import_never_overwrites_and_adds_missing(self):
        self.cli("export", self.out)
        with sc.transaction(self.conn):
            self.conn.execute("DELETE FROM titles")
            self.conn.execute("UPDATE labels SET value = 'kept' WHERE session = 's2'")
        added = sc.import_tsv(self.conn, self.out, apply=True)
        self.assertEqual(added, {"labels": 0, "titles": 1, "sessions": 0})
        self.assertEqual(sc.values_at(self.conn, "s2")["file"], "kept")

    def test_dry_run(self):
        self.cli("export", self.out)
        fresh = self.other()
        self.assertEqual(sc.import_tsv(fresh, self.out), {"labels": 4, "titles": 1, "sessions": 1})
        self.assertEqual(self.dump(fresh), {"labels": [], "titles": [], "sessions": []})
        self.assertFalse(fresh.in_transaction)
        self.use_base("cli.db")
        report = self.cli("import", self.out)
        self.assertIn("labels: 4 to add", report)
        self.assertIn("preview only", report)
        self.assertEqual(self.dump(self.cli_base()), {"labels": [], "titles": [], "sessions": []})

    def test_cli_import_apply(self):
        self.cli("export", self.out)
        self.use_base("cli.db")
        self.assertIn("labels: 4 added", self.cli("import", self.out, "--apply"))
        self.assertIn("labels: 0 added", self.cli("import", self.out, "--apply"))

    def test_write_only_on_change(self):
        self.cli("export", self.out)
        before = {n: os.stat(os.path.join(self.out, n)).st_mtime_ns for n in os.listdir(self.out)}
        self.assertEqual(self.cli("export", self.out), "nothing to write")
        self.assertEqual(before, {n: os.stat(os.path.join(self.out, n)).st_mtime_ns for n in os.listdir(self.out)})
        self.set("s3", T3, {"task": "x"})
        self.assertEqual(self.cli("export", self.out), "labels.tsv: 5 rows written")
        self.assertFalse([n for n in os.listdir(self.out) if n.endswith(".tmp")])

    def test_export_needs_a_folder(self):
        with self.assertRaisesRegex(ValueError, "usage: export DIR"):
            self.cli("export")

    def test_home_handling(self):
        self.assertEqual(sc.short(self.FAKE_HOME), "~")
        self.assertEqual(sc.short(self.FAKE_HOME + "/a"), "~/a")
        self.assertEqual(sc.short(self.FAKE_HOME + "x/a"), self.FAKE_HOME + "x/a")  # not a prefix folder
        self.assertEqual(sc.full("~/a"), self.FAKE_HOME + "/a")
        self.assertEqual(sc.full("~"), self.FAKE_HOME)
        self.assertEqual(sc.full("/other"), "/other")
        self.cli("export", self.out)
        self.assertNotIn(self.FAKE_HOME, "".join(self.read(n) for n in os.listdir(self.out)))

    def test_collect_usage_labels_file(self):
        os.makedirs(self.out)
        with open(os.path.join(self.out, "labels.tsv"), "w", encoding="utf-8") as f:  # as collect-usage writes it
            f.write("session\tts_from\tkey\tvalue\torigin\n"
                    f"c1\t\tfile\t~/dev/c.md\tmigrated\nc1\t{T2}\tphase\timplementation\ttask-status\n")
            f.write("bad line\n")
        with open(os.path.join(self.out, "usage-2026-12.tsv"), "w") as f:  # other files are ignored
            f.write("day\tsession\n2026-12-04\tc1\n")
        fresh = self.other()
        self.assertEqual(sc.import_tsv(fresh, self.out, apply=True), {"labels": 2, "titles": 0, "sessions": 0})
        self.assertEqual(fresh.execute("SELECT session, ts_from, key, value, origin FROM labels ORDER BY ts_from").fetchall(),
                         [("c1", "", "file", self.FAKE_HOME + "/dev/c.md", "migrated"),
                          ("c1", T2, "phase", "implementation", "task-status")])

    def test_crlf_and_missing_files(self):
        os.makedirs(self.out)
        with open(os.path.join(self.out, "titles.tsv"), "w", newline="") as f:
            f.write(f"session\tts\ttitle\r\ns9\t{T1}\ta\\tb\r\n")
        fresh = self.other()
        self.assertEqual(sc.import_tsv(fresh, self.out, apply=True), {"labels": 0, "titles": 1, "sessions": 0})
        self.assertEqual(fresh.execute("SELECT title FROM titles").fetchall(), [("a\tb",)])

    def test_bad_usage(self):
        for args in (["export", "a", "b"], ["import"], ["import", "a", "b"], ["export", "a", "--apply"]):
            with self.assertRaises(ValueError):
                self.cli(*args)


if __name__ == "__main__":
    unittest.main()
