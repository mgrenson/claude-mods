#!/usr/bin/env python3
"""session-labels-odoo: labels and state of the Odoo sessions (client, task, worktree, version) - JSON in, JSON out.

Usage: odoo_labels.py resolve  {session, cwd, title, transcript} -> {labels: {project, task?, activity?, subject?, file?}}
                               or {} (resolver of session-labels, resolvers.conf)
       odoo_labels.py state    --labels '<json>'  -> {client, taskId?, version?, flow?, worktree?, branch?, links} or {}
                               (not an Odoo session, or no --labels); reads only the labels project and task
       odoo_labels.py config-dir  -> prints the config dir (plain text; exit 1 when it cannot be used)

Conf: odoo.conf of the config dir ($SESSION_LABELS_ODOO_CONFIG, else `<plugin data dir>/config`; the former
~/.config/session-labels-odoo is moved there on first use; example odoo.conf.example), one
`<key> <value>` per line (`#` comment lines, unknown keys ignored; no conf or no `task` -> inactive):
  task        task file of a task, placeholders {client} and {task_id}, glob allowed
              (e.g. ~/odoo/clients/{client}/tasks/{task_id}-*.md); the part before {client} = folder of the clients
  archive     notes of a closed task (same placeholders, repeatable): task files too
  worktree    folder of the task worktree (placeholder {task_id}, glob allowed): a session in it is bound to the task
  session     regex on the session name, named groups `client` and `task_id` (optional group: session without task,
              e.g. ^(?:\\[(?P<task_id>\\d+)\\]\\s*)?(?P<client>[a-z0-9-]+)\\s*:), the rest of the name after the match
              being `<activity> - <subject>`, `<activity>` or `<subject>`
  activity    regex of the known activities (e.g. ^(analysis|implementation|review pull/\\d+)$): the part of the rest
              before ` - ` (or the whole rest) is the label `activity` when it matches, else the whole rest is
              `subject`; without it: `<a> - <s>` with a task -> activity / subject, a rest alone -> activity with a
              task, subject without one
  project     project of a client, label `project` (default odoo/{client}); label task = <project>/<task_id>
  task_url    link of a task (default https://www.odoo.com/odoo/project.task/{task_id})
  client_file file of a client holding `- VAR : value` lines (placeholder {client}, e.g. ~/odoo/clients/{client}/README.md)
  client_var  `<name> <VAR>`: value of VAR in client_file given as <name> (repeatable; `version` -> 18.0 from odoo18;
              `repo` -> `<org>/<repo>` of the GitHub `origin` of the first folder of a comma list, e.g. ADDONS_PATH)
Task (find_task, importable by other scripts): from the session name, else from the cwd (worktree).
Resolve: client (and task) from the name, else the worktree, else the cwd under the folder of a client.
State: client and task from the labels project / task; branch of the worktree while it exists; writes nothing.
"""
import glob
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import plugin_data  # noqa: E402

KEYS = {"task", "archive", "worktree", "session", "activity", "project", "task_url", "client_file", "client_var"}
RAW = {"session", "activity", "task_url", "client_var"}  # values without ~ expansion
TASK_URL = "https://www.odoo.com/odoo/project.task/{task_id}"
GITHUB_RE = re.compile(r"^(?:git@github\.com:|ssh://git@github\.com/|https://(?:[^@/]+@)?github\.com/)([\w.-]+/[\w.-]+?)(?:\.git)?/?$")
_warned = []


def config_dir():
    """Return the config dir: $SESSION_LABELS_ODOO_CONFIG, else `<plugin data dir>/config` (the former
    $XDG_CONFIG_HOME/session-labels-odoo is moved there on first use). When it cannot be used: one warning on stderr
    and os.devnull (no conf = inactive plugin)."""
    folder = os.environ.get("SESSION_LABELS_ODOO_CONFIG")
    if folder:
        return folder
    legacy = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "session-labels-odoo")
    try:
        return plugin_data.settings_dir("session-labels-odoo", legacy)
    except OSError as exc:
        if not _warned:
            _warned.append(True)
            print(f"session-labels-odoo: cannot use the config dir, the plugin stays inactive: "
                  f"{exc.strerror or exc}", file=sys.stderr)
        return os.devnull


def conf_path():
    return os.path.join(config_dir(), "odoo.conf")


def conf(path=None):
    """Return the settings of odoo.conf: {key: value}, `archive` as a list, `client_var` as {name: VAR}; {} without
    conf or `task`."""
    settings = {"archive": [], "client_var": {}}
    try:
        with open(path or conf_path(), encoding="utf-8") as f:
            lines = [line.strip().split(None, 1) for line in f if line.strip() and not line.startswith("#")]
    except OSError:
        return {}
    for key, value in (p for p in lines if len(p) == 2 and p[0] in KEYS):
        value = value.strip() if key in RAW else os.path.expanduser(value.strip())
        if key == "archive":
            settings["archive"].append(value)
        elif key == "client_var":
            name, _, var = value.partition(" ")
            if var.strip():
                settings["client_var"][name] = var.strip()
        else:
            settings[key] = value
    if "task" not in settings:
        return {}
    settings.setdefault("project", "odoo/{client}")
    settings.setdefault("task_url", TASK_URL)
    return settings


def pattern_re(pattern):
    """Return the regex of a path pattern: {client} and {task_id} captured, * = any name part."""
    out = ""
    for part in re.split(r"(\{client\}|\{task_id\}|\*)", pattern):
        out += {"{client}": r"(?P<client>[^/]+)", "{task_id}": r"(?P<task_id>\d+)", "*": r"[^/]*"}.get(part, re.escape(part))
    return out


def fill(pattern, client="*", task_id="*"):
    """Return a pattern with its placeholders replaced."""
    return pattern.replace("{client}", client).replace("{task_id}", task_id)


def read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return ""


def parse(path, settings):
    """Return (client, task_id) of a task file or archived notes, or (None, None)."""
    for pattern in [settings["task"]] + settings["archive"]:
        m = re.fullmatch(pattern_re(pattern), path or "")
        if m and "client" in m.groupdict() and "task_id" in m.groupdict():
            return m.group("client"), m.group("task_id")
    return None, None


def clients_dir(settings):
    """Return the folder of the clients (part of `task` before {client}, ending with /)."""
    return settings["task"].split("{client}")[0]


def is_client(client, settings):
    return bool(client) and os.path.isdir(clients_dir(settings) + client)


def find_task(cwd, name, settings=None):
    """Return (client, task_id) of a session, from its name else its cwd, or (None, None)."""
    settings = conf() if settings is None else settings
    if not settings:
        return None, None
    m = settings.get("session") and re.match(settings["session"], name or "")
    if m and m.groupdict().get("task_id") and is_client(m.group("client"), settings):
        return m.group("client"), m.group("task_id")
    if settings.get("worktree") and cwd:
        m = re.match(pattern_re(settings["worktree"]) + r"(?:/|$)", cwd)
        if m:
            for path in sorted(glob.glob(fill(settings["task"], task_id=m.group("task_id")))):
                client, task_id = parse(path, settings)
                if client:
                    return client, task_id
    return None, None


def resolve(payload, settings=None):
    """Return the labels of a session from its name, else its worktree, else its cwd: {labels: {...}} or {}."""
    settings = conf() if settings is None else settings
    if not settings:
        return {}
    title, cwd = (payload.get("title") or "").strip(), payload.get("cwd") or ""
    client = task_id = None
    labels = {}
    m = settings.get("session") and re.match(settings["session"], title)
    if m and is_client(m.group("client"), settings):
        client, task_id = m.group("client"), m.groupdict().get("task_id")
        labels.update(activity_subject(title[m.end():].strip(), task_id, settings))
    if not client:
        client, task_id = find_task(cwd, "", settings)
    if not client and cwd:
        m = re.match(re.escape(clients_dir(settings)) + r"([^/]+)(?:/|$)", os.path.realpath(cwd) + "/")
        client = m.group(1) if m and is_client(m.group(1), settings) else None
    if not client:
        return {}
    project = fill(settings["project"], client)
    labels["project"] = project
    if task_id:
        labels["task"] = f"{project}/{task_id}"
        path = task_file(client, task_id, settings=settings)
        if path:
            labels["file"] = path
    return {"labels": {k: v for k, v in labels.items() if v}}


def task_file(client, task_id, settings=None):
    """Return the task file of a task, or None."""
    settings = conf() if settings is None else settings
    if not (settings and client and task_id):
        return None
    files = sorted(glob.glob(fill(settings["task"], client, task_id)))
    return files[0] if files else None


def task_worktree(task_id, settings=None):
    """Return the worktree of a task, or None."""
    settings = conf() if settings is None else settings
    if not settings.get("worktree"):
        return None
    found = sorted(p for p in glob.glob(fill(settings["worktree"], task_id=task_id)) if os.path.isdir(p))
    return found[0] if found else None


def git_branch(folder):
    """Return the current branch of a worktree, or ''."""
    out = subprocess.run(["git", "-C", folder, "branch", "--show-current"], capture_output=True, text=True)
    return out.stdout.strip()


def github_repo(folder):
    """Return `<org>/<repo>` of the GitHub `origin` of a folder, or ''."""
    out = subprocess.run(["git", "-C", os.path.expanduser(folder), "remote", "get-url", "origin"], capture_output=True, text=True)
    m = GITHUB_RE.match(out.stdout.strip()) if out.returncode == 0 else None
    return m.group(1) if m else ""


def activity_subject(rest, task_id, settings):
    """Return the labels activity / subject of the rest of a session name (see `activity` in the docstring)."""
    head, sep, tail = (part.strip() for part in rest.partition(" - "))
    known = settings.get("activity")
    if known:
        if re.search(known, head):
            return {"activity": head, **({"subject": tail} if sep and tail else {})}
        return {"subject": rest} if rest else {}
    if task_id and sep:
        return {"activity": head, "subject": tail}
    return ({"activity": rest} if task_id else {"subject": rest}) if rest else {}


def client_vars(client, settings):
    """Return {name: value} of the client_var lines found in the client file ('- VAR : value')."""
    text = read(fill(settings["client_file"], client)) if settings.get("client_file") else ""
    found = {}
    for name, var in settings["client_var"].items():
        m = re.search(rf"^-\s*{re.escape(var)}\s*:\s*(\S+)", text, re.M)
        if m:
            found[name] = m.group(1)
    if "version" in found:  # odoo18 / saas-17.4 / 17.0 -> 18.0 / 17.4 / 17.0
        version = re.sub(r"^\D+", "", found["version"])
        found["version"] = f"{version}.0" if version.isdigit() else version or found["version"]
    if "repo" in found:  # /a/psbe-acme,/a/psbe-acme/sub -> odoo-ps/psbe-acme (dropped without a GitHub origin)
        found["repo"] = github_repo(found["repo"].split(",")[0])
        if not found["repo"]:
            del found["repo"]
    return found


def client_of(project, settings):
    """Return the client of a label project (template `project` of the conf), or None."""
    m = re.fullmatch(re.escape(settings["project"]).replace(re.escape("{client}"), r"(?P<client>[^/]+)"), project or "")
    return m.group("client") if m and is_client(m.group("client"), settings) else None


def state(labels, settings=None):
    """Return what an Odoo session shows (client, task, worktree, branch, client vars, links) from its labels, or {}."""
    settings = conf() if settings is None else settings
    client = client_of(labels.get("project"), settings) if settings else None
    if not client:
        return {}
    out = {"client": client, **client_vars(client, settings), "links": []}
    project = fill(settings["project"], client)
    task = labels.get("task") or ""
    task_id = task[len(project) + 1:] if task.startswith(project + "/") else ""
    if task_id.isdigit():
        out["taskId"] = task_id
        url = fill(settings["task_url"], client, task_id)
        out["links"].append({"label": "Task", "href": url, "text": f"#{task_id}"})
        worktree = task_worktree(task_id, settings)
        if worktree:
            out["worktree"] = worktree
            out["branch"] = git_branch(worktree)
    return out


def main(argv):
    action = argv[0] if argv else ""
    if action == "state":
        args = dict(zip(argv[1::2], argv[2::2]))
        labels = json.loads(args["--labels"]) if "--labels" in args else {}
        return state(labels if isinstance(labels, dict) else {})
    data = json.loads(sys.stdin.read() or "{}")
    return resolve(data) if action == "resolve" else {}


if __name__ == "__main__":
    if sys.argv[1:2] == ["config-dir"]:
        folder = config_dir()
        if folder == os.devnull:
            print("config-dir: the config dir cannot be used (see the warning above)", file=sys.stderr)
            sys.exit(1)
        print(folder)
        sys.exit(0)
    try:
        result = main(sys.argv[1:])
    except Exception as exc:  # never break a resolver, a pane or a report
        result = {"error": f"{type(exc).__name__}: {exc}"}
    print(json.dumps(result))
