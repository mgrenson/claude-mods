"""Session name set by the hook (session_title.py, `title --hook`): first prompt, later prompts, resume, free names.

Run: python3 -m unittest discover -s tests (from the plugin folder). Everything happens in a temporary folder.
"""
import io
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, HERE)

import session_labels as sc  # noqa: E402
import session_title as st  # noqa: E402

PHASE_RESOLVER = """import json, sys
data = json.loads(sys.stdin.read())
task = data.get("labels", {}).get("task", "")
print(json.dumps({"labels": {"phase": "analysis"} if task.endswith("/1234") else {}}))
"""


def write(path, text=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = dict(os.environ)
        root = self.tmp.name
        os.environ["SESSION_LABELS_DIR"] = root
        os.environ["SESSION_LABELS_CONFIG"] = root
        os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
        self.acme = os.path.join(root, "work", "acme")
        self.common = os.path.join(root, "common")
        self.file = write(f"{self.acme}/tasks/1234-fix-login.md", "---\ntask: x\n---\n# 1234 - Fix the Login page\n")
        write(f"{self.acme}/tasks/5678-export.md", "# [5678] Export\n")
        write(f"{self.common}/tasks/notes.md", "# Notes\n")
        write(f"{root}/layout.conf", f"project work {root}/work/*\nproject work/common {self.common}\n"
                                     "item work [0-9]+\nitem work/common .+\n")
        self.conn = sc.connect()

    def tearDown(self):
        self.conn.close()
        os.environ.clear()
        os.environ.update(self.env)
        self.tmp.cleanup()

    def phase_resolver(self):
        sc.register(self.conn, "fake", write(f"{self.tmp.name}/fake.py", PHASE_RESOLVER))

    def hook(self, title=None, prompt=None, cwd=None, event="UserPromptSubmit", session="s1"):
        payload = {"session_id": session, "cwd": cwd or self.acme, "hook_event_name": event, "transcript_path": ""}
        if title is not None:
            payload["session_title"] = title
        if prompt is not None:
            payload["prompt"] = prompt
        out = io.StringIO()
        sc.main(["title", "--hook"], out=out, stdin=io.StringIO(json.dumps(payload)))
        text = out.getvalue().strip()
        if not text:
            return None
        answer = json.loads(text)["hookSpecificOutput"]
        self.assertEqual(answer["hookEventName"], event)
        return answer["sessionTitle"]

    def set(self, values, origin="task-status", session="s1"):
        with sc.transaction(self.conn):
            sc.set_labels(self.conn, session, "", values, origin)


class TestFirstPrompt(Base):
    def test_prompt_subject(self):
        self.assertEqual(self.hook("", "Fix the **login** page. Then the tests"), "work/acme : fix the login page")
        self.assertEqual(self.hook("", "Fix the login", cwd=f"{self.acme}/src"), "work/acme : fix the login")

    def test_task_file_cited(self):
        self.phase_resolver()
        self.assertEqual(self.hook("", "go on with tasks/1234-fix-login.md please"),
                         "work/acme/1234 : analysis - fix the login page")
        self.assertEqual(self.hook("", f"read {self.acme}/tasks/1234*.md"),
                         "work/acme/1234 : analysis - fix the login page")
        self.assertEqual(self.hook("", "see `@tasks/5678-export.md`"), "work/acme/5678 : export")  # no phase given

    def test_task_file_of_named_project(self):
        self.assertEqual(self.hook("", "notes: tasks/notes.md", cwd=self.common), "work/common/notes : notes")

    def test_no_task_file(self):
        # two files, a file of another project, a missing one: the prompt gives the subject
        self.assertEqual(self.hook("", "compare tasks/1234-fix-login.md and tasks/5678-export.md"),
                         "work/acme : compare tasks/1234-fix-login.md")
        self.assertTrue(self.hook("", f"see {self.common}/tasks/notes.md").startswith("work/acme : see /"))
        self.assertEqual(self.hook("", "see tasks/9999-gone.md"), "work/acme : see tasks/9999-gone.md")

    def test_nothing(self):
        self.assertIsNone(self.hook("", "hello", cwd="/"))  # outside the layout
        self.assertIsNone(self.hook("", "/clear"))  # a command
        self.assertIsNone(self.hook("", "<command-name>x</command-name>"))
        self.assertIsNone(self.hook("", "   "))
        self.assertIsNone(self.hook("", None, event="SessionStart"))  # no prompt yet

    def test_free_name_never_touched(self):
        self.set({"task": "work/acme/1234", "phase": "analysis"})
        self.assertIsNone(self.hook("my own name", "tasks/1234-fix-login.md"))
        self.assertIsNone(self.hook("acme : something", "x"))  # not the grammar (one segment)

    def test_no_layout(self):
        os.remove(f"{self.tmp.name}/layout.conf")
        self.assertIsNone(self.hook("", "hello"))


class TestLaterPrompts(Base):
    def test_task_added(self):
        self.set({"task": "work/acme/1234", "phase": "implementation"})
        self.assertEqual(self.hook("work/acme : login page", "x"), "work/acme/1234 : implementation - login page")

    def test_task_of_another_project_ignored(self):
        self.set({"task": "work/other/1234"})
        self.assertIsNone(self.hook("work/acme : login page", "x"))

    def test_phase_updated(self):
        self.set({"task": "work/acme/1234", "phase": "implementation"})
        self.assertEqual(self.hook("work/acme/1234 : analysis - login", "x"), "work/acme/1234 : implementation - login")
        self.assertEqual(self.hook("work/acme/1234 : login", "x"), "work/acme/1234 : implementation - login")
        self.assertIsNone(self.hook("work/acme/1234 : implementation - login", "x"))  # unchanged: nothing printed

    def test_phase_detail_kept(self):
        self.set({"task": "work/acme/1234", "phase": "review"})
        self.assertIsNone(self.hook("work/acme/1234 : review pull/7 - login", "x"))

    def test_phase_of_another_task_or_of_the_name(self):
        self.set({"task": "work/acme/5678", "phase": "implementation"})
        self.assertIsNone(self.hook("work/acme/1234 : analysis - login", "x"))
        self.set({"task": "work/acme/1234", "phase": "release"}, origin=sc.BUILTIN, session="s2")
        self.assertIsNone(self.hook("work/acme/1234 : analysis - login", "x", session="s2"))

    def test_unknown_project(self):
        self.set({"task": "work/nowhere/1234", "phase": "implementation"})
        self.assertIsNone(self.hook("work/nowhere/1234 : analysis - login", "x"))


class TestSessionStart(Base):
    def test_resume_asks_the_phase(self):
        self.phase_resolver()
        self.assertEqual(self.hook("work/acme/1234 : implementation - login", event="SessionStart"),
                         "work/acme/1234 : analysis - login")
        self.assertIsNone(self.hook("work/acme/5678 : implementation - export", event="SessionStart"))  # no phase

    def test_title_from_transcript_when_not_given(self):
        transcript = write(f"{self.tmp.name}/t.jsonl", json.dumps({"type": "custom-title", "customTitle": "free"}, separators=(",", ":")) + "\n")
        payload = {"session_id": "s1", "cwd": self.acme, "transcript_path": transcript, "prompt": "hello"}
        out = io.StringIO()
        sc.main(["title", "--hook"], out=out, stdin=io.StringIO(json.dumps(payload)))
        self.assertEqual(out.getvalue(), "")


class TestSubject(unittest.TestCase):
    def test_clean(self):
        self.assertEqual(st.clean("  # Title  \nmore"), "title")
        self.assertEqual(st.clean("a" * 80), "a" * 50)
        cut = st.clean("add an option to the export command of collect usage with the tests and the docs")
        self.assertLessEqual(len(cut), st.SUBJECT_MAX)
        self.assertFalse(cut.endswith((" of", " the", " de")))
        self.assertEqual(st.clean("Ajoute une option --json à la commande export de collect-usage"),
                         "ajoute une option --json à la commande export")

    def test_title_subject(self):
        with tempfile.TemporaryDirectory() as tmp:
            for h1, item, want in [("1234 - Fix the login", "1234", "fix the login"),
                                   ("[1234] Fix", "1234", "fix"), ("Tâche 1234 — Fix", "1234", "fix"),
                                   ("Other title", "1234", "other title"), ("", "1234", "1234")]:
                path = write(f"{tmp}/x.md", f"# {h1}\n" if h1 else "no title\n")
                self.assertEqual(st.title_subject(path, item), want)


class TestCli(Base):
    def test_never_fails(self):
        out = io.StringIO()
        self.assertEqual(sc.main(["title", "--hook"], out=out, stdin=io.StringIO("not json")), 0)
        self.assertEqual(sc.main(["title", "--hook"], out=out, stdin=io.StringIO("[1]")), 0)
        self.assertEqual(out.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
