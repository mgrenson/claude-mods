"""Machine state: SQLite base collect-usage.db in the state dir (see state_dir).

Tables:
  calls     journal, one row per API call of every session (see usage.py): ts (UTC, 'YYYY-MM-DDTHH:MM:SS.mmmZ'),
            session, agent, model, the 5 counters [input, cache 5 min, cache 1 h, cache read, output], msg (message
            id of the call, unique: a call copied into several transcripts is kept once; '' for the hidden calls and
            the imported rows)
  cursors   reading position of a transcript: offset, id of the last message, sums / hidden ({model: counters}, JSON),
            ino / size of the file at the last reading (0 = unknown)
  samples   quota: weekly quota points [ts, pct, reset]
  meta      key -> value: schema version, quota ratio, export day, path of the session-labels base (JSON)
Peer CLIs (session-labels, task-status): found by peer_cli (env var, else meta `cli.<plugin>`, else `claude plugin list
--json`), never through the PATH. `collect --hook` (Stop / SessionEnd) calls none: it attaches the base of the path kept
in meta `context.db`, else the stand-in.
Labels (what a session works on, per time range: task, file, phase, pass...): base of the session-labels plugin, attached
as `ctx` (path given by `session-labels db`, kept in meta), read only through its published views `ctx.labels_v1`, `ctx.sessions_v1`
(contract: session-labels README, "Contract for readers"); an empty stand-in in memory without the plugin or when the
base has no view. Always read-only: the labels are written by the session-labels CLI (task-status: task, phase, pass;
`session-labels set`, `session-labels import`), never by this plugin.
Temporary view `attributed`: calls with the labels task, file, phase, pass, project valid at their ts ('', '', '', 1,
'' without label).
Writes go through transactions (WAL, several sessions and collectors write at once).

Schema: a new base is created at VERSION; a base at version 6 is migrated in place (cursors: columns ino, size); a base of
an older schema is refused (connect raises RuntimeError): migrate it first with an older version of the plugin, one that
still holds the migrations.
"""
import datetime
import json
import os
import sqlite3
import subprocess
import sys
import time
import urllib.parse

import plugin_data

DB = "collect-usage.db"
VERSION = 7
HERE = os.path.dirname(os.path.realpath(__file__))
COUNTERS = ["input", "cache_5m", "cache_1h", "cache_read", "output"]
UNKNOWN = "_unknown"  # phase of a call split between phases by an estimate (see dispatch.py)


def _label(key):
    # label valid at the call (contract labels_v1: latest row from before it, '' = ended)
    return (f"(SELECT l.value FROM ctx.labels_v1 l WHERE l.session = c.session AND l.key = '{key}' "
            "AND l.ts_from <= c.ts ORDER BY l.ts_from DESC LIMIT 1)")


VIEW = (f"CREATE TEMP VIEW IF NOT EXISTS attributed AS SELECT c.id, c.ts, c.session, c.agent, c.model, "
        f"{', '.join(f'c.{c}' for c in COUNTERS)}, COALESCE({_label('task')}, '') AS task, "
        f"COALESCE({_label('file')}, '') AS file, COALESCE({_label('phase')}, '') AS phase, "
        f"CAST(COALESCE(NULLIF({_label('pass')}, ''), '1') AS INTEGER) AS pass, "
        f"COALESCE({_label('project')}, '') AS project FROM main.calls c")
SCHEMA = [
    "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT) WITHOUT ROWID",
    "CREATE TABLE IF NOT EXISTS calls (id INTEGER PRIMARY KEY, ts TEXT NOT NULL, session TEXT NOT NULL DEFAULT '', "
    "agent TEXT NOT NULL DEFAULT '', model TEXT NOT NULL, "
    f"{', '.join(f'{c} INTEGER NOT NULL DEFAULT 0' for c in COUNTERS)}, msg TEXT NOT NULL DEFAULT '')",
    "CREATE INDEX IF NOT EXISTS calls_ts ON calls (ts)",
    "CREATE INDEX IF NOT EXISTS calls_session ON calls (session, ts)",
    # one row per message id; '' = no id, never unique
    "CREATE UNIQUE INDEX IF NOT EXISTS calls_msg ON calls (msg) WHERE msg != ''",
    "CREATE TABLE IF NOT EXISTS cursors (path TEXT PRIMARY KEY, \"offset\" INTEGER NOT NULL DEFAULT 0, "
    "last TEXT NOT NULL DEFAULT '', sums TEXT NOT NULL DEFAULT '{}', hidden TEXT NOT NULL DEFAULT '{}', "
    "ino INTEGER NOT NULL DEFAULT 0, size INTEGER NOT NULL DEFAULT 0) WITHOUT ROWID",
    "CREATE TABLE IF NOT EXISTS samples (ts INTEGER PRIMARY KEY, pct REAL NOT NULL, reset INTEGER NOT NULL)",
]
# views read in the labels base (contract of session-labels)
LABELS_VIEWS = ("labels_v1", "sessions_v1")
# stand-in of a labels base attached in memory (session-labels missing, or a base without the views): the tables
# labels (written by `import`), sessions and titles, and the views of the contract over them, same definitions as in
# session-labels
MEMORY_LABELS = [
    "CREATE TABLE IF NOT EXISTS ctx.labels (session TEXT NOT NULL, ts_from TEXT NOT NULL, key TEXT NOT NULL, "
    "value TEXT NOT NULL, origin TEXT NOT NULL DEFAULT '', PRIMARY KEY (session, key, ts_from)) WITHOUT ROWID",
    "CREATE VIEW IF NOT EXISTS ctx.labels_v1 AS SELECT session, key, value, ts_from, (SELECT MIN(n.ts_from) "
    "FROM labels n WHERE n.session = l.session AND n.key = l.key AND n.ts_from > l.ts_from) AS ts_to, origin "
    "FROM labels l",
    "CREATE TABLE IF NOT EXISTS ctx.sessions (session TEXT PRIMARY KEY, cwd TEXT NOT NULL DEFAULT '', "
    "first_seen TEXT NOT NULL, last_seen TEXT NOT NULL) WITHOUT ROWID",
    "CREATE TABLE IF NOT EXISTS ctx.titles (session TEXT NOT NULL, ts TEXT NOT NULL, title TEXT NOT NULL, "
    "PRIMARY KEY (session, ts)) WITHOUT ROWID",
    "CREATE VIEW IF NOT EXISTS ctx.sessions_v1 AS SELECT session, cwd, COALESCE((SELECT t.title FROM titles t WHERE "
    "t.session = s.session ORDER BY t.ts DESC LIMIT 1), '') AS title, first_seen, last_seen FROM sessions s",
]


def utc(ts):
    """Return an ISO timestamp as UTC 'YYYY-MM-DDTHH:MM:SS.mmmZ' (sortable as text), or it unchanged if unreadable."""
    try:
        moment = datetime.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return ts or ""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=datetime.timezone.utc)
    return moment.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


class StateDirError(OSError):
    """The state dir cannot be created or written."""


def legacy_dir():
    """Return the former state dir (before the plugin data dir)."""
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(base, "collect-usage")


def state_dir():
    """Return the state dir (created): $COLLECT_USAGE_DIR, else the Claude Code plugin data dir, where the former
    dir is moved on first use. StateDirError when it is not writable."""
    folder = os.environ.get("COLLECT_USAGE_DIR")
    try:
        if folder:
            os.makedirs(folder, exist_ok=True)
        else:
            folder = plugin_data.ensure("collect-usage", legacy_dir())
    except OSError as exc:
        raise StateDirError(f"cannot use the state dir {folder or legacy_dir()}: {exc.strerror or exc}") from exc
    if not os.access(folder, os.W_OK):
        raise StateDirError(f"state dir {folder} is not writable")
    return folder


_DB = None


def db(hook=False):
    """Return the connection to the base of the state dir (one per process). hook: no call to another plugin."""
    global _DB
    if _DB is None:
        _DB = connect(state_dir(), hook)
    return _DB


def connect(folder, hook=False):
    """Return a connection to the base of a state dir (created at VERSION if needed, labels base attached read-only; hook: without any call to another plugin);
    RuntimeError for a base of an older schema."""
    # transactions opened explicitly; uri: the labels base is attached read-only by a file: URI
    conn = sqlite3.connect(f"{folder}/{DB}", timeout=30, isolation_level=None, uri=True)
    try:
        return _prepare(conn, folder, hook)
    except BaseException:
        conn.close()
        raise


def _prepare(conn, folder, hook=False):
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute(SCHEMA[0])
    version = get_meta(conn, "version")
    if version is not None and int(version) == 6:
        version = _migrate_6(conn)
    if version is not None and int(version) < VERSION:
        raise RuntimeError(f"{folder}/{DB}: schema {version}, this version of collect-usage reads schema {VERSION} only; "
                           "migrate the base first with an older version of the plugin (one that still holds the "
                           "migrations)")
    for statement in SCHEMA[1:]:  # IF NOT EXISTS on an existing base: no write lock taken
        conn.execute(statement)
    if version is None:  # written once, at creation: a read never takes the write lock
        conn.execute("INSERT OR IGNORE INTO meta VALUES ('version', ?)", (str(VERSION),))
    attach(conn, hook=hook)
    conn.execute(VIEW)
    return conn


def _migrate_6(conn):
    """Add the columns ino, size to cursors of a base at version 6 (several collectors may open it at once: the version
    is read again under the write lock); return the version found."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        version = get_meta(conn, "version")
        if version is not None and int(version) == 6:
            for column in ("ino", "size"):
                conn.execute(f"ALTER TABLE cursors ADD COLUMN {column} INTEGER NOT NULL DEFAULT 0")
            conn.execute("UPDATE meta SET value = ? WHERE key = 'version'", (str(VERSION),))
            version = str(VERSION)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return version


def tables(conn, schema="main", kind="table"):
    """Return the table (kind: or view) names of a schema."""
    return [row[0] for row in conn.execute(f"SELECT name FROM {schema}.sqlite_master WHERE type = ?", (kind,))]


# --- labels base (session-labels) -----------------------------------------------------------------------------

PEER_FAIL_TTL = 600  # s a cached failure of the lookup of a peer plugin stays valid
PLUGINS_FILE = "~/.claude/plugins/installed_plugins.json"


def _peer_lookup(plugin, cli):
    """Ask `claude plugin list --json` for the CLI of an enabled plugin; return its path, or ''."""
    try:
        out = subprocess.run(["claude", "plugin", "list", "--json"], capture_output=True, text=True, timeout=10)
        entries = json.loads(out.stdout) if out.returncode == 0 else []
        for entry in entries:
            if entry["id"].split("@")[0] == plugin and entry.get("enabled"):
                path = os.path.join(entry.get("readFromFolder") or entry["installPath"], "bin", cli)
                return path if os.path.isfile(path) else ""
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return ""


def peer_cli(conn, plugin, cli, envvar):
    """Return the path of the CLI `cli` of another plugin, or '' (absent). Order: $envvar when set (even to '': absent,
    no lookup); meta `cli.<plugin>` {path, at} while path is an executable file and installed_plugins.json is not newer
    than `at` (a failure {path: '', at} holds PEER_FAIL_TTL s); else `claude plugin list --json` (first enabled entry
    of the plugin; root = readFromFolder or installPath; <root>/bin/<cli>), stored in meta. No transaction is open
    during the call."""
    if envvar in os.environ:
        return os.environ[envvar]
    key, moment = f"cli.{plugin}", time.time()
    cached = get_meta(conn, key)
    if isinstance(cached, dict) and isinstance(cached.get("at"), (int, float)):
        path, at = cached.get("path") or "", cached["at"]
        if path:
            try:
                plugins = os.path.expanduser(PLUGINS_FILE)
                if (os.path.isfile(path) and os.access(path, os.X_OK)
                        and (not os.path.exists(plugins) or os.path.getmtime(plugins) <= at)):
                    return path
            except OSError:
                pass
        elif moment - at < PEER_FAIL_TTL:
            return ""
    path = _peer_lookup(plugin, cli)
    set_meta(conn, key, {"path": path, "at": moment})
    return path


def context_cli(conn):
    """Return the command of the session-labels CLI (see peer_cli), or ''."""
    return peer_cli(conn, "session-labels", "session-labels", "SESSION_LABELS_CLI")


def context(conn, *args):
    """Run the session-labels CLI; return its output (OSError when missing or failing)."""
    cli = context_cli(conn)
    if not cli:
        raise OSError("session-labels not found (plugin session-labels)")
    try:
        out = subprocess.run([cli, *args], capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired as exc:
        raise OSError(f"session-labels {args[0]}: timeout") from exc
    if out.returncode:
        raise OSError(out.stderr.strip() or f"session-labels {args[0]}: exit {out.returncode}")
    return out.stdout


def context_db(conn, hook=False):
    """Return the path of the session-labels base: the one kept in meta while it exists, else asked to its CLI
    (`session-labels db`, which creates it), or '' without the plugin. The kept path is asked again when the list
    of installed plugins is newer than meta context.db.at (a reinstall can move the data folder). hook: the kept path
    only, no CLI call."""
    kept = get_meta(conn, "context.db")
    if not (kept and os.path.isfile(kept)):
        kept = ""
    if kept and not hook:
        try:
            changed = os.stat(os.path.expanduser(PLUGINS_FILE)).st_mtime > float(get_meta(conn, "context.db.at") or 0)
        except (OSError, ValueError, TypeError):
            changed = False  # file absent: no check
        if not changed:
            return kept
    if hook:
        return kept
    try:
        path = context(conn, "db").strip()
    except OSError:
        return kept
    set_meta(conn, "context.db", path)
    set_meta(conn, "context.db.at", time.time())
    return path


def _detach(conn):
    if any(name == "ctx" for _seq, name, _path in conn.execute("PRAGMA database_list")):
        conn.execute("DETACH DATABASE ctx")


def _attach_base(conn, path):
    """Attach the session-labels base as `ctx`, read-only; return whether it has the views of the
    contract (else detached)."""
    try:
        conn.execute("ATTACH DATABASE ? AS ctx", (f"file:{urllib.parse.quote(path)}?mode=ro",))
        if set(LABELS_VIEWS) <= set(tables(conn, "ctx", "view")):
            return True
    except sqlite3.DatabaseError:
        pass
    _detach(conn)
    return False


def attach(conn, hook=False):
    """Attach the labels base as `ctx`, read-only, replacing the one attached. A base without
    the views (made by an older session-labels) is opened once by its CLI (`session-labels db` adds the views); an empty
    stand-in in memory without session-labels, or when the base cannot be opened or lacks a view. Call it outside a
    transaction. hook: never calls another plugin (meta path only, else the stand-in)."""
    _detach(conn)
    path = context_db(conn, hook)
    if path and _attach_base(conn, path):
        return
    if path and not hook and os.path.isfile(path):
        try:
            context(conn, "db")
        except OSError:
            pass
        else:
            if _attach_base(conn, path):
                return
    conn.execute("ATTACH DATABASE ':memory:' AS ctx")
    for statement in MEMORY_LABELS:
        conn.execute(statement)


def attached(conn):
    """Return whether the labels base is the one of session-labels (not an empty one in memory)."""
    return any(name == "ctx" and path for _seq, name, path in conn.execute("PRAGMA database_list"))


class transaction:
    """`with transaction(conn):` -> BEGIN IMMEDIATE (one writer at a time), COMMIT, or ROLLBACK on error."""

    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        self.conn.execute("BEGIN IMMEDIATE")
        return self.conn

    def __exit__(self, kind, *_):
        self.conn.execute("ROLLBACK" if kind else "COMMIT")


def now():
    """Return the current UTC ts."""
    return utc(datetime.datetime.now(datetime.timezone.utc).isoformat())


def insert_calls(conn, entries):
    """Insert journal entries {ts, session, agent, model, usage: counters, msg?: message id}; an entry whose msg is
    already in the journal is skipped (the first one collected is kept). Return per entry (inserted, session holding
    the call: its own when inserted, else the one of the row kept)."""
    query = (f"INSERT OR IGNORE INTO calls (ts, session, agent, model, {', '.join(COUNTERS)}, msg) "
             f"VALUES ({', '.join('?' * (5 + len(COUNTERS)))})")
    result = []
    for e in entries:
        session, msg = e.get("session") or "", e.get("msg") or ""
        if conn.execute(query, (utc(e.get("ts", "")), session, e.get("agent") or "", e.get("model") or "",
                                *(list(e.get("usage") or []) + [0] * 5)[:5], msg)).rowcount:
            result.append((True, session))
        else:
            row = conn.execute("SELECT session FROM calls WHERE msg = ?", (msg,)).fetchone() if msg else None
            result.append((False, row[0] if row else session))
    return result


def labels_at(conn, session, ts=None):
    """Return the labels {key: value} of a session valid at ts (None: the last ones), ended ones ('') included."""
    query = ("SELECT key, value FROM ctx.labels_v1 WHERE session = ?" + (" AND ts_from <= ?" if ts is not None else "")
             + " AND (ts_to IS NULL" + (" OR ? < ts_to)" if ts is not None else ")"))
    return dict(conn.execute(query, (session, ts, ts) if ts is not None else (session,)))


def load_cursors(conn, paths=None):
    """Return the cursors {transcript path: {offset, last, sums, hidden, ino, size}} (paths: only these ones)."""
    query = 'SELECT path, "offset", last, sums, hidden, ino, size FROM cursors'
    rows = conn.execute(query) if paths is None else conn.execute(
        f"{query} WHERE path IN ({', '.join('?' * len(paths))})", list(paths))
    return {path: {"offset": offset, "last": last, "sums": json.loads(sums), "hidden": json.loads(hidden),
                   "ino": ino, "size": size}
            for path, offset, last, sums, hidden, ino, size in rows}


def _cursor_rows(cursors):
    return [(path, c.get("offset") or 0, c.get("last") or "",
             json.dumps(c.get("sums") or {}), json.dumps(c.get("hidden") or {}),
             c.get("ino") or 0, c.get("size") or 0)
            for path, c in cursors.items() if isinstance(c, dict)]


def save_cursors(conn, cursors, loaded=None):
    """Write the cursors that differ from loaded (a copy of load_cursors; None: all of them)."""
    loaded = loaded or {}
    old = {row[0]: row for row in _cursor_rows(loaded)}
    rows = [row for row in _cursor_rows(cursors) if old.get(row[0]) != row]
    conn.executemany("INSERT OR REPLACE INTO cursors (path, \"offset\", last, sums, hidden, ino, size) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?)", rows)


def get_meta(conn, key, default=None):
    """Return a meta value (JSON), or default."""
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    try:
        return json.loads(row[0]) if row else default
    except ValueError:
        return default


def set_meta(conn, key, value):
    """Set a meta value (JSON; None removes it)."""
    if value is None:
        conn.execute("DELETE FROM meta WHERE key = ?", (key,))
    else:
        conn.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, json.dumps(value)))


def sessions_of(conn, task):
    """Return the sessions labelled with a task (key of task-status)."""
    return [row[0] for row in conn.execute("SELECT DISTINCT session FROM ctx.labels_v1 WHERE key = 'task' AND value = ?",
                                           (task,))]


def totals(conn, task):
    """Return ({phase: {model: counters}}, same for the passes after the first one, same for the calls of the subagents)
    of a task (phase _unknown: calls to split between phases, see dispatch.py; no phase label: _none; orchestrator =
    usage - agents, hidden calls included)."""
    usage, rework, agents = {}, {}, {}
    rows = conn.execute(
        f"SELECT phase, model, pass > 1, agent NOT IN ('', '_hidden'), {', '.join(f'SUM({c})' for c in COUNTERS)} "
        "FROM attributed WHERE session IN (SELECT session FROM ctx.labels_v1 WHERE key = 'task' AND value = ?) "
        "AND task = ? GROUP BY phase, model, pass > 1, agent NOT IN ('', '_hidden') ORDER BY MIN(id)", (task, task))
    for phase, model, again, sub, *values in rows:
        phase = phase or "_none"  # call of the task with no phase label: out of any phase, as _none
        for target in [usage] + ([rework] if again else []) + ([agents] if sub else []):
            current = target.setdefault(phase, {}).setdefault(model, [0] * 5)
            target[phase][model] = [a + b for a, b in zip(current, values)]
    return usage, rework, agents


def transcript_titles(paths):
    """Return {main transcript: its last custom title} of transcript paths (subagents left out)."""
    paths = [p for p in paths if "/subagents/" not in p and os.path.isfile(p)]
    titles = {}
    for start in range(0, len(paths), 200):
        out = subprocess.run(["grep", "-H", "-F", "custom-title", *paths[start:start + 200]],
                             capture_output=True, text=True).stdout
        for line in out.splitlines():
            path, _, data = line.partition(".jsonl:")
            try:
                entry = json.loads(data)
            except ValueError:
                continue
            if isinstance(entry, dict) and entry.get("type") == "custom-title":
                titles[path + ".jsonl"] = entry.get("customTitle") or ""
    return titles


if __name__ == "__main__":
    # store.py [state dir]: create the base if needed (RuntimeError for a base of an older schema)
    connect(sys.argv[1] if len(sys.argv) > 1 else state_dir()).close()
