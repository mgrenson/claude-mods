"""Resolvers: conf, priority, origins, title ranges, ended keys, observe triggers, built-in session-name.

Run: python3 -m unittest discover -s tests (from the plugin folder). Everything happens in a temporary folder.
"""
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, HERE)

import session_labels as sc  # noqa: E402
import session_name  # noqa: E402  (path added by session_labels)

T1, T2, T3 = "2026-12-04T10:00:00.000Z", "2026-12-04T11:00:00.000Z", "2026-12-04T12:00:00.000Z"


def write(path, text=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.realpath(self.tmp.name)
        self.env = dict(os.environ)
        os.environ["SESSION_LABELS_DIR"] = f"{self.dir}/state"
        os.environ["SESSION_LABELS_CONFIG"] = f"{self.dir}/conf"
        os.makedirs(f"{self.dir}/conf")
        self.conn = sc.connect()

    def tearDown(self):
        self.conn.close()
        os.environ.clear()
        os.environ.update(self.env)
        self.tmp.cleanup()

    def resolver(self, name, labels_by_title):
        """Write a resolver script answering the labels of a title (from a JSON file it reads at each call)."""
        data = write(f"{self.dir}/{name}.json", json.dumps(labels_by_title))
        return write(f"{self.dir}/{name}.py", "import json, sys\n"
                     f"table = json.load(open({data!r}))\n"
                     "payload = json.load(sys.stdin)\n"
                     "labels = table.get(payload['title'])\n"
                     "print(json.dumps({'labels': labels} if labels else {}))\n")

    def conf(self, *lines):
        write(f"{self.dir}/conf/resolvers.conf", "\n".join(lines) + "\n")

    def observe(self, session, title, ts, cwd="/w", transcript=""):
        return sc.observe(self.conn, {"session_id": session, "transcript_path": transcript, "cwd": cwd}, title, ts=ts)


class TestResolve(Base):
    def test_conf(self):
        self.assertEqual(sc.resolvers(), [("session-name", None)])  # no conf
        self.conf("# comment", "~/x/odoo.py", "session-name", "/bin/other --flag")
        found = sc.resolvers()
        self.assertEqual([name for name, _argv in found], ["odoo", "session-name", "other"])
        self.assertEqual(found[0][1], [sys.executable, os.path.expanduser("~/x/odoo.py")])
        self.assertEqual(found[2][1], ["/bin/other", "--flag"])

    def test_priority_origins_and_ranges(self):
        first = self.resolver("first", {"a : x": {"project": "odoo/a", "task": "odoo/a/1"},
                                        "a : y": {"project": "odoo/a"}})
        second = self.resolver("second", {"a : x": {"project": "other", "subject": "x"},
                                          "a : y": {"subject": "y"}})
        self.conf(first, second, "/nowhere/broken.py")  # a failing resolver is ignored
        result = self.observe("s1", "a : x", T1)["resolved"]
        self.assertEqual(sorted(result["written"]), ["project", "subject", "task"])
        self.assertEqual(sc.labels_at(self.conn, "s1", ""), {"project": ("odoo/a", "first"),
                                                              "task": ("odoo/a/1", "first"),
                                                              "subject": ("x", "second")})
        # rename: new range from the rename, task no longer given -> ended
        result = self.observe("s1", "a : y", T2)["resolved"]
        self.assertEqual((result["written"], result["ended"]), (["subject"], ["task"]))
        self.assertEqual(sc.values_at(self.conn, "s1", T1), {"project": "odoo/a", "task": "odoo/a/1", "subject": "x"})
        self.assertEqual(sc.values_at(self.conn, "s1"), {"project": "odoo/a", "subject": "y"})
        self.assertIn((T2, "subject", "y", "second"), sc.history(self.conn, "s1"))

    def test_overlapping_resolve_does_not_write_back_stale(self):
        # a slow resolver answers task X while another writer sets Y during the consult: X must not come back
        self.conf(self.resolver("r", {"t": {"task": "X"}}))
        self.observe("s1", "t", T1)
        real, calls = sc.consult, []

        def slow(listed, payload, held, since=None):
            answers = real(listed, payload, held, since)
            calls.append(dict(held))
            if len(calls) == 1:  # another resolve writes a newer label while this one was consulting
                write(f"{self.dir}/r.json", json.dumps({"t": {"task": "Y"}}))
                with sc.transaction(self.conn):
                    sc.set_labels(self.conn, "s1", sc.now(), {"task": "Y"}, "other")
            return answers
        sc.consult = slow
        try:
            result = sc.resolve(self.conn, "s1")
        finally:
            sc.consult = real
        self.assertEqual(sc.labels_at(self.conn, "s1")["task"][0], "Y")
        self.assertEqual(len(calls), 2)  # restarted once, with the fresher labels
        self.assertEqual(calls[1]["task"], ("Y", "other"))
        # always changing labels: gives up after the retries, writes nothing
        calls.clear()

        def always(listed, payload, held, since=None):
            answers = real(listed, payload, held, since)
            calls.append(1)
            with sc.transaction(self.conn):
                sc.set_labels(self.conn, "s1", sc.now(), {"n": str(len(calls))}, "other")
            return answers
        sc.consult = always
        try:
            result = sc.resolve(self.conn, "s1")
        finally:
            sc.consult = real
        self.assertEqual((len(calls), result["written"], result["ended"]), (3, [], []))

    def test_manual_kept(self):
        self.conf(self.resolver("r", {"t": {"file": "/r.md", "project": "p"}}))
        with sc.transaction(self.conn):
            sc.set_labels(self.conn, "s1", "", {"file": "/mine.md"})
        self.observe("s1", "t", T1)
        self.assertEqual(sc.labels_at(self.conn, "s1")["file"], ("/mine.md", "manual"))
        self.assertEqual(sc.values_at(self.conn, "s1")["project"], "p")

    def test_observe_triggers(self):
        calls = write(f"{self.dir}/calls.txt")
        script = write(f"{self.dir}/count.py", "import json, sys\n"
                       f"open({calls!r}, 'a').write('x')\n"
                       "title = json.load(sys.stdin)['title']\n"
                       "print(json.dumps({'labels': {'file': '/f.md'}} if title == 'with file' else {}))\n")
        self.conf(script)

        def count():
            with open(calls) as f:
                return len(f.read())
        self.observe("s1", "no file", T1)
        self.observe("s1", "no file", T2)  # unchanged, but no file label yet: run again
        self.assertEqual(count(), 2)
        self.observe("s1", "with file", T3)  # a new label: asked once more with it (consult)
        self.assertEqual(count(), 4)
        self.observe("s1", "with file", "2026-12-04T13:00:00.000Z")  # file found, nothing changed: not run
        self.assertEqual(count(), 4)
        self.observe("s1", "with file", "2026-12-04T14:00:00.000Z", cwd="/elsewhere")  # cwd changed, same answer
        self.assertEqual(count(), 5)

    def test_own_labels_not_given(self):
        """A resolver gets the labels of the session without the ones it gave itself (never keeps up an old answer)."""
        seen = f"{self.dir}/seen.txt"
        mine = write(f"{self.dir}/mine.py", "import json, sys\n"
                     f"open({seen!r}, 'a').write(json.dumps(json.load(sys.stdin)['labels']) + '\\n')\n"
                     "print(json.dumps({'labels': {'task': 't1'}}))\n")
        self.conf(mine, self.resolver("other", {"t": {"project": "p"}}))
        self.observe("s1", "t", T1)
        with open(seen) as f:
            given = [json.loads(line) for line in f]
        self.assertTrue(given)
        self.assertTrue(all("task" not in labels for labels in given))
        self.assertIn({"project": "p"}, given)  # second pass: the labels of the other resolver

    def test_late_file_from_title_start(self):
        """A file found later under the same first title covers the session from its start."""
        self.conf(self.resolver("late", {}))
        self.observe("s1", "t", T1)
        write(f"{self.dir}/late.json", json.dumps({"t": {"file": "/f.md"}}))
        self.observe("s1", "t", T2)
        self.assertEqual(sc.values_at(self.conn, "s1", ""), {"file": "/f.md"})

    def test_failed_resolver_keeps_its_labels(self):
        """A failing resolver is unknown this time: its labels stay open (not replaced by a resolver after it); only
        a successful empty answer ends them."""
        mode = write(f"{self.dir}/mode.txt", "ok")
        flaky = write(f"{self.dir}/flaky.py", "import json, sys\n"
                      f"mode = open({mode!r}).read()\n"
                      "json.load(sys.stdin)\n"
                      "if mode == 'crash': sys.exit(1)\n"
                      "print({'ok': json.dumps({'labels': {'project': 'hi', 'task': 't'}}), 'bad': 'oops',\n"
                      "       'error': json.dumps({'error': 'boom'}), 'labels': json.dumps({'labels': [1]}),\n"
                      "       'none': '', 'empty': '{}'}[mode])\n")
        self.conf(flaky, self.resolver("low", {"t": {"project": "low", "subject": "s"}}))
        self.observe("s1", "t", T1)
        kept = {"project": ("hi", "flaky"), "task": ("t", "flaky"), "subject": ("s", "low")}
        self.assertEqual(sc.labels_at(self.conn, "s1"), kept)
        for failure in ("crash", "bad", "error", "labels", "none"):
            write(mode, failure)
            result = sc.resolve(self.conn, "s1")
            self.assertEqual(result["answers"][0], ("flaky", None), failure)
            self.assertEqual((result["written"], result["ended"]), ([], []), failure)
            self.assertEqual(sc.labels_at(self.conn, "s1"), kept, failure)
        out = io.StringIO()
        sc.main(["resolve", "--session", "s1", "--dry-run"], out=out)
        self.assertIn("flaky: (failed)", out.getvalue())
        write(mode, "empty")  # a successful answer without labels: they end, the next resolver takes over
        result = sc.resolve(self.conn, "s1")
        self.assertEqual((result["written"], result["ended"]), (["project"], ["task"]))
        self.assertEqual(sc.values_at(self.conn, "s1"), {"project": "low", "subject": "s"})

    def test_timeout_and_parallel(self):
        """Resolvers run side by side, a slow one times out (failed), the priority order holds."""
        def sleeper(name, seconds, labels):
            return write(f"{self.dir}/{name}.py", "import json, sys, time\n"
                         f"time.sleep({seconds})\n"
                         f"print(json.dumps({{'labels': {labels!r}}}))\n")
        listed = [(n, [sys.executable, sleeper(n, s, labels)]) for n, s, labels in
                  [("slow", 1, {"project": "first"}), ("quick", 0, {"project": "second", "task": "q"}),
                   ("stuck", 30, {"task": "never"}), ("also", 1, {"subject": "x"})]]
        old, sc.RESOLVER_TIMEOUT = sc.RESOLVER_TIMEOUT, 2
        try:
            started = time.monotonic()
            answers, final = sc.ask(listed, {"session": "s1", "cwd": "", "title": "", "transcript": ""})
            elapsed = time.monotonic() - started
        finally:
            sc.RESOLVER_TIMEOUT = old
        self.assertLess(elapsed, 3.5)  # sequential: 2 s of sleeps + the 2 s timeout at least
        self.assertEqual([name for name, _labels in answers], ["slow", "quick", "stuck", "also"])
        self.assertIsNone(answers[2][1])
        self.assertEqual(final, {"project": ("first", "slow"), "task": ("q", "quick"), "subject": ("x", "also")})

    def register(self, source, path, priority=None):
        args = ["resolvers", "--source", source, "--path", path] + (["--priority", str(priority)] if priority else [])
        out = io.StringIO()
        self.assertEqual(sc.main(args, out=out), 0)
        return out.getvalue()

    def test_registered_persisted_and_used_out_of_session(self):
        """A registration is kept in the base: another process (CLI resolve, observe hook, backfill) runs it."""
        script = self.resolver("reg", {"t": {"project": "from-reg"}})
        listing = self.register("some-plugin", script, 5)
        self.assertIn("1. reg  [some-plugin, priority 5]", listing)
        self.assertIn("2. session-name", listing)
        row = self.conn.execute("SELECT source, path, priority, registered != '' FROM resolvers").fetchone()
        self.assertEqual(row, ("some-plugin", script, 5, 1))
        sc.observe(self.conn, {"session_id": "s1", "transcript_path": "", "cwd": "/w"}, "t", ts=T1, run_resolvers=False)
        out = subprocess.run([sys.executable, os.path.join(HERE, "session_labels.py"), "resolve", "--session", "s1",
                              "--json"], capture_output=True, text=True, env=os.environ)
        self.assertEqual(json.loads(out.stdout)["written"], ["project"], out.stderr)
        self.assertEqual(sc.labels_at(self.conn, "s1")["project"], ("from-reg", "reg"))
        # refreshed at each registration (path, priority, time); an empty path removes it
        before = self.conn.execute("SELECT registered FROM resolvers").fetchone()[0]
        time.sleep(0.01)
        self.register("some-plugin", script, 7)
        self.assertEqual(self.conn.execute("SELECT priority, registered > ? FROM resolvers", (before,)).fetchone(), (7, 1))
        self.register("some-plugin", "")
        self.assertEqual(sc.resolvers(None, self.conn), [("session-name", None)])

    def test_priority_and_merge_with_conf(self):
        a, b, c = (self.resolver(n, {}) for n in ("a", "b", "c"))
        sc.register(self.conn, "plugin-b", b, 50)
        sc.register(self.conn, "plugin-a", a, 10)
        sc.register(self.conn, "plugin-c", c, 2000)  # after session-name
        sc.register(self.conn, "plugin-gone", f"{self.dir}/gone.py", 1)  # path missing: skipped
        names = lambda: [name for name, _argv in sc.resolvers(None, self.conn)]  # noqa: E731
        self.assertEqual(names(), ["a", "b", "session-name", "c"])  # no conf: by priority, session-name at 1000
        self.conf("session-name")  # the ones it does not name first, by priority, then its lines
        self.assertEqual(names(), ["a", "b", "c", "session-name"])
        self.conf("session-name", "plugin-a", "plugin-gone")  # a source named: placed there; gone: skipped
        self.assertEqual(names(), ["b", "c", "session-name", "a"])
        # old line with the absolute path of a registered resolver: run once, from the line (its place)
        self.conf(f"{self.dir}/elsewhere/b.py", "session-name")
        found = sc.resolvers(None, self.conn)
        self.assertEqual([name for name, _argv in found], ["a", "c", "b", "session-name"])
        self.assertEqual(found[2][1], [sys.executable, f"{self.dir}/elsewhere/b.py"])
        out = io.StringIO()
        sc.main(["resolvers", "--json"], out=out)
        data = json.loads(out.getvalue())
        self.assertEqual([e["source"] for e in data["order"]], ["plugin-a", "plugin-c", "plugin-b", ""])
        self.assertEqual([g["source"] for g in data["skipped"]], ["plugin-gone"])
        with self.assertRaises(ValueError):
            sc.main(["resolvers", "--source", "x"], out=io.StringIO())

    def test_labels_given_and_second_round(self):
        """Resolvers get the labels of the session; when the answers change them, they are asked once more: a
        resolver deducing a label from another one's (task of a file) answers in the same run."""
        files = self.resolver("files", {"t": {"file": "/f.md"}})
        tasks = write(f"{self.dir}/tasks.py", "import json, sys\n"
                      "labels = json.load(sys.stdin).get('labels', {})\n"
                      "print(json.dumps({'labels': {'task': 'k'}} if labels.get('file') == '/f.md' else {}))\n")
        self.conf(tasks, files)
        result = self.observe("s1", "t", T1)["resolved"]
        self.assertEqual(sorted(result["written"]), ["file", "task"])
        self.assertEqual(sc.labels_at(self.conn, "s1", ""), {"file": ("/f.md", "files"), "task": ("k", "tasks")})
        # a manual file is a label of the session too
        with sc.transaction(self.conn):
            sc.set_labels(self.conn, "s2", "", {"file": "/f.md"})
        sc.observe(self.conn, {"session_id": "s2", "transcript_path": "", "cwd": "/w"}, "other", ts=T1)
        self.assertEqual(sc.values_at(self.conn, "s2"), {"file": "/f.md", "task": "k"})

    def test_explicit_none_and_since(self):
        """A '' value: the session has no such label, a later resolver does not give it; `since`: no earlier."""
        data = write(f"{self.dir}/binding.json", json.dumps({}))
        binding = write(f"{self.dir}/binding.py", "import json, sys\n"
                        f"print(open({data!r}).read())\n")
        self.conf(binding, self.resolver("guess", {"t": {"task": "guessed", "project": "p"}}))
        self.observe("s1", "t", T1)
        self.assertEqual(sc.values_at(self.conn, "s1"), {"task": "guessed", "project": "p"})
        write(data, json.dumps({"labels": {"task": ""}, "since": T2}))  # e.g. `task-status use none` at T2
        sc.resolve(self.conn, "s1")
        self.assertEqual(sc.values_at(self.conn, "s1"), {"project": "p"})
        self.assertEqual(sc.values_at(self.conn, "s1", T1), {"task": "guessed", "project": "p"})  # history kept
        self.assertIn((T2, "task", "", "binding"), sc.history(self.conn, "s1"))
        write(data, json.dumps({"labels": {"task": "bound"}, "since": T3}))  # changed in this title before T3: T3
        sc.resolve(self.conn, "s1")
        self.assertIn((T3, "task", "bound", "binding"), sc.history(self.conn, "s1"))
        self.assertIn((T2, "task", "", "binding"), sc.history(self.conn, "s1"))
        self.assertEqual(sc.labels_at(self.conn, "s1")["task"], ("bound", "binding"))

    def test_new_value_keeps_history(self):
        """A key written at the title start, then changed: a new row from now on, the first value stays."""
        data = write(f"{self.dir}/phase.json", json.dumps({"labels": {"phase": "brainstorming"}}))
        phase = write(f"{self.dir}/phase.py", "import json, sys\n"
                      f"print(open({data!r}).read())\n")
        self.conf(phase)
        self.observe("s1", "t", T1)
        write(data, json.dumps({"labels": {"phase": "analysis"}}))
        sc.resolve(self.conn, "s1")
        rows = [r for r in sc.history(self.conn, "s1") if r[1] == "phase"]
        self.assertEqual([r[2] for r in rows], ["brainstorming", "analysis"])
        self.assertGreater(rows[-1][0], rows[0][0])

    def test_relabel(self):
        with sc.transaction(self.conn):
            sc.set_labels(self.conn, "s1", "", {"task": "old", "file": "/old.md"})
            sc.set_labels(self.conn, "s2", T1, {"task": "old"}, "r")
            sc.set_labels(self.conn, "s2", T2, {"task": "other"}, "r")
        out = io.StringIO()
        sc.main(["relabel", "task", "old", "new"], out=out)
        self.assertEqual(out.getvalue().strip(), "2")
        self.assertEqual(sc.values_at(self.conn, "s1"), {"task": "new", "file": "/old.md"})
        self.assertEqual(sc.values_at(self.conn, "s2", T1), {"task": "new"})
        self.assertEqual(sc.labels_at(self.conn, "s2")["task"], ("other", "r"))

    def test_cli_dry_run(self):
        self.conf(self.resolver("r", {"t": {"project": "p"}}))
        sc.observe(self.conn, {"session_id": "s1", "transcript_path": "", "cwd": "/w"}, "t", ts=T1,
                   run_resolvers=False)
        out = io.StringIO()
        sc.main(["resolve", "--session", "s1", "--dry-run"], out=out)
        self.assertIn("r: project=p", out.getvalue())
        self.assertIn("would write: project", out.getvalue())
        self.assertEqual(sc.values_at(self.conn, "s1"), {})
        out = io.StringIO()
        sc.main(["resolve", "--session", "s1", "--json"], out=out)
        self.assertEqual(json.loads(out.getvalue())["written"], ["project"])
        self.assertEqual(sc.values_at(self.conn, "s1"), {"project": "p"})


class TestSessionName(Base):
    def setUp(self):
        super().setUp()
        self.work, self.home = f"{self.dir}/work", f"{self.dir}/home"
        write(f"{self.dir}/conf/layout.conf", f"items tasks\nproject work {self.work}/*\nproject home {self.home}/*\n"
              f"attach home/site {self.dir}/src/site\nitem work [0-9]+\n")
        os.makedirs(f"{self.dir}/src/site")
        self.acme = f"{self.work}/acme/tasks"
        self.report = write(f"{self.acme}/1234-report.md", "# Monthly report\n")
        self.closed = write(f"{self.acme}/archive/99-old.md", "")
        self.cpl = write(f"{self.home}/site/tasks/infra/reseau-cpl.md", "# Réseau CPL buanderie\n")
        write(f"{self.home}/site/tasks/infra/cpl.md", "# CPL\n")
        self.heating = write(f"{self.home}/site/tasks/heating.md", "")

    def resolve(self, title, cwd="/home", read=()):
        transcript = write(f"{self.dir}/t.jsonl", "\n".join(json.dumps({"input": p}) for p in read))
        return session_name.resolve({"title": title, "cwd": cwd, "transcript": transcript}).get("labels")

    def test_name_with_item(self):
        self.assertEqual(self.resolve("work/acme/1234 : analysis - monthly report - draft"),
                         {"area": "work", "project": "work/acme", "task": "work/acme/1234", "phase": "analysis",
                          "subject": "monthly report - draft", "file": self.report})
        self.assertEqual(self.resolve("[99] acme : review pull/7 - old"),  # former form
                         {"area": "work", "project": "work/acme", "task": "work/acme/99", "phase": "review pull/7",
                          "subject": "old", "file": self.closed})  # archived item
        self.assertEqual(self.resolve("[99] work/acme : x")["task"], "work/acme/99")  # former form with the area
        self.assertEqual(self.resolve("home/acme/1234 : x"), None)  # wrong area: not a project of the layout
        self.assertEqual(self.resolve("home/site/reseau-cpl : network")["file"], self.cpl)  # category folder
        # item without a file yet: the task all the same
        self.assertEqual(self.resolve("work/acme/5 : implementation - new"),
                         {"area": "work", "project": "work/acme", "task": "work/acme/5", "phase": "implementation",
                          "subject": "new"})

    def test_name_without_item(self):
        self.assertEqual(self.resolve("home/site : analysis - cpl buanderie"),
                         {"area": "home", "project": "home/site", "subject": "analysis - cpl buanderie"})
        self.assertEqual(self.resolve("work/acme : review pull/7 - login"),
                         {"area": "work", "project": "work/acme", "subject": "review pull/7 - login"})
        # file: the closest item file among the ones read, and its task
        found = self.resolve("home/site : cpl buanderie", cwd=f"{self.home}/site", read=["tasks/infra/reseau-cpl.md"])
        self.assertEqual((found["file"], found["task"]), (self.cpl, "home/site/reseau-cpl"))
        home = os.path.expanduser("~")
        if self.cpl.startswith(home + os.sep):  # ~ form
            found = self.resolve("home/site : cpl buanderie", read=["~" + self.cpl[len(home):]])
            self.assertEqual(found["file"], self.cpl)

    def test_without_name(self):
        site = f"{self.home}/site"
        self.assertEqual(self.resolve("", cwd=site), {"area": "home", "project": "home/site"})
        self.assertEqual(self.resolve("", cwd=site, read=["tasks/heating.md"]),
                         {"area": "home", "project": "home/site", "task": "home/site/heating", "file": self.heating})
        # several item files read: none is the file
        self.assertEqual(self.resolve("", cwd=site, read=["tasks/heating.md", "tasks/infra/cpl.md"]),
                         {"area": "home", "project": "home/site"})
        # attached folder, unknown project, no layout
        self.assertEqual(self.resolve("x", cwd=f"{self.dir}/src/site"), {"area": "home", "project": "home/site"})
        self.assertEqual(self.resolve("work/unknown : x"), None)
        self.assertEqual(self.resolve("work/unknown : x", cwd=f"{self.work}/acme"), {"area": "work", "project": "work/acme"})
        os.remove(f"{self.dir}/conf/layout.conf")
        self.assertEqual(self.resolve("work/acme/1234 : x", cwd=f"{self.work}/acme"), None)


if __name__ == "__main__":
    unittest.main()


def transcript(path, entries):
    """Write a transcript: entries = ("title", name) or ("at", iso ts) (a dated user entry)."""
    lines = []
    for kind, value in entries:
        if kind == "title":
            lines.append({"type": "custom-title", "customTitle": value})
        else:
            lines.append({"type": "user", "timestamp": value, "cwd": "/w", "message": {"content": "x"}})
    return write(path, "".join(json.dumps(line) + "\n" for line in lines))


class TestBackfill(Base):
    def setUp(self):
        super().setUp()
        os.environ["CLAUDE_CONFIG_DIR"] = f"{self.dir}/claude"
        self.conf(self.resolver("r", {"a": {"project": "p/a", "subject": "a"}, "b": {"project": "p/b"},
                                      "": {"project": "p"}}))

    def session(self, sid, *entries):
        return transcript(f"{self.dir}/claude/projects/-w/{sid}.jsonl", entries)

    def labels(self, sid):
        return [row[:4] for row in sc.history(self.conn, sid)]

    def test_read_transcript_titles_dated(self):
        path = self.session("s1", ("title", "a"), ("at", T1), ("title", "a"), ("at", T2), ("title", "b"), ("at", T3))
        info = sc.read_transcript(path)
        self.assertEqual((info["cwd"], info["first"], info["last"]), ("/w", T1, T3))
        self.assertEqual(info["titles"], [("", "a"), (T2, "b")])
        self.assertEqual(sc.ranges(info), [("", "a"), (T2, "b")])
        # untitled start, then a name; two names before any dated entry: the last one
        self.assertEqual(sc.ranges({"titles": [(T1, "a")]}), [("", ""), (T1, "a")])
        self.assertEqual(sc.ranges({"titles": [("", "a"), ("", "b")]}), [("", "b")])

    def test_ranges_preview_then_apply(self):
        self.session("s1", ("title", "a"), ("at", T1), ("at", T2), ("title", "b"), ("at", T3))
        plans = sc.backfill(self.conn, every=True)
        self.assertEqual([p["session"] for p in plans], ["s1"])
        self.assertEqual(plans[0]["written"], [("", "project", "p/a", "r"), ("", "subject", "a", "r"),
                                               (T2, "project", "p/b", "r"), (T2, "subject", "", "r")])
        self.assertEqual(self.labels("s1"), [])  # preview: nothing written
        sc.backfill(self.conn, every=True, apply=True)
        self.assertEqual(self.labels("s1"), [("", "project", "p/a", "r"), ("", "subject", "a", "r"),
                                             (T2, "project", "p/b", "r"), (T2, "subject", "", "r")])
        self.assertEqual(sc.values_at(self.conn, "s1", T1), {"project": "p/a", "subject": "a"})
        self.assertEqual(sc.values_at(self.conn, "s1"), {"project": "p/b"})
        # unknown session noted, with its titles; backup written
        self.assertEqual(self.conn.execute("SELECT transcript != '', cwd, first_seen, last_seen FROM sessions").fetchall(),
                         [(1, "/w", T1, T3)])
        self.assertEqual(self.conn.execute("SELECT ts, title FROM titles").fetchall(), [(T1, "a"), (T2, "b")])
        self.assertTrue([f for f in os.listdir(f"{self.dir}/state") if f.startswith("backup-before-resolve-")])
        # resolved now: left out of --all
        self.assertEqual(sc.backfill(self.conn, every=True), [])

    def test_existing_key_kept_and_disagreement(self):
        self.session("s1", ("title", "a"), ("at", T1))
        with sc.transaction(self.conn):
            sc.set_labels(self.conn, "s1", "", {"project": "x", "file": "/f.md"}, "migrated")
        plans = sc.backfill(self.conn, ["s1"])
        self.assertEqual(plans[0]["written"], [("", "subject", "a", "r")])
        self.assertEqual(plans[0]["disagree"], {"project": (["x"], ["p/a"])})
        sc.backfill(self.conn, ["s1"], apply=True)
        self.assertEqual(sc.values_at(self.conn, "s1"), {"project": "x", "file": "/f.md", "subject": "a"})

    def test_all_skips_resolved_sessions_and_targets(self):
        self.session("s1", ("title", "a"), ("at", T1))
        self.session("s2", ("at", T2))
        self.session("s3", ("at", T1))
        with sc.transaction(self.conn):
            sc.set_labels(self.conn, "s1", "", {"project": "p/a"}, "r")  # resolved by observe
        self.assertEqual([p["session"] for p in sc.backfill(self.conn, every=True)], ["s3", "s2"])  # by start
        self.assertEqual([p["session"] for p in sc.backfill(self.conn, ["s2"])], ["s2"])
        with self.assertRaises(ValueError):
            sc.backfill(self.conn, ["s"])  # ambiguous
        with self.assertRaises(ValueError):
            sc.backfill(self.conn, ["zz"])  # unknown

    def test_cli(self):
        self.session("s1", ("title", "a"), ("at", T1))
        out = io.StringIO()
        sc.run_backfill(self.conn, ["--all"], out)
        self.assertIn("would write: 1 sessions, 2 labels; project 1, file 0", out.getvalue())
        self.assertIn("p/a", out.getvalue())
        self.assertEqual(self.labels("s1"), [])
        out = io.StringIO()
        sc.run_backfill(self.conn, ["s1", "--apply"], out)
        self.assertIn("written: 1 sessions", out.getvalue())
        self.assertEqual(len(self.labels("s1")), 2)
        with self.assertRaises(ValueError):
            sc.run_backfill(self.conn, ["--all", "s1"], io.StringIO())
