#!/usr/bin/env python3
"""plugin-backup: saves the state of the other plugins through their own CLI.

Each plugin registers itself (`register --name N --cli PATH [--after A,B]`, or `$.pluginBackup.register` from a module).
Its CLI offers `<cli> export DIR` and `<cli> import DIR [--apply]` (TSV files; without --apply: report only).

  register --name N --cli PATH [--after A,B]   register (empty --cli: remove)
  run [--due] [--dir D]                        export every registered plugin into <backupDir>/<name> (default dir: <data dir>/backups)
  restore DIR [--apply]                        import the sub-folders of DIR, in the order given by `after`
  list [--json]                                registered plugins and state of the last run
  link [--dir D] [--force]                     write the shim D/plugin-backup (default ~/.local/bin); run once from Claude's Bash tool
  timer install|remove|status [--time HH:MM] [--dry-run]
                                               daily `run --due` without a session: systemd user timer (Linux, default 12:00)
                                               or launchd agent (macOS); runs the shim if present, else this plugin's bin/
  db                                           print the path of the base

plugin-backup writes only its own base; it never touches another plugin's base, it only runs their CLI.
The base is plugin-backup.db in the Claude Code plugin data dir (`$PLUGIN_BACKUP_DB` overrides it); the former
$XDG_STATE_HOME/plugin-backup is moved there on first use. An unusable data dir: one stderr line, exit 1.
Options (userConfig): backupDir (default: <plugin data>/backups = the data dir of the plugin, the same dir as the base), afterCommand
(default: none). The data dir is deleted by `claude plugin uninstall` unless --keep-data: copy the backups off the
machine with afterCommand (a git commit + push, an rsync...). afterCommand is retried by `run --due` until it exits 0
(meta after.pending). Nothing here ever raises into a session: an unusable backup folder or a failing afterCommand is
reported in the output and the exit code.
"""
import datetime
import fcntl
import json
import os
import plistlib
import sqlite3
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import options  # noqa: E402
import plugin_data  # noqa: E402

VERSION = 1
EXPORT_TIMEOUT = 300  # seconds per child CLI call (export, import)
AFTER_TIMEOUT = 300  # seconds for afterCommand


class StateDirError(OSError):
    """The state dir cannot be created or written."""


def legacy_dir():
    """Return the former state dir (before the plugin data dir)."""
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(base, "plugin-backup")


def state_dir():
    """Return the state dir (created) of the base: the Claude Code plugin data dir, where the former dir is moved on
    first use. StateDirError when it is not writable."""
    try:
        folder = plugin_data.ensure("plugin-backup", legacy_dir())
    except OSError as exc:
        raise StateDirError(f"cannot use the state dir {legacy_dir()}: {exc.strerror or exc}") from exc
    if not os.access(folder, os.W_OK):
        raise StateDirError(f"state dir {folder} is not writable")
    return folder


def db_path():
    """Return the path of the base: $PLUGIN_BACKUP_DB, else plugin-backup.db in the plugin data dir (state_dir)."""
    if os.environ.get("PLUGIN_BACKUP_DB"):
        return os.environ["PLUGIN_BACKUP_DB"]
    return os.path.join(state_dir(), "plugin-backup.db")


def timer_log_path():
    """Return the path of the launchd log: timer.log in the plugin data dir (not created; the legacy dir while the
    plugin is not installed, as plugin_data.data_dir does)."""
    return os.path.join(plugin_data.data_dir("plugin-backup", legacy_dir()), "timer.log")


def connect():
    """Open the base (created on the fly); a base of another version is refused."""
    path = db_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    conn.execute("CREATE TABLE IF NOT EXISTS plugins(name TEXT PRIMARY KEY, cli TEXT NOT NULL, after TEXT NOT NULL DEFAULT '', "
                 "registered TEXT NOT NULL)")
    conn.execute("CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT)")
    conn.execute("INSERT OR IGNORE INTO meta VALUES('version', ?)", (str(VERSION),))
    conn.commit()
    version = conn.execute("SELECT value FROM meta WHERE key = 'version'").fetchone()[0]
    if version != str(VERSION):
        raise RuntimeError(f"base version {version}, expected {VERSION}")
    return conn


def meta_get(conn, key):
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else ""


def meta_set(conn, key, value):
    conn.execute("INSERT OR REPLACE INTO meta VALUES(?, ?)", (key, value))
    conn.commit()


def names(value):
    """Return the list of names of an `after` value: comma separated, or a JSON list."""
    value = (value or "").strip()
    if value.startswith("["):
        try:
            return [str(n).strip() for n in json.loads(value) if str(n).strip()]
        except ValueError:
            pass
    return [n.strip() for n in value.strip("[]").split(",") if n.strip()]


def parse_args(rest, spec):
    """Return (positional, options): spec maps each option to True (takes a value) or False (flag)."""
    positional, found, i = [], {}, 0
    while i < len(rest):
        arg = rest[i]
        if arg in spec:
            if spec[arg]:
                i += 1
                if i >= len(rest):
                    raise ValueError(f"{arg} needs a value")
                found[arg] = rest[i]
            else:
                found[arg] = True
        elif arg.startswith("--"):
            raise ValueError(f"unknown option {arg}")
        else:
            positional.append(arg)
        i += 1
    return positional, found


DATA_DIR_WORD = "<plugin data>"  # start of the option backupDir replaced by the data dir of the plugin


def backup_dir(override=None):
    """Return the backup folder: --dir, else the option backupDir (`~` and a leading DATA_DIR_WORD expanded; empty:
    the default), default <state_dir()>/backups. StateDirError when the data dir is needed and unusable."""
    chosen = override or options.get("backupDir").strip() or f"{DATA_DIR_WORD}/backups"
    if chosen == DATA_DIR_WORD or chosen.startswith(DATA_DIR_WORD + "/"):
        chosen = state_dir() + chosen[len(DATA_DIR_WORD):]
    return os.path.abspath(os.path.expanduser(chosen))


def today():
    return datetime.date.today().isoformat()


def registered(conn):
    """Return the registered plugins as dicts (name, cli, after (list), registered), sorted by name."""
    rows = conn.execute("SELECT name, cli, after, registered FROM plugins ORDER BY name").fetchall()
    return [{"name": n, "cli": c, "after": names(a), "registered": r} for n, c, a, r in rows]


def child(argv, out, cwd=None, env=None, timeout=EXPORT_TIMEOUT):
    """Run a child command, print its output to `out`; return its exit code (124: timeout, 127: not runnable)."""
    try:
        run = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, cwd=cwd, env=env)
    except subprocess.TimeoutExpired:
        print(f"  timeout after {timeout} s", file=out)
        return 124
    except OSError as exc:
        print(f"  {exc}", file=out)
        return 127
    for text in (run.stdout, run.stderr):
        if text.strip():
            print("\n".join("  " + line for line in text.rstrip().splitlines()), file=out)
    return run.returncode


# --- register ---------------------------------------------------------------------------------------------------

def register(conn, rest, out):
    """`register --name N --cli PATH [--after A,B]`: add or replace; an empty --cli removes."""
    _p, opts = parse_args(rest, {"--name": True, "--cli": True, "--after": True})
    name = (opts.get("--name") or "").strip()
    if not name or "--cli" not in opts:
        raise ValueError("usage: register --name N --cli PATH [--after A,B]")
    cli = opts["--cli"].strip()
    if not cli:
        conn.execute("DELETE FROM plugins WHERE name = ?", (name,))
        conn.commit()
        print(f"removed {name}", file=out)
        return 0
    after = ",".join(names(opts.get("--after")))
    conn.execute("INSERT OR REPLACE INTO plugins VALUES(?, ?, ?, ?)",
                 (name, cli, after, datetime.datetime.now().isoformat(timespec="seconds")))
    conn.commit()
    print(f"registered {name}", file=out)
    return 0


# --- run ---------------------------------------------------------------------------------------------------------

def run(conn, rest, out):
    """`run [--due] [--dir D]`: export every plugin into <dir>/<name>. Exit 1 when one failed.

    --due: exports only once a day (meta run.day, set when every plugin succeeded, so a failure is retried next time).
    A plugin whose cli is gone is skipped, not a failure. afterCommand runs when every plugin succeeded (and there is
    at least one); meta after.pending stays set until it exits 0, and `--due` retries it the same day without
    exporting again. A backup folder that cannot be created: one line, exit 1, run.day not set. One run at a time
    (lock file beside the base): a second one returns at once."""
    _p, opts = parse_args(rest, {"--due": False, "--dir": True})
    # one run at a time (sessions started together): the lock is released when the process ends
    lock = open(db_path() + ".lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        print("another run in progress", file=out)
        return 0
    try:
        return run_locked(conn, opts, out)
    finally:
        lock.close()


def usable_folder(opts, out):
    """Return the backup folder (created), or None after one line in `out` when it cannot be used."""
    try:
        folder = backup_dir(opts.get("--dir"))
        os.makedirs(folder, exist_ok=True)
        if not os.access(folder, os.W_OK):
            raise PermissionError(f"{folder} is not writable")
    except OSError as exc:
        print(f"backup folder unusable, run skipped: {exc}", file=out)
        return None
    return folder


def run_after(conn, folder, out):
    """Run afterCommand in `folder` when configured; after.pending is cleared only when it exits 0 (or is not
    configured). Return 0, or 1 when it failed."""
    command = options.get("afterCommand").strip()
    if not command:
        meta_set(conn, "after.pending", "")
        return 0
    meta_set(conn, "after.pending", "1")
    print("== afterCommand", file=out)
    code = child(["sh", "-c", command], out, cwd=folder, env={**os.environ, "PLUGIN_BACKUP_DIR": folder},
                 timeout=AFTER_TIMEOUT)
    if code:
        print(f"  afterCommand failed (exit {code}), retried by the next `run --due`", file=out)
        return 1
    meta_set(conn, "after.pending", "")
    return 0


def run_locked(conn, opts, out):
    if "--due" in opts and meta_get(conn, "run.day") == today():
        if meta_get(conn, "after.pending") != "1":
            print("already done today", file=out)
            return 0
        folder = usable_folder(opts, out)
        return 1 if folder is None else run_after(conn, folder, out)
    plugins = registered(conn)
    if not plugins:
        print("no plugin registered", file=out)
        return 0
    folder = usable_folder(opts, out)
    if folder is None:
        return 1
    failed = 0
    for plugin in plugins:
        print(f"== {plugin['name']}", file=out)
        cli = os.path.expanduser(plugin["cli"])
        if not os.path.exists(cli):
            # uninstalled plugin: not a failure, or it would block --due and afterCommand for good
            print(f"  cli not found: {cli} (skipped; `plugin-backup register --name {plugin['name']} --cli ''` "
                  "removes it)", file=out)
            continue
        target = os.path.join(folder, plugin["name"])
        os.makedirs(target, exist_ok=True)
        code = child([cli, "export", target], out)
        if code:
            print(f"  export failed (exit {code})", file=out)
            failed += 1
        else:
            write_descriptor(target, plugin)
    if failed:
        print(f"{failed} of {len(plugins)} plugin(s) failed", file=out)
        return 1
    meta_set(conn, "run.day", today())
    return run_after(conn, folder, out)


DESCRIPTOR = "plugin-backup.json"


def write_descriptor(target, plugin):
    """Write <target>/plugin-backup.json (name, cli relative to the plugin root as bin/<file>, after) so a restore
    works before the registry is filled; rewritten only when its content changes."""
    data = {"name": plugin["name"], "cli": "bin/" + os.path.basename(plugin["cli"]), "after": plugin["after"]}
    text = json.dumps(data, sort_keys=True, indent=1) + "\n"
    path = os.path.join(target, DESCRIPTOR)
    try:
        with open(path) as handle:
            if handle.read() == text:
                return
    except OSError:
        pass
    write_atomic(path, text.encode())


def installed_plugins():
    """Return the parsed `claude plugin list --json` (a list), or [] on any error (timeout 30 s). Tests replace it."""
    try:
        done = subprocess.run(["claude", "plugin", "list", "--json"], capture_output=True, text=True, timeout=30)
        data = json.loads(done.stdout) if done.returncode == 0 else []
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return []
    return data if isinstance(data, list) else []


def installed_root(name):
    """Return the root folder of the enabled installed plugin `name` (first match), else ''."""
    for entry in installed_plugins():
        if isinstance(entry, dict) and str(entry.get("id", "")).split("@")[0] == name and entry.get("enabled"):
            return entry.get("readFromFolder") or entry.get("installPath") or ""
    return ""


def descriptor(folder):
    """Return the dict of <folder>/plugin-backup.json, or None when absent or unreadable."""
    try:
        with open(os.path.join(folder, DESCRIPTOR)) as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("name") and data.get("cli") else None


# --- restore -----------------------------------------------------------------------------------------------------

def order(plugins):
    """Return the plugins sorted so each follows the ones in its `after` (names not in `plugins` ignored; a cycle
    is broken at the first name in alphabetical order)."""
    by_name = {p["name"]: p for p in plugins}
    done, result = set(), []

    def visit(name, stack):
        if name in done or name in stack:
            return
        for dep in sorted(d for d in by_name[name]["after"] if d in by_name):
            visit(dep, stack | {name})
        done.add(name)
        result.append(by_name[name])

    for name in sorted(by_name):
        visit(name, frozenset())
    return result


def restore(conn, rest, out):
    """`restore DIR [--apply]`: import each sub-folder of DIR matching a registered plugin, or holding a
    plugin-backup.json whose plugin is installed (registry wins), `after` order."""
    positional, opts = parse_args(rest, {"--apply": False})
    if len(positional) != 1:
        raise ValueError("usage: restore DIR [--apply]")
    folder = os.path.abspath(os.path.expanduser(positional[0]))
    if not os.path.isdir(folder):
        raise ValueError(f"{folder}: not a folder")
    known = {p["name"]: p for p in registered(conn)}
    present = sorted(n for n in os.listdir(folder) if os.path.isdir(os.path.join(folder, n)))
    failed = 0
    plugins, unknown = [], []
    for name in present:
        if name in known:
            plugins.append(known[name])
            continue
        info = descriptor(os.path.join(folder, name))
        if not info:
            unknown.append(name)
            continue
        root = installed_root(name)
        if not root:
            print(f"== {name}\n  skipped: plugin {name} not installed", file=out)
            failed += 1
            continue
        plugins.append({"name": name, "cli": os.path.join(root, info["cli"]), "after": names(",".join(map(str, info.get("after") or [])))})
    for plugin in order(plugins):
        print(f"== {plugin['name']}", file=out)
        cli = os.path.expanduser(plugin["cli"])
        if not os.path.exists(cli):
            print(f"  cli not found: {cli} (skipped)", file=out)
            failed += 1
            continue
        argv = [cli, "import", os.path.join(folder, plugin["name"])] + (["--apply"] if "--apply" in opts else [])
        code = child(argv, out)
        if code:
            print(f"  import failed (exit {code})", file=out)
            failed += 1
    for name in unknown:
        print(f"== {name}\n  skipped: no registered plugin", file=out)
    if "--apply" not in opts:
        print("report only (--apply to import)", file=out)
    return 1 if failed else 0


# --- list / link -------------------------------------------------------------------------------------------------

def listing(conn, rest, out):
    """`list [--json]`: registered plugins, cli present or not, backup folder, last run day, afterCommand pending."""
    _p, opts = parse_args(rest, {"--json": False})
    try:
        folder = backup_dir()
    except StateDirError:
        folder = None  # data dir unusable: listed without a folder
    pending = meta_get(conn, "after.pending") == "1"
    plugins = [{**p, "present": os.path.exists(os.path.expanduser(p["cli"]))} for p in registered(conn)]
    last = meta_get(conn, "run.day")
    if "--json" in opts:
        print(json.dumps({"backupDir": folder, "lastRun": last, "afterPending": pending, "plugins": plugins}), file=out)
        return 0
    print(f"backup dir {folder or '-'}\nlast run {last or '-'}", file=out)
    if pending:
        print("afterCommand pending (retried by the next `run --due`)", file=out)
    for p in plugins:
        after = ",".join(p["after"]) or "-"
        print(f"{p['name']}  {p['cli']}  after={after}  cli {'present' if p['present'] else 'MISSING'}", file=out)
    if not plugins:
        print("no plugin registered", file=out)
    return 0


SHIM = r'''#!/bin/sh
# plugin-backup shim (written by `plugin-backup link`): finds the installed plugin at each call
c="${XDG_CACHE_HOME:-$HOME/.cache}/plugin-backup/cli"; p=$(cat "$c" 2>/dev/null)
if [ ! -x "$p" ] || [ "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/plugins/installed_plugins.json" -nt "$c" ]; then
  p=$(claude plugin list --json 2>/dev/null | python3 -c 'import json,sys
for e in json.load(sys.stdin):
    if e.get("id","").split("@")[0]=="plugin-backup" and e.get("enabled"): print((e.get("readFromFolder") or e.get("installPath") or "")+"/bin/plugin-backup"); break' 2>/dev/null)
  [ -x "$p" ] || { echo "plugin-backup: plugin not installed (claude plugin list)" >&2; exit 127; }
  mkdir -p "${c%/*}" && printf %s "$p" >"$c"
fi
exec "$p" "$@"
'''
SHIM_MARKER = SHIM.splitlines()[1]


def link(rest, out):
    """`link [--dir D] [--force]`: writes the sh shim D/plugin-backup (temp file in D, renamed); replaces a symlink or a shim."""
    _p, opts = parse_args(rest, {"--dir": True, "--force": False})
    directory = os.path.expanduser(opts.get("--dir") or os.environ.get("PLUGIN_BACKUP_LINK_DIR") or "~/.local/bin")
    target = os.path.join(directory, "plugin-backup")
    if os.path.lexists(target) and not os.path.islink(target) and not opts.get("--force"):
        try:
            with open(target, errors="replace") as handle:
                lines = handle.read().splitlines()
        except OSError:
            lines = []
        if len(lines) < 2 or lines[1] != SHIM_MARKER:
            print(f"plugin-backup link: {target} exists and is not a shim (--force to replace it)", file=sys.stderr)
            return 1
    os.makedirs(directory, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=directory, prefix=".plugin-backup-")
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


LAUNCHD_LABEL = "local.plugin-backup"
DEFAULT_TIME = "12:00"


def platform_name():
    """Platform of the timer: "linux", "darwin" or whatever `sys.platform` says (tests replace this function)."""
    return sys.platform


def run_system(argv):
    """Run systemctl / launchctl; return (exit code, output). Tests replace this function."""
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 127, str(exc)
    return done.returncode, (done.stdout + done.stderr).strip()


def timer_command():
    """Return the command the timer runs: the shim if it exists, else this plugin's bin/plugin-backup (realpath)."""
    directory = os.path.expanduser(os.environ.get("PLUGIN_BACKUP_LINK_DIR") or "~/.local/bin")
    shim = os.path.join(directory, "plugin-backup")
    if os.path.exists(shim):
        return shim, "shim"
    return os.path.join(os.path.dirname(os.path.realpath(__file__)), "bin", "plugin-backup"), "plugin bin"


def parse_time(value):
    """Return (hour, minute) of an HH:MM string, else ValueError."""
    parts = value.split(":")
    if len(parts) != 2 or not all(p.isdigit() and len(p) in (1, 2) for p in parts) or int(parts[0]) > 23 or int(parts[1]) > 59:
        raise ValueError(f"bad --time {value!r} (expected HH:MM, 00:00 to 23:59)")
    return int(parts[0]), int(parts[1])


def timer_files(kind):
    """Return {file name: path} of the files of the timer for `kind` (linux or darwin)."""
    if kind == "linux":
        base = os.environ.get("PLUGIN_BACKUP_TIMER_DIR") or os.path.join(
            os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "systemd", "user")
        return {n: os.path.join(base, n) for n in ("plugin-backup.service", "plugin-backup.timer")}
    base = os.environ.get("PLUGIN_BACKUP_TIMER_DIR") or os.path.expanduser("~/Library/LaunchAgents")
    return {f"{LAUNCHD_LABEL}.plist": os.path.join(base, f"{LAUNCHD_LABEL}.plist")}


def systemd_quote(text):
    """Quote a value for a systemd unit (spaces, quotes, backslashes, `%` specifiers)."""
    text = text.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    return f'"{text}"'


def timer_contents(kind, command, hour, minute):
    """Return {file name: bytes} of the files of the timer."""
    path = os.environ.get("PATH", "")
    if kind == "linux":
        service = ("[Unit]\nDescription=plugin-backup: daily backup of the plugins (run --due)\n\n"
                   f"[Service]\nType=oneshot\nEnvironment={systemd_quote('PATH=' + path)}\n"
                   f"ExecStart={systemd_quote(command)} run --due\n")
        timer = ("[Unit]\nDescription=plugin-backup daily timer\n\n"
                 f"[Timer]\nOnCalendar=*-*-* {hour:02d}:{minute:02d}:00\nPersistent=true\n\n"
                 "[Install]\nWantedBy=timers.target\n")
        return {"plugin-backup.service": service.encode(), "plugin-backup.timer": timer.encode()}
    log = timer_log_path()
    plist = {"Label": LAUNCHD_LABEL, "ProgramArguments": [command, "run", "--due"],
             "StartCalendarInterval": {"Hour": hour, "Minute": minute},
             "EnvironmentVariables": {"PATH": path}, "StandardOutPath": log, "StandardErrorPath": log}
    return {f"{LAUNCHD_LABEL}.plist": plistlib.dumps(plist)}


def write_atomic(path, data):
    """Write `data` to `path` through a temp file in the same folder, then os.replace."""
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=directory, prefix=".plugin-backup-")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.chmod(temp, 0o644)
        os.replace(temp, path)
    except BaseException:
        if os.path.exists(temp):
            os.unlink(temp)
        raise


def system_step(argv, out, check=True):
    """Run one systemctl / launchctl command through `run_system`; a failure raises RuntimeError when `check`."""
    code, output = run_system(argv)
    if code != 0 and check:
        raise RuntimeError(f"{' '.join(argv)} failed ({code}): {output}")
    return code, output


def timer(rest, out):
    """`timer install|remove|status [--time HH:MM] [--dry-run]`: daily `run --due` through systemd (Linux) or launchd (macOS)."""
    positional, opts = parse_args(rest, {"--time": True, "--dry-run": False})
    if len(positional) != 1 or positional[0] not in ("install", "remove", "status"):
        raise ValueError("usage: timer install|remove|status [--time HH:MM] [--dry-run]")
    action, dry = positional[0], "--dry-run" in opts
    hour, minute = parse_time(opts.get("--time", DEFAULT_TIME))
    platform = platform_name()
    kind = "linux" if platform.startswith("linux") else "darwin" if platform == "darwin" else ""
    if not kind:
        print(f"timer: not supported on {platform}", file=sys.stderr)
        return 2
    files = timer_files(kind)
    uid = os.getuid()
    plist = next(iter(files.values()))
    if kind == "linux":
        reload_cmd = ["systemctl", "--user", "daemon-reload"]
        install_cmds = [reload_cmd, ["systemctl", "--user", "enable", "--now", "plugin-backup.timer"]]
        remove_cmds = [["systemctl", "--user", "disable", "--now", "plugin-backup.timer"]]
        after_remove = [reload_cmd]
    else:
        bootout = ["launchctl", "bootout", f"gui/{uid}/{LAUNCHD_LABEL}"]
        install_cmds = [bootout, ["launchctl", "bootstrap", f"gui/{uid}", plist]]
        remove_cmds, after_remove = [bootout], []
    command, source = timer_command()

    if action == "status":
        print(f"platform {platform} ({'systemd user' if kind == 'linux' else 'launchd'})", file=out)
        for path in files.values():
            print(f"{path}  {'present' if os.path.exists(path) else 'absent'}", file=out)
        print(f"command {command} ({source})", file=out)
        probes = ([["systemctl", "--user", "is-enabled", "plugin-backup.timer"],
                   ["systemctl", "--user", "list-timers", "plugin-backup.timer", "--no-pager"]] if kind == "linux"
                  else [["launchctl", "print", f"gui/{uid}/{LAUNCHD_LABEL}"]])
        for probe in probes:
            code, output = run_system(probe)
            if kind == "darwin":
                lines = [l.strip() for l in output.splitlines() if l.strip().startswith(("state", "Hour", "Minute", "path"))]
                output = "\n".join(lines) if code == 0 else "not loaded"
            print(output or f"({' '.join(probe[:3])}: exit {code})", file=out)
        return 0

    if action == "install":
        contents = timer_contents(kind, command, hour, minute)
        for name, path in files.items():
            print(f"{'would write' if dry else 'write'} {path}", file=out)
            if dry:
                print(contents[name].decode(errors="replace").rstrip(), file=out)
        steps = install_cmds
    else:
        for path in files.values():
            print(f"{'would delete' if dry else 'delete'} {path}", file=out)
        steps = remove_cmds
    if dry:
        for argv in steps + (after_remove if action == "remove" else []):
            print(f"would run: {' '.join(argv)}", file=out)
        return 0

    if action == "install":
        for name, path in files.items():
            write_atomic(path, contents[name])
        if kind == "linux":
            steps_checked = [(install_cmds[0], True), (install_cmds[1], True)]
        else:
            steps_checked = [(bootout, False), (install_cmds[1], True)]
        if kind == "darwin":
            os.makedirs(os.path.dirname(timer_log_path()), exist_ok=True)
    else:
        steps_checked = [(c, False) for c in remove_cmds]
    for argv, check in steps_checked:
        system_step(argv, out, check)
    if action == "remove":
        for path in files.values():
            if os.path.exists(path):
                os.unlink(path)
        for argv in after_remove:
            system_step(argv, out, False)
    print(f"timer {action}: done ({platform}, {command})", file=out)
    return 0


def main(args, out=sys.stdout):
    if not args or args[0] in ("-h", "--help", "help"):
        print(__doc__, file=out)
        return 0
    command, rest = args[0], args[1:]
    if command == "link":
        return link(rest, out)
    if command == "timer":
        return timer(rest, out)
    if command not in ("register", "run", "restore", "list", "db"):
        raise ValueError(f"unknown command {command} (register, run, restore, list, link, timer, db)")
    conn = connect()
    try:
        if command == "db":
            print(db_path(), file=out)
            return 0
        return {"register": register, "run": run, "restore": restore, "list": listing}[command](conn, rest, out)
    finally:
        conn.close()


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except StateDirError as exc:
        print(f"plugin-backup: {exc}", file=sys.stderr)
        sys.exit(1)
    except (ValueError, OSError, sqlite3.Error, RuntimeError) as exc:
        print(f"plugin-backup: {exc}", file=sys.stderr)
        sys.exit(2)
