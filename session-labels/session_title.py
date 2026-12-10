#!/usr/bin/env python3
"""Session name set by a hook (`session-labels title --hook`): the name of a session follows the grammar of layout.py
(`<area>/<project>/<task> : <phase> - <subject>`, without a task `<area>/<project> : <subject>`).

Hook SessionStart / UserPromptSubmit, synchronous: JSON on stdin {session_id, cwd, transcript_path, prompt?,
session_title?} -> {hookSpecificOutput: {hookEventName, sessionTitle}} on stdout when the name changes, nothing else.
Reads the base (labels) and the layout, writes nothing (the async `observe` hook notes the new title).

- a name outside the grammar (free name) is never touched
- no name, a prompt, cwd in a project of the layout: a task file of that project cited in the prompt (path absolute,
  with ~, relative to the cwd or to the project folder, `*` allowed, unique match) -> `<task key> : <phase> - <H1 of
  the file>`; else `<project key> : <start of the prompt>`; a prompt starting with `/` or `<` (command, tags): nothing
- a name of the grammar, labels of the session (the async observe of the previous prompts wrote them):
  - without a task, label `task` in the same project -> key added, subject kept
  - with a task, label `task` = that key and label `phase` (of another origin than the session-name resolver, which
    reads it from the name) changed -> phase replaced; a written phase that only details it (`review pull/7` for
    `review`) is kept
- phase of a task cited in the first prompt (the session holds no label yet): asked to the resolvers (as `resolve`,
  e.g. task-status) with the labels {task, file}; none (no resolver gives one, failure, timeout) -> no phase
- SessionStart (resume): the same as a later prompt, the phase asked to the resolvers (the labels of an old session
  may be out of date)
"""
import glob
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
import layout  # noqa: E402
import session_labels as sl  # noqa: E402

session_name = sl.session_name

SUBJECT_MAX = 50  # characters of a subject, cut at a word
PHASE_TIMEOUT = 3  # seconds for the resolvers asked for a phase
PATH_RE = re.compile(r"[^\s`'\"()<>\[\]{},;]+\.md\b")
DASHES = "-–—:"
TRAILING = session_name.STOP | {"a", "and", "or", "of", "to", "in", "with", "by", "ou", "avec", "dans", "par", "à"}


def clean(text, limit=SUBJECT_MAX):
    """Return a short subject: first line, markdown marks and extra spaces removed, lowercase, cut at a word (or a
    sentence end) within limit characters, no trailing stop word nor punctuation."""
    line = next((s for s in (text or "").splitlines() if s.strip()), "")
    line = re.sub(r"[`*_#>|]+", " ", line)
    line = re.sub(r"\s+", " ", line).strip().lower()
    end = re.search(r"[.?!](\s|$)", line)
    if end and end.start() >= 10:
        line = line[:end.start()]
    if len(line) > limit:
        cut = line[:limit + 1].rsplit(" ", 1)[0]
        line = cut if " " in line[:limit + 1] and len(cut) >= limit // 2 else line[:limit]
        words = line.split(" ")
        while len(words) > 1 and words[-1] in TRAILING:  # no dangling `de`, `and`...
            words.pop()
        line = " ".join(words)
    return line.strip(" " + DASHES + ".,;!?")


def title_subject(path, item):
    """Return the subject of a task file: its H1 without the item at its start (`1234 - x`, `[1234] x`,
    `Task 1234 - x`), cleaned; the item when the file has no H1."""
    h1 = session_name.label(path)
    m = re.match(rf"^(?:\S+\s+)?[\[(#]?{re.escape(item)}[\])]?\s*[{DASHES}]?\s*(.*)$", h1)
    return clean(m.group(1) if m and m.group(1) else h1) or item


def cited_file(prompt, cwd, lay, project):
    """Return (key_of info) of the one task file of a project cited in a prompt, or None."""
    base = [cwd, project.folder]
    found = {}
    for token in PATH_RE.findall(prompt or ""):
        token = token.lstrip("@")
        if os.path.isabs(os.path.expanduser(token)):
            candidates = [os.path.expanduser(token)]
        else:
            candidates = [os.path.join(b, token) for b in base if b]
        for pattern in candidates:
            for path in (glob.glob(pattern) if "*" in pattern or "?" in pattern else [pattern]):
                if not os.path.isfile(path):
                    continue
                info = lay.key_of(path)
                if info and info["task"] and info["project"] == f"{project.area}/{project.name}":
                    found[info["task"]] = info
    return next(iter(found.values())) if len(found) == 1 else None


def asked_phase(conn, session, cwd, key, path):
    """Return the phase the resolvers give for a task (labels {task, file}), or '' (none, failure, timeout, or the
    answer is about another task)."""
    payload = {"session": session, "cwd": cwd, "title": "", "transcript": "",
               "labels": {"task": key, **({"file": path} if path else {})}}
    listed = [(name, argv) for name, argv in sl.resolvers(conn=conn) if name != sl.BUILTIN]
    _answers, final = sl.ask(listed, payload, timeout=PHASE_TIMEOUT)
    if final.get("task", (key,))[0] not in ("", key):
        return ""
    return (final.get("phase") or ("", ""))[0]


def label_phase(held, key):
    """Return the phase label of a session working on a task (not the one the session-name resolver reads from the
    name), or ''."""
    if held.get("task", ("",))[0] != key:
        return ""
    value, origin = held.get("phase", ("", ""))
    return value if origin != sl.BUILTIN else ""


def same_phase(written, phase):
    return written == phase or written.startswith(phase + " ")


def propose(conn, payload, title, lay, event="UserPromptSubmit"):
    """Return the new session name, or None (no change). title: the current name ('' = none)."""
    session, cwd = payload.get("session_id") or "", payload.get("cwd") or ""
    if not title:
        prompt = (payload.get("prompt") or "").strip()
        if event != "UserPromptSubmit" or not prompt or prompt[0] in "/<":
            return None
        project, _attached = lay.locate(cwd)
        if not project:
            return None
        key = f"{project.area}/{project.name}"
        info = cited_file(prompt, cwd, lay, project)
        if info:
            phase = asked_phase(conn, session, cwd, info["task"], info["file"])
            return layout.format_name(key, title_subject(info["file"], info["item"]), info["item"], phase)
        subject = clean(prompt)
        return layout.format_name(key, subject) if subject else None
    name = layout.parse_name(title)
    project = lay.project(layout.name_ref(name)) if name else None
    if not project:
        return None
    key = f"{project.area}/{project.name}"
    held = sl.labels_at(conn, session) if session else {}
    if not name["item"]:
        task = held.get("task", ("",))[0]
        if not task.startswith(key + "/") or task.count("/") != 2:
            return None
        item = task.rsplit("/", 1)[1]
        phase = label_phase(held, task)
        new = layout.format_name(key, name["subject"], item, phase)
    else:
        task = f"{key}/{name['item']}"
        if event == "SessionStart":
            phase = asked_phase(conn, session, cwd, task, lay.item_file(task) or "")
        else:
            phase = label_phase(held, task)
        if not phase or same_phase(name["phase"], phase):
            return None
        new = layout.format_name(key, name["subject"], name["item"], phase)
    return new if new != title else None


def hook(conn, stdin, out):
    """title --hook: prints the hook answer when the name changes; silent otherwise."""
    try:
        payload = json.loads(stdin.read() or "{}")
    except ValueError:
        return
    if not isinstance(payload, dict):
        return
    event = payload.get("hook_event_name") or ("UserPromptSubmit" if "prompt" in payload else "SessionStart")
    if "session_title" in payload:
        title = payload.get("session_title") or ""
    else:
        title = sl.transcript_title(payload.get("transcript_path") or "") or sl.launch_name(sl.claude_process()[1])
    lay = layout.load()
    if not lay:
        return
    new = propose(conn, payload, title.strip(), lay, event)
    if new:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": event, "sessionTitle": new}}), file=out)
