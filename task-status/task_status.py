#!/usr/bin/env python3
"""task-status: state of the tasks (phases, waiting, next, fields of the profile), in a base rather than in a header.

Base: task-status.db in the state dir ($TASK_STATUS_DIR, else the Claude Code plugin data dir, where the former
~/.local/state/task-status is moved on first use).
Tables:
  tasks   (key, profile, title, file, created, closed): register; key = stable id of the task, fixed at its creation
          (odoo/acme/4321, projects/my-plan, home/garden/shed, session/<id>); file unique when set
  phases  (task, phase, state): current state, every phase of the profile (todo, active, done, ko, skipped)
  fields  (task, name, value): waiting, next, due, flow, pr, branch, project... (fields of the profile)
  events  (task, ts, session, name, value, origin): every change; name phase:<key>, pass:<key> (the phase turns
          active again: value = first KO phase, else the phase left, else reopen) or a field; origin: claude (CLI),
          me (/task), github, task-status (hooks); migrated in the events of older versions
  bindings (session, task, ts): task given to a session (`use`, `new`), task '' = none (`use none`); ts = start
          of the binding ('' = from the start of the session); filled once from the labels task (origin task-status or
          manual) of session-labels when meta bindings.seeded is missing
  meta    key -> value (schema version, path of the session-labels base, profiles.dirs, bindings.seeded,
          cli.session-labels = {path, at}: its CLI, found by `claude plugin list --json`, $SESSION_LABELS_CLI first)

Settings ($TASK_STATUS_CONFIG, else <plugin data dir>/config;
the former ~/.config/task-status is moved there on first use; `task-status config-dir` prints it):
  profiles/<name>.yaml  phases of a profile; else the folders given by other plugins (`profiles --source`, API
                        $.taskStatus.profiles of the module), else the ones of the plugin
  keys.conf             `profile <key glob> <profile>`: profile of a new task; `file <pattern> <key template> [closed]
                        [track]`: key of a task file outside the session-labels layout, or of any file when
                        session-labels is missing / fails (pattern: ~ allowed, {id} = digits, {name} = part of one path
                        segment, {path} = one or more segments; first matching line wins);
                        `done_next <profile> <text>`, `skill <profile> <skill> <phase>`: added to a profile, whoever
                        gives it (commands and skills of the user: a published profile names none)
Key of a task file: `session-labels key-of` (layout.conf of session-labels): a work item file -> key = its task,
closed when archived, tracked when open; another path of the layout -> no task.
Task of a session: its binding (table bindings), else its label `task` (session-labels) if registered, else the task
of its label `file`; none else (an unknown key never creates a task).

Labels of a session: task-status never writes the base of session-labels. It is a resolver of session-labels
(`task-status resolve`, registered by the module at session start, source task-status): {session, labels...} on stdin
-> {labels: {task, file, phase, pass}, since?}: the task of the session, its file, its current phase (first active
one, else the last one reached, else the first one) and pass; bound to none -> all ''. since = start of the binding.
After a change of these answers (new, use, set / github of a phase, file, rename) it asks `session-labels resolve`;
a task renamed or a file moved: `session-labels relabel`; `use` / `new` against a manual label of another value:
`session-labels set|unset --origin manual` (the choice of the person wins over an old manual label).

CLI (session: --session <id>, else $CLAUDE_CODE_SESSION_ID; task: --task <key or unique part of one>, else the task of
the session):
  task-status new [<key>] [--profile P] [--title T] [--file F]   registers a task, gives it to the session
  task-status set <phase>=<state>... [<field>=<value>...] [--origin O]   one call per milestone, one transaction;
                                        the flow adds (origin task-status, given values win): a phase active / done
                                        -> todo / active phases of earlier steps done; a phase done, none active ->
                                        todo / ko phases of the first unfinished step from its own on active (github writes too)
  task-status show [--json]              --json: with the profile (profile_def); {} when the session has no task
  task-status pane [--json]              what a pane shows of the task (phases, badges, next...); {} without task
  task-status list [<prefix>] [--open] [--json | --full]   --full: JSON {tasks: [states], profiles: {name: profile}}
  task-status use <key|file|none>       task of the session (binding; from the start of the session when it never
                                        had a label task / file, else from now)
  task-status file <path>               file of the task (attach, or follow a move: labels file of the sessions too)
  task-status close [--undo]
  task-status rename <old> <new>        state, events, bindings and labels task of the sessions
  task-status export <dir>              TSV (tasks, phases, fields, events, bindings) in <dir>
  task-status import <dir> [--apply]    without --apply: shows what it would add
  task-status github --json '<pr>'      state of the PR of the task ({ref, number, url, state, reviewDecision}, as
                                        github-link publishes it) -> phases of the profile `github` mapping (origin github)
                                        and field pr; applied once per change of the PR (a later manual state stays)
                                        a phase before the mapped pr phase active again while that PR is merged /
                                        closed (or release done): set empties the field pr (origin task-status,
                                        event pr-dropped); that PR, while not open, is ignored afterwards
  task-status profiles [--source S --dir D]   folders of profiles given by other plugins ({source: dir} in meta,
                                        replaced per source, removed with an empty dir); prints the folders and names
  task-status config-dir                prints the settings dir (profiles/, keys.conf)
  task-status link [--dir D] [--force]  writes the shim D/task-status (D: $TASK_STATUS_LINK_DIR, else ~/.local/bin; a
                                        sh script that finds the installed plugin at each call); replaces a symlink or
                                        a shim, any other file only with --force; prints the path
  task-status resolve                   resolver of session-labels: JSON {session, labels...} on stdin -> answer
  task-status hook                      hook SessionStart (JSON on stdin): summary of the task as context;
                                        PostToolUse (Write): task file attached / tracked; PostToolUse (Skill) and
                                        UserPromptExpansion (/skill typed): phase of the `skills` of the profile active
"""
import datetime
import fnmatch
import io
import json
import os
import re
import sqlite3
import urllib.parse
import subprocess
import sys
import tempfile
import time
import unicodedata

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
import plugin_data  # noqa: E402

DB = "task-status.db"
VERSION = 1
STATES = ("todo", "active", "done", "ko", "skipped")
STATE_ALIASES = {"ok": "done", "done": "done", "ko": "ko", "skip": "skipped", "skipped": "skipped",
                 "active": "active", "start": "active", "todo": "todo", "reset": "todo"}
ICONS = {"done": "✓", "active": "◆", "todo": "○", "ko": "✗", "skipped": "–"}
COMMON_FIELDS = ("waiting", "next", "due", "project", "repo")
NO_WAIT = {"claude", "both", ""}  # actors the task does not wait for
PR_RE = re.compile(r"^([\w.-]+/[\w.-]+)#(\d+)$")  # field pr: <org>/<repo>#<n>
REPO_RE = re.compile(r"^[\w.-]+/[\w.-]+$")  # field repo: <org>/<repo> (GitHub)
SCHEMA = [
    "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT) WITHOUT ROWID",
    "CREATE TABLE IF NOT EXISTS tasks (key TEXT PRIMARY KEY, profile TEXT NOT NULL, title TEXT NOT NULL DEFAULT '', "
    "file TEXT NOT NULL DEFAULT '', created TEXT NOT NULL, closed TEXT NOT NULL DEFAULT '') WITHOUT ROWID",
    "CREATE UNIQUE INDEX IF NOT EXISTS tasks_file ON tasks (file) WHERE file != ''",
    "CREATE TABLE IF NOT EXISTS phases (task TEXT NOT NULL, phase TEXT NOT NULL, state TEXT NOT NULL, "
    "PRIMARY KEY (task, phase)) WITHOUT ROWID",
    "CREATE TABLE IF NOT EXISTS fields (task TEXT NOT NULL, name TEXT NOT NULL, value TEXT NOT NULL, "
    "PRIMARY KEY (task, name)) WITHOUT ROWID",
    "CREATE TABLE IF NOT EXISTS events (task TEXT NOT NULL, ts TEXT NOT NULL, session TEXT NOT NULL DEFAULT '', "
    "name TEXT NOT NULL, value TEXT NOT NULL, origin TEXT NOT NULL DEFAULT '')",
    "CREATE INDEX IF NOT EXISTS events_task ON events (task, ts)",
    "CREATE TABLE IF NOT EXISTS bindings (session TEXT PRIMARY KEY, task TEXT NOT NULL, ts TEXT NOT NULL) WITHOUT ROWID",
]
SEEDED = "bindings.seeded"  # meta: bindings filled from the labels of session-labels (once)
TABLES = {"tasks": ("key", "profile", "title", "file", "created", "closed"),
          "phases": ("task", "phase", "state"),
          "fields": ("task", "name", "value"),
          "events": ("task", "ts", "session", "name", "value", "origin"),
          "bindings": ("session", "task", "ts")}


# --- base ------------------------------------------------------------------------------------------------------

class StateDirError(OSError):
    """The state dir cannot be created or written."""


def legacy_dir():
    """Return the former state dir (before the plugin data dir)."""
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(base, "task-status")


def state_dir():
    """Return the state dir (created): $TASK_STATUS_DIR, else the Claude Code plugin data dir, where the former
    dir is moved on first use. StateDirError when it is not writable."""
    folder = os.environ.get("TASK_STATUS_DIR")
    try:
        if folder:
            os.makedirs(folder, exist_ok=True)
        else:
            folder = plugin_data.ensure("task-status", legacy_dir())
    except OSError as exc:
        raise StateDirError(f"cannot use the state dir {folder or legacy_dir()}: {exc.strerror or exc}") from exc
    if not os.access(folder, os.W_OK):
        raise StateDirError(f"state dir {folder} is not writable")
    return folder


def connect(path=None):
    """Return a connection to the base (created at VERSION if needed); transactions are opened explicitly.
    RuntimeError for a base of an older schema: migrate it first with an older version of the plugin."""
    path = path or os.path.join(state_dir(), DB)
    conn = sqlite3.connect(path, timeout=30, isolation_level=None)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute(SCHEMA[0])
        version = get_meta(conn, "version")
        if version and int(version) < VERSION:
            raise RuntimeError(f"{path}: schema {version}, this version of task-status reads schema {VERSION} only; "
                               "migrate the base first with an older version of the plugin (one that still holds the "
                               "migrations)")
        for statement in SCHEMA[1:]:  # IF NOT EXISTS on an existing base: no write lock taken
            conn.execute(statement)
        if not version:  # written once, at creation: a read command never opens a write transaction
            with transaction(conn):
                conn.execute("INSERT OR IGNORE INTO meta VALUES ('version', ?)", (str(VERSION),))
    except BaseException:
        conn.close()
        raise
    return conn


class transaction:
    """`with transaction(conn):` -> BEGIN IMMEDIATE (one writer at a time), COMMIT, or ROLLBACK on error."""

    def __init__(self, conn, rollback=False):
        self.conn, self.rollback = conn, rollback

    def __enter__(self):
        self.conn.execute("BEGIN IMMEDIATE")
        return self.conn

    def __exit__(self, kind, *_):
        self.conn.execute("ROLLBACK" if kind or self.rollback else "COMMIT")


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def get_meta(conn, key):
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else ""


# --- settings: profiles, keys.conf -----------------------------------------------------------------------------

_warned = []


def config_dir():
    """Return the settings dir: $TASK_STATUS_CONFIG, else `<plugin data dir>/config` (the former
    $XDG_CONFIG_HOME/task-status is moved there on first use). When it cannot be used: one warning on stderr and a
    path under which no file exists (= no settings). Nothing writes into it."""
    folder = os.environ.get("TASK_STATUS_CONFIG")
    if folder:
        return folder
    legacy = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "task-status")
    try:
        return plugin_data.settings_dir("task-status", legacy)
    except OSError as exc:
        if not _warned:
            _warned.append(True)
            print(f"task-status: cannot use the config dir, no profiles or keys.conf read: {exc.strerror or exc}",
                  file=sys.stderr)
        return os.devnull


def read(path, size=-1, newline=None):
    """Return the content of a file, or ''. newline: as open() (None: universal newlines)."""
    try:
        with open(path, encoding="utf-8", newline=newline) as f:
            return f.read(size)
    except (OSError, UnicodeDecodeError):
        return ""


KEY_RE = re.compile(r"^[\w.-]+:(\s|$)")


def _scalar(value):
    """Return a YAML scalar as a string, or a list for an inline [a, b]."""
    value = value.strip()
    if value.startswith("[") and value.endswith("]"):
        items, depth, item = [], 0, ""
        for char in value[1:-1] + ",":  # split on the commas outside nested [...]
            depth += {"[": 1, "]": -1}.get(char, 0)
            if char == "," and not depth:
                items.append(item)
                item = ""
            else:
                item += char
        return [_scalar(item) for item in items if item.strip()]
    if len(value) > 1 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]
    return value


def _block(lines, i, indent):
    """Parse the block of lines starting at i with this indent; return (value, next index)."""
    if lines[i][1].startswith("- ") or lines[i][1] == "-":
        items = []
        while i < len(lines) and lines[i][0] == indent and lines[i][1].startswith("-"):
            rest = lines[i][1][1:].strip()
            if KEY_RE.match(rest):  # "- key: value": a mapping whose first key is on the dash line
                lines[i] = (indent + 2, rest)
                value, i = _block(lines, i, indent + 2)
            else:
                value, i = _scalar(rest), i + 1
            items.append(value)
        return items, i
    mapping = {}
    while i < len(lines) and lines[i][0] == indent and not lines[i][1].startswith("- "):
        key, _, value = lines[i][1].partition(":")
        key, value, i = key.strip(), value.strip(), i + 1
        child = i < len(lines) and (lines[i][0] > indent or (lines[i][0] == indent and lines[i][1].startswith("- ")))
        if child and not value and (KEY_RE.match(lines[i][1]) or lines[i][1].startswith("-")):
            mapping[key], i = _block(lines, i, lines[i][0])
            continue
        parts = [value]
        while i < len(lines) and lines[i][0] > indent:  # over-indented lines continue the value
            parts.append(lines[i][1])
            i += 1
        mapping[key] = _scalar(" ".join(p for p in parts if p))
    return mapping, i


def parse_yaml(text):
    """Parse the YAML subset of the profiles: nested mappings, lists, inline lists, scalars."""
    lines = [(len(line) - len(line.lstrip()), line.strip()) for line in text.splitlines()
             if line.strip() and not line.lstrip().startswith("#")]
    return _block(lines, 0, lines[0][0])[0] if lines else {}


_GIVEN = None  # {source: folder} of meta profiles.dirs, read once per process


def given_dirs():
    """Return {source: folder} of the profile folders given by other plugins (meta profiles.dirs)."""
    global _GIVEN
    if _GIVEN is None:
        try:
            conn = connect()
            try:
                _GIVEN = json.loads(get_meta(conn, "profiles.dirs") or "{}")
            finally:
                conn.close()
        except (OSError, sqlite3.Error, ValueError):
            _GIVEN = {}
    return _GIVEN


def profile_dirs():
    """Return the folders of profiles, first one wins: user, given by other plugins (existing ones), plugin."""
    given = [folder for _source, folder in sorted(given_dirs().items()) if os.path.isdir(folder)]
    return [os.path.join(config_dir(), "profiles"), *given, os.path.join(HERE, "profiles")]


def give_dirs(conn, source, folder):
    """Set (or remove, empty folder) the profile folder given by a plugin; return {source: folder}."""
    global _GIVEN
    with transaction(conn):
        given = json.loads(get_meta(conn, "profiles.dirs") or "{}")
        if folder:
            given[source] = os.path.realpath(os.path.expanduser(folder))
        else:
            given.pop(source, None)
        conn.execute("INSERT OR REPLACE INTO meta VALUES ('profiles.dirs', ?)", (json.dumps(given, sort_keys=True),))
    _GIVEN = given
    return given


def profile_names():
    names = set()
    for folder in profile_dirs():
        if os.path.isdir(folder):
            names |= {n[:-5] for n in os.listdir(folder) if n.endswith(".yaml")}
    return sorted(names)


_STANDINS = {}  # {profile name: stand-in} for the tasks whose profile is not found (task_profile)
_WARNED = set()  # profile names already reported on stderr by this process


def find_profile(name):
    """Return the profile `name` from the first folder of profile_dirs() that has it, or None."""
    for folder in profile_dirs():
        path = os.path.join(folder, f"{name}.yaml")
        if os.path.isfile(path):
            profile = parse_yaml(read(path))
            profile["name"] = name
            profile["phases"] = [p for p in profile.get("phases") or [] if isinstance(p, dict) and p.get("key")]
            text, skills = profile_conf(name)
            if text:
                profile["done_next"] = text
            if skills:
                profile["skills"] = {**(profile.get("skills") or {}), **skills}
            return profile
    return None


def missing_profile(name):
    """Return the message of a profile not found, printed on stderr once per process (never a silent fallback)."""
    text = f"profile {name} not found (plugin giving it not installed? see `task-status profiles`)"
    if name not in _WARNED:
        _WARNED.add(name)
        print(f"task-status: warning: {text}", file=sys.stderr)
    return text


def load_profile(name):
    """Return a profile as a dict: the first one of profile_dirs(); not found -> the stand-in of a task of that
    profile (task_profile), else default, with a warning on stderr."""
    profile = find_profile(name or "default")
    if profile:
        return profile
    if name in _STANDINS:
        return _STANDINS[name]
    missing_profile(name)
    return find_profile("default") or {"name": "default", "phases": []}


def task_profile(conn, task):
    """Return the profile of a registered task. Not found (plugin giving it uninstalled): a stand-in that keeps its
    name and the phases stored for the task (no phase lost or added), with `missing` = the message shown."""
    profile = find_profile(task["profile"] or "default")
    if profile:
        return profile
    keys = [r[0] for r in conn.execute("SELECT phase FROM phases WHERE task = ? ORDER BY phase", (task["key"],))]
    profile = {"name": task["profile"], "phases": [{"key": k} for k in keys], "missing": missing_profile(task["profile"])}
    _STANDINS.setdefault(task["profile"], profile)
    return profile


def profile_fields(profile):
    """Return the field names a task of this profile accepts."""
    return list(dict.fromkeys(list(COMMON_FIELDS) + list(profile.get("fields") or [])))


def resolve_phase(profile, name):
    """Return the phase key matching a name, a label or a unique prefix of them ('local', 'impl'...), or None."""
    name = re.sub(r"[\s_]+", "-", (name or "").strip().lower())
    keys = [p["key"] for p in profile["phases"]]
    labels = {re.sub(r"\s+", "-", p.get("label", p["key"]).lower()): p["key"] for p in profile["phases"]}
    if name in keys or name in labels:
        return labels.get(name, name)
    found = {key for key in keys if key.startswith(name)} | {k for lb, k in labels.items() if lb.startswith(name)}
    return found.pop() if name and len(found) == 1 else None


def flow_steps(profile, flow):
    """Return the steps of a flow of the profile: [[phase key]], a group of parallel phases (nested list in `flows`)
    being one step; phases of the profile only, the ones left out of the flow too. An empty flow -> the first flow of
    the profile; no `flows` or an unknown flow -> the order of `phases`."""
    keys = [p["key"] for p in profile["phases"]]
    flows = profile.get("flows") or {}
    steps = [step if isinstance(step, list) else [step] for step in (flows.get(flow or next(iter(flows), "")) or keys)]
    return [s for s in ([k for k in step if k in keys] for step in steps) if s]


def order_of(profile, flow):
    """Return the phase keys in the order of a flow of the profile (`flow_steps`), then the ones the flow leaves
    out."""
    order = [k for step in flow_steps(profile, flow) for k in step]
    return order + [p["key"] for p in profile["phases"] if p["key"] not in order]


def cascade(steps, before, phases):
    """Return {phase: state} the flow adds to a set of phase states (`phases`; its values win over these):
    - a phase set active or done: the todo / active phases of the earlier steps -> done (never its siblings of a group)
    - a phase set done and no phase active afterwards: the todo / ko phases of the first step not finished (done /
      skipped only) from its own step on (its siblings, else the next steps) -> active (a ko phase is redone);
      nothing when the task is finished."""
    index = {k: i for i, step in enumerate(steps) for k in step}
    after, auto = {**before, **phases}, {}
    reached = [index[k] for k, v in phases.items() if v in ("active", "done") and k in index]
    for step in steps[:max(reached, default=0)]:
        auto.update({k: "done" for k in step if k not in phases and after.get(k) in ("todo", "active")})
    after.update(auto)
    ended = [index[k] for k, v in phases.items() if v == "done" and k in index]
    if ended and "active" not in after.values():
        step = next((s for s in steps[max(ended):] if any(after.get(k) not in ("done", "skipped") for k in s)), [])
        auto.update({k: "active" for k in step if k not in phases and after.get(k) in ("todo", "ko")})
    return auto


def keys_conf(path=None):
    """Return ([(regex, template, closed, pattern, track)], [(glob, profile)]) of keys.conf."""
    files, profiles = [], []
    for line in read(path or os.path.join(config_dir(), "keys.conf")).splitlines():
        parts = line.split()
        if not parts or parts[0].startswith("#"):
            continue
        if parts[0] == "file" and len(parts) >= 3:
            files.append((pattern_regex(parts[1]), parts[2], "closed" in parts[3:], parts[1], "track" in parts[3:]))
        elif parts[0] == "profile" and len(parts) == 3:
            profiles.append((parts[1], parts[2]))
    return files, profiles


def profile_conf(name):
    """Return (done_next, {skill: phase}) the `done_next` and `skill` lines of keys.conf add to a profile."""
    text, skills = "", {}
    for line in read(os.path.join(config_dir(), "keys.conf")).splitlines():
        parts = line.split(None, 2)
        if len(parts) < 3 or parts[1] != name:
            continue
        if parts[0] == "done_next":
            text = parts[2].strip()
        elif parts[0] == "skill" and len(parts[2].split()) == 2:
            skill, phase = parts[2].split()
            skills[skill] = phase
    return text, skills


def pattern_regex(pattern):
    """Return the regex of a keys.conf path pattern ({path}: one or more segments, {id}: digits, other names: part of
    one segment); a name repeated must match the same text."""
    out, pos, seen = "", 0, set()
    pattern = os.path.expanduser(pattern)
    for m in re.finditer(r"\{(\w+)\}", pattern):
        name = m.group(1)
        out += re.escape(pattern[pos:m.start()])
        if name in seen:
            out += f"(?P={name})"
        else:
            out += {"path": r"(?P<path>.+?)", "id": r"(?P<id>\d+)"}.get(name, rf"(?P<{name}>[^/]+?)")
        seen.add(name)
        pos = m.end()
    return re.compile(out + re.escape(pattern[pos:]) + "$")


_KEY_OF = {}  # {real path: answer of `session-labels key-of` (dict), None outside the layout} of this process


def layout_key(path, conn=None):
    """Return the answer of `session-labels key-of <path> --json` ({area, project, task, item, file, archived}),
    {} outside the layout (exit 1), None when session-labels is missing or fails (one warning on stderr per process).
    Kept per path for the process."""
    real = os.path.realpath(os.path.expanduser(path))
    if real in _KEY_OF:
        return _KEY_OF[real]
    own = conn is None and os.environ.get("SESSION_LABELS_CLI") is None
    db = connect() if own else conn
    try:
        cli = peer_cli(db, "session-labels", "session-labels", "SESSION_LABELS_CLI")
    finally:
        if own:
            db.close()
    timeout = CLI_TIMEOUT if _DEADLINE is None else min(CLI_TIMEOUT, _DEADLINE - time.monotonic())
    error = "not found (plugin session-labels)" if not cli else "hook time budget spent" if timeout < 0.5 else ""
    if not error:
        try:
            out = subprocess.run([cli, "key-of", real, "--json"], capture_output=True, text=True, timeout=timeout)
            if out.returncode == 1 and not out.stdout.strip():
                answer = {}
            elif out.returncode:
                error = out.stderr.strip() or f"exit {out.returncode}"
            else:
                answer = json.loads(out.stdout)
                if not isinstance(answer, dict):
                    raise ValueError("not an object")
        except subprocess.TimeoutExpired:
            error = "timeout"
        except (OSError, ValueError) as exc:
            error = str(exc)
    if error:
        if "key-of" not in _WARNED:
            _WARNED.add("key-of")
            print(f"task-status: warning: session-labels key-of: {error}; keys of the task files from the file lines "
                  "of keys.conf", file=sys.stderr)
        return None
    _KEY_OF[real] = answer
    return answer


def file_rule(path, conf=None, conn=None):
    """Return (key, closed, track) of a task file, or (None, False, False): the work item of the session-labels
    layout (`key-of`: key = task, closed = archived, track = open item); a path outside the layout (or session-labels
    missing / failing) -> the first `file` line of keys.conf it matches."""
    info = layout_key(path, conn)
    if info:
        if not info.get("task"):
            return None, False, False
        return info["task"], bool(info.get("archived")), not info.get("archived")
    files, _profiles = conf or keys_conf()
    real = os.path.realpath(os.path.expanduser(path))
    for regex, template, closed, _pattern, track in files:
        m = regex.match(real) or regex.match(os.path.abspath(os.path.expanduser(path)))
        if m:
            return template.format(**m.groupdict()).strip("/"), closed, track
    return None, False, False


def file_key(path, conf=None, conn=None):
    """Return (key, closed) of a task file (file_rule), or (None, False)."""
    return file_rule(path, conf, conn)[:2]


def key_profile(key, conf=None):
    """Return the profile of a new task from keys.conf (first matching glob), else default."""
    _files, profiles = conf or keys_conf()
    return next((name for glob, name in profiles if fnmatch.fnmatch(key, glob)), "default")


def slug(text):
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return "-".join(w for w in re.split(r"[^a-z0-9]+", text) if w)


# --- session-labels (read by its base, asked by its CLI, never written) --------------------------------------

PLUGINS_FILE = "~/.claude/plugins/installed_plugins.json"  # touched by every install / update of a plugin
FAILURE_TTL = 600  # seconds a failed lookup of a peer plugin is trusted


def peer_cli(conn, plugin, binary, env):
    """Return the command of the CLI `bin/<binary>` of a peer plugin, or ''.
    $<env>, when set (even to ''), is authoritative ('' = peer absent, no lookup). Else the answer kept in meta
    cli.<plugin> ({path, at}) while the path is an executable file and the list of installed plugins is not newer
    than at (a failure: for FAILURE_TTL seconds); else `claude plugin list --json` (first enabled entry of that
    name; readFromFolder, else installPath), kept in meta."""
    if env in os.environ:
        return os.environ[env]
    key = f"cli.{plugin}"
    try:
        kept = json.loads(get_meta(conn, key) or "{}")
        path, at = kept["path"], float(kept["at"])
    except (ValueError, KeyError, TypeError):
        path, at = None, 0.0
    if path is not None:
        if not path:
            if time.time() - at < FAILURE_TTL:
                return ""
        else:
            try:
                changed = os.stat(os.path.expanduser(PLUGINS_FILE)).st_mtime > at
            except OSError:
                changed = False  # file absent: no check
            if os.access(path, os.X_OK) and os.path.isfile(path) and not changed:
                return path
    path = ""
    try:
        out = subprocess.run(["claude", "plugin", "list", "--json"], capture_output=True, text=True, timeout=10)
        entries = json.loads(out.stdout) if out.returncode == 0 else []
        for entry in entries:
            if entry["id"].split("@")[0] == plugin and entry.get("enabled"):
                found = os.path.join(entry.get("readFromFolder") or entry["installPath"], "bin", binary)
                path = found if os.path.isfile(found) else ""
                break
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError):
        path = ""
    try:  # like context_db: one autocommit write; a locked or read-only base only loses the cache
        conn.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, json.dumps({"path": path, "at": time.time()})))
    except sqlite3.Error:
        pass
    return path


CLI_TIMEOUT = 30  # seconds for one call of the session-labels CLI
HOOK_BUDGET = 15  # seconds for all the session-labels calls of one hook run (hooks.json timeout: 30, above it)
_DEADLINE = None  # time.monotonic() after which a hook run makes no more session-labels call (None: no limit)


def context(conn, *args, stdin=None):
    """Run the session-labels CLI; return its output (OSError when missing, failing or out of the hook budget)."""
    cli = peer_cli(conn, "session-labels", "session-labels", "SESSION_LABELS_CLI")
    if not cli:
        raise OSError("session-labels not found (plugin session-labels)")
    timeout = CLI_TIMEOUT if _DEADLINE is None else min(CLI_TIMEOUT, _DEADLINE - time.monotonic())
    if timeout < 0.5:
        raise OSError(f"session-labels {args[0]}: hook time budget spent")
    try:
        out = subprocess.run([cli, *args], input=stdin, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise OSError(f"session-labels {args[0]}: timeout") from exc
    if out.returncode:
        raise OSError(out.stderr.strip() or f"session-labels {args[0]}: exit {out.returncode}")
    return out.stdout


def context_db(conn, ask=True):
    """Return the path of the session-labels base: the one kept in meta while it exists and the list of installed
    plugins is not newer than meta context.db.at (a reinstall can move the data folder), else asked to its CLI
    (`session-labels db`, which creates it; not when ask is false: the kept path while it exists), or ''."""
    kept = get_meta(conn, "context.db")
    if kept and not os.path.isfile(kept):
        kept = ""
    if kept and not ask:
        return kept
    if kept:
        try:
            changed = os.stat(os.path.expanduser(PLUGINS_FILE)).st_mtime > float(get_meta(conn, "context.db.at") or 0)
        except (OSError, ValueError):
            changed = False  # file absent: no check
        if not changed:
            return kept
    if not ask:
        return ""
    try:
        path = context(conn, "db").strip()
    except OSError:
        return kept
    conn.execute("INSERT OR REPLACE INTO meta VALUES ('context.db', ?)", (path,))
    conn.execute("INSERT OR REPLACE INTO meta VALUES ('context.db.at', ?)", (str(time.time()),))
    return path

def session_labels(conn, session, ts=None, starts=False, origins=False):
    """Return the labels {key: value} of a session valid now (or at ts), ended ones left out; {} without base.
    starts: {key: (value, ts_from)} instead; origins: {key: (value, origin)}."""
    path = context_db(conn) if session else ""
    if not path:
        return {}
    ctx = sqlite3.connect(f"file:{urllib.parse.quote(path)}?mode=ro", uri=True, timeout=30)
    try:
        # view labels_v1: contract of session-labels (a base without it -> sqlite3.Error -> {})
        at = ts or now()
        rows = ctx.execute("SELECT key, value, ts_from, origin FROM labels_v1 WHERE session = ? AND ts_from <= ? "
                           "AND (ts_to IS NULL OR ? < ts_to)", (session, at, at)).fetchall()
    except sqlite3.Error:
        return {}
    finally:
        ctx.close()
    return {key: (value, origin) if origins else (value, start) if starts else value
            for key, value, start, origin in rows if value}


def bind_start(conn, session):
    """Return the start of a task given by hand to a session: '' (its start) when it never had a label task or file,
    else None (now)."""
    path = context_db(conn) if session else ""
    if not path:
        return None
    ctx = sqlite3.connect(f"file:{urllib.parse.quote(path)}?mode=ro", uri=True, timeout=30)
    try:
        seen = ctx.execute("SELECT 1 FROM labels_v1 WHERE session = ? AND key IN ('task', 'file') LIMIT 1",
                           (session,)).fetchone()
    except sqlite3.Error:
        return None
    finally:
        ctx.close()
    return None if seen else ""


def ask_labels(conn, *args):
    """Send a request to the session-labels CLI (resolve, relabel, set / unset by hand); return its output, or None
    when it failed (missing, error, hook budget spent): the labels stay as they are until its next resolve."""
    try:
        return context(conn, *args)
    except OSError:
        return None


def relabel(conn, key, old, new):
    """Ask session-labels to replace a value of a label in every session (task renamed, file moved); return the
    number of labels changed (0 when it failed)."""
    if not old or old == new:
        return 0
    out = ask_labels(conn, "relabel", key, old, new)
    try:
        return int((out or "0").strip() or 0)
    except ValueError:
        return 0


# --- bindings (task given to a session: own data, the answers of the resolver) ---------------------------------

def seed_bindings(conn, ask=True):
    """Fill the bindings once from the labels of session-labels (read-only, view labels_v1): current label task of
    every session of origin task-status or manual (a manual one ended -> bound to none), from its start. Skipped, and
    tried again later, while the base or its view is missing; done once meta bindings.seeded is set."""
    if get_meta(conn, SEEDED):
        return
    path = context_db(conn, ask)
    if not path:
        return
    ctx = sqlite3.connect(f"file:{urllib.parse.quote(path)}?mode=ro", uri=True, timeout=30)
    try:
        rows = ctx.execute("SELECT session, value, ts_from FROM labels_v1 WHERE key = 'task' AND ts_to IS NULL AND "
                           "(origin = 'manual' OR origin = 'task-status' AND value != '')").fetchall()
    except sqlite3.Error:
        return
    finally:
        ctx.close()
    with transaction(conn):
        if not get_meta(conn, SEEDED):  # another process may have done it meanwhile
            conn.executemany("INSERT OR IGNORE INTO bindings VALUES (?, ?, ?)", rows)
            conn.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (SEEDED, now()))


def inherit_binding(conn, session, ask=True):
    """/clear gives a new session id with the same title: copy to a session without binding the binding (even to
    none) of the most recent other session of the same current title, if it has one (view sessions_v1, read only; same
    rule as the inherit of session-labels), from its start (ts ''). Return the row (task, ts) or None; no title, no
    base, sqlite error -> None."""
    path = context_db(conn, ask)
    if not path:
        return None
    try:
        ctx = sqlite3.connect(f"file:{urllib.parse.quote(path)}?mode=ro", uri=True, timeout=30)
        try:
            row = ctx.execute("SELECT title FROM sessions_v1 WHERE session = ?", (session,)).fetchone()
            if not row or not row[0]:
                return None
            others = [r[0] for r in ctx.execute("SELECT session FROM sessions_v1 WHERE title = ? AND session != ? "
                                                "ORDER BY last_seen DESC LIMIT 1", (row[0], session))]
        finally:
            ctx.close()
    except sqlite3.Error:
        return None
    for other in others:
        found = conn.execute("SELECT task FROM bindings WHERE session = ?", (other,)).fetchone()
        if found:
            with transaction(conn):
                conn.execute("INSERT OR IGNORE INTO bindings VALUES (?, ?, '')", (session, found[0]))
            return found[0], ""
    return None


def binding(conn, session, ask=True):
    """Return (task, ts) bound to a session (task '' = bound to none), or None. A session without binding inherits
    the one of the previous session of the same title (/clear), once (inherit_binding)."""
    if not session:
        return None
    seed_bindings(conn, ask)
    row = conn.execute("SELECT task, ts FROM bindings WHERE session = ?", (session,)).fetchone()
    return tuple(row) if row else inherit_binding(conn, session, ask)


def bind(conn, session, task, ts):
    """Give a session a task ('' = none) from ts ('' = its start)."""
    seed_bindings(conn)
    with transaction(conn):
        conn.execute("INSERT OR REPLACE INTO bindings VALUES (?, ?, ?)", (session, task, ts))


# --- tasks -----------------------------------------------------------------------------------------------------

def get_task(conn, key):
    row = conn.execute("SELECT key, profile, title, file, created, closed FROM tasks WHERE key = ?",
                       (key,)).fetchone()
    return dict(zip(TABLES["tasks"], row)) if row else None


def task_of_file(conn, path):
    if not path:
        return None
    row = conn.execute("SELECT key FROM tasks WHERE file IN (?, ?)",
                       (os.path.realpath(path), os.path.abspath(path))).fetchone()
    return row[0] if row else None


def find_task(conn, ref):
    """Return the key of a task from its key, a file, or a unique part of a key (ValueError if none or several)."""
    if get_task(conn, ref):
        return ref
    if os.path.isfile(os.path.expanduser(ref)):
        key = task_of_file(conn, os.path.expanduser(ref))
        if key:
            return key
    found = [r[0] for r in conn.execute("SELECT key FROM tasks WHERE instr(key, ?) ORDER BY key", (ref,))]
    if len(found) == 1:
        return found[0]
    raise ValueError(f"unknown task {ref}" if not found else f"ambiguous task {ref}: {', '.join(found[:5])}")


def choose_task(conn, session, labels, ask=True):
    """Return (task, since) of a session from its labels {key: value}: its binding (task '' = bound to none, since =
    start of the binding), else its label task if registered, else the task of its label file (since None); task None
    when none of them gives one."""
    bound = binding(conn, session, ask)
    if bound is not None and (not bound[0] or get_task(conn, bound[0])):
        return bound
    if labels.get("task") and get_task(conn, labels["task"]):
        return labels["task"], None
    return task_of_file(conn, labels.get("file", "")), None


def session_task(conn, session):
    """Return the task key of a session (choose_task on its labels valid now), or None."""
    if not session:
        return None
    return choose_task(conn, session, session_labels(conn, session))[0] or None


def state(conn, key):
    """Return the full state of a task: register row, phases (ordered by its flow), fields."""
    task = get_task(conn, key)
    profile = task_profile(conn, task)
    fields = dict(conn.execute("SELECT name, value FROM fields WHERE task = ?", (key,)).fetchall())
    phases = dict(conn.execute("SELECT phase, state FROM phases WHERE task = ?", (key,)).fetchall())
    order = order_of(profile, fields.get("flow", ""))
    phases = {k: phases.get(k, "todo") for k in order}
    passes, reprises = {}, {}
    for name, value in conn.execute("SELECT name, value FROM events WHERE task = ? AND name LIKE 'pass:%' "
                                    "ORDER BY ts, rowid", (key,)):
        passes[name[5:]] = passes.get(name[5:], 1) + 1
        reprises.setdefault(name[5:], []).append(value)
    labels = {p["key"]: p.get("label", p["key"]) for p in profile["phases"]}
    return {**task, "phases": phases, "labels": labels, "fields": fields, "passes": passes, "reprises": reprises,
            **({"warning": profile["missing"]} if profile.get("missing") else {})}


def current_phase(st):
    """Return (phase, pass) the calls of a session on a task go to: first active phase in order, else the last one
    reached (done / ko), else the first one ('_none' without phases)."""
    order = list(st["phases"])
    active = next((k for k in order if st["phases"][k] == "active"), None)
    reached = [k for k in order if st["phases"][k] in ("done", "ko")]
    phase = active or (reached[-1] if reached else order[0] if order else "_none")
    return phase, st["passes"].get(phase, 1)


def resolver_answer(conn, payload):
    """Answer of the resolver for session-labels: payload {session, cwd, title, transcript, labels} (labels: the ones
    the session holds, without the ones this resolver gave) -> {labels: {task, file, phase, pass, project}, since?}.

    Bound session: its task, the file of the task (when it has one), its current phase and pass, since = start of the
    binding (none when ''); bound to none -> all ''. Not bound, task found by its labels: phase and pass, plus task /
    file only when the labels do not already hold that value / a file (session-labels asks once more with the labels
    the answers give, without the ones of this resolver: an answer never rests on a label it gives itself). `project`:
    field `project` of the task, whenever a task is known and has one (never blanked, not even bound to none). No task ->
    {labels: {}}. Reads the base only (seeds the bindings once): no CLI call."""
    if not isinstance(payload, dict):
        raise ValueError("resolve: a JSON object on stdin")
    labels = {k: v for k, v in (payload.get("labels") or {}).items() if v}
    task, since = choose_task(conn, payload.get("session") or "", labels, ask=False)
    extra = {"since": since} if since else {}
    if task == "":
        return {"labels": dict.fromkeys(("task", "file", "phase", "pass"), ""), **extra}
    if not task:
        return {"labels": {}}
    st = state(conn, task)
    phase, passage = current_phase(st)
    answer = {"phase": phase, "pass": str(passage)}
    if since is not None or labels.get("task") != task:
        answer["task"] = task
    if st["file"] and (since is not None or not labels.get("file")):
        answer["file"] = st["file"]
    if st["fields"].get("project"):
        answer["project"] = st["fields"]["project"]
    return {"labels": answer, **extra}


def refresh_labels(conn, session, key=None):
    """Ask session-labels to run its resolvers for a session (one request) after a change of what task-status
    answers for it; key given: only when the session works on that task."""
    if session and (key is None or session_task(conn, session) == key):
        ask_labels(conn, "resolve", "--session", session)


def give_by_hand(conn, session, task, path, start):
    """`use` / `new` typed by the person: when a manual label of the session (an old /task use or /ctx) holds another
    task or file, the choice goes to session-labels as manual input (a manual label is never replaced by a
    resolver); else the binding alone gives it, through the resolver. task '' = none; start '' = from the start."""
    held = {k: v for k, (v, origin) in session_labels(conn, session, origins=True).items() if origin == "manual"}
    wanted = {"task": task, "file": path if task else ""}
    differ = {k: v for k, v in wanted.items() if k in held and held[k] != v}
    if not differ:
        return
    given = {k: v for k, v in wanted.items() if v and (k in differ or "task" in differ)}
    if given:
        ask_labels(conn, "set", *(f"{k}={v}" for k, v in given.items()), "--session", session,
                   "--from", "start" if start == "" else "now", "--origin", "manual")
    gone = [k for k, v in differ.items() if not v]
    if gone:
        ask_labels(conn, "unset", *gone, "--session", session, "--origin", "manual")


def add_event(conn, key, ts, session, name, value, origin):
    conn.execute("INSERT INTO events VALUES (?, ?, ?, ?, ?, ?)", (key, ts, session, name, value, origin))


def create(conn, key, profile, title="", path="", session="", origin="claude", ts=None):
    """Register a task (all phases todo); ValueError if the key or the file is already taken."""
    ts = ts or now()
    if get_task(conn, key):
        raise ValueError(f"task {key} exists")
    path = os.path.realpath(path) if path else ""
    if path and task_of_file(conn, path):
        raise ValueError(f"{path} is already the file of task {task_of_file(conn, path)}")
    prof = load_profile(profile)
    conn.execute("INSERT INTO tasks VALUES (?, ?, ?, ?, ?, '')", (key, prof["name"], title, path, ts))
    conn.executemany("INSERT INTO phases VALUES (?, ?, 'todo')", [(key, p["key"]) for p in prof["phases"]])
    add_event(conn, key, ts, session, "created", prof["name"], origin)


def reprise(order, before, after, phase):
    """Return why a phase turns active again: first KO phase, else the phase left active, else 'reopen'."""
    kos = [k for k in order if after.get(k) == "ko" and k != phase]
    left = [k for k in order if before.get(k) == "active" and after.get(k) != "active" and k != phase]
    return (kos or left or ["reopen"])[0]


def parse_pairs(profile, pairs):
    """Split name=value pairs into ({phase: state}, {field: value}); ValueError on an unknown name or state."""
    phases, fields, allowed = {}, {}, profile_fields(profile)
    for pair in pairs:
        name, sep, value = pair.partition("=")
        name, value = name.strip(), value.strip()
        if not sep or not name:
            raise ValueError(f"expected name=value: {pair}")
        phase = resolve_phase(profile, name)
        if phase and value.lower() in STATE_ALIASES:
            phases[phase] = STATE_ALIASES[value.lower()]
        elif name == "title":
            fields["title"] = value
        elif name == "repo" and value and not REPO_RE.match(value):
            raise ValueError(f"expected repo=<org>/<repo>: {value}")
        elif name in allowed:
            fields[name] = value
        elif phase:
            raise ValueError(f"unknown state {value} for phase {phase} ({', '.join(STATES)})")
        else:
            names = [p["key"] for p in profile["phases"]] + allowed + ["title"]
            raise ValueError(f"unknown phase or field {name} (profile {profile['name']}: {', '.join(names)})")
    return phases, fields


def stale_pr(conn, key, profile, order, current, phases):
    """True when a phase before the `pr` phase of the github mapping turns active again while the field pr holds a
    PR no longer open (last github state MERGED / CLOSED, or release phase done): a new PR will come, from the branch."""
    mapping = profile.get("github") or {}
    before, ref = current["phases"], current["fields"].get("pr")
    if mapping.get("pr") not in order or not ref:
        return False
    early = order[:order.index(mapping["pr"])]
    if not any(v == "active" and before.get(k) != "active" and k in early for k, v in phases.items()):
        return False
    if mapping.get("release") and before.get(mapping["release"]) == "done":
        return True
    last = conn.execute("SELECT value FROM events WHERE task = ? AND name = 'github' ORDER BY ts DESC, rowid DESC "
                        "LIMIT 1", (key,)).fetchone()
    try:
        pr = json.loads(last[0]) if last else {}
    except ValueError:
        return False
    return pr.get("ref") == ref and pr.get("state") in ("MERGED", "CLOSED")


def apply_set(conn, key, phases, fields, session="", origin="claude", ts=None):
    """Write phase states and fields of a task with their events; return the names that changed. The phases the
    flow changes with them (`cascade`) are written with origin task-status; a set that finishes the task without
    `next`: next = `done_next` of the profile."""
    ts, current = ts or now(), state(conn, key)
    profile = task_profile(conn, current)
    flow = fields.get("flow", current["fields"].get("flow", ""))
    before = dict(current["phases"])
    auto = cascade(flow_steps(profile, flow), before, phases)
    after = {**before, **phases, **auto}
    order = order_of(profile, flow)
    if "next" not in fields and finished(after) and not finished(before) and done_next(profile, key):
        fields = {**fields, "next": done_next(profile, key)}
    changed = []
    seen = {r[0][6:] for r in conn.execute("SELECT name FROM events WHERE task = ? AND name LIKE 'phase:%' AND "
                                           "value IN ('active', 'done', 'ko')", (key,))}
    writes = [(k, v, origin) for k, v in phases.items()] + [(k, v, "task-status") for k, v in auto.items()]
    for phase, value, by in writes:
        if before.get(phase) == value:
            continue
        conn.execute("INSERT OR REPLACE INTO phases VALUES (?, ?, ?)", (key, phase, value))
        add_event(conn, key, ts, session, f"phase:{phase}", value, by)
        if value == "active" and (phase in seen or before.get(phase) in ("done", "ko")):
            add_event(conn, key, ts, session, f"pass:{phase}", reprise(order, before, after, phase), by)
        changed.append(phase)
    if origin != "github" and "pr" not in fields and stale_pr(conn, key, profile, order, current,
                                                              {**phases, **auto}):
        add_event(conn, key, ts, session, "pr-dropped", current["fields"]["pr"], "task-status")
        conn.execute("DELETE FROM fields WHERE task = ? AND name = 'pr'", (key,))
        add_event(conn, key, ts, session, "pr", "", "task-status")
        changed.append("pr")
    for name, value in fields.items():
        if name == "title":
            if value != current["title"]:
                conn.execute("UPDATE tasks SET title = ? WHERE key = ?", (value, key))
                add_event(conn, key, ts, session, "title", value, origin)
                changed.append(name)
            continue
        if current["fields"].get(name, "") == value:
            continue
        if value:
            conn.execute("INSERT OR REPLACE INTO fields VALUES (?, ?, ?)", (key, name, value))
        else:
            conn.execute("DELETE FROM fields WHERE task = ? AND name = ?", (key, name))
        add_event(conn, key, ts, session, name, value, origin)
        changed.append(name)
    return changed


def rename(conn, old, new):
    """Rename a task everywhere in the base (the labels of session-labels: relabel, by the caller)."""
    if get_task(conn, new):
        raise ValueError(f"task {new} exists")
    for table, column in (("tasks", "key"), ("phases", "task"), ("fields", "task"), ("events", "task"),
                          ("bindings", "task")):
        conn.execute(f"UPDATE {table} SET {column} = ? WHERE {column} = ?", (new, old))


def set_file(conn, key, path, session="", origin="claude"):
    """Give a task its file (attach, or follow a move); return the previous one. ValueError if another task has it."""
    path = os.path.realpath(path)
    other = task_of_file(conn, path)
    if other and other != key:
        raise ValueError(f"{path} is already the file of task {other}")
    old = get_task(conn, key)["file"]
    if old != path:
        conn.execute("UPDATE tasks SET file = ? WHERE key = ?", (path, key))
        add_event(conn, key, now(), session, "file", path, origin)
    return old


# --- display ---------------------------------------------------------------------------------------------------

def progress(st):
    done = sum(s in ("done", "skipped") for s in st["phases"].values())
    current = [f"{ICONS[s]} {st['labels'].get(k, k)}" for k, s in st["phases"].items() if s in ("active", "ko")]
    text = ", ".join(current) or ("✓ Done" if done == len(st["phases"]) else "○ Not started")
    return f"{done}/{len(st['phases'])}", text


def show_text(st):
    head = f"{st['key']}  [{st['profile']}]" + ("  (closed)" if st["closed"] else "")
    lines = [head + (f"  {st['title']}" if st["title"] else "")]
    if st["file"]:
        lines.append(f"  file: {st['file']}")
    cells = []
    for key, value in st["phases"].items():
        count = st["passes"].get(key)
        cells.append(f"{ICONS.get(value, '?')} {st['labels'].get(key, key)}" + (f" x{count}" if count else ""))
    lines.append("  " + "  ".join(cells))
    lines += [f"  {name}: {value}" for name, value in sorted(st["fields"].items())]
    if st.get("warning"):
        lines.append(f"  warning: {st['warning']}")
    return "\n".join(lines)


def phase_reminder(profile, st):
    """Return the line (after a newline) that `set` of the agent adds after a `next` given without a phase: the active
    phases with their `done`, to advance when `next` goes beyond them ('' when the task is finished)."""
    if finished(st["phases"]):
        return ""
    done = {p["key"]: p.get("done") for p in profile["phases"]}
    keys = [k for k, v in st["phases"].items() if v == "active"]
    if not keys:
        return "\nNo active phase: set the current phase active (task-status set <phase>=active)"
    active = ", ".join(st["labels"].get(k, k) + (f" (done: {done[k]})" if done.get(k) else "") for k in keys)
    return (f"\nActive phase: {active}. If next goes beyond it: task-status set "
            f"{keys[0] if len(keys) == 1 else '<phase>'}=done")


def summary(st):
    """One-paragraph summary of a task for the context of a session."""
    done, state_text = progress(st)
    parts = [f"Task (task-status): {st['key']}" + (f" - {st['title']}" if st["title"] else ""),
             f"profile {st['profile']}, phases {done}: {state_text}"]
    if st["fields"].get("waiting"):
        parts.append(f"waiting: {st['fields']['waiting']}")
    if st["fields"].get("next"):
        parts.append(f"next: {st['fields']['next']}")
    if st["file"]:
        parts.append(f"file: {st['file']}")
    if st.get("warning"):
        parts.append(f"warning: {st['warning']}")
    parts.append("update at each milestone with `task-status set ...` (skill task-status)")
    return "; ".join(parts)


def waiting_label(profile, who, due=""):
    """Return the badge of an actor the task waits for, or '' (Claude, alone or with me)."""
    if who in NO_WAIT:
        return ""
    if who == "me":
        return "Your turn"
    if who == "time":
        return f"Waiting until {due}" if due else "Waiting"
    return f"Waiting {(profile.get('actors') or {}).get(who, who)}"


def phase_waits(profile, phases, fields):
    """Return {phase key: who the active phase waits for}; an explicit `waiting` goes to the first active phase."""
    due = fields.get("due", "")
    active = [k for k in phases if phases[k] == "active"]
    if fields.get("waiting"):
        label = waiting_label(profile, fields["waiting"], due)
        return {active[0]: label} if active and label else {}
    actors = {p["key"]: p.get("actor", "") for p in profile["phases"]}
    waits = {k: waiting_label(profile, actors.get(k, ""), due) for k in active}
    return {k: v for k, v in waits.items() if v}


def finished(phases):
    """Return whether all phases are done or skipped."""
    return all(value in ("done", "skipped") for value in phases.values())


def badges(profile, phases, fields):
    """Return the status badges: KO phases, then who the task waits for, else the active phases."""
    labels = {p["key"]: p.get("label", p["key"]) for p in profile["phases"]}
    actors = {p["key"]: p.get("actor", "") for p in profile["phases"]}
    due = fields.get("due", "")
    kos = [f"KO: {labels.get(k, k)}" for k in phases if phases[k] == "ko"]
    if fields.get("waiting"):
        waits = [waiting_label(profile, fields["waiting"], due)]
    else:
        waits = [waiting_label(profile, actors.get(k, ""), due) for k in phases if phases[k] == "active"]
    waits = list(dict.fromkeys(w for w in waits if w))
    if kos or waits:
        return kos + waits
    active = [labels.get(k, k) for k in phases if phases[k] == "active"]
    if active:
        return [" + ".join(active)]
    return ["Done"] if finished(phases) else ["Not started"]


def key_vars(key, conf=None):
    """Return the placeholders of a task key: {area, project, item} of a layout key `<space>/<project>/<item>`, plus
    those of the first key template of keys.conf it matches ({client, id...})."""
    files, _profiles = conf or keys_conf()
    parts = (key or "").split("/", 2)
    base = dict(zip(("area", "project", "item"), parts)) if len(parts) == 3 else {}
    for _regex, template, _closed, _pattern, _track in files:
        out, pos = "", 0
        for m in re.finditer(r"\{(\w+)\}", template):
            out += re.escape(template[pos:m.start()]) + (rf"(?P<{m.group(1)}>.+?)" if m.group(1) == "path"
                                                          else rf"(?P<{m.group(1)}>[^/]+)")
            pos = m.end()
        try:
            found = re.fullmatch(out + re.escape(template[pos:]), key or "")
        except re.error:  # a name used twice in a template
            continue
        if found:
            return {**base, **found.groupdict()}
    return base


def done_next(profile, key=""):
    """Return the next action of a finished task from the profile (`done_next`), placeholders filled from the task key
    (key_vars), the others left out; or ''."""
    values = key_vars(key) if key else {}
    text = re.sub(r"\{(\w+)\}", lambda m: values.get(m.group(1), m.group(0)), profile.get("done_next") or "")
    return re.sub(r"\s*\{[^}]*\}", "", text).strip()


def github_targets(mapping, pr):
    """Return {phase: state} the PR gives to the phases of the profile mapping (pr, review, release)."""
    targets = {}
    if mapping.get("pr"):
        targets[mapping["pr"]] = "done"
    decision = pr.get("reviewDecision")
    if mapping.get("review") and decision == "APPROVED":
        targets[mapping["review"]] = "done"
    elif mapping.get("review") and decision == "CHANGES_REQUESTED":
        targets[mapping["review"]] = "ko"
    if mapping.get("release") and pr.get("state") == "MERGED":
        targets[mapping["release"]] = "done"
    return targets


def apply_github(conn, key, pr, session=""):
    """Apply the state of the PR of a task (origin github) once per change of it: phases of the `github` mapping of
    the profile, field pr when it is a new PR, next action when it finishes the task. Return the names changed."""
    st = state(conn, key)
    profile = task_profile(conn, st)
    mapping = profile.get("github") or {}
    if not mapping or not isinstance(pr, dict) or not pr.get("ref"):
        return []
    if pr.get("state") != "OPEN" and conn.execute("SELECT 1 FROM events WHERE task = ? AND name = 'pr-dropped' AND "
                                                  "value = ?", (key, pr["ref"])).fetchone():
        return []  # old PR set aside when the task went back before pr (still the head of the reused branch)
    snapshot = json.dumps({k: pr.get(k) for k in ("ref", "state", "reviewDecision")}, sort_keys=True)
    last = conn.execute("SELECT value FROM events WHERE task = ? AND name = 'github' ORDER BY ts DESC, rowid DESC "
                        "LIMIT 1", (key,)).fetchone()
    if last and last[0] == snapshot:
        return []  # already applied: a state set since then by hand stays
    phases = {k: v for k, v in github_targets(mapping, pr).items() if k in st["phases"] and st["phases"][k] != v}
    fields = {}
    if "pr" in profile_fields(profile) and st["fields"].get("pr") != pr["ref"]:
        fields["pr"] = pr["ref"]
    with transaction(conn):
        changed = apply_set(conn, key, phases, fields, session, "github")
        add_event(conn, key, now(), session, "github", snapshot, "github")
    return changed


def pr_url(pr):
    m = PR_RE.match(pr or "")
    return f"https://github.com/{m.group(1)}/pull/{m.group(2)}" if m else ""


def pane(st):
    """Return what a pane shows of a task: data, not layout (phases in the order of its flow, badges, next...)."""
    profile = load_profile(st["profile"])
    fields, phases = st["fields"], st["phases"]
    waits = phase_waits(profile, phases, fields)
    h1 = next((line[2:].strip() for line in read(st["file"]).splitlines() if line.startswith("# ")), "") \
        if st["file"] else ""
    last = st["key"].rsplit("/", 1)[-1]  # the H1 often starts with it: 6154011 - Bozar -> Bozar
    h1 = re.sub(rf"^{re.escape(last)}\b(\s*\([^)]*\))?\s*[-:]\s*", "", h1) or h1
    title = h1 or st["title"] or st["key"]
    return {
        "task": st["key"],
        "title": title,
        "file": st["file"],
        "profile": profile["name"],
        "closed": st["closed"],
        "phases": [{"key": k, "label": st["labels"].get(k, k), "state": v, "passes": st["passes"].get(k, 1),
                    **({"waiting": waits[k]} if k in waits else {})} for k, v in phases.items()],
        "done": sum(v in ("done", "skipped") for v in phases.values()),
        "total": len(phases),
        "badges": badges(profile, phases, fields),
        "next": fields.get("next", ""),
        "waiting": fields.get("waiting", ""),
        "due": fields.get("due", ""),
        "flow": fields.get("flow", ""),
        "pr": fields.get("pr", ""),
        "prUrl": pr_url(fields.get("pr", "")),
        "repo": fields.get("repo", ""),
        "description": st["title"] if st["title"] and st["title"] != title else "",
        **({"warning": st["warning"]} if st.get("warning") else {}),
    }


def list_rows(conn, prefix="", open_only=False):
    keys = [r[0] for r in conn.execute("SELECT key FROM tasks WHERE key LIKE ? || '%' ORDER BY key", (prefix,))]
    rows = []
    for key in keys:
        st = state(conn, key)
        if open_only and st["closed"]:
            continue
        done, text = progress(st)
        if st["fields"].get("waiting"):
            text += f" (waiting {st['fields']['waiting']})"
        elif st["fields"].get("due") and "active" in st["phases"].values():
            text += f" (until {st['fields']['due']})"
        rows.append({"key": key, "done": done, "state": text, "next": st["fields"].get("next", ""),
                     "closed": st["closed"]})
    return rows


# --- export / import -------------------------------------------------------------------------------------------

def tsv_escape(value):
    return str(value).replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n").replace("\r", "\\r")


def tsv_unescape(value):
    return re.sub(r"\\(.)", lambda m: {"t": "\t", "n": "\n", "r": "\r"}.get(m.group(1), m.group(1)), value)


def export_text(conn, table):
    """Return (content, rows) of the TSV of a table: header line, rows sorted, values escaped."""
    columns = TABLES[table]
    rows = conn.execute(f"SELECT {', '.join(columns)} FROM {table} ORDER BY {', '.join(columns)}").fetchall()
    text = "\t".join(columns) + "\n" + "".join("\t".join(tsv_escape(v) for v in row) + "\n" for row in rows)
    return text, len(rows)


def write_if_changed(path, content):
    """Write a file when its content changed (temp file, renamed); return True when written."""
    try:
        with open(path, encoding="utf-8", newline="") as f:
            if f.read() == content:
                return False
    except OSError:
        pass
    with open(path + ".tmp", "w", encoding="utf-8", newline="") as f:
        f.write(content)
    os.replace(path + ".tmp", path)
    return True


def export(conn, folder):
    """Write the TSV that changed into folder; return the report lines."""
    os.makedirs(folder, exist_ok=True)
    lines = []
    for table in TABLES:
        content, count = export_text(conn, table)
        if write_if_changed(os.path.join(folder, f"{table}.tsv"), content):
            lines.append(f"{table}.tsv: {count} rows written")
    return lines or ["nothing to write"]


def import_tsv(conn, folder, apply=False):
    """Add the tasks of an export missing from the base (with their phases and fields), the missing events and the
    bindings of sessions not bound yet;
    return {table: rows added}. Without apply, the transaction is rolled back."""
    def rows(table):
        # lines end with \n, or \r\n (file edited / copied on Windows): \r stripped; nothing else splits a row
        text = read(os.path.join(folder, f"{table}.tsv"), newline="")
        lines = [line[:-1] if line.endswith("\r") else line for line in text.split("\n")]
        if not lines:
            return []
        columns = lines[0].split("\t")
        return [dict(zip(columns, map(tsv_unescape, line.split("\t")))) for line in lines[1:] if line]

    added = dict.fromkeys(TABLES, 0)
    with transaction(conn, rollback=not apply):
        new = set()
        for row in rows("tasks"):
            if not get_task(conn, row["key"]):
                conn.execute("INSERT INTO tasks VALUES (?, ?, ?, ?, ?, ?)", tuple(row[c] for c in TABLES["tasks"]))
                new.add(row["key"])
                added["tasks"] += 1
        for table in ("phases", "fields"):
            for row in rows(table):
                if row["task"] in new:
                    conn.execute(f"INSERT OR REPLACE INTO {table} VALUES (?, ?, ?)",
                                 tuple(row[c] for c in TABLES[table]))
                    added[table] += 1
        for row in rows("events"):  # an event already there (same row) is skipped
            values = tuple(row[c] for c in TABLES["events"])
            if not conn.execute("SELECT 1 FROM events WHERE task = ? AND ts = ? AND session = ? AND name = ? AND "
                                "value = ? AND origin = ?", values).fetchone():
                conn.execute("INSERT INTO events VALUES (?, ?, ?, ?, ?, ?)", values)
                added["events"] += 1
        for row in rows("bindings"):  # a session already bound keeps its binding
            added["bindings"] += conn.execute("INSERT OR IGNORE INTO bindings VALUES (?, ?, ?)",
                                              tuple(row[c] for c in TABLES["bindings"])).rowcount
    return added


# --- hook ------------------------------------------------------------------------------------------------------

def hook(conn, stdin):
    """SessionStart: print the summary of the task of the session as additional context (nothing without task).

    Labels not there yet (first prompt of a new session: the observe of session-labels runs async) -> its observe
    is run here first, synchronously."""
    payload = json.loads(stdin.read() or "{}")
    session = payload.get("session_id", "")
    if not session:
        return ""
    labels = session_labels(conn, session)
    if not labels.get("task") and not labels.get("file"):
        try:
            context(conn, "observe", "--hook", stdin=json.dumps(payload))
        except OSError:
            pass
    key = session_task(conn, session)
    if not key:
        return ""
    return json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart",
                                              "additionalContext": summary(state(conn, key))}})


def written(conn, payload):
    """PostToolUse (Write): the file written is a task file (file_rule, not closed) -> its task gets it when
    it has none (task created before its file) or when its file is gone (renamed); no task yet and a
    tracked file (open work item of the layout, `track` line of keys.conf) -> the task is created. Returns one line
    of context, or ''."""
    path = (payload.get("tool_input") or {}).get("file_path", "")
    if not path or not os.path.isfile(path):
        return ""
    path = os.path.realpath(path)
    key, closed, track = file_rule(path, conn=conn)
    if not key or closed or task_of_file(conn, path):
        return ""
    session, out = payload.get("session_id", ""), io.StringIO()
    task = get_task(conn, key)
    if task and task["file"] and os.path.isfile(task["file"]):
        return ""
    if task:
        run(conn, "file", [path], {"--task": key}, session, "task-status", out)
        done = f"task {key}: file {path}"
    elif track:
        run(conn, "new", [key], {"--file": path}, session, "task-status", out)
        done = f"task {key} created (profile {get_task(conn, key)['profile']}) for {path}"
    else:
        return ""
    return json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext":
                       f"task-status: {done}; update it at each milestone with `task-status set ...` "
                       "(skill task-status)"}})


def launched(conn, payload):
    """PostToolUse (Skill) or UserPromptExpansion (/skill typed): `skills` of the profile ({skill: phase}, name without
    its `plugin:` / `path:` prefix) -> the phase turns active (apply_set, origin task-status), forward only: it is todo,
    in the flow of the task, and every phase of the later steps is todo / skipped. Else nothing; never any output."""
    session = payload.get("session_id", "")
    name = payload.get("command_name") or (payload.get("tool_input") or {}).get("skill") or ""
    key = session_task(conn, session)
    if not key:
        return ""
    profile = task_profile(conn, get_task(conn, key))
    phase = (profile.get("skills") or {}).get(re.split("[:/]", name)[-1])
    if not phase:
        return ""
    with transaction(conn):
        st = state(conn, key)
        steps = flow_steps(profile, st["fields"].get("flow", ""))
        at = next((i for i, step in enumerate(steps) if phase in step), None)
        if at is None or st["phases"][phase] != "todo" or any(
                st["phases"][k] not in ("todo", "skipped") for step in steps[at + 1:] for k in step):
            return ""
        apply_set(conn, key, {phase: "active"}, {}, session, "task-status")
    refresh_labels(conn, session, key)
    return ""


# --- CLI -------------------------------------------------------------------------------------------------------

SHIM_MARK = "# task-status shim (written by `task-status link`): finds the installed plugin at each call"
SHIM = """#!/bin/sh
""" + SHIM_MARK + """
c="${XDG_CACHE_HOME:-$HOME/.cache}/task-status/cli"; p=$(cat "$c" 2>/dev/null)
if [ ! -x "$p" ] || [ "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/plugins/installed_plugins.json" -nt "$c" ]; then
  p=$(claude plugin list --json 2>/dev/null | python3 -c 'import json,sys
for e in json.load(sys.stdin):
    if e.get("id","").split("@")[0]=="task-status" and e.get("enabled"): print((e.get("readFromFolder") or e.get("installPath") or "")+"/bin/task-status"); break' 2>/dev/null)
  [ -x "$p" ] || { echo "task-status: plugin not installed (claude plugin list)" >&2; exit 127; }
  mkdir -p "${c%/*}" && printf %s "$p" >"$c"
fi
exec "$p" "$@"
"""


def link(directory, force):
    """Write the shim <dir>/task-status (temp file in dir, then rename); return its path."""
    directory = os.path.expanduser(directory or os.environ.get("TASK_STATUS_LINK_DIR") or "~/.local/bin")
    path = os.path.join(directory, "task-status")
    if os.path.lexists(path) and not os.path.islink(path) and not force:
        try:
            with open(path) as f:
                f.readline()
                mine = f.readline().rstrip("\n") == SHIM_MARK
        except (OSError, UnicodeDecodeError):
            mine = False
        if not mine:
            raise ValueError(f"{path} exists and is not a task-status shim (--force to replace it)")
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".task-status-", dir=directory)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(SHIM)
        os.chmod(tmp, 0o755)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return path


def parse_args(args, spec):
    """Return (positional, {option: value or True}); spec: {option: takes a value}."""
    positional, options, i = [], {}, 0
    while i < len(args):
        arg = args[i]
        if arg in spec:
            if spec[arg]:
                if i + 1 >= len(args):
                    raise ValueError(f"{arg} needs a value")
                options[arg], i = args[i + 1], i + 2
                continue
            options[arg] = True
        elif arg.startswith("--") and "=" in arg and arg.split("=", 1)[0] in spec:
            options[arg.split("=", 1)[0]] = arg.split("=", 1)[1]
        elif arg.startswith("--"):
            raise ValueError(f"unknown option {arg}")
        else:
            positional.append(arg)
        i += 1
    return positional, options


def new_key(conn, session, path):
    """Return the key of a new task: from its file (file_key), else from the labels of the session (task, file,
    project + subject), else session/<id>."""
    if path:
        key, _closed = file_key(path, conn=conn)
        if key:
            return key
        raise ValueError(f"no key for {path} (not a work item of the session-labels layout nor a file line of "
                         "keys.conf): task-status new <key> --file ...")
    labels = session_labels(conn, session)
    if labels.get("task"):
        return labels["task"]
    if labels.get("file"):
        key, _closed = file_key(labels["file"], conn=conn)
        if key:
            return key
    if labels.get("project") and labels.get("subject"):
        return f"{labels['project'].strip('/')}/{slug(labels['subject'])}"
    if session:
        return f"session/{session}"
    raise ValueError("no key: give one (task-status new <key>), a --file or run it from a session")


def target(conn, options, session):
    if options.get("--task"):
        return find_task(conn, options["--task"])
    key = session_task(conn, session)
    if not key:
        raise ValueError("no task for this session: task-status use <key|file>, task-status new, or --task <key>")
    return key


def main(args, out=sys.stdout, stdin=sys.stdin):
    command, rest = (args[0], args[1:]) if args else ("show", [])
    if command == "resolve":  # resolver of session-labels: JSON on stdin; an error -> exit code != 0 (unknown)
        conn = connect()
        try:
            print(json.dumps(resolver_answer(conn, json.loads(stdin.read() or "{}"))), file=out)
        finally:
            conn.close()
        return 0
    if command == "hook":  # never fails: the session must start anyway, within the hook timeout of hooks.json
        global _DEADLINE
        _DEADLINE = time.monotonic() + HOOK_BUDGET
        try:
            conn = connect()
            conn.execute("PRAGMA busy_timeout = 5000")  # a base locked by another writer: give up sooner than 30 s
            try:
                payload = json.loads(stdin.read() or "{}")
                event = payload.get("hook_event_name")
                text = (launched(conn, payload) if event == "UserPromptExpansion" or payload.get("tool_name") == "Skill"
                        else written(conn, payload) if event == "PostToolUse"
                        else hook(conn, io.StringIO(json.dumps(payload))))
            finally:
                conn.close()
            if text:
                print(text, file=out)
        except Exception as exc:  # noqa: BLE001
            print(f"task-status hook: {type(exc).__name__}: {exc}", file=sys.stderr)
        finally:
            _DEADLINE = None
        return 0
    positional, options = parse_args(rest, {
        "--task": True, "--profile": True, "--title": True, "--file": True, "--origin": True, "--json": False,
        "--open": False, "--undo": False, "--apply": False, "--session": True, "--full": False, "--source": True,
        "--dir": True, "--force": False})
    if command == "link":  # no base needed
        print(link(options.get("--dir"), bool(options.get("--force"))), file=out)
        return 0
    if command == "config-dir":  # no base needed
        folder = config_dir()
        if folder == os.devnull:
            raise ValueError("the config dir cannot be used (see the warning above)")
        print(folder, file=out)
        return 0
    session = options.get("--session") or os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    origin = options.get("--origin") or "claude"
    conn = connect()
    try:
        return run(conn, command, positional, options, session, origin, out)
    finally:
        conn.close()


def run(conn, command, positional, options, session, origin, out):
    if command == "profiles":
        if options.get("--source"):
            give_dirs(conn, options["--source"], options.get("--dir") or "")
        elif "--dir" in options:
            raise ValueError("--dir needs --source")
        for folder in profile_dirs():
            print(f"{folder}: {', '.join(sorted(n[:-5] for n in os.listdir(folder) if n.endswith('.yaml'))) if os.path.isdir(folder) else '-'}", file=out)
        return 0
    if command == "new":
        path = os.path.realpath(os.path.expanduser(options["--file"])) if options.get("--file") else ""
        if path and not os.path.isfile(path):
            raise ValueError(f"no file {path}")
        key = positional[0] if positional else new_key(conn, session, path)
        profile = options.get("--profile") or key_profile(key)
        if profile not in profile_names():
            raise ValueError(f"unknown profile {profile} ({', '.join(profile_names())})")
        title = options.get("--title") or next((line[2:].strip() for line in read(path).splitlines()
                                                if line.startswith("# ")), "")
        with transaction(conn):
            create(conn, key, profile, title, path, session, origin)
        if session:
            start = "" if bind_start(conn, session) == "" else now()
            bind(conn, session, key, start)
            if origin != "task-status":  # typed by the person or Claude, not a file written (hook)
                give_by_hand(conn, session, key, path, start)
            refresh_labels(conn, session)
        print(show_text(state(conn, key)), file=out)
    elif command == "set":
        key = target(conn, options, session)
        profile = task_profile(conn, get_task(conn, key))
        phases, fields = parse_pairs(profile, positional)
        if not phases and not fields:
            raise ValueError("usage: set <phase>=<state>... [<field>=<value>...]")
        with transaction(conn):
            changed = apply_set(conn, key, phases, fields, session, origin)
        if any(name in phases for name in changed):
            refresh_labels(conn, session, key)
        st = state(conn, key)
        print(("changed: " + " ".join(changed) if changed else "unchanged") + "\n" + show_text(st) +
              (phase_reminder(profile, st) if origin == "claude" and fields.get("next") and not phases else ""),
              file=out)
    elif command == "show":  # --json: with the profile; {} when the session has no task
        key = find_task(conn, options["--task"]) if options.get("--task") else session_task(conn, session)
        if not key and "--json" in options:
            print("{}", file=out)
            return 0
        st = state(conn, key or target(conn, options, session))
        print(json.dumps({**st, "profile_def": load_profile(st["profile"])}) if "--json" in options
              else show_text(st), file=out)
    elif command == "pane":  # JSON only; {} when the session has no task
        key = find_task(conn, options["--task"]) if options.get("--task") else session_task(conn, session)
        if not key:
            print("{}", file=out)
            return 0
        print(json.dumps(pane(state(conn, key))), file=out)
    elif command == "github":  # state of the PR published by github-link
        if "--json" not in options or len(positional) != 1:
            raise ValueError("usage: github --json '<pr>'")
        key = find_task(conn, options["--task"]) if options.get("--task") else session_task(conn, session)
        if not key:
            print("no task", file=out)
            return 0
        changed = apply_github(conn, key, json.loads(positional[0]), session)
        if any(name in state(conn, key)["phases"] for name in changed):  # a phase changed (pr: field or phase)
            refresh_labels(conn, session, key)
        print("changed: " + " ".join(changed) if changed else "unchanged", file=out)
    elif command == "list":
        rows = list_rows(conn, positional[0] if positional else "", "--open" in options)
        if "--full" in options:  # every state with its profile (reports: one call for all the tasks)
            profiles = {}
            states = [state(conn, r["key"]) for r in rows]
            for st in states:
                profiles.setdefault(st["profile"], load_profile(st["profile"]))
            print(json.dumps({"tasks": states, "profiles": profiles}), file=out)
        elif "--json" in options:
            print(json.dumps(rows), file=out)
        elif rows:
            widths = [max(len(r[c]) for r in rows) for c in ("key", "done", "state")]
            print("\n".join("  ".join(r[c].ljust(w) for c, w in zip(("key", "done", "state"), widths)) +
                            f"  {r['next']}" for r in rows), file=out)
    elif command == "use":
        if len(positional) != 1 or not session:
            raise ValueError("usage: use <key|file|none> (from a session)")
        key = "" if positional[0] == "none" else find_task(conn, positional[0])
        start = "" if key and bind_start(conn, session) == "" else now()
        bind(conn, session, key, start)
        give_by_hand(conn, session, key, get_task(conn, key)["file"] if key else "", start)
        refresh_labels(conn, session)
        print(show_text(state(conn, key)) if key else "no task", file=out)
    elif command == "file":
        if len(positional) != 1:
            raise ValueError("usage: file <path> [--task <key>]")
        path = os.path.realpath(os.path.expanduser(positional[0]))
        if not os.path.isfile(path):
            raise ValueError(f"no file {path}")
        key = target(conn, options, session)
        with transaction(conn):
            old = set_file(conn, key, path, session, origin)
        moved = relabel(conn, "file", old, path)
        if old != path:
            refresh_labels(conn, session, key)
        print(f"{key}: {path}" + (f" (was {old}, {moved} session labels)" if old and old != path else ""), file=out)
    elif command == "close":
        key = target(conn, options, session)
        with transaction(conn):
            ts = "" if "--undo" in options else now()
            conn.execute("UPDATE tasks SET closed = ? WHERE key = ?", (ts, key))
            add_event(conn, key, now(), session, "closed", ts, origin)
        print(f"{key} {'reopened' if not ts else 'closed'}", file=out)
    elif command == "rename":
        if len(positional) != 2:
            raise ValueError("usage: rename <old> <new>")
        old = find_task(conn, positional[0])
        with transaction(conn):
            rename(conn, old, positional[1])
        moved = relabel(conn, "task", old, positional[1])
        refresh_labels(conn, session, positional[1])
        print(f"{old} -> {positional[1]}, {moved} session labels", file=out)
    elif command == "export":
        if len(positional) != 1:
            raise ValueError("usage: export <dir>")
        report = export(conn, positional[0])
        if report:
            print("\n".join(report), file=out)
    elif command == "import":
        if len(positional) != 1:
            raise ValueError("usage: import <dir> [--apply]")
        added = import_tsv(conn, positional[0], "--apply" in options)
        print(("added: " if "--apply" in options else "would add: ") +
              ", ".join(f"{t} {n}" for t, n in added.items()), file=out)
    else:
        raise ValueError(f"unknown command {command} (new, set, show, pane, github, list, use, file, close, rename, export, "
                         "import, profiles, config-dir, link, resolve, hook)")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except StateDirError as exc:
        print(f"task-status: {exc}", file=sys.stderr)
        sys.exit(1)
    except (ValueError, OSError, sqlite3.Error) as exc:
        print(f"task-status: {exc}", file=sys.stderr)
        sys.exit(2)
