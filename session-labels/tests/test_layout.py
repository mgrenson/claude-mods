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


def name(area, project, item="", phase="", subject=""):
    return {"area": area, "project": project, "item": item, "phase": phase, "subject": subject}


class TestNames(unittest.TestCase):
    def test_parse_task(self):
        parse = layout.parse_name
        self.assertEqual(parse("odoo/bozar/6733846 : implementation - rapport suivi des so"),
                         name("odoo", "bozar", "6733846", "implementation", "rapport suivi des so"))
        self.assertEqual(parse("odoo/shared/cl-plugins : implementation - cl et les plugins"),
                         name("odoo", "shared", "cl-plugins", "implementation", "cl et les plugins"))
        self.assertEqual(parse("tools/claude-mods/task-status-transitions : brainstorming - x"),
                         name("tools", "claude-mods", "task-status-transitions", "brainstorming", "x"))
        self.assertEqual(parse("perso/home-assistant/dashboard : implementation - vue énergie"),
                         name("perso", "home-assistant", "dashboard", "implementation", "vue énergie"))
        self.assertEqual(parse("odoo/acme/6526257 : Analysis - rapport - suivi"),  # subject holding ` - `
                         name("odoo", "acme", "6526257", "analysis", "rapport - suivi"))
        self.assertEqual(parse("perso/home-assistant/dashboard : review pull/12 - vue énergie"),
                         name("perso", "home-assistant", "dashboard", "review pull/12", "vue énergie"))
        # no ` - `: subject only
        self.assertEqual(parse("perso/site/dash : energy"), name("perso", "site", "dash", "", "energy"))

    def test_parse_project(self):
        parse = layout.parse_name
        # without a task: never a phase (review without a task included)
        self.assertEqual(parse("perso/home-assistant : panne zigbee"), name("perso", "home-assistant", subject="panne zigbee"))
        self.assertEqual(parse("odoo/bozar : review pull/312 - export sepa"),
                         name("odoo", "bozar", subject="review pull/312 - export sepa"))
        self.assertEqual(parse("perso/site : analysis - energy"), name("perso", "site", subject="analysis - energy"))

    def test_parse_bad(self):
        for bad in ("", "no colon", "site : x", "a/b/c/d : x", "two words/x : y", "odoo/bozar :", "odoo / bozar : x",
                    "odoo/ bozar : x", "odoo /bozar : x", "odoo/bozar /1 : x", "odoo//1 : x", "/bozar : x",
                    "odoo/bozar/ : x", "odoo/ : x", "[a b] site : x", "odoo/bozar/x y : z", "odoo/[b] : x"):
            self.assertIsNone(layout.parse_name(bad), bad)

    def test_parse_former(self):
        parse = layout.parse_name
        self.assertEqual(parse("[6526257] acme : Analysis - rapport - suivi"),
                         name("", "acme", "6526257", "analysis", "rapport - suivi"))
        self.assertEqual(parse("[dash] site : review pull/12 - energy"), name("", "site", "dash", "review pull/12", "energy"))
        self.assertEqual(parse("[dash] site : energy"), name("", "site", "dash", "", "energy"))
        self.assertEqual(parse("[12] work/site : x"), name("", "work/site", "12", "", "x"))
        self.assertEqual(layout.name_ref(parse("[12] work/site : x")), "work/site")
        self.assertEqual(layout.name_ref(parse("[12] site : x")), "site")
        self.assertEqual(layout.name_ref(parse("work/site/12 : x")), "work/site")

    def test_format_round_trip(self):
        fmt = layout.format_name
        self.assertEqual(fmt("work/acme", "report", "12", "Analysis"), "work/acme/12 : analysis - report")
        self.assertEqual(fmt("work/acme", "report", "12"), "work/acme/12 : report")
        self.assertEqual(fmt("work/acme", "a - b"), "work/acme : a - b")
        self.assertEqual(fmt("work/acme", "review pull/3 - x"), "work/acme : review pull/3 - x")
        for args in (("work/acme", "a - b", "12", "review pull/3"), ("home/site", "a - b", "x-y", "analysis"),
                     ("work/acme", "a - b")):
            parsed = layout.parse_name(fmt(*args))
            self.assertEqual((layout.name_ref(parsed), parsed["subject"], parsed["item"], parsed["phase"]),
                             args + ("",) * (4 - len(args)))

    def test_format_bare_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = os.path.realpath(tmp)
            os.makedirs(f"{d}/work/acme")
            write(f"{d}/conf/layout.conf", f"project work {d}/work/*\nproject home/site {d}/site\n")
            old = os.environ.get("SESSION_LABELS_CONFIG")
            os.environ["SESSION_LABELS_CONFIG"] = f"{d}/conf"
            try:
                self.assertEqual(layout.format_name("acme", "report", "12", "analysis"), "work/acme/12 : analysis - report")
                self.assertEqual(layout.format_name("site", "x"), "home/site : x")
                self.assertEqual(layout.format_name("unknown", "x", "1"), "unknown/1 : x")  # unknown: kept bare
            finally:
                if old is None:
                    os.environ.pop("SESSION_LABELS_CONFIG")
                else:
                    os.environ["SESSION_LABELS_CONFIG"] = old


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

    def test_task_folders(self):
        acme, common = f"{self.dir}/work/clients/acme/notes", f"{self.dir}/work/common/notes"
        main = write(f"{acme}/12-report/12-report.md")
        for rel in ("plan.md", "12-plan.md", "resources/q.sql", "resources/12.md", "sub/sub.md"):
            write(f"{acme}/12-report/{rel}")
        closed = write(f"{acme}/closed/13/13.md")
        write(f"{acme}/closed/13/notes.md")
        cat = write(f"{common}/infra/box.md")  # a category: no infra/infra.md
        boxed = write(f"{common}/infra/nas/nas.md")  # a task folder in a category
        write(f"{common}/infra/nas/plan.md")
        tool = write(f"{common}/wrapper/wrapper.md")
        write(f"{common}/wrapper/plan.md")
        self.assertEqual(self.key("work/clients/acme/notes/12-report/12-report.md"), ("work/acme/12", False))
        self.assertEqual(self.key("work/clients/acme/notes/closed/13/13.md"), ("work/acme/13", True))
        for rel in ("12-report/plan.md", "12-report/12-plan.md", "12-report/resources/12.md", "12-report/sub/sub.md",
                    "closed/13/notes.md", "12-report"):
            self.assertEqual(self.key(f"work/clients/acme/notes/{rel}"), ("work/acme", False), rel)
        self.assertEqual(self.key("work/common/notes/infra/box.md"), ("work/common/box", False))
        self.assertEqual(self.key("work/common/notes/infra/nas/nas.md"), ("work/common/nas", False))
        self.assertEqual(self.key("work/common/notes/wrapper/wrapper.md"), ("work/common/wrapper", False))
        for rel in ("infra/nas/plan.md", "wrapper/plan.md"):
            self.assertEqual(self.key(f"work/common/notes/{rel}"), ("work/common", False), rel)
        self.assertEqual(self.lay.item_files("work/acme", archived=True), [main, closed])
        self.assertEqual(self.lay.item_files("work/common"), [cat, boxed, tool])
        self.assertEqual(self.lay.item_file("work/acme/13"), closed)
        self.assertEqual(self.lay.item_file("work/common/nas"), boxed)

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
