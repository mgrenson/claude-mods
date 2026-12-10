#!/usr/bin/env python3
"""Resolver session-name of session-labels: labels of a session from its name (title) and its cwd.

Usage: session_name.py resolve   {session, cwd, title, transcript} on stdin -> {labels: {...}} (also imported)

Conf: the layout (layout.py, layout.conf of the config dir); without it the resolver gives nothing.
Labels given: area, project, task, file, subject, phase (it reads no label). Needs grep on the PATH (reads the
transcript). No call to task-status.
- name `<area>/<project>/<task> : [<phase> - ]<subject>` or `<area>/<project> : <subject>` (layout.parse_name; former
  `[<task>] <project> : ...` too) of a known project -> area, project (`<area>/<project>`), subject, phase; with a
  task: task (`<project key>/<item>`) and file = its item file (open, else archived); without a task: file = the item
  file of the project closest to the subject (name, 1st `# ` title) among the ones the session read (path in the
  transcript: absolute, with ~ or relative to the cwd), and its task
- else, cwd in a project folder or an attached folder -> area, project; file = the only item file of the project
  read in the session, and its task
"""
import json
import os
import re
import subprocess
import sys
import unicodedata

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
import layout  # noqa: E402

STOP = {"de", "du", "des", "la", "le", "les", "et", "en", "au", "aux", "un", "une", "pour", "sur", "the"}
config_dir = layout.config_dir


def words(text):
    """Return the significant words of a text, lowercase and without accents."""
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return [w for w in re.split(r"[^a-z0-9]+", text) if len(w) > 1 and w not in STOP]


def label(path):
    """Return the first H1 of a markdown file."""
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read(20000)
    except (OSError, UnicodeDecodeError):
        return ""
    return next((line[2:].strip() for line in text.splitlines() if line.startswith("# ")), "")


def stem(path):
    return os.path.splitext(os.path.basename(path))[0]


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


def resolve(payload, conf=None):
    """Return {labels: {...}} of a session {cwd, title, transcript}, or {}. conf: a layout.Layout (default: load())."""
    lay = layout.load() if conf is None else conf
    if not lay:
        return {}
    cwd, transcript = payload.get("cwd") or "", payload.get("transcript") or ""
    name = layout.parse_name(payload.get("title") or "")
    project = lay.project(layout.name_ref(name)) if name else None
    if project:
        key = f"{project.area}/{project.name}"
        labels = {"area": project.area, "project": key, "subject": name["subject"]}
        if name["phase"]:
            labels["phase"] = name["phase"]
        if name["item"]:
            labels["task"] = f"{key}/{name['item']}"
            path = lay.item_file(labels["task"])
        else:
            files = lay.item_files(key, archived=True)
            read = read_files(files, transcript, cwd)
            path = fuzzy([f for f in files if f in read], name["subject"])
    else:
        project, _attached = lay.locate(cwd)
        if not project:
            return {}
        key = f"{project.area}/{project.name}"
        labels = {"area": project.area, "project": key}
        read = sorted(read_files(lay.item_files(key), transcript, cwd))
        path = read[0] if len(read) == 1 else None
    if path:
        info = lay.key_of(path)
        labels["file"] = path
        if info and info["task"] and "task" not in labels:
            labels["task"] = info["task"]
    return {"labels": labels}


if __name__ == "__main__":
    try:
        data = json.loads(sys.stdin.read() or "{}")
        result = resolve(data) if sys.argv[1:2] == ["resolve"] else {}
    except Exception as exc:  # noqa: BLE001 - a resolver never breaks the caller
        result = {"error": f"{type(exc).__name__}: {exc}"}
    print(json.dumps(result))
