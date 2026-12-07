#!/usr/bin/env python3
"""Resolver session-name of session-labels: labels of a session from its name (title) and its cwd.

Usage: session_name.py resolve   {session, cwd, title, transcript} on stdin -> {labels: {...}} (also imported)

Conf: names.conf of the session-labels config dir (config_dir(): $SESSION_LABELS_CONFIG, else
`<plugin data dir>/config/`, moved from ~/.config/session-labels on first use; example names.conf.example), one
`<head> <root> <folder>` per line (exactly 3 words, `#` comment lines; e.g. `notes notes ~/notes`,
`work shared ~/work`). Without the file the resolver gives nothing.
Labels given: project, subject, file (it reads no label). Needs grep on the PATH (reads the transcript).
Name `<head> : [<theme> - ]<subject>` -> project=<root>[/<theme>], subject; theme = folder of that name under
<folder> (else the slug of <theme>), or the first folder of the cwd under <folder>.
No such name: cwd under <folder> -> project=<root>[/<first folder of the cwd>].
file: .md of the theme folder (then of <folder> itself) whose name is the subject (`plan-` prefix left out), else the
one sharing the most words with the subject among the ones whose path (absolute, with ~ or relative to the cwd)
appears in the transcript (the session read them); no name: the only .md of the theme folder read in the transcript.
With a file, project = <root>/<folders of the file>
(the task-status resolver gives the project of a task, with a higher priority). No call to task-status.
Skipped: CLAUDE.md, README.md, hidden and archive folders, nested git repositories.
"""
import json
import os
import re
import subprocess
import sys
import unicodedata

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
import plugin_data  # noqa: E402

STOP = {"de", "du", "des", "la", "le", "les", "et", "en", "au", "aux", "un", "une", "pour", "sur", "the"}
SKIP = {"CLAUDE.md", "README.md"}
ARCHIVES = {"archives", "archive"}
_warned = []


def config_dir():
    """Return the config dir: $SESSION_LABELS_CONFIG, else `<plugin data dir>/config` (the former
    $XDG_CONFIG_HOME/session-labels is moved there on first use). When it cannot be used: one warning on stderr and a
    path under which no file exists (= no config file)."""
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


def entries(path=None):
    """Return [(head, root, folder)] of names.conf."""
    try:
        with open(path or os.path.join(config_dir(), "names.conf"), encoding="utf-8") as f:
            lines = [line.split() for line in f if line.strip() and not line.lstrip().startswith("#")]
    except OSError:
        return []
    return [(p[0], p[1].strip("/"), os.path.realpath(os.path.expanduser(p[2]))) for p in lines if len(p) == 3]


def words(text):
    """Return the significant words of a text, lowercase and without accents."""
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return [w for w in re.split(r"[^a-z0-9]+", text) if len(w) > 1 and w not in STOP]


def slug(text):
    return "-".join(re.split(r"[^a-z0-9]+", unicodedata.normalize("NFKD", text).encode("ascii", "ignore")
                             .decode().lower())).strip("-")


def label(path):
    """Return the first H1 of a markdown file."""
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read(20000)
    except (OSError, UnicodeDecodeError):
        return ""
    return next((line[2:].strip() for line in text.splitlines() if line.startswith("# ")), "")


def candidates(folder, recursive=True):
    """Return the .md files of a folder, outside hidden or archive folders and nested git repositories."""
    found = []
    for base, dirs, files in os.walk(folder):
        if not recursive:
            dirs[:] = []
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in ARCHIVES
                         and not os.path.exists(f"{base}/{d}/.git"))
        found += [f"{base}/{name}" for name in sorted(files) if name.endswith(".md") and name not in SKIP]
    return found


def stem(path):
    name = os.path.splitext(os.path.basename(path))[0]
    return name[5:] if name.startswith("plan-") else name


def fuzzy(files, subject):
    """Return the file sharing the most words with a subject (name, H1; unique best; at least 2
    words when the subject has several, unless all the words of the file name are in it), or None."""
    target = words(subject)

    def hit(word, file_words):
        return any(w == word or (min(len(w), len(word)) >= 4 and (w.startswith(word) or word.startswith(w)))
                   for w in file_words)

    scores = sorted(((sum(hit(w, words(os.path.basename(p) + " " + label(p))) for w in target), i)
                     for i, p in enumerate(files)), reverse=True)
    if scores and scores[0][0] and (len(scores) == 1 or scores[0][0] > scores[1][0]):
        best = files[scores[0][1]]
        if scores[0][0] >= min(2, len(target)) or all(hit(w, target) for w in words(stem(best))):
            return best
    return None


def read_files(files, transcript, cwd=""):
    """Return the files whose path appears in a transcript (absolute, with ~, or relative to the cwd)."""
    if not files or not transcript or not os.path.isfile(transcript):
        return set()
    home, forms = os.path.expanduser("~"), {}
    for path in files:
        for form in {path, os.path.realpath(path)}:
            forms[form] = path
            if form.startswith(home + os.sep):
                forms["~" + form[len(home):]] = path
            if cwd and form.startswith(os.path.realpath(cwd) + os.sep):
                forms[os.path.relpath(form, os.path.realpath(cwd))] = path
    out = subprocess.run(["grep", "-o", "-F", "-f", "/dev/stdin", transcript], input="\n".join(forms), capture_output=True,
                         text=True).stdout
    return {forms[m] for m in set(out.splitlines()) if m in forms}


def find_file(folders, subject, transcript, cwd=""):
    """Return the task file of a subject: exact name in the folders [(folder, recursive)], else the best match among
    the files of the folders read in the transcript, or None."""
    target, files = words(subject), []
    for folder, recursive in folders:
        found = candidates(folder, recursive)
        exact = [p for p in found if words(stem(p)) == target]
        if exact:
            return exact[0]
        files += [p for p in found if p not in files]
    read = read_files(files, transcript, cwd)
    return fuzzy([p for p in files if p in read], subject)


def file_project(path, root, folder):
    """Return the project of a file: <root>/<its folders> (archives skipped)."""
    rel = os.path.relpath(os.path.dirname(os.path.realpath(path)), folder)
    return "/".join([root] + [p for p in rel.split(os.sep) if p not in (".", *ARCHIVES)])


def locate(path, conf):
    """Return ((head, root, folder), theme folder or None) of a path under a folder of names.conf, or (None, None)."""
    path = os.path.realpath(path) if path else ""
    for entry in conf:
        folder = entry[2]
        if path == folder:
            return entry, None
        if path.startswith(folder + os.sep):
            first = path[len(folder) + 1:].split(os.sep)[0]
            return entry, f"{folder}/{first}" if os.path.isdir(f"{folder}/{first}") else None
    return None, None


def theme_dir(folder, name):
    """Return the folder under <folder> named like a theme, or None."""
    target = words(name)
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return None
    return next((f"{folder}/{d}" for d in names if os.path.isdir(f"{folder}/{d}") and words(d) == target), None)


def resolve(payload, conf=None):
    """Return {labels: {...}} of a session {cwd, title, transcript}, or {}."""
    conf = entries() if conf is None else conf
    title, transcript = (payload.get("title") or "").strip(), payload.get("transcript") or ""
    cwd_entry, cwd_theme = locate(payload.get("cwd") or "", conf)
    for head, root, folder in conf:
        m = re.match(rf"^{re.escape(head)}\s*:\s*(.+)$", title, re.I)
        if not m or (cwd_entry and cwd_entry[2] != folder):
            continue
        rest, theme_folder, theme = m.group(1).strip(), cwd_theme, ""
        part, sep, subject = rest.partition(" - ")
        if sep:
            named = theme_dir(folder, part)
            if named and (not theme_folder or os.path.realpath(named) == os.path.realpath(theme_folder)):
                theme_folder, rest = named, subject.strip()
            elif not named and not theme_folder:
                theme, rest = slug(part), subject.strip()
        theme = os.path.basename(theme_folder) if theme_folder else theme
        labels = {"project": f"{root}/{theme}" if theme else root, "subject": rest}
        folders = ([(theme_folder, True)] if theme_folder else []) + [(folder, False)]
        path = find_file(folders, rest, transcript, payload.get("cwd") or "")
        if path:
            labels.update(file=path, project=file_project(path, root, folder))
        return {"labels": labels}
    if not cwd_entry:
        return {}
    head, root, folder = cwd_entry
    labels = {"project": f"{root}/{os.path.basename(cwd_theme)}" if cwd_theme else root}
    read = sorted(read_files(candidates(cwd_theme), transcript, payload.get("cwd") or "")) if cwd_theme else []
    if len(read) == 1:
        labels.update(file=read[0], project=file_project(read[0], root, folder))
    return {"labels": labels}


if __name__ == "__main__":
    try:
        data = json.loads(sys.stdin.read() or "{}")
        result = resolve(data) if sys.argv[1:2] == ["resolve"] else {}
    except Exception as exc:  # noqa: BLE001 - a resolver never breaks the caller
        result = {"error": f"{type(exc).__name__}: {exc}"}
    print(json.dumps(result))
