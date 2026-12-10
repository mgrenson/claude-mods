#!/usr/bin/env python3
"""session-labels: what each Claude session works on, as labels valid per time range.

Base: session-labels.db in the state dir ($SESSION_LABELS_DIR, else the plugin data dir
<config dir>/plugins/data/session-labels-<marketplace>/, where ~/.local/state/session-labels is moved on first use;
that old dir is used as it is where the plugin is not installed and CLAUDE_PLUGIN_DATA is unset).
Tables:
  labels    (session, ts_from, key, value, origin): valid from ts_from to the next label of the same key of the
            session ('' = from the start of the session; value '' = label ended); ts UTC 'YYYY-MM-DDTHH:MM:SS.mmmZ'
            (sortable as text, same format as the calls of collect-usage); origin: manual (set by hand, `set`; default of
            the CLI), <resolver file name> (task-status, odoo_labels...), migrated; a write of another origin never
            replaces a manual label
  sessions  (session, transcript, cwd, pid, first_seen, last_seen): sessions seen by `observe`
  titles    (session, ts, title): one row per change of title of a session
  resolvers (source, path, priority, registered): resolvers registered by other plugins ($.sessionLabels.resolvers,
            `resolvers --source`), refreshed at each registration
  meta      key -> value (schema version)
View labels_v1 (contract for the other plugins, read-only, see README "Contract for readers"): (session, key, value,
  ts_from, ts_to, origin), one row per row of labels, ts_to = ts_from of the next row of the same session + key (NULL:
  still valid), value '' = ended. Created at connect when missing (no write when it exists); never changed: a new
  shape is a new view labels_v2.
View sessions_v1 (contract, same rules): (session, cwd, title, first_seen, last_seen), title = last title seen.
Usual keys: area (first level), project (groups the costs: <area>/<project>), task (key of the task-status register),
file (task file), phase, pass, subject, activity.

After /clear (new session id, same title): a session without manual label gets the current manual labels of the most
recent other session of the same title, from its start.

Resolvers: registered by other plugins (table resolvers: source, path, priority, lower first; a path gone is skipped)
and resolvers.conf of the config dir ($SESSION_LABELS_CONFIG, else `<plugin data dir>/config/`,
moved from ~/.config/session-labels on first use; example resolvers.conf.example), one command per line (split on
spaces, `#` comment lines, `~` allowed, .py run with python3, `session-name` = built-in, see resolvers/session_name.py,
or the source of a registered one to place it). Order (resolvers()): without the conf, the registered ones by priority and session-name
last (BUILTIN_PRIORITY); with it, the registered ones it does not name first, then its lines. Each one is called as
`<command> resolve` with {session, cwd, title, transcript, labels} on stdin (labels: the ones the session holds; asked
once more with the new ones when the answers change them, consult()) and prints {labels: {...}, since?} (file is a
label like the others; {} = nothing; '' = no such label, later resolvers do not give it; since: its labels start no
earlier; empty or bad output = failed). They run side by side; first value of a key in that order wins; the labels are written with the resolver
name as origin (command file name without extension), from the start of the current title ('' for the first one,
else the time of the rename; from now on for a key changed since); keys a resolver wrote before and no resolver gives
anymore are ended from now on. A resolver that fails (error, exit code, timeout, bad output) is unknown this time:
its labels stay as they are. Run by `observe` when the title or the cwd changed, or while the session has no file
label, and on request (`resolve`, e.g. task-status after a change of binding).

CLI (session: --session <id or unique prefix>, else $CLAUDE_CODE_SESSION_ID; without a command: get):
  session-labels get [key...] [--at <ts>] [--json]     labels valid now (or at ts), ended ones hidden
  session-labels set key=value... [--from start|now|<ts>] [--origin manual]
  session-labels unset key... [--origin manual]          ends the labels from now on
  session-labels list [--json]                           every label of the session, and its titles
  session-labels now [--json]                            current title and labels valid now (state of the TS module)
  session-labels resolve [--dry-run] [--json]           runs the resolvers now, shows their answers and the writes
  session-labels resolve --all | <session>... [--apply] [--json]
                                                          labels of old sessions from their transcripts, see backfill
  session-labels resolvers [--source S --path P [--priority N]] [--json]
                                                          registers (empty path: removes) a resolver; lists the order
  session-labels relabel <key> <old> <new>               replaces a value in every label (task renamed, file moved)
  session-labels observe --hook                          hook SessionStart / UserPromptSubmit (JSON on stdin); never fails (exit 0)
  session-labels title --hook                            hook SessionStart / UserPromptSubmit, synchronous: prints the
                                                          session name to set (session_title.py); never fails (exit 0)
  session-labels link [--dir D] [--force]               writes the shim D/session-labels (D: $SESSION_LABELS_LINK_DIR, else ~/.local/bin);
                                                          run it once from Claude's Bash tool (the plugin bin/ is on its PATH there)
  session-labels export DIR                               labels.tsv, titles.tsv, sessions.tsv into DIR
  session-labels import DIR [--apply]                   adds what the files hold beyond the base (preview without --apply)
  session-labels db                                      path of the base, created if needed (ATTACH from collect-usage)
  session-labels config-dir                              path of the config dir (exit 1 with a warning when it cannot be used)
  session-labels key-of <file|folder> [--json]          key of a path in the layout (layout.py): task key of an item
                                                          file, else project key; --json: {area, project, task, item,
                                                          file, archived}; outside the layout: exit 1, nothing printed
"""
import concurrent.futures
import datetime
import glob
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "resolvers"))
import layout  # noqa: E402
import plugin_data  # noqa: E402
import session_name  # noqa: E402

DB = "session-labels.db"
BUILTIN = "session-name"
BUILTIN_PRIORITY = 1000  # session-name, without resolvers.conf: after the registered resolvers by default
DEFAULT_PRIORITY = 100  # of a registered resolver that gives none
RESOLVER_TIMEOUT = 10  # per resolver; they run side by side, so this also bounds the whole round (ask)
VERSION = 1
MANUAL = "manual"
HOME = os.path.expanduser("~")
# tables of the export, one TSV each (labels.tsv: the format collect-usage exports); `sessions` without pid
EXPORT = {
    "labels": ["session", "ts_from", "key", "value", "origin"],
    "titles": ["session", "ts", "title"],
    "sessions": ["session", "transcript", "cwd", "first_seen", "last_seen"],
}
EXPORT_SORT = {"labels": [0, 2, 1]}  # column positions to sort by (default: all); labels: session, key, ts_from
HOME_COLUMNS = {"labels": [], "titles": [], "sessions": ["transcript", "cwd"]}  # paths (labels: key file, below)
SCHEMA = [
    "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT) WITHOUT ROWID",
    "CREATE TABLE IF NOT EXISTS labels (session TEXT NOT NULL, ts_from TEXT NOT NULL, key TEXT NOT NULL, "
    "value TEXT NOT NULL, origin TEXT NOT NULL DEFAULT '', PRIMARY KEY (session, key, ts_from)) WITHOUT ROWID",
    "CREATE INDEX IF NOT EXISTS labels_value ON labels (key, value)",
    "CREATE TABLE IF NOT EXISTS sessions (session TEXT PRIMARY KEY, transcript TEXT NOT NULL DEFAULT '', "
    "cwd TEXT NOT NULL DEFAULT '', pid INTEGER NOT NULL DEFAULT 0, first_seen TEXT NOT NULL, "
    "last_seen TEXT NOT NULL) WITHOUT ROWID",
    "CREATE TABLE IF NOT EXISTS titles (session TEXT NOT NULL, ts TEXT NOT NULL, title TEXT NOT NULL, "
    "PRIMARY KEY (session, ts)) WITHOUT ROWID",
    # resolvers registered by other plugins ($.sessionLabels.resolvers): known out of a session too
    "CREATE TABLE IF NOT EXISTS resolvers (source TEXT PRIMARY KEY, path TEXT NOT NULL, priority INTEGER NOT NULL, "
    "registered TEXT NOT NULL) WITHOUT ROWID",
]
# published views: contracts for the plugins that read the base (attached read-only); they reference only tables of
# this base (so `<schema>.labels_v1` works in an attached base), never change once published (new shape -> _v2)
VIEWS = [
    # label valid at T: `ts_from <= T ORDER BY ts_from DESC LIMIT 1` (primary key seek), or
    # `ts_from <= T AND (ts_to IS NULL OR T < ts_to)`; value '' = ended (no label)
    "CREATE VIEW IF NOT EXISTS labels_v1 AS SELECT session, key, value, ts_from, (SELECT MIN(n.ts_from) FROM labels n "
    "WHERE n.session = l.session AND n.key = l.key AND n.ts_from > l.ts_from) AS ts_to, origin FROM labels l",
    # one row per session seen: its cwd, its last title ('' before the first), first and last time seen
    "CREATE VIEW IF NOT EXISTS sessions_v1 AS SELECT session, cwd, COALESCE((SELECT t.title FROM titles t WHERE "
    "t.session = s.session ORDER BY t.ts DESC LIMIT 1), '') AS title, first_seen, last_seen FROM sessions s",
]


# --- base ------------------------------------------------------------------------------------------------------

class StateDirError(OSError):
    """The state dir cannot be created or written."""


def legacy_dir():
    """Return the former state dir (before the plugin data dir)."""
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(base, "session-labels")


def state_dir():
    """Return the state dir (created): $SESSION_LABELS_DIR, else the Claude Code plugin data dir, where the former
    dir is moved on first use. StateDirError when it is not writable."""
    folder = os.environ.get("SESSION_LABELS_DIR")
    try:
        if folder:
            os.makedirs(folder, exist_ok=True)
        else:
            folder = plugin_data.ensure("session-labels", legacy_dir())
    except OSError as exc:
        raise StateDirError(f"cannot use the state dir {folder or legacy_dir()}: {exc.strerror or exc}") from exc
    if not os.access(folder, os.W_OK):
        raise StateDirError(f"state dir {folder} is not writable")
    return folder


def db_path():
    return os.path.join(state_dir(), DB)


def connect(path=None):
    """Return a connection to the base (created at VERSION if needed); transactions are opened explicitly.
    RuntimeError for a base of an older schema: migrate it first with an older version of the plugin."""
    path = path or db_path()
    conn = sqlite3.connect(path, timeout=30, isolation_level=None)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute(SCHEMA[0])
        row = conn.execute("SELECT value FROM meta WHERE key = 'version'").fetchone()
        if row and int(row[0]) < VERSION:
            raise RuntimeError(f"{path}: schema {row[0]}, this version of session-labels reads schema {VERSION} only; "
                               "migrate the base first with an older version of the plugin (one that still holds the "
                               "migrations)")
        for statement in SCHEMA[1:] + VIEWS:  # no write when the tables and views exist
            conn.execute(statement)
        # version written only when the base is created: a read command never takes the write lock
        if not row:
            conn.execute("INSERT OR IGNORE INTO meta VALUES ('version', ?)", (str(VERSION),))
    except BaseException:
        conn.close()
        raise
    return conn


class transaction:
    """`with transaction(conn):` -> BEGIN IMMEDIATE (one writer at a time), COMMIT, or ROLLBACK on error."""

    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        self.conn.execute("BEGIN IMMEDIATE")
        return self.conn

    def __exit__(self, kind, *_):
        self.conn.execute("ROLLBACK" if kind else "COMMIT")


def utc(ts):
    """Return an ISO timestamp as UTC 'YYYY-MM-DDTHH:MM:SS.mmmZ', '' unchanged; ValueError if unreadable."""
    if not ts:
        return ""
    moment = datetime.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    if moment.tzinfo is None:
        moment = moment.astimezone()  # local time
    return moment.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def now():
    return utc(datetime.datetime.now(datetime.timezone.utc).isoformat())


# --- labels ----------------------------------------------------------------------------------------------------

def labels_at(conn, session, ts=None):
    """Return {key: (value, origin)} of a session valid at ts (None: the last ones), ended ones ('') included."""
    query = ("SELECT key, value, origin FROM labels l WHERE session = ? AND ts_from = (SELECT MAX(ts_from) FROM labels "
             "WHERE session = l.session AND key = l.key" + (" AND ts_from <= ?)" if ts is not None else ")"))
    rows = conn.execute(query, (session, ts) if ts is not None else (session,))
    return {key: (value, origin) for key, value, origin in rows}


def values_at(conn, session, ts=None):
    """Return {key: value} of the labels of a session valid at ts (None: now), ended ones left out."""
    return {key: value for key, (value, _origin) in labels_at(conn, session, ts).items() if value}


def _manual_from(conn, session, key, ts):
    """Return whether a manual label of a key is valid at ts or starts after it."""
    current = labels_at(conn, session, ts).get(key)
    if current and current[1] == MANUAL and current[0]:
        return True
    return bool(conn.execute("SELECT 1 FROM labels WHERE session = ? AND key = ? AND ts_from > ? AND origin = ?",
                             (session, key, ts, MANUAL)).fetchone())


def set_labels(conn, session, ts, values, origin=MANUAL):
    """Give a session the labels {key: value} from ts on (ts '' = from its start; value '' ends a label).

    Skipped: values equal to the ones valid at ts; for another origin than manual, the keys with a manual label valid
    at ts or starting after it. Return the keys written."""
    at = labels_at(conn, session, ts)
    written = []
    for key, value in values.items():
        value = "" if value is None else str(value)
        if key in at and at[key][0] == value or key not in at and not value:
            continue
        if origin != MANUAL and _manual_from(conn, session, key, ts):
            continue
        conn.execute("INSERT OR REPLACE INTO labels VALUES (?, ?, ?, ?, ?)", (session, ts, key, value, origin))
        written.append(key)
    return written


def unset_labels(conn, session, keys, origin=MANUAL, ts=None):
    """End labels of a session from ts on (None: now); return the keys ended."""
    current = values_at(conn, session)
    return set_labels(conn, session, now() if ts is None else ts, {k: "" for k in keys if k in current}, origin)


def history(conn, session):
    """Return the label rows [(ts_from, key, value, origin)] of a session, in time order."""
    return conn.execute("SELECT ts_from, key, value, origin FROM labels WHERE session = ? ORDER BY ts_from, key",
                        (session,)).fetchall()


# --- sessions and titles ---------------------------------------------------------------------------------------

def find_session(conn, ref):
    """Return the session id of an id or a unique prefix of a known one (sessions or labels), else ref."""
    if not ref:
        return ref
    rows = {r[0] for r in conn.execute("SELECT session FROM sessions WHERE session LIKE ? UNION "
                                       "SELECT DISTINCT session FROM labels WHERE session LIKE ?",
                                       (f"{ref}%", f"{ref}%"))}
    if ref in rows or len(rows) != 1:
        if len(rows) > 1 and ref not in rows:
            raise ValueError(f"ambiguous session prefix {ref}: {len(rows)} sessions")
        return ref
    return rows.pop()


def title_of(conn, session):
    """Return the last title seen of a session, or ''."""
    row = conn.execute("SELECT title FROM titles WHERE session = ? ORDER BY ts DESC LIMIT 1", (session,)).fetchone()
    return row[0] if row else ""


def claude_process(pid=None):
    """Return (pid, argv) of the nearest `claude` ancestor process, or (0, []). Reads /proc (Linux only): without it
    nothing is found and the caller goes on (no launch name, pid 0)."""
    pid = pid or os.getppid()
    while pid > 1:
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                argv = [a.decode(errors="replace") for a in f.read().split(b"\0") if a]
            with open(f"/proc/{pid}/stat") as f:
                ppid = int(f.read().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            return 0, []
        if argv and os.path.basename(argv[0]) == "claude":
            return pid, argv
        pid = ppid
    return 0, []


def launch_name(argv):
    """Return the `-n` / `--name` of a claude command line, or ''."""
    for i, arg in enumerate(argv[1:-1], 1):
        if arg in ("-n", "--name"):
            return argv[i + 1]
    return next((a.split("=", 1)[1] for a in argv if a.startswith("--name=")), "")


def transcript_title(transcript):
    """Return the last custom title written in a transcript, or ''."""
    if not transcript or not os.path.isfile(transcript):
        return ""
    out = subprocess.run(["grep", "-F", '"type":"custom-title"', transcript], capture_output=True, text=True).stdout
    for line in reversed(out.splitlines()):
        try:
            return json.loads(line).get("customTitle") or ""
        except ValueError:
            continue
    return ""


def inherit(conn, session, title, ts):
    """Give a session without manual label the current manual labels of the most recent other session of the same
    title (/clear), from its start; return the keys written."""
    if not title or conn.execute("SELECT 1 FROM labels WHERE session = ? AND origin = ?",
                                 (session, MANUAL)).fetchone():
        return []
    row = conn.execute(
        "SELECT t.session FROM titles t JOIN sessions s ON s.session = t.session WHERE t.title = ? AND t.session != ? "
        "AND t.ts = (SELECT MAX(ts) FROM titles WHERE session = t.session) ORDER BY s.last_seen DESC LIMIT 1",
        (title, session)).fetchone()
    if not row:
        return []
    manual = {k: v for k, (v, origin) in labels_at(conn, row[0]).items() if v and origin == MANUAL}
    return set_labels(conn, session, "", manual)


def observe(conn, payload, title=None, pid=0, ts=None, run_resolvers=True):
    """Note a session seen by a hook {session_id, transcript_path, cwd}: session row, title change, labels kept after
    /clear (inherit), then the resolvers when the title or the cwd changed or while the session has no file label.
    title: None = read from the transcript. Return {session, title, inherited, resolved}."""
    session = payload.get("session_id") or ""
    if not session:
        return {}
    ts = ts or now()
    transcript, cwd = payload.get("transcript_path") or "", payload.get("cwd") or ""
    if title is None:
        title = transcript_title(transcript)
    with transaction(conn):
        before = conn.execute("SELECT cwd FROM sessions WHERE session = ?", (session,)).fetchone()
        changed = not before or before[0] != cwd or bool(title and title != title_of(conn, session))
        conn.execute("INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (session) DO UPDATE SET "
                     "transcript = excluded.transcript, cwd = excluded.cwd, pid = excluded.pid, "
                     "last_seen = excluded.last_seen", (session, transcript, cwd, pid, ts, ts))
        if title and title != title_of(conn, session):
            conn.execute("INSERT OR REPLACE INTO titles VALUES (?, ?, ?)", (session, ts, title))
        inherited = inherit(conn, session, title, ts)
        missing = "file" not in values_at(conn, session)
    resolved = resolve(conn, session) if run_resolvers and (changed or missing) else None
    return {"session": session, "title": title, "inherited": inherited, "resolved": resolved}


# --- resolvers -------------------------------------------------------------------------------------------------

def config_dir():
    """Return the config dir (see session_name.config_dir: never raises)."""
    return session_name.config_dir()


def registered(conn):
    """Return [(source, path, priority, registered)] of the resolvers registered by other plugins, by priority."""
    try:
        return conn.execute("SELECT source, path, priority, registered FROM resolvers ORDER BY priority, source").fetchall()
    except sqlite3.Error:
        return []


def register(conn, source, path, priority=None):
    """Register (or refresh) the resolver of a plugin: path of its command, priority (lower first, default
    DEFAULT_PRIORITY); an empty path removes it. Return the registrations."""
    with transaction(conn):
        if path:
            priority = DEFAULT_PRIORITY if priority in (None, "") else int(priority)
            conn.execute("INSERT OR REPLACE INTO resolvers VALUES (?, ?, ?, ?)",
                         (source, os.path.expanduser(path), priority, now()))
        else:
            conn.execute("DELETE FROM resolvers WHERE source = ?", (source,))
    return registered(conn)


def resolver_command(argv):
    """Return (name, argv) of a resolver command: `~` expanded, a .py run by python3; name = file name without
    extension (the origin of its labels)."""
    argv = [os.path.expanduser(a) for a in argv]
    if argv[0].endswith(".py"):
        argv = [sys.executable] + argv
    return os.path.splitext(os.path.basename(argv[-1] if argv[0] == sys.executable else argv[0]))[0], argv


def resolvers(path=None, conn=None):
    """Return [(name, command argv or None for the built-in)] in priority order.

    Registered resolvers (base, given by conn) whose path exists, then resolvers.conf:
    - without resolvers.conf: the registered ones by priority, session-name at BUILTIN_PRIORITY (last by default)
    - with it: the registered ones it does not name, by priority, then its lines in their order; a line naming a
      registered source (or a command of the same name) places that resolver there; session-name runs only if listed
    A resolver is run once (first place kept)."""
    rows = registered(conn) if conn is not None else []
    sources = {source: resolver_command([p]) if os.path.exists(p) else None for source, p, _priority, _ts in rows}
    live = [(priority, source) for source, _p, priority, _ts in rows if sources[source]]
    path = path or os.path.join(config_dir(), "resolvers.conf")
    try:
        with open(path, encoding="utf-8") as f:
            lines = [line.split() for line in f if line.strip() and not line.lstrip().startswith("#")]
    except OSError:
        lines = None
    if lines is None:
        ordered = sorted([(priority, 0, sources[source]) for priority, source in live]
                         + [(BUILTIN_PRIORITY, 1, (BUILTIN, None))], key=lambda item: item[:2])
        return [entry for _priority, _rank, entry in ordered]
    placed, named = [], set()
    by_name = {sources[source][0]: source for _priority, source in live}
    for argv in lines:
        if argv == [BUILTIN]:
            placed.append((BUILTIN, None))
        elif len(argv) == 1 and argv[0] in sources:  # a registered source, placed here (skipped when gone)
            named.add(argv[0])
            if sources[argv[0]]:
                placed.append(sources[argv[0]])
        else:
            name, argv = resolver_command(argv)
            named.add(by_name.get(name, ""))  # same name as a registered one: that resolver, run from this line
            placed.append((name, argv))
    found, seen = [], set()
    for name, argv in [sources[source] for _priority, source in live if source not in named] + placed:
        if name not in seen:
            seen.add(name)
            found.append((name, argv))
    return found


def call_resolver(argv, payload, since=None):
    """Return the labels of a resolver answer ({} = it gives nothing; a key with '' = it says the session has no such
    label), or None when it failed (error, exit code, timeout, empty or bad output, {error}): unknown this time;
    argv None = built-in session-name. since: list given the answer's `since` (its labels start no earlier)."""
    try:
        if argv is None:
            answer = session_name.resolve(payload)
        else:
            out = subprocess.run(argv + ["resolve"], input=json.dumps(payload), capture_output=True, text=True,
                                 timeout=RESOLVER_TIMEOUT)
            if out.returncode != 0:
                return None
            answer = json.loads(out.stdout)
    except Exception:  # noqa: BLE001 - a resolver never breaks the caller (built-in included)
        return None
    if not isinstance(answer, dict) or answer.get("error"):
        return None
    labels = answer.get("labels", {})
    if not isinstance(labels, dict):
        return None
    if since is not None and isinstance(answer.get("since"), str):
        since.append(answer["since"])
    return {str(k): str(v) for k, v in labels.items() if k and v is not None}


def title_start(conn, session):
    """Return the start of the current title of a session: '' for its first title (or none), else its ts."""
    rows = conn.execute("SELECT ts FROM titles WHERE session = ? ORDER BY ts", (session,)).fetchall()
    return rows[-1][0] if len(rows) > 1 else ""


def ask(listed, payload, timeout=None, since=None):
    """Return (answers [(name, labels or None if it failed)], final {key: (value, resolver)}) of the resolvers for a
    payload. They run side by side; the answers stay in priority order (first value of a key wins, '' included). A
    resolver not done within timeout counts as failed (a stuck built-in thread is left behind, its answer ignored).
    payload: dict, or function name -> dict (one payload per resolver). since: dict given {name: since} of the
    answers that have one."""
    if not listed:
        return [], {}
    pool = concurrent.futures.ThreadPoolExecutor(len(listed))
    starts = [[] for _ in listed]
    try:
        futures = [pool.submit(call_resolver, argv, payload(name) if callable(payload) else payload, start)
                   for (name, argv), start in zip(listed, starts)]
        concurrent.futures.wait(futures, timeout=RESOLVER_TIMEOUT + 2 if timeout is None else timeout)
        answers = [(name, future.result() if future.done() else None) for (name, _argv), future in zip(listed, futures)]
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    final = {}
    for (name, labels), start in zip(answers, starts):
        for key, value in (labels or {}).items():
            final.setdefault(key, (value, name))
        if since is not None and labels is not None and start:
            since[name] = start[0]
    return answers, final


def consult(listed, payload, held, since=None):
    """ask() with `labels` in the payload = the labels the session holds, without the ones the resolver itself gave
    (it never keeps up its own old answer); when the answers change them, asked once more with the labels they give
    (plus the ones of other origins, and of the resolvers that failed), so a resolver reading labels (task-status:
    task of a file) sees the new ones. held: {key: (value, origin)}. Return (answers, final)."""
    names = {name for name, _argv in listed}

    def given(labels):
        return lambda name: {**payload, "labels": {k: v for k, (v, o) in labels.items() if v and o != name}}

    labels = {k: vo for k, vo in held.items() if vo[0]}
    starts = {}
    answers, final = ask(listed, given(labels), since=starts)
    failed = {name for name, found in answers if found is None}
    after = {k: vo for k, vo in labels.items() if vo[1] not in names or vo[1] in failed}
    # a manual label stays: resolve never replaces it, so the second round must not see another value
    after.update({k: vo for k, vo in final.items() if vo[0] and not (k in after and after[k][1] == MANUAL)})
    if {k: v for k, (v, _o) in after.items()} != {k: v for k, (v, _o) in labels.items()}:
        starts = {}
        answers, final = ask(listed, given(after), since=starts)
    if since is not None:
        since.update(starts)
    return answers, final


RESOLVE_RETRIES = 2


def resolve(conn, session, dry_run=False, conf=None):
    """Run the resolvers for a session and write their labels; return {answers: [(name, labels)], written, ended}.
    Optimistic: the resolvers (slow, outside any transaction) are asked with a snapshot of the labels held; in the
    write transaction (BEGIN IMMEDIATE), if the labels are no longer that snapshot (another resolve or a `set` wrote
    meanwhile), nothing is written and the whole resolve starts again, at most RESOLVE_RETRIES times, then the round
    writes nothing (the other writer's labels are fresher)."""
    for attempt in range(RESOLVE_RETRIES + 1):
        result = _resolve_once(conn, session, dry_run, conf)
        if result is not None:
            return result
    return {"session": session, "payload": payload_of(conn, session), "answers": [], "written": [], "ended": []}


def payload_of(conn, session):
    row = conn.execute("SELECT transcript, cwd FROM sessions WHERE session = ?", (session,)).fetchone()
    transcript, cwd = row if row else ("", "")
    return {"session": session, "cwd": cwd, "title": title_of(conn, session), "transcript": transcript}


def _resolve_once(conn, session, dry_run, conf):
    """One round of resolve; None if the labels changed during the consult (nothing written)."""
    payload = payload_of(conn, session)
    listed = resolvers(conf, conn)
    since = {}
    snapshot = labels_at(conn, session)
    answers, final = consult(listed, payload, snapshot, since)
    rank = {}
    for i, (name, _argv) in enumerate(listed):
        rank.setdefault(name, i)
    # a failed resolver is unknown this time: its labels stay open, and a resolver after it does not replace them
    failed = {name for name, labels in answers if labels is None}
    written, ended = [], []
    with transaction(conn):
        start, current = title_start(conn, session), labels_at(conn, session)
        if current != snapshot:
            return None
        for key, (value, origin) in sorted(final.items()):
            if current.get(key, ("",))[0] == value or current.get(key, ("", ""))[1] == MANUAL and current[key][0]:
                continue
            held = current.get(key, ("", ""))
            if held[0] and held[1] in failed and rank[held[1]] < rank[origin]:
                continue
            # from the start of the title for the first write of the key in this title, else from now on (never
            # over a row of this title: the history stays); a `since` (binding made at that time) moves it later,
            # or back to it when the key changed in this title before it
            first = conn.execute("SELECT 1 FROM labels WHERE session = ? AND key = ? AND ts_from >= ?",
                                 (session, key, start)).fetchone() is None
            ts, begun = (start if first else now()), since.get(origin, "")
            if begun and (first or begun > _label_start(conn, session, key)):
                ts = max(start, begun) if first else min(begun, ts)
            if dry_run or set_labels(conn, session, ts, {key: value}, origin):
                written.append(key)
        for key, (value, origin) in sorted(current.items()):
            if value and origin in rank and origin not in failed and key not in final:
                if dry_run or set_labels(conn, session, now(), {key: ""}, origin):
                    ended.append(key)
    return {"session": session, "payload": payload, "answers": answers, "written": written, "ended": ended}


def _label_start(conn, session, key):
    """Return the ts_from of the current label of a key of a session ('' if none)."""
    row = conn.execute("SELECT MAX(ts_from) FROM labels WHERE session = ? AND key = ?", (session, key)).fetchone()
    return row[0] or ""


# --- old sessions (backfill) -----------------------------------------------------------------------------------
# Sessions held before session-labels (or out of its hooks): labels from their transcript, title by title. The
# resolvers are called once per title range (no title: cwd only), the labels are valid from the start of the range
# ('' for the first one) and the keys a range does not give anymore are ended at its start. A key the session already
# has (any origin) is never written: a different value proposed is reported as a disagreement.

TS_RE = re.compile(r'"timestamp"\s*:\s*"([^"]+)"')
CWD_RE = re.compile(r'"cwd"\s*:\s*"((?:[^"\\]|\\.)*)"')
WORKERS = 8


def projects_dir():
    return os.path.join(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude"), "projects")


def transcripts():
    """Return {session: main transcript} of every session of Claude Code."""
    return {os.path.basename(p)[:-len(".jsonl")]: p for p in glob.glob(os.path.join(projects_dir(), "*", "*.jsonl"))}


def read_transcript(path):
    """Return {cwd, first, last, titles: [(ts, title)]} of a transcript; a title (custom-title, not dated) gets the
    time of the last dated entry before it ('' if none); the same title repeated is kept once."""
    info = {"cwd": "", "first": "", "last": "", "titles": []}
    try:
        f = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return info
    last = ""
    with f:
        for line in f:
            if '"custom-title"' in line:
                try:
                    entry = json.loads(line)
                except ValueError:
                    entry = {}
                title = entry.get("customTitle") if entry.get("type") == "custom-title" else ""
                if title and (not info["titles"] or info["titles"][-1][1] != title):
                    info["titles"].append((last, title))
                continue
            m = TS_RE.search(line)
            if m:
                try:
                    last = utc(m.group(1))
                except ValueError:
                    continue
                info["first"] = info["first"] or last
            if not info["cwd"]:
                c = CWD_RE.search(line)
                if c:
                    info["cwd"] = json.loads(f'"{c.group(1)}"')
    info["last"] = last
    return info


def ranges(info):
    """Return [(ts, title)] of the title ranges of a transcript: from '' (start), one per change of title."""
    found = [("", "")] if not info["titles"] or info["titles"][0][0] else []
    for ts, title in info["titles"]:
        ts = ts if found else ""
        if found and found[-1][0] == ts:  # renamed before any dated entry: the last title wins
            found.pop()
        found.append((ts, title))
    return found


def proposals(session, transcript, listed):
    """Return (info, rows [(ts, key, value, origin)]) the resolvers give an old session, range by range."""
    info = read_transcript(transcript)
    rows, previous = [], {}
    for ts, title in ranges(info):
        answers, final = consult(listed, {"session": session, "cwd": info["cwd"], "title": title,
                                          "transcript": transcript}, previous)
        # a failed resolver keeps its keys of the range before, over the ones of a resolver after it
        failed = {name for name, labels in answers if labels is None}
        rank = {name: i for i, (name, _argv) in reversed(list(enumerate(listed)))}
        final.update({k: v for k, v in previous.items() if v[1] in failed
                      and (k not in final or rank[v[1]] < rank[final[k][1]])})
        for key, (value, origin) in sorted(final.items()):
            if previous.get(key, ("",))[0] != value:
                rows.append((ts, key, value, origin))
        for key, (value, origin) in sorted(previous.items()):
            if key not in final:
                rows.append((ts, key, "", origin))
        previous = final
    return info, rows


def compare(conn, session, rows):
    """Split proposed rows into (written, disagreements {key: (existing values, proposed values)}): the keys the
    session already has are left out."""
    existing = {}
    for key, value in conn.execute("SELECT key, value FROM labels WHERE session = ?", (session,)):
        existing.setdefault(key, set()).add(value)
    written, disagree = [], {}
    for row in rows:
        key = row[1]
        if key not in existing:
            written.append(row)
            continue
        proposed = {r[2] for r in rows if r[1] == key and r[2]}
        if proposed - existing[key]:
            disagree[key] = (sorted(v for v in existing[key] if v), sorted(proposed))
    return written, disagree


def targets(conn, refs, every, listed):
    """Return {session: transcript} of the sessions to backfill: refs (ids or unique prefixes), or with every the
    sessions without any label of a resolver."""
    found = transcripts()
    if every:
        names = [name for name, _argv in listed]
        done = {r[0] for r in conn.execute(
            f"SELECT DISTINCT session FROM labels WHERE origin IN ({','.join('?' * len(names))})", names)}
        return {s: p for s, p in found.items() if s not in done}
    chosen = {}
    for ref in refs:
        hits = [s for s in found if s.startswith(ref)]
        if len(hits) != 1:
            raise ValueError(f"{'ambiguous' if hits else 'unknown'} session {ref}: {len(hits)} transcripts")
        chosen[hits[0]] = found[hits[0]]
    return chosen


def backfill(conn, refs=(), every=False, apply=False, conf=None, workers=WORKERS):
    """Labels of old sessions from their transcripts (see above); apply: written in one transaction, after a backup
    of the base. Return [{session, transcript, info, written, disagree, new}] of the sessions with a proposal."""
    listed = resolvers(conf, conn)
    chosen = targets(conn, refs, every, listed)
    with concurrent.futures.ThreadPoolExecutor(max(1, workers)) as pool:  # resolvers = processes: run side by side
        computed = dict(zip(chosen, pool.map(lambda item: proposals(item[0], item[1], listed), chosen.items())))
    plans = []
    for session, (info, rows) in sorted(computed.items(), key=lambda item: (item[1][0]["first"], item[0])):
        written, disagree = compare(conn, session, rows)
        if written or disagree:
            new = not conn.execute("SELECT 1 FROM sessions WHERE session = ?", (session,)).fetchone()
            plans.append({"session": session, "transcript": chosen[session], "info": info, "written": written,
                          "disagree": disagree, "new": new})
    if apply and plans:
        backup = os.path.join(os.path.dirname(db_file(conn)),
                              f"backup-before-resolve-{datetime.datetime.now():%Y%m%d-%H%M%S}.db")
        conn.execute("VACUUM INTO ?", (backup,))
        with transaction(conn):
            for plan in plans:
                write_plan(conn, plan)
    return plans


def db_file(conn):
    return conn.execute("PRAGMA database_list").fetchone()[2]


def write_plan(conn, plan):
    """Write a backfill proposal: session row and titles if unknown, then its labels (keys the session got meanwhile
    left out)."""
    session, info = plan["session"], plan["info"]
    first = info["first"] or now()
    conn.execute("INSERT OR IGNORE INTO sessions VALUES (?, ?, ?, 0, ?, ?)",
                 (session, plan["transcript"], info["cwd"], first, info["last"] or first))
    if not conn.execute("SELECT 1 FROM titles WHERE session = ?", (session,)).fetchone():
        conn.executemany("INSERT OR IGNORE INTO titles VALUES (?, ?, ?)",
                         [(session, ts or first, title) for ts, title in info["titles"]])
    taken = {r[0] for r in conn.execute("SELECT DISTINCT key FROM labels WHERE session = ?", (session,))}
    conn.executemany("INSERT OR IGNORE INTO labels VALUES (?, ?, ?, ?, ?)",
                     [(session, ts, key, value, origin) for ts, key, value, origin in plan["written"]
                      if key not in taken])


def backfill_report(plans, applied):
    """Return the lines of a backfill: one block per session, then the totals."""
    lines, projects = [], {}
    for plan in plans:
        info = plan["info"]
        title = info["titles"][-1][1] if info["titles"] else f"(no title) {info['cwd']}"
        lines.append(f"{plan['session'][:8]}  {info['first'][:16]}  {title}" + ("  [new]" if plan["new"] else ""))
        for ts, key, value, origin in plan["written"]:
            lines.append(f"    {ts[:16] or 'start':16}  {key}={value or '(ended)'}  [{origin}]")
        for key, (old, new) in sorted(plan["disagree"].items()):
            lines.append(f"    kept {key}: {', '.join(old) or '(ended)'}  (proposed: {', '.join(new)})")
        for project in {r[2] for r in plan["written"] if r[1] == "project" and r[2]} or {"(none)"}:
            projects[project] = projects.get(project, 0) + 1
    count = lambda key: sum(1 for p in plans if any(r[1] == key and r[2] for r in p["written"]))  # noqa: E731
    lines.append(f"{'written' if applied else 'would write'}: {len(plans)} sessions, "
                 f"{sum(len(p['written']) for p in plans)} labels; project {count('project')}, file {count('file')}, "
                 f"disagreements {sum(1 for p in plans if p['disagree'])}")
    lines += [f"  {n:4}  {project}" for project, n in sorted(projects.items(), key=lambda item: (-item[1], item[0]))]
    return lines


# --- CLI -------------------------------------------------------------------------------------------------------

def parse_args(args, flags):
    """Split args into (positional, {flag: value}); flags: {name: takes a value}."""
    positional, options, i = [], {}, 0
    while i < len(args):
        name = args[i]
        if name in flags:
            if flags[name]:
                if i + 1 >= len(args):
                    raise ValueError(f"{name} needs a value")
                options[name], i = args[i + 1], i + 2
                continue
            options[name] = True
        else:
            positional.append(name)
        i += 1
    return positional, options


def when(value):
    """Return the ts of --from / --at: start -> '', now -> now, else an ISO time (local without offset)."""
    if value in (None, "now"):
        return now()
    if value == "start":
        return ""
    return utc(value)


def hook(conn, stdin):
    """observe --hook: payload on stdin, title from the transcript, else the launch name; silent."""
    try:
        payload = json.loads(stdin.read() or "{}")
    except ValueError:
        return
    if not isinstance(payload, dict):
        return
    pid, argv = claude_process()
    title = transcript_title(payload.get("transcript_path") or "") or launch_name(argv)
    observe(conn, payload, title, pid)


# --- export / import -------------------------------------------------------------------------------------------

def short(path):
    """Return a path with the home folder written `~`."""
    return "~" + path[len(HOME):] if path == HOME or path.startswith(HOME + "/") else path


def full(path):
    """Return a path with a leading `~` as the home folder."""
    return HOME + path[1:] if path == "~" or path.startswith("~/") else path


def tsv_escape(value):
    return str(value).replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n").replace("\r", "\\r")


def tsv_unescape(value):
    return re.sub(r"\\(.)", lambda m: {"t": "\t", "n": "\n", "r": "\r"}.get(m.group(1), m.group(1)), value)


def convert(table, row, columns, change):
    """Return a row with `change` (short / full) applied to its paths: the columns of HOME_COLUMNS, and the value
    of a label of key file."""
    row = list(row)
    for i, column in enumerate(columns):
        if column in HOME_COLUMNS[table] or (table == "labels" and column == "value" and row[columns.index("key")] == "file"):
            row[i] = change(row[i])
    return row


def export_text(conn, table):
    """Return the content of the TSV of a table: header line, rows sorted (paths with `~`, values escaped)."""
    columns = EXPORT[table]
    rows = [convert(table, row, columns, short) for row in conn.execute(f"SELECT {', '.join(columns)} FROM {table}")]
    order = EXPORT_SORT.get(table, range(len(columns)))
    rows.sort(key=lambda row: [str(row[i]) for i in order])
    return "\t".join(columns) + "\n" + "".join("\t".join(tsv_escape(v) for v in row) + "\n" for row in rows), len(rows)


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
    for table in EXPORT:
        content, count = export_text(conn, table)
        if write_if_changed(os.path.join(folder, f"{table}.tsv"), content):
            lines.append(f"{table}.tsv: {count} rows written")
    return lines or ["nothing to write"]


def read_tsv(path, columns):
    """Return the rows of an export file as lists of values (unescaped), [] when the file is missing or lacks a column;
    lines end with \n or \r\n, a line with another number of cells is skipped."""
    try:
        with open(path, encoding="utf-8", newline="") as f:
            text = f.read()
    except OSError:
        return []
    lines = [line[:-1] if line.endswith("\r") else line for line in text.split("\n")]
    header = lines[0].split("\t") if lines else []
    if any(c not in header for c in columns):
        return []
    index = [header.index(c) for c in columns]
    rows = []
    for line in lines[1:]:
        cells = line.split("\t")
        if line and len(cells) == len(header):
            rows.append([tsv_unescape(cells[i]) for i in index])
    return rows


def import_tsv(conn, folder, apply=False):
    """Add what the TSV of folder hold beyond the base (labels, titles by primary key, sessions by id), never
    overwriting; return {table: rows added}. Without apply, the transaction is rolled back."""
    inserts = {
        "labels": "INSERT OR IGNORE INTO labels (session, ts_from, key, value, origin) VALUES (?, ?, ?, ?, ?)",
        "titles": "INSERT OR IGNORE INTO titles (session, ts, title) VALUES (?, ?, ?)",
        "sessions": "INSERT OR IGNORE INTO sessions (session, transcript, cwd, first_seen, last_seen) "
                    "VALUES (?, ?, ?, ?, ?)",
    }
    added = dict.fromkeys(EXPORT, 0)
    with transaction(conn) if apply else rolled_back(conn):
        for table, columns in EXPORT.items():
            for row in read_tsv(os.path.join(folder, f"{table}.tsv"), columns):
                added[table] += conn.execute(inserts[table], convert(table, row, columns, full)).rowcount
    return added


class rolled_back(transaction):
    """`with rolled_back(conn):` -> BEGIN IMMEDIATE, always ROLLBACK (preview)."""

    def __exit__(self, kind, *_):
        self.conn.execute("ROLLBACK")


def run_export(conn, command, rest, out):
    """export DIR | import DIR [--apply]."""
    positional, flags = parse_args(rest, {"--apply": False})
    if command == "export":
        if len(positional) != 1 or "--apply" in flags:
            raise ValueError("usage: export DIR")
        report = export(conn, os.path.expanduser(positional[0]))
        if report:
            print("\n".join(report), file=out)
        return 0
    if len(positional) != 1:
        raise ValueError("usage: import DIR [--apply]")
    added = import_tsv(conn, os.path.expanduser(positional[0]), "--apply" in flags)
    verb = "added" if "--apply" in flags else "to add"
    lines = [f"{table}: {count} {verb}" for table, count in added.items()]
    if "--apply" not in flags:
        lines.append("preview only (--apply to import)")
    print("\n".join(lines), file=out)
    return 0


SHIM = r'''#!/bin/sh
# session-labels shim (written by `session-labels link`): finds the installed plugin at each call
c="${XDG_CACHE_HOME:-$HOME/.cache}/session-labels/cli"; p=$(cat "$c" 2>/dev/null)
if [ ! -x "$p" ] || [ "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/plugins/installed_plugins.json" -nt "$c" ]; then
  p=$(claude plugin list --json 2>/dev/null | python3 -c 'import json,sys
for e in json.load(sys.stdin):
    if e.get("id","").split("@")[0]=="session-labels" and e.get("enabled"): print((e.get("readFromFolder") or e.get("installPath") or "")+"/bin/session-labels"); break' 2>/dev/null)
  [ -x "$p" ] || { echo "session-labels: plugin not installed (claude plugin list)" >&2; exit 127; }
  mkdir -p "${c%/*}" && printf %s "$p" >"$c"
fi
exec "$p" "$@"
'''
SHIM_MARKER = SHIM.splitlines()[1]


def link(rest, out):
    """`link`: writes the sh shim D/session-labels (temp file in D, renamed); replaces a symlink or a shim."""
    positional, options = parse_args(rest, {"--dir": True, "--force": False})
    directory = os.path.expanduser(options.get("--dir") or os.environ.get("SESSION_LABELS_LINK_DIR") or "~/.local/bin")
    target = os.path.join(directory, "session-labels")
    if os.path.lexists(target) and not os.path.islink(target) and not options.get("--force"):
        try:
            with open(target, errors="replace") as handle:
                lines = handle.read().splitlines()
        except OSError:
            lines = []
        if len(lines) < 2 or lines[1] != SHIM_MARKER:
            print(f"session-labels link: {target} exists and is not a shim (--force to replace it)", file=sys.stderr)
            return 1
    os.makedirs(directory, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=directory, prefix=".session-labels-")
    try:
        with os.fdopen(fd, "w") as handle:
            handle.write(SHIM)
        os.chmod(temp, 0o755)
        os.replace(temp, target)
    except BaseException:
        if os.path.exists(temp):
            os.unlink(temp)
        raise
    print(target, file=out)
    return 0


def main(args, out=sys.stdout, stdin=sys.stdin):
    command, rest = (args[0], args[1:]) if args else ("get", [])
    if command == "db":
        connect().close()  # created if needed: ready to be attached
        print(db_path(), file=out)
        return 0
    if command == "config-dir":  # no base needed
        folder = config_dir()
        if folder == os.devnull:
            return 1  # the warning is already printed
        print(folder, file=out)
        return 0
    if command == "link":
        return link(rest, out)
    if command == "key-of":  # no base needed
        return key_of(rest, out)
    if command == "observe":  # never fails: exit code 2 would block the prompt
        try:
            if "--hook" in rest:
                conn = connect()
                try:
                    hook(conn, stdin)
                finally:
                    conn.close()
        except Exception as exc:  # noqa: BLE001
            print(f"session-labels observe: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 0
    if command == "title":  # never fails, prints nothing but the hook answer
        try:
            if "--hook" in rest:
                import session_title
                conn = connect()
                try:
                    session_title.hook(conn, stdin, out)
                finally:
                    conn.close()
        except Exception as exc:  # noqa: BLE001
            print(f"session-labels title: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 0
    conn = connect()
    try:
        if command in ("export", "import"):
            return run_export(conn, command, rest, out)
        if command in ("resolvers", "relabel"):
            return run_global(conn, command, rest, out)
        named = [a for a in parse_args(rest, {"--session": True})[0] if not a.startswith("--")]
        if command == "resolve" and ("--all" in rest or named):
            return run_backfill(conn, rest, out)
        return run(conn, command, rest, out)
    finally:
        conn.close()


def key_of(rest, out):
    """key-of <file|folder> [--json]: exit 1 and nothing on stdout outside the layout."""
    positional, options = parse_args(rest, {"--json": False})
    if len(positional) != 1:
        raise ValueError("usage: key-of <file|folder> [--json]")
    info = layout.load().key_of(positional[0])
    if not info:
        return 1
    print(json.dumps(info) if "--json" in options else info["task"] or info["project"], file=out)
    return 0


def run_backfill(conn, rest, out):
    """resolve --all | <session>... [--apply] [--json]."""
    refs, options = parse_args(rest, {"--all": False, "--apply": False, "--json": False})
    if "--all" in options and refs:
        raise ValueError("usage: resolve --all | <session>... [--apply] [--json]")
    plans = backfill(conn, refs, "--all" in options, "--apply" in options)
    if "--json" in options:
        print(json.dumps(plans), file=out)
    else:
        print("\n".join(backfill_report(plans, "--apply" in options)), file=out)
    return 0


def run_global(conn, command, rest, out):
    """Run a command that works on every session (resolvers, relabel)."""
    positional, options = parse_args(rest, {"--source": True, "--path": True, "--priority": True, "--json": False})
    if command == "relabel":
        if len(positional) != 3:
            raise ValueError("usage: relabel <key> <old value> <new value>")
        print(relabel(conn, *positional), file=out)
        return 0
    if "--source" in options:
        if "--path" not in options:
            raise ValueError("usage: resolvers --source <name> --path <command or ''> [--priority N]")
        register(conn, options["--source"], options["--path"], options.get("--priority"))
    elif positional or "--path" in options or "--priority" in options:
        raise ValueError("usage: resolvers [--source <name> --path <command or ''> [--priority N]] [--json]")
    rows = {source: (p, priority, ts) for source, p, priority, ts in registered(conn)}
    by_name = {resolver_command([p])[0]: source for source, (p, _priority, _ts) in rows.items()}
    order = [{"name": name, "command": argv, "source": by_name.get(name, "")} for name, argv in resolvers(None, conn)]
    listed = {entry["source"] for entry in order}
    gone = [{"source": s, "path": p, "priority": priority, "registered": ts} for s, (p, priority, ts) in rows.items()
            if s not in listed]
    if "--json" in options:
        print(json.dumps({"order": order, "registered": [{"source": s, "path": p, "priority": priority,
                                                           "registered": ts} for s, (p, priority, ts) in rows.items()],
                          "skipped": gone}), file=out)
    else:
        lines = [f"{i}. {e['name']}" + (f"  [{e['source']}, priority {rows[e['source']][1]}]" if e["source"] else "")
                 + f"  {' '.join(e['command']) if e['command'] else '(built-in)'}" for i, e in enumerate(order, 1)]
        lines += [f"   skipped {g['source']}: {g['path']} (missing, or not placed by resolvers.conf)" for g in gone]
        print("\n".join(lines), file=out)
    return 0


def relabel(conn, key, old, new):
    """Replace a value of a key in every label of every session (a task renamed, a task file moved, at the request
    of its owner); return the number of rows changed."""
    with transaction(conn):
        return conn.execute("UPDATE labels SET value = ? WHERE key = ? AND value = ?", (new, key, old)).rowcount


def run(conn, command, rest, out):
    """Run a command that works on one session (get, set, unset, list, now, resolve)."""
    positional, options = parse_args(rest, {"--session": True, "--at": True, "--from": True, "--origin": True,
                                            "--json": False, "--dry-run": False})
    session = find_session(conn, options.get("--session") or os.environ.get("CLAUDE_CODE_SESSION_ID", ""))
    if not session:
        raise ValueError("no session: --session <id> (or $CLAUDE_CODE_SESSION_ID)")
    origin = options.get("--origin") or MANUAL
    if command == "get":
        values = values_at(conn, session, utc(options["--at"]) if "--at" in options else None)
        values = {k: values[k] for k in positional if k in values} if positional else values
        print(json.dumps(values) if "--json" in options else "\n".join(f"{k}={v}" for k, v in sorted(values.items())),
              file=out)
    elif command == "set":
        pairs = [p.partition("=") for p in positional]
        if not pairs or any(not sep or not key for key, sep, _v in pairs):
            raise ValueError("usage: set key=value...")
        with transaction(conn):
            written = set_labels(conn, session, when(options.get("--from")), {k: v for k, _s, v in pairs}, origin)
        print(" ".join(written) if written else "unchanged", file=out)
    elif command == "unset":
        if not positional:
            raise ValueError("usage: unset key...")
        with transaction(conn):
            ended = unset_labels(conn, session, positional, origin)
        print(" ".join(ended) if ended else "unchanged", file=out)
    elif command == "list":
        rows = history(conn, session)
        titles = conn.execute("SELECT ts, title FROM titles WHERE session = ? ORDER BY ts", (session,)).fetchall()
        if "--json" in options:
            print(json.dumps({"session": session, "titles": titles, "labels": rows}), file=out)
        else:
            lines = [f"session {session}"] + [f"{ts}  title  {title}" for ts, title in titles]
            lines += [f"{ts or 'start':24}  {key}={value or '(ended)'}  [{origin}]" for ts, key, value, origin in rows]
            print("\n".join(lines), file=out)
    elif command == "now":
        row = conn.execute("SELECT title FROM titles WHERE session = ? ORDER BY ts DESC LIMIT 1", (session,)).fetchone()
        state = {"session": session, "title": row[0] if row else "", "labels": values_at(conn, session)}
        if "--json" in options:
            print(json.dumps(state), file=out)
        else:
            lines = [f"session {session}", f"title {state['title']}"]
            print("\n".join(lines + [f"{k}={v}" for k, v in sorted(state["labels"].items())]), file=out)
    elif command == "resolve":
        result = resolve(conn, session, dry_run="--dry-run" in options)
        if "--json" in options:
            print(json.dumps(result), file=out)
        else:
            lines = [f"session {session}  title {result['payload']['title']!r}  cwd {result['payload']['cwd']}"]
            lines += [f"  {name}: " + ("(failed)" if labels is None else
                                         " ".join(f"{k}={v}" for k, v in sorted(labels.items())) or "-")
                      for name, labels in result["answers"]]
            verb = "would write" if "--dry-run" in options else "written"
            lines.append(f"{verb}: {' '.join(result['written']) or '-'}  ended: {' '.join(result['ended']) or '-'}")
            print("\n".join(lines), file=out)
    else:
        raise ValueError(f"unknown command {command} (get, set, unset, list, now, resolve, resolvers, relabel, export, import, "
                         "observe, db, config-dir, key-of)")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except StateDirError as exc:
        print(f"session-labels: {exc}", file=sys.stderr)
        sys.exit(1)
    except (ValueError, OSError, sqlite3.Error) as exc:
        print(f"session-labels: {exc}", file=sys.stderr)
        sys.exit(2)
