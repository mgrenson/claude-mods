"""Token usage of every session, read from the transcripts into the journal (store.py), and totals of a task.

Journal: table `calls`, one row per API call {ts, session, agent, model, 5 counters [input, cache 5 min, cache 1 h,
cache read, output], msg: message id}.
agent: '' for the main session, '<agent type>:<agent id>' for a subagent (subagents/agent-<id>.jsonl next to the
transcript), '_hidden' for the calls missing from the transcripts (auto mode classifier, titles...): difference
between the `cost-state` line a session writes when it ends (/clear, exit; cumulative) and its transcripts.
Collection (collect): each transcript is read from a byte cursor (table `cursors`): only the calls written since the
last reading are added; calls and cursors of a session are written in one transaction, which also holds the reading
(several collectors at once: pane, quota, hooks, export). A call is journaled once (message id unique, the first
one collected kept): a forked session copies the calls of its parent, a fork subagent starts with the call of its
parent, a rewritten transcript is read again from its start.

Totals of a task (track, from `collect_usage.py pane`): the session and the earlier sessions of the task are collected (the
earlier ones grow after a /clear: their `cost-state` comes then), then the token totals per phase and model (`usage`,
`rework` for the passes after the first one, `agents` for the calls of the subagents) are summed from the journal by
the labels task / phase / pass of the sessions (written by task-status, see store.py).
"""
import copy
import datetime
import glob
import json
import os
import time

import store

# transcripts of the sessions (CLAUDE_CONFIG_DIR, as Claude Code)
PROJECTS = os.path.join(os.path.expanduser(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude"), "projects")
FIELDS = ["inputTokens", "cacheCreationEphemeral5mInputTokens", "cacheCreationEphemeral1hInputTokens",
          "cacheReadInputTokens", "outputTokens"]  # cost-state modelUsage, in counters order


def counters(usage):
    """Return the 5 counters of a message usage: [input, cache 5 min, cache 1 h, cache read, output]."""
    created = usage.get("cache_creation_input_tokens") or 0
    detail = usage.get("cache_creation") or {}
    one_hour = detail.get("ephemeral_1h_input_tokens") or 0
    five_min = detail.get("ephemeral_5m_input_tokens") or (created - one_hour)
    return [usage.get("input_tokens") or 0, five_min, one_hour,
            usage.get("cache_read_input_tokens") or 0, usage.get("output_tokens") or 0]


def add(sums, model, values):
    """Add 5 counters to sums[model]."""
    total = sums.setdefault(model, [0] * 5)
    for i, value in enumerate(values):
        total[i] += value


def read_calls(path, cursor):
    """Return (calls, last cost-state or None, new cursor) of the complete lines written in a transcript since
    cursor {offset, last, ino, size} (other cursor keys are kept). The file is read again from its start when it is
    shorter than offset or when its inode differs from the known one (replaced file); the new cursor holds the inode
    and the size seen.

    A response spans several lines (one per content block) with the same message id: counted once."""
    offset, last = cursor.get("offset", 0), cursor.get("last", "")
    try:
        with open(path, "rb") as f:
            st = os.fstat(f.fileno())  # same file as the read below
            if st.st_size < offset or (cursor.get("ino") and cursor["ino"] != st.st_ino):  # rewritten / replaced: again
                offset, last = 0, ""
            f.seek(offset)
            chunk = f.read()
    except OSError:
        return [], None, cursor
    end = chunk.rfind(b"\n") + 1  # a partial last line is read next time
    calls, cost_state = [], None
    for line in chunk[:end].splitlines():
        if b'"usage"' not in line and b'"cost-state"' not in line:  # neither a call nor a cost-state: not parsed
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if entry.get("type") == "cost-state":
            cost_state = entry
            continue
        message = entry.get("message") if entry.get("type") == "assistant" else None
        if not isinstance(message, dict) or not message.get("usage") or message.get("model") == "<synthetic>":
            continue
        if message.get("id") == last:
            continue
        last = message.get("id", "")
        calls.append({"ts": entry.get("timestamp", ""), "model": message.get("model", ""),
                      "usage": counters(message["usage"]), "msg": last})
    return calls, cost_state, {**cursor, "offset": offset + end, "last": last,
                                   "ino": st.st_ino, "size": st.st_size}


def agent_label(path):
    """Return '<agent type>:<agent id>' of a subagent transcript."""
    agent_id = os.path.basename(path)[len("agent-"):-len(".jsonl")]
    try:
        with open(path[:-len(".jsonl")] + ".meta.json", encoding="utf-8") as f:
            agent_type = json.load(f).get("agentType", "")
    except (OSError, ValueError):
        agent_type = ""
    return f"{agent_type}:{agent_id}" if agent_type else agent_id


def hidden_calls(cost_state, cursor):
    """Return {model: counters} of the calls of a session not counted yet: its cost-state minus its transcripts and
    the hidden calls already counted (cursor keys `sums`, `hidden`, updated)."""
    sums, hidden, delta = cursor.setdefault("sums", {}), cursor.setdefault("hidden", {}), {}
    for model, usage in (cost_state.get("modelUsage") or {}).items():
        target = [max(0, (usage.get(field) or 0) - seen) for field, seen in zip(FIELDS, sums.get(model, [0] * 5))]
        values = [max(0, t - h) for t, h in zip(target, hidden.get(model, [0] * 5))]
        if any(values):
            delta[model] = values
            add(hidden, model, values)
    return delta


def session_id(path):
    """Return the session id of a transcript path (main transcript or subagent)."""
    parts = path.split("/")
    return parts[-3] if len(parts) >= 3 and parts[-2] == "subagents" else os.path.splitext(parts[-1])[0]


def sources(transcript):
    """Return [(path, agent)] of a session: main transcript, then its subagents."""
    return [(transcript, "")] + [(path, agent_label(path)) for path in
                                 sorted(glob.glob(f"{transcript[:-len('.jsonl')]}/subagents/agent-*.jsonl"))]


def record(conn, transcript, cursors):
    """Journal the calls of a session (main transcript, subagents, hidden calls) written since the last reading
    (cursors updated); return the number of rows added.

    A call already in the journal (same message id) is skipped; the sums of the cursor (estimate of the hidden calls)
    count it only when another session holds it: the cost-state of a forked session includes the calls of its
    parent, while a fork subagent or a transcript read again repeats calls of the session already counted."""
    session = session_id(transcript)
    added, cost_state = 0, None
    for path, agent in sources(transcript):
        calls, found, cursors[path] = read_calls(path, cursors.get(path) or {})  # a new dict: main read after
        cost_state = found if path == transcript and found else cost_state
        entries = [{"ts": call["ts"], "session": session, "agent": agent, "model": call["model"],
                    "usage": call["usage"], "msg": call["msg"]} for call in calls]
        for call, (inserted, holder) in zip(calls, store.insert_calls(conn, entries)):
            added += inserted
            if inserted or holder != session:
                add(cursors[transcript].setdefault("sums", {}), call["model"], call["usage"])
    if cost_state:
        ts = datetime.datetime.fromtimestamp(os.path.getmtime(transcript), datetime.timezone.utc).isoformat()
        hidden = [{"ts": ts, "session": session, "agent": "_hidden", "model": model, "usage": values}
                  for model, values in hidden_calls(cost_state, cursors[transcript]).items()]
        added += sum(inserted for inserted, _holder in store.insert_calls(conn, hidden))
    return added


def grew(transcript, cursors):
    """Tell if a session wrote something since its last reading (main transcript or a subagent)."""
    for path, _agent in sources(transcript):
        try:
            st = os.stat(path)
        except OSError:
            continue
        cursor = cursors.get(path) or {}
        if cursor.get("ino") and cursor["ino"] != st.st_ino:
            return True
        if st.st_size != (cursor.get("size") or cursor.get("offset", 0)):
            return True
    return False


def transcripts():
    """Return the main transcripts of every session, most recent first."""
    found = []
    for path in glob.glob(f"{PROJECTS}/*/*.jsonl"):
        try:
            found.append((os.path.getmtime(path), path))
        except OSError:
            continue
    return [path for _mtime, path in sorted(found, reverse=True)]


def collect(conn, paths=None, budget=None):
    """Journal the calls written since the last reading of the given main transcripts (None: every session, most
    recent first); stop after budget seconds. Return True when every session that grew was read.

    One transaction per session (reading included): a long collection never blocks the other writers."""
    start = time.monotonic()
    paths = transcripts() if paths is None else [p for p in dict.fromkeys(paths) if p and os.path.isfile(p)]
    known = store.load_cursors(conn)
    for transcript in paths:
        if not grew(transcript, known):
            continue
        if budget is not None and time.monotonic() - start > budget:
            return False
        with store.transaction(conn):
            names = [path for path, _agent in sources(transcript)]
            cursors = store.load_cursors(conn, names)
            loaded = copy.deepcopy(cursors)
            record(conn, transcript, cursors)
            store.save_cursors(conn, cursors, loaded)
    return True


def track(conn, transcript, task):
    """Journal the new calls of the sessions of a task (the current one, and the earlier ones that grew); return
    {usage, rework, agents} of the task ({phase: {model: counters}}; agents: calls of the subagents)."""
    session = session_id(transcript) if transcript else ""
    earlier = [row[0] for sid in store.sessions_of(conn, task) if sid != session
               for row in conn.execute("SELECT path FROM cursors WHERE path LIKE ?", (f"%/{sid}.jsonl",))]
    collect(conn, ([transcript] if transcript else []) + earlier)
    usage, rework, agents = store.totals(conn, task)
    return {"usage": usage, "rework": rework, "agents": agents}
