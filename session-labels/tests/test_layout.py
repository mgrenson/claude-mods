"""Layout (layout.py): conf, session names, keys of paths, folders of keys, CLI key-of.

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

import layout  # noqa: E402
import session_labels as sc  # noqa: E402


def write(path, text=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


class TestNames(unittest.TestCase):
    def test_parse(self):
        parse = layout.parse_name
        self.assertEqual(parse("bozar/6733846 : implementation - rapport suivi des so"),
                         {"item": "6733846", "project": "bozar", "phase": "implementation",
                          "subject": "rapport suivi des so"})
        self.assertEqual(parse("acme/6526257 : Analysis - rapport - suivi"),  # subject holding ` - `
                         {"item": "6526257", "project": "acme", "phase": "analysis", "subject": "rapport - suivi"})
        self.assertEqual(parse("home-assistant/dashboard : review pull/12 - vue énergie"),
                         {"item": "dashboard", "project": "home-assistant", "phase": "review pull/12",
                          "subject": "vue énergie"})
        # with an item but no ` - `: subject only
        self.assertEqual(parse("site/dash : energy"), {"item": "dash", "project": "site", "phase": "", "subject": "energy"})
        # without an item: never a phase (review without a task included)
        self.assertEqual(parse("site : analysis - energy"),
                         {"item": "", "project": "site", "phase": "", "subject": "analysis - energy"})
        self.assertEqual(parse("bozar : review pull/312 - sujet"),
                         {"item": "", "project": "bozar", "phase": "", "subject": "review pull/312 - sujet"})
        for bad in ("", "no colon", "two words : x", "site :", "site / x : y", "a/b/c : x", "site/ : x",
                    "[a b] site : x", "site/x y : z"):
            self.assertIsNone(parse(bad), bad)

    def test_parse_former(self):
        parse = layout.parse_name
        self.assertEqual(parse("[6526257] acme : Analysis - rapport - suivi"),
                         {"item": "6526257", "project": "acme", "phase": "analysis", "subject": "rapport - suivi"})
        self.assertEqual(parse("[dash] site : review pull/12 - energy"),
                         {"item": "dash", "project": "site", "phase": "review pull/12", "subject": "energy"})
        self.assertEqual(parse("[dash] site : energy"), {"item": "dash", "project": "site", "phase": "", "subject": "energy"})
        self.assertEqual(parse("[12] work/site : x")["project"], "work/site")

    def test_format_round_trip(self):
        fmt = layout.format_name
        self.assertEqual(fmt("work/acme", "report", "12", "Analysis"), "acme/12 : analysis - report")
        self.assertEqual(fmt("acme", "report", "12"), "acme/12 : report")
        self.assertEqual(fmt("acme", "a - b"), "acme : a - b")
        self.assertEqual(fmt("work/acme", "review pull/3 - x"), "acme : review pull/3 - x")
        for args in (("acme", "a - b", "12", "review pull/3"), ("acme", "a - b", "x-y", "analysis"), ("acme", "a - b")):
            parsed = layout.parse_name(fmt(*args))
            self.assertEqual((parsed["project"], parsed["subject"], parsed["item"], parsed["phase"]),
                             args + ("",) * (4 - len(args)))


class TestLayout(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = self.dir = os.path.realpath(self.tmp.name)
        self.conf = write(f"{d}/conf/layout.conf", f"""# comment
items notes
archive closed
project work {d}/work/clients/*
project work/common {d}/work/common
project home {d}/home/*
attach home/site {d}/home/code/site
exclude {d}/home/code
item work [0-9]+
item work/common .+
""")
        for folder in ("work/clients/acme", "work/common", "home/site", "home/code/site", "home/.hidden"):
            os.makedirs(f"{d}/{folder}")
        write(f"{d}/home/file.md")
        self.lay = layout.load(self.conf)

    def tearDown(self):
        self.tmp.cleanup()

    def key(self, rel):
        info = self.lay.key_of(f"{self.dir}/{rel}")
        return info and (info["task"] or info["project"], info["archived"])

    def test_defaults_and_missing_conf(self):
        empty = layout.load(f"{self.dir}/none.conf")
        self.assertFalse(empty)
        self.assertEqual((empty.items, empty.archive), ("tasks", "archive"))
        self.assertIsNone(empty.key_of(self.dir))

    def test_projects(self):
        self.assertEqual([f"{p.area}/{p.name}" for p in self.lay.projects()], ["work/common", "work/acme", "home/site"])
        self.assertEqual(self.lay.project("acme").folder, f"{self.dir}/work/clients/acme")
        self.assertEqual(self.lay.project("work/acme/12").name, "acme")
        self.assertIsNone(self.lay.project("home/acme"))  # wrong space
        for name in ("code", ".hidden", "file.md", "nope", ""):
            self.assertIsNone(self.lay.project(name), name)

    def test_key_of(self):
        self.assertEqual(self.key("work/clients/acme"), ("work/acme", False))
        self.assertEqual(self.key("work/clients/acme/src/x.py"), ("work/acme", False))
        self.assertEqual(self.key("work/clients/acme/notes/12-report.md"), ("work/acme/12", False))
        self.assertEqual(self.key("work/clients/acme/notes/cat/12-report.md"), ("work/acme/12", False))
        self.assertEqual(self.key("work/clients/acme/notes/closed/12-report.md"), ("work/acme/12", True))
        self.assertEqual(self.key("work/clients/acme/notes/closed/cat/12.md"), ("work/acme/12", True))
        # not an item: regex, extension, README, too deep, items folder itself -> the project
        for rel in ("notes/report.md", "notes/12-x.txt", "notes/README.md", "notes/a/b/12.md", "notes"):
            self.assertEqual(self.key(f"work/clients/acme/{rel}"), ("work/acme", False), rel)
        self.assertEqual(self.key("work/common/notes/cl-plugins.md"), ("work/common/cl-plugins", False))
        self.assertEqual(self.key("home/site/notes/dash-board.md"), ("home/site/dash-board", False))
        # attached folder: the project, never an item
        self.assertEqual(self.key("home/code/site/notes/x.md"), ("home/site", False))
        # outside: excluded, hidden, a file of a `<dir>/*` folder, unknown
        for rel in ("home/code", "home/code/other", "home/.hidden", "home/file.md", "home", "elsewhere"):
            self.assertIsNone(self.lay.key_of(f"{self.dir}/{rel}"), rel)
        info = self.lay.key_of(f"{self.dir}/work/clients/acme/notes/closed/12-report.md")
        self.assertEqual(info, {"area": "work", "project": "work/acme", "task": "work/acme/12", "item": "12",
                                "file": f"{self.dir}/work/clients/acme/notes/closed/12-report.md", "archived": True})

    def test_folders_of_keys(self):
        acme = f"{self.dir}/work/clients/acme"
        self.assertEqual(self.lay.project_folder("work/acme/12"), acme)
        self.assertEqual(self.lay.project_folder("work/new"), f"{self.dir}/work/clients/new")  # not created yet
        self.assertIsNone(self.lay.project_folder("other/new"))
        self.assertEqual(self.lay.archive_folder("work/acme"), f"{acme}/notes/closed")
        self.assertIsNone(self.lay.item_file("work/acme/12"))
        closed = write(f"{acme}/notes/closed/12-old.md")
        self.assertEqual(self.lay.item_file("work/acme/12"), closed)
        opened = write(f"{acme}/notes/cat/12-report.md")
        self.assertEqual(self.lay.item_file("work/acme/12"), opened)  # open first
        write(f"{acme}/notes/120.md")
        self.assertEqual(self.lay.item_files("work/acme"), [f"{acme}/notes/120.md", opened])
        self.assertIsNone(self.lay.item_file("work/acme"))

    def test_cli(self):
        os.environ["SESSION_LABELS_CONFIG"] = f"{self.dir}/conf"
        self.addCleanup(os.environ.pop, "SESSION_LABELS_CONFIG")
        path = write(f"{self.dir}/work/clients/acme/notes/12-report.md")
        out = io.StringIO()
        self.assertEqual(sc.main(["key-of", path], out=out), 0)
        self.assertEqual(out.getvalue(), "work/acme/12\n")
        out = io.StringIO()
        self.assertEqual(sc.main(["key-of", f"{self.dir}/home/site", "--json"], out=out), 0)
        self.assertEqual(json.loads(out.getvalue()), {"area": "home", "project": "home/site", "task": "", "item": "",
                                                      "file": "", "archived": False})
        out = io.StringIO()
        self.assertEqual(sc.main(["key-of", f"{self.dir}/elsewhere", "--json"], out=out), 1)
        self.assertEqual(out.getvalue(), "")
        with self.assertRaises(ValueError):
            sc.main(["key-of"], out=out)


if __name__ == "__main__":
    unittest.main()
