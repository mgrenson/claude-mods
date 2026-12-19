#!/usr/bin/env python3
"""Layout of session-labels: areas, projects, tasks, their folders on disk and the session names.

Importable by other tools (`sys.path.insert(0, <plugin root>)`, `import layout`); standard library only.

Vocabulary (labels): project = `project` (`<area>/<project>`; the area has no label), task = `task`
(`<area>/<project>/<task>`; `item` in the code = the last segment), the file of a task = `file`.

Conf: layout.conf of the session-labels config dir (config_dir(); example layout.conf.example), one directive per
line, words split on spaces, `#` comment lines, `~` allowed in folders:
  items <folder>             folder of the task files in a project folder (default `tasks`)
  archive <folder>           sub-folder of the items folder holding the closed items (default `archive`)
  project <area> <dir>/*     every folder of <dir> is a project of <area> (named like the folder)
  project <area>/<name> <dir>   <dir> is the project <name> of <area>
  attach <area>/<name> <dir>    extra folder of a project (a cwd there -> the project; no items)
  exclude <dir>              not a project (e.g. a folder of code under a `<dir>/*`)
  item <area>[/<name>] <regex>  item of a file name = the regex matched at its start, followed by `-<slug>` or
                             nothing (default `.+`: the whole name); a project line wins over an area line
Project names are unique across areas (a former session name gives the name only, its area is deduced).
The most specific folder wins (attach / project / exclude inside a `<dir>/*`); hidden folders are never projects.

Item files, under <project folder>/<items>/ (closed: the same under <items>/<archive>/), N = <item>[-<slug>]:
  N/N.md                 folder of a task: its other files (notes, resources/...) are not items
  N.md                   flat
  <category>/N.md        a category = a sub-folder that is not the folder of a task (no <category>.md in it); not
  <category>/N/N.md      part of the key
README.md and CLAUDE.md are never items; hidden folders are skipped.

Session names (parse_name / format_name), starting with the full key (as task-status, side-panel, collect-usage):
  <area>/<project>/<task> : <phase> - <subject>   with a task (= the task-status key); the first ` - ` ends the
                                                  phase (the subject may hold others, the phase cannot); no ` - `:
                                                  subject only, no phase
  <area>/<project> : <subject>                    without a task (= the project label): all the rest is the subject
                                                  (no phase), e.g. `odoo/acme : review pull/312 - export`
No space around `/`; a segment holds no space, `/`, `:`, `[` or `]`; 2 segments = area/project, 3 = area/project/task,
anything else is not a session name. The phase is free text (the task-status phase key, lowercase), e.g. `analysis`,
`review pull/123`. Former names `[<task>] <project> : ...` (<project> = name or `<area>/<name>`) are still read, with
the same rules (area '': resolved through the layout, project names being unique); format_name writes the current form
only.
"""
import os
import re
import sys
from collections import namedtuple

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import plugin_data  # noqa: E402

CONF = "layout.conf"
SKIP = {"CLAUDE.md", "README.md"}
SEGMENT = r"[^\s/:\[\]]+"
NAME_RE = re.compile(rf"^\s*(?P<area>{SEGMENT})/(?P<project>{SEGMENT})(?:/(?P<item>{SEGMENT}))?\s*:\s*(?P<rest>.*?)\s*$")
OLD_NAME_RE = re.compile(r"^\s*\[(?P<item>[^\]\s]+)\]\s*(?P<project>[^\s:\[\]]+)\s*:\s*(?P<rest>.*?)\s*$")
_warned = []

Project = namedtuple("Project", "area name folder")  # key: f"{area}/{name}"


def config_dir():
    """Return the config dir: $SESSION_LABELS_CONFIG, else `<plugin data dir>/config` (the former
    $XDG_CONFIG_HOME/session-labels is moved there on first use). When it cannot be used: one warning on stderr and
    os.devnull (= no config file)."""
    folder = os.environ.get("SESSION_LABELS_CONFIG")
    if folder:
        return folder
    legacy = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "session-labels")
    try:
        return plugin_data.settings_dir("session-labels", legacy)
    except OSError as exc:
        if not _warned:
            _warned.append(True)
            print(f"session-labels: cannot use the config dir, no config file read: {exc.strerror or exc}",
                  file=sys.stderr)
        return os.devnull


def parse_name(title):
    """Return {area, project, item, phase, subject} of a session name (missing parts ''), or None. project = the
    project name; area '' for a former name (whose project may then be `<area>/<name>`: Layout.project() takes both)."""
    m = NAME_RE.match(title or "") or OLD_NAME_RE.match(title or "")
    if not m or not m.group("rest"):
        return None
    item, rest, phase = m.group("item") or "", m.group("rest"), ""
    if item:
        head, sep, tail = rest.partition(" - ")
        if sep and head.strip() and tail.strip():
            phase, rest = head.strip().lower(), tail.strip()
    area = m.groupdict().get("area") or ""
    return {"area": area, "project": m.group("project"), "item": item, "phase": phase, "subject": rest}


def name_ref(name):
    """Return the project reference of a parse_name result for Layout.project(): `<area>/<project>`, or the project
    as written for a former name."""
    return f"{name['area']}/{name['project']}" if name["area"] else name["project"]


def format_name(project, subject, item="", phase=""):
    """Return the session name: `<area>/<project>/<item> : <phase> - <subject>` (phase left out when empty), or
    `<area>/<project> : <subject>` without an item. project: the key `<area>/<project>`; a bare name gets its area
    from the layout (load()), kept bare when unknown."""
    if "/" not in project:
        found = load().project(project)
        project = f"{found.area}/{found.name}" if found else project
    if not item:
        return f"{project} : {subject}"
    return f"{project}/{item} : " + (f"{phase.lower()} - {subject}" if phase else subject)


def _folder(text):
    return os.path.realpath(os.path.expanduser(text))


def _under(path, folder):
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


class Layout:
    """The layout read from a conf (load()). Paths are compared after realpath."""

    def __init__(self, lines=()):
        self.items, self.archive = "tasks", "archive"
        self.wild, self.fixed, self.attached, self.excluded, self.item_re = [], [], [], [], {}
        for words in lines:
            kind, args = words[0], words[1:]
            if kind in ("items", "archive") and len(args) == 1:
                setattr(self, kind, args[0].strip("/"))
            elif kind == "project" and len(args) == 2 and args[1].endswith("/*") and "/" not in args[0]:
                self.wild.append((args[0], _folder(args[1][:-2])))
            elif kind in ("project", "attach") and len(args) == 2 and args[0].count("/") == 1:
                area, name = args[0].split("/")
                (self.fixed if kind == "project" else self.attached).append(Project(area, name, _folder(args[1])))
            elif kind == "exclude" and len(args) == 1:
                self.excluded.append(_folder(args[0]))
            elif kind == "item" and len(args) == 2:
                self.item_re[args[0]] = re.compile(rf"({args[1]})(?:-.*)?")

    def __bool__(self):
        return bool(self.wild or self.fixed)

    # --- projects ---------------------------------------------------------------------------------------------

    def _wild_ok(self, parent, name):
        folder = os.path.join(parent, name)
        return (not name.startswith(".") and os.path.isdir(folder) and folder not in self.excluded
                and all(p.folder != folder for p in self.fixed + self.attached))

    def projects(self):
        """Return every project [Project], fixed ones first, then the folders of the `<dir>/*` lines (sorted)."""
        found = list(self.fixed)
        for area, parent in self.wild:
            try:
                names = sorted(os.listdir(parent))
            except OSError:
                continue
            found += [Project(area, n, os.path.join(parent, n)) for n in names if self._wild_ok(parent, n)]
        return found

    def project(self, ref):
        """Return the Project of a name (`bozar`) or key (`odoo/bozar`, `odoo/bozar/<item>`), or None."""
        parts = (ref or "").strip("/").split("/")
        area, name = (parts[0], parts[1]) if len(parts) >= 2 else ("", parts[0])
        if not name:
            return None
        for p in self.fixed:
            if p.name == name and area in ("", p.area):
                return p
        for wild_area, parent in self.wild:
            if area in ("", wild_area) and self._wild_ok(parent, name):
                return Project(wild_area, name, os.path.join(parent, name))
        return None

    def project_folder(self, key):
        """Return the folder of the project of a key (project or task key), or None."""
        p = self.project(key)
        if p:
            return p.folder
        parts = (key or "").strip("/").split("/")
        if len(parts) >= 2:  # not created yet: under the first `<dir>/*` of the area
            parent = next((d for a, d in self.wild if a == parts[0]), None)
            if parent and not parts[1].startswith("."):
                return os.path.join(parent, parts[1])
        return None

    def items_folder(self, key):
        folder = self.project_folder(key)
        return os.path.join(folder, self.items) if folder else None

    def archive_folder(self, key):
        """Return the folder of the closed items of the project of a key, or None."""
        folder = self.items_folder(key)
        return os.path.join(folder, self.archive) if folder else None

    # --- items ------------------------------------------------------------------------------------------------

    def item_of(self, key, filename):
        """Return the item of an item file name (`6526257-x.md` -> `6526257`) in the project of a key, or None."""
        stem, ext = os.path.splitext(os.path.basename(filename))
        if ext != ".md" or filename in SKIP or not stem:
            return None
        parts = (key or "").strip("/").split("/")
        rx = self.item_re.get("/".join(parts[:2])) or self.item_re.get(parts[0]) or re.compile(r"(.+)")
        m = rx.fullmatch(stem)
        return m.group(1) if m else None

    @staticmethod
    def _task_dir(folder):
        """True when a folder is the folder of a task (holds `<its name>.md`)."""
        return os.path.isfile(os.path.join(folder, os.path.basename(folder) + ".md"))

    def _item_at(self, key, base, rel):
        """Return the item of a file given by its parts `rel` under `base` (items or archive folder), or None."""
        if not rel or any(part.startswith(".") for part in rel[:-1]):
            return None
        if len(rel) == 1:
            return self.item_of(key, rel[0])
        if os.path.splitext(rel[-1])[0] == rel[-2]:  # N/N.md, alone or in a category
            if len(rel) == 2 or (len(rel) == 3 and not self._task_dir(os.path.join(base, rel[0]))):
                return self.item_of(key, rel[-1])
            return None
        if len(rel) == 2 and not self._task_dir(os.path.join(base, rel[0])):  # <category>/N.md
            return self.item_of(key, rel[1])
        return None

    def _items(self, key, archived=False):
        """Return [(file, item)] of the project of a key: items folder, then its sub-folders (sorted); with archived,
        the closed ones after them."""
        top = self.items_folder(key)
        if not top:
            return []

        def listing(folder):
            try:
                return sorted(os.listdir(folder))
            except OSError:
                return []

        found = []
        for base in [top] + ([os.path.join(top, self.archive)] if archived else []):
            names = listing(base)
            rels = [[n] for n in names if os.path.isfile(os.path.join(base, n))]
            for d in names:
                folder = os.path.join(base, d)
                if d.startswith(".") or (base == top and d == self.archive) or not os.path.isdir(folder):
                    continue
                if self._task_dir(folder):
                    rels.append([d, d + ".md"])
                    continue
                for n in listing(folder):
                    sub = os.path.join(folder, n)
                    if os.path.isfile(sub):
                        rels.append([d, n])
                    elif os.path.isdir(sub) and self._task_dir(sub):
                        rels.append([d, n, n + ".md"])
            for rel in rels:
                item = self._item_at(key, base, rel)
                if item:
                    found.append((os.path.join(base, *rel), item))
        return found

    def item_files(self, key, archived=False):
        """Return the item files of the project of a key (see _items)."""
        return [f for f, _ in self._items(key, archived)]

    def item_file(self, key):
        """Return the file of a task key (`<area>/<project>/<item>`): open ones first, then the archive; or None."""
        p, item = self.project(key), (key or "").strip("/").split("/")[2:]
        if not p or len(item) != 1:
            return None
        return next((f for f, i in self._items(key, archived=True) if i == item[0]), None)

    # --- paths ------------------------------------------------------------------------------------------------

    def locate(self, path):
        """Return (Project, attached) of the folder holding a path (most specific folder wins), or (None, False)."""
        path = _folder(path) if path else ""
        if not path:
            return None, False
        best = (0, None, False)
        for p in self.fixed:
            if _under(path, p.folder) and len(p.folder) > best[0]:
                best = (len(p.folder), p, False)
        for p in self.attached:
            if _under(path, p.folder) and len(p.folder) > best[0]:
                best = (len(p.folder), self.project(f"{p.area}/{p.name}") or p, True)
        for folder in self.excluded:
            if _under(path, folder) and len(folder) > best[0]:
                best = (len(folder), None, False)
        for area, parent in self.wild:
            if path.startswith(parent + os.sep):
                name = path[len(parent) + 1:].split(os.sep)[0]
                folder = os.path.join(parent, name)
                if len(folder) > best[0] and self._wild_ok(parent, name):
                    best = (len(folder), Project(area, name, folder), False)
        return best[1], best[2]

    def key_of(self, path):
        """Return {area, project, task, item, file, archived} of a path (an item file -> its task key, else the
        project key, task ''), or None outside the layout."""
        p, attached = self.locate(path)
        if not p:
            return None
        info = {"area": p.area, "project": f"{p.area}/{p.name}", "task": "", "item": "", "file": "",
                "archived": False}
        real = _folder(path)
        top = os.path.join(p.folder, self.items)
        if attached or not real.startswith(top + os.sep) or os.path.isdir(real):
            return info
        rel = real[len(top) + 1:].split(os.sep)
        archived = rel[0] == self.archive and len(rel) > 1
        base = os.path.join(top, self.archive) if archived else top
        rel = rel[1:] if archived else rel
        if rel[0] == self.archive:
            return info
        item = self._item_at(info["project"], base, rel)
        if item:
            info.update(task=f"{info['project']}/{item}", item=item, file=real, archived=archived)
        return info


def read_conf(path):
    """Return the directive lines [[word...]] of a conf file ([] when missing)."""
    try:
        with open(path, encoding="utf-8") as f:
            return [line.split() for line in f if line.strip() and not line.lstrip().startswith("#")]
    except OSError:
        return []


def load(path=None):
    """Return the Layout of layout.conf (path: default config_dir()/layout.conf); empty (falsy) without the file."""
    return Layout(read_conf(path or os.path.join(config_dir(), CONF)))
