#!/usr/bin/env python3
"""session-labels-odoo: what is Odoo specific in a session (task worktree, client vars, task link, start context).

Usage: odoo_labels.py resolve  {session, cwd, title, transcript} -> {labels: {project, task, file?}} or {}
                               (resolver of session-labels: only a cwd inside a task worktree, see Resolve)
       odoo_labels.py state    --labels '<json>'  -> {client, taskId?, version?, flow?, repo?, worktree?, branch?, links}
                               or {} (not an Odoo session, or no --labels); reads only the labels project and task
       odoo_labels.py context  SessionStart hook payload on stdin -> hook JSON with additionalContext, or nothing
       odoo_labels.py config-dir  -> prints the config dir (plain text; exit 1 when it cannot be used)

Conf: odoo.conf of the config dir ($SESSION_LABELS_ODOO_CONFIG, else `<plugin data dir>/config`; the former
~/.config/session-labels-odoo is moved there on first use; example odoo.conf.example), one `<key> <value>` per line
(`#` comment lines, unknown keys ignored; no conf or no known key -> inactive):
  worktree    folder of a task worktree (placeholder {task_id}, glob allowed): a session in it is bound to the task
  project     project of a client, label `project` (default odoo/{client}); label task = <project>/<task_id>
  task_url    link of a task (default https://www.odoo.com/odoo/project.task/{task_id})
  client_file file of a client holding `- VAR : value` lines (placeholder {client}); a client = a project of the layout
              or a client with this file
  client_var  `<name> <VAR>`: value of VAR in client_file given as <name> (repeatable). Known names: `version`
              (shown 18.0 from odoo18), `flow`, `repo` (first folder of a comma list, e.g. ADDONS_PATH: main repo of
              the client; shown as `<org>/<repo>` of its GitHub origin), `db` (DB of the client, default
              odoo<version>_<client>), `branch` (base branch of a repo shared between clients)
  stacked_base git config key holding the branch a task branch is stacked on (placeholder {branch}); none: not looked for
  worktree_hint  line added to the start context of a task with a worktree, e.g. the command giving its ports
              (placeholders {client}, {task_id}, {db}, {worktree})
Layout (task files, client folders): layout.py of the plugin session-labels, found through $SESSION_LABELS_ROOT
(authoritative, '' = none), else the sibling folder `session-labels`, else its installPath in installed_plugins.json;
without it: no task file, clients known by their client_file only.
Resolve: the session name names a project of the layout (other than the worktree client, or with a task) -> {}
(the resolver session-name decides); else a cwd inside a task worktree -> its task. Client of a worktree: the client
whose main repo (`repo`) is the git common dir of the worktree, the task file deciding between clients sharing a repo;
no repo match -> the only client with a task file of that id.
State: client and task from the labels project / task; branch of the worktree while it exists; writes nothing.
Context: task of the session from its name (transcript custom title, else `claude -n`) or worktree, else from the
labels of session-labels (`now`); prints worktree / branch / DB / base branch hints and the session name.
find_task(cwd, name), importable by other scripts: (client, task_id) from the session name, else the worktree.
"""
import glob
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import plugin_data  # noqa: E402

HERE = os.path.dirname(os.path.realpath(__file__))
KEYS = {"worktree", "project", "task_url", "client_file", "client_var", "stacked_base", "worktree_hint"}
RAW = {"task_url", "client_var", "stacked_base", "worktree_hint"}  # values without ~ expansion
TASK_URL = "https://www.odoo.com/odoo/project.task/{task_id}"
GITHUB_RE = re.compile(r"^(?:git@github\.com:|ssh://git@github\.com/|https://(?:[^@/]+@)?github\.com/)([\w.-]+/[\w.-]+?)(?:\.git)?/?$")
GIT_TIMEOUT = 3  # seconds per git call
NOW_TIMEOUT = 4  # seconds for `session-labels now` in the context hook
_warned = []
_layout = {}  # cache: module, root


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
    """Return the settings of odoo.conf: {key: value}, `client_var` as {name: VAR}; {} without conf or known key."""
    settings = {"client_var": {}}
    try:
        with open(path or conf_path(), encoding="utf-8") as f:
            lines = [line.strip().split(None, 1) for line in f if line.strip() and not line.startswith("#")]
    except OSError:
        return {}
    known = [p for p in lines if len(p) == 2 and p[0] in KEYS]
    for key, value in known:
        value = value.strip() if key in RAW else os.path.expanduser(value.strip())
        if key == "client_var":
            name, _, var = value.partition(" ")
            if var.strip():
                settings["client_var"][name] = var.strip()
        else:
            settings[key] = value
    if not known:
        return {}
    settings.setdefault("project", "odoo/{client}")
    settings.setdefault("task_url", TASK_URL)
    return settings


# --- layout of session-labels ----------------------------------------------------------------------------------

def session_labels_root():
    """Return the folder of the plugin session-labels (holding layout.py), or ''."""
    if "SESSION_LABELS_ROOT" in os.environ:
        return os.environ["SESSION_LABELS_ROOT"]
    sibling = os.path.join(os.path.dirname(HERE), "session-labels")
    if os.path.isfile(os.path.join(sibling, "layout.py")):
        return sibling
    try:
        with open(os.path.join(plugin_data.config_dir(), "plugins", "installed_plugins.json"), encoding="utf-8") as f:
            plugins = json.load(f).get("plugins", {})
        for key in sorted(plugins):
            if key.partition("@")[0] == "session-labels":
                for entry in plugins[key]:
                    root = entry.get("installPath") or ""
                    if os.path.isfile(os.path.join(root, "layout.py")):
                        return root
    except (OSError, ValueError, AttributeError, TypeError):
        pass
    return ""


def layout_module():
    """Return the module layout of session-labels, or None."""
    if "module" not in _layout:
        root, _layout["module"] = session_labels_root(), None
        if root and os.path.isfile(os.path.join(root, "layout.py")):
            sys.path.insert(1, root)
            try:
                import layout
                _layout["module"], _layout["root"] = layout, root
            except Exception:  # noqa: BLE001 - a broken peer: no layout
                pass
    return _layout["module"]


def layout_of(settings):
    """Return the Layout of session-labels (settings["_layout"] when set, e.g. tests), or None."""
    if "_layout" not in settings:
        module = layout_module()
        try:
            settings["_layout"] = module.load() if module else None
        except Exception:  # noqa: BLE001
            settings["_layout"] = None
    return settings["_layout"] or None


def parse_name(title):
    module = layout_module()
    return module.parse_name(title) if module and title else None


def name_ref(name):
    """Return the project reference of a parsed name: `<area>/<project>`, or the project as written (former name)."""
    return f"{name['area']}/{name['project']}" if name.get("area") else name["project"]


# --- clients and tasks -----------------------------------------------------------------------------------------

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


def project_key(client, settings):
    return fill(settings["project"], client)


def is_client(client, settings):
    """A client: a project of the layout (key from the `project` template) or a client with its client_file."""
    if not client or "/" in client:
        return False
    lay = layout_of(settings)
    if lay and lay.project(project_key(client, settings)):
        return True
    return bool(settings.get("client_file")) and os.path.isfile(fill(settings["client_file"], client))


def client_of(project, settings):
    """Return the client of a label project (template `project` of the conf), or None."""
    m = re.fullmatch(re.escape(settings["project"]).replace(re.escape("{client}"), r"(?P<client>[^/]+)"), project or "")
    return m.group("client") if m and is_client(m.group("client"), settings) else None


def clients(settings):
    """Return the clients with a client_file (sorted)."""
    if not settings.get("client_file"):
        return []
    rx = pattern_re(settings["client_file"])
    found = (re.fullmatch(rx, p) for p in glob.glob(fill(settings["client_file"], "*")))
    return sorted({m.group("client") for m in found if m and "client" in m.groupdict()})


def task_file(client, task_id, settings=None):
    """Return the task file of a task (layout of session-labels: open, else archived), or None."""
    settings = conf() if settings is None else settings
    lay = layout_of(settings) if settings and client and task_id else None
    return lay.item_file(f"{project_key(client, settings)}/{task_id}") if lay else None


def task_worktree(task_id, settings=None):
    """Return the worktree of a task, or None."""
    settings = conf() if settings is None else settings
    if not settings.get("worktree"):
        return None
    found = sorted(p for p in glob.glob(fill(settings["worktree"], task_id=task_id)) if os.path.isdir(p))
    return found[0] if found else None


def git(folder, *args):
    """Return the stdout of a git command in a folder ('' on failure)."""
    try:
        out = subprocess.run(["git", "-C", folder, *args], capture_output=True, text=True, timeout=GIT_TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.stdout.strip() if out.returncode == 0 else ""


def git_branch(folder):
    """Return the current branch of a worktree, or ''."""
    return git(folder, "branch", "--show-current")


def stacked_base(folder, branch, settings):
    """Return the branch a task branch is stacked on (git config key `stacked_base`), or '' (none, or gone from
    origin: merged and deleted)."""
    key = settings.get("stacked_base")
    base = git(folder, "config", "--get", key.replace("{branch}", branch)) if key and branch else ""
    return base if base and git(folder, "rev-parse", "-q", "--verify", f"refs/remotes/origin/{base}") else ""


def main_repo(folder):
    """Return the main repo (realpath) of a git worktree or repo, or ''."""
    common = git(folder, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if not common:
        return ""
    common = os.path.realpath(common)
    return os.path.dirname(common) if os.path.basename(common) == ".git" else common


def github_repo(folder):
    """Return `<org>/<repo>` of the GitHub `origin` of a folder, or ''."""
    m = GITHUB_RE.match(git(os.path.expanduser(folder), "remote", "get-url", "origin"))
    return m.group(1) if m else ""


def client_values(client, settings):
    """Return {name: raw value} of the client_var lines found in the client file ('- VAR : value')."""
    text = read(fill(settings["client_file"], client)) if settings.get("client_file") else ""
    found = {}
    for name, var in settings["client_var"].items():
        m = re.search(rf"^-\s*{re.escape(var)}\s*:\s*(\S+)", text, re.M)
        if m:
            found[name] = m.group(1)
    return found


def repo_dir(values):
    """Return the main repo folder of client values (first folder of `repo`), or ''."""
    first = (values.get("repo") or "").split(",")[0].strip()
    return os.path.realpath(os.path.expanduser(first)) if first else ""


def shown_version(raw):
    """odoo18 / saas-17.4 / 17.0 -> 18.0 / 17.4 / 17.0"""
    version = re.sub(r"^\D+", "", raw)
    return f"{version}.0" if version.isdigit() else version or raw


def client_vars(client, settings):
    """Return the client values as shown: version 18.0, repo `<org>/<repo>` (dropped without a GitHub origin)."""
    found = {k: v for k, v in client_values(client, settings).items() if k not in ("db", "branch")}
    if "version" in found:
        found["version"] = shown_version(found["version"])
    if "repo" in found:  # /a/psbe-acme,/a/psbe-acme/sub -> odoo-ps/psbe-acme
        found["repo"] = github_repo(found["repo"].split(",")[0])
        if not found["repo"]:
            del found["repo"]
    return found


def worktree_task(cwd, settings):
    """Return (worktree folder, task_id) of a cwd inside a task worktree, or (None, None)."""
    if not (settings.get("worktree") and cwd):
        return None, None
    path = os.path.realpath(cwd)
    for candidate in dict.fromkeys([cwd, path]):
        m = re.match(pattern_re(settings["worktree"]) + r"(?:/|$)", candidate)
        if m:
            return candidate[:m.end()].rstrip("/"), m.group("task_id")
    return None, None


def worktree_client(folder, task_id, settings):
    """Return the client of a task worktree: its main repo vs the `repo` of the clients, the task file deciding
    between clients sharing that repo; no repo match -> the only client with a task file of that id. Or None."""
    main = main_repo(folder)
    every = clients(settings)
    same = [c for c in every if main and repo_dir(client_values(c, settings)) == main]
    if len(same) == 1:
        return same[0]
    with_file = [c for c in (same or every) if task_file(c, task_id, settings)]
    return with_file[0] if len(with_file) == 1 else None


def name_task(title, settings):
    """Return (client, task_id or '') of a session name naming a client, or (None, None)."""
    name = parse_name(title)
    if not name:
        return None, None
    ref = name_ref(name)
    lay = layout_of(settings)
    found = lay.project(ref) if lay else None
    # the key of the project: from the layout, else as named (`<area>/<project>`), else a bare former name -> template
    key = f"{found.area}/{found.name}" if found else ref if "/" in ref else project_key(ref, settings)
    client = client_of(key, settings)
    return (client, name["item"] if name["item"].isdigit() else "") if client else (None, None)


def find_task(cwd, name, settings=None):
    """Return (client, task_id) of a session, from its name else its cwd (task worktree), or (None, None)."""
    settings = conf() if settings is None else settings
    if not settings:
        return None, None
    client, task_id = name_task(name, settings)
    if client and task_id:
        return client, task_id
    folder, task_id = worktree_task(cwd, settings)
    client = worktree_client(folder, task_id, settings) if folder else None
    return (client, task_id) if client else (None, None)


# --- resolver, state -------------------------------------------------------------------------------------------

def resolve(payload, settings=None):
    """Return the labels of a session in a task worktree {labels: {project, task, file?}}, or {}.
    A session name naming a project of the layout decides (resolver session-name): {} unless it names the client
    of the worktree without an item."""
    settings = conf() if settings is None else settings
    if not settings:
        return {}
    folder, task_id = worktree_task(payload.get("cwd") or "", settings)
    if not folder:
        return {}
    name = parse_name((payload.get("title") or "").strip())
    lay = layout_of(settings)
    named = lay.project(name_ref(name)) if name and lay else None
    client = worktree_client(folder, task_id, settings)
    if not client:
        return {}
    project = project_key(client, settings)
    if named and (name["item"] or f"{named.area}/{named.name}" != project):
        return {}
    labels = {"project": project, "task": f"{project}/{task_id}"}
    path = task_file(client, task_id, settings)
    if path:
        labels["file"] = path
    return {"labels": labels}


def state(labels, settings=None):
    """Return what an Odoo session shows (client, task, worktree, branch, client vars, links) from its labels, or {}."""
    settings = conf() if settings is None else settings
    client = client_of(labels.get("project"), settings) if settings else None
    if not client:
        return {}
    out = {"client": client, **client_vars(client, settings), "links": []}
    project = project_key(client, settings)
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


# --- session start context -------------------------------------------------------------------------------------

def transcript_title(transcript):
    """Return the last custom title written in a transcript, or ''."""
    if not transcript or not os.path.isfile(transcript):
        return ""
    title = ""
    with open(transcript, encoding="utf-8", errors="replace") as f:
        for line in f:
            if '"custom-title"' in line:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if entry.get("type") == "custom-title" and entry.get("customTitle"):
                    title = entry["customTitle"]
    return title


def launch_name(pid=None):
    """Return the `-n` / `--name` of the nearest `claude` ancestor process (Linux /proc), or ''."""
    pid = pid or os.getppid()
    while pid > 1:
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                argv = [a.decode(errors="replace") for a in f.read().split(b"\0") if a]
            with open(f"/proc/{pid}/stat") as f:
                pid = int(f.read().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            return ""
        if argv and os.path.basename(argv[0]) == "claude":
            for i, arg in enumerate(argv[1:-1], 1):
                if arg in ("-n", "--name"):
                    return argv[i + 1]
            return next((a.split("=", 1)[1] for a in argv if a.startswith("--name=")), "")
    return ""


def labels_now(session):
    """Return {title, labels} of a session from session-labels (`now`), or {}."""
    root = session_labels_root()
    script = os.path.join(root, "session_labels.py") if root else ""
    if not session or not os.path.isfile(script):
        return {}
    try:
        out = subprocess.run([sys.executable, script, "now", "--session", session, "--json"], capture_output=True,
                             text=True, timeout=NOW_TIMEOUT)
        found = json.loads(out.stdout) if out.returncode == 0 else {}
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def context_text(client, task_id, cwd, title, settings):
    """Return the start context of a session on an Odoo task (English, short)."""
    values = client_values(client, settings)
    repo, base = repo_dir(values), values.get("branch", "")
    worktree = task_worktree(task_id, settings)
    version = f" (version {shown_version(values['version'])})" if "version" in values else ""
    lines = [f"Odoo task {task_id} of client {client}{version}."]
    path = task_file(client, task_id, settings)
    if path:
        lines.append(f"Task file: {path}.")
    in_repo = bool(repo) and cwd and (os.path.realpath(cwd) + "/").startswith(repo + "/")
    if worktree:
        branch = git_branch(worktree)
        db = values.get("db") or f"odoo{values.get('version', '').removeprefix('odoo')}_{client}"
        lines.append(f"Task code: worktree {worktree}" + (f" (branch {branch})" if branch else "")
                     + " -> work and commit only there" + (f", never in the main repo {repo}" if repo else "") + ".")
        if settings.get("worktree_hint"):
            hint = fill(settings["worktree_hint"], client, task_id)
            lines.append(hint.replace("{db}", db).replace("{worktree}", worktree))
    elif in_repo:
        lines.append(f"WARNING: no worktree for this task, the session is in the main repo {repo}. Never commit on "
                     f"its default branch: switch to the task branch first (existing, or created from "
                     f"origin/{base or '<default branch>'}) or ask me.")
    stacked = stacked_base(worktree, git_branch(worktree), settings) if worktree else ""
    if stacked:
        lines.append(f"Task stacked on another branch: base branch of the task = {stacked} (not the repo default) -> "
                     f"PR to it (`gh pr create --base {stacked}`), diff, review, merge-base and fixup merges on "
                     f"`origin/{stacked}`.")
    elif base and (worktree or in_repo):
        lines.append(f"Repo shared between projects: base branch of the client = {base} (not the repo default) -> "
                     f"PR to it (`gh pr create --base {base}`), merge-base and fixup merges on `origin/{base}`.")
    if title:
        lines.append(f'Session name already set: "{title}" -> do not propose /rename unless the activity changes.')
    return "\n".join(lines)


def context(payload, settings=None):
    """SessionStart: return the hook JSON with the context of an Odoo session on a task, or ''."""
    settings = conf() if settings is None else settings
    if not settings or not isinstance(payload, dict):
        return ""
    cwd = payload.get("cwd") or ""
    title = transcript_title(payload.get("transcript_path") or "") or launch_name()
    client, task_id = find_task(cwd, title, settings)
    if not task_id:
        now = labels_now(payload.get("session_id") or "")
        labels = now.get("labels") or {}
        client = client_of(labels.get("project"), settings) if isinstance(labels, dict) else None
        task = labels.get("task") or "" if client else ""
        prefix = project_key(client, settings) + "/" if client else ""
        task_id = task[len(prefix):] if prefix and task.startswith(prefix) else ""
        task_id = task_id if task_id.isdigit() else ""
        title = title or now.get("title") or ""
    if not (client and task_id):
        return ""
    return json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart",
                                              "additionalContext": context_text(client, task_id, cwd, title, settings)}})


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
    if sys.argv[1:2] == ["context"]:  # never fails: the session must start anyway
        try:
            text = context(json.loads(sys.stdin.read() or "{}"))
        except Exception as exc:  # noqa: BLE001
            print(f"session-labels-odoo context: {type(exc).__name__}: {exc}", file=sys.stderr)
            text = ""
        if text:
            print(text)
        sys.exit(0)
    try:
        result = main(sys.argv[1:])
    except Exception as exc:  # never break a resolver, a pane or a report
        result = {"error": f"{type(exc).__name__}: {exc}"}
    print(json.dumps(result))
