"""State of the tasks: plugin task-status, through its CLI only (JSON), never imported.

CLI: store.peer_cli ($TASK_STATUS_CLI, else meta `cli.task-status`, else `claude plugin list --json`); the base is
opened (short-lived connection, closed before the CLI runs) only when the variable and the in-process cache are empty.
  show(session)        -> state of the task of the session with its profile (profile_def), or {} without task
  tasks()              -> {tasks: {key: state}, files: {file: key}, profiles: {name: profile}} of every task (once
                          per process; reports, estimate of dispatch.py)
"""
import json
import os
import subprocess

import store

_TASKS = None
_CLI = None


def cli():
    """Return the command of the task-status CLI, or ''."""
    global _CLI
    if "TASK_STATUS_CLI" in os.environ:
        return os.environ["TASK_STATUS_CLI"]
    if _CLI is None:
        conn = store.connect(store.state_dir(), hook=True)  # no label base needed here
        try:
            _CLI = store.peer_cli(conn, "task-status", "task-status", "TASK_STATUS_CLI")
        finally:
            conn.close()
    return _CLI


def run(*args):
    """Run the task-status CLI; return its output (OSError when missing or failing, with its message)."""
    command = cli()
    if not command:
        raise OSError("task-status not found (plugin task-status)")
    try:
        out = subprocess.run([command, *args], capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired as exc:
        raise OSError(f"task-status {args[0]}: timeout") from exc
    if out.returncode:
        raise OSError((out.stderr.strip() or f"exit {out.returncode}").removeprefix("task-status: "))
    return out.stdout


def show(session):
    """Return the state of the task of a session (with profile_def), or {} (no task, or task-status missing)."""
    if not session or not cli():
        return {}
    return json.loads(run("show", "--json", "--session", session) or "{}")


def tasks():
    """Return {tasks: {key: state}, files: {file: key}, profiles} of every task ({} lists without task-status)."""
    global _TASKS
    if _TASKS is None:
        try:
            data = json.loads(run("list", "--full") or "{}") if cli() else {}
        except (OSError, ValueError):
            data = {}
        states = {st["key"]: st for st in data.get("tasks") or []}
        _TASKS = {"tasks": states, "files": {st["file"]: key for key, st in states.items() if st.get("file")},
                  "profiles": data.get("profiles") or {}}
    return _TASKS


def of_file(path):
    """Return (state, profile) of the task of a file, or (None, None)."""
    data = tasks()
    key = data["files"].get(os.path.realpath(path)) or data["files"].get(path)
    if not key:
        return None, None
    st = data["tasks"][key]
    return st, data["profiles"].get(st["profile"]) or {"name": st["profile"], "phases": []}
