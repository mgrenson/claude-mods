"""Usage totals of the base over a period (alias collect-usage).

Usage: collect_usage.py report [PROJECT...] [PERIOD] [--by KEYS] [--project PATHS] [--json]

Project (none = all): the report is placed in it and shows the level below (key item): its sub-projects
(ending in /), its tasks (column title: task-status title, cut) and "PROJECT (direct)" for its cost without
task. PROJECT may be shortened to its last segments when unique (bozar -> odoo/bozar). With --by, PROJECT
only filters (like --project).

Period (local days, bounds included; none = everything):
  --since DAY         from DAY to today
  --until DAY         from the first call to DAY
  --week [DAY]        ISO week holding DAY (default: this week)
  --month [MONTH]     MONTH (default: this month)
  DAY = YYYY-MM-DD or YYYYMMDD, MONTH = YYYY-MM or YYYYMM

Grouping and filter:
  --by KEYS           comma separated, default item:
                        item         level below the projects in argument (see above)
                        project[:N]  label project of the session (session-labels), or the parent of its
                                     label task when that one is under it (perso/x/y/<task> -> perso/x/y),
                                     first N levels only
                        task         label task (key of the task-status register)
                        file, phase, model ((none): sessions without task)
                        agent        main (orchestrator), type of the subagent, _hidden (calls missing
                                     from the transcripts: classifier, titles)
                        day, week, month
                      rows sorted by time keys, then by cost
  --project PATHS     comma separated, sub-projects included (odoo = odoo/*);
                      total and shares over them only
  --unassigned        sessions without task, task file nor project instead (cost, first and last call, title, cwd)
  --json              JSON output (adds rework: passes after the first one)

Amounts (prices.yaml):
  API prices in the currency of the options; once the quota ratio is calibrated, also subscription and % of the weekly quota
  (last ratio measured, meta quota.ratio)

Examples:
  collect-usage
  collect-usage odoo --month 2026-11
  collect-usage bozar --week
  collect-usage claude-mods --by item,month
  collect-usage --month 2026-11 --by project:2,file
  collect-usage --since 2026-11-01 --by week --project odoo
  collect-usage --month --unassigned
  collect-usage --week --by agent
"""
import argparse
import datetime
import json
import os

import collect_usage
import dispatch
import export
import status
import store

KEYS = ["item", "project", "task", "file", "phase", "model", "agent", "day", "week", "month"]
# agent of a call: '' -> main, '<type>:<id>' -> type, '_hidden' kept, id without type -> agent
AGENT = ("CASE WHEN a.agent = '' THEN 'main' WHEN a.agent = '_hidden' THEN '_hidden' WHEN instr(a.agent, ':') > 1 "
         "THEN substr(a.agent, 1, instr(a.agent, ':') - 1) ELSE 'agent' END")
TIME_KEYS = {"day", "week", "month"}
NONE = "(none)"
TITLE_WIDTH = 40  # title column of the text report, cut with …


def parse_by(text):
    """Return [(key, depth or None)] of a --by value; ValueError on an unknown key."""
    result = []
    for part in filter(None, (p.strip() for p in text.split(","))):
        name, _sep, depth = part.partition(":")
        if name not in KEYS or (depth and (name != "project" or not depth.isdigit() or int(depth) < 1)):
            raise ValueError(f"unknown key {part!r} (keys: item, project[:N], {', '.join(KEYS[2:])})")
        result.append((name, int(depth) if depth else None))
    if not result:
        raise ValueError("--by needs at least one key")
    return result


def day(text):
    """Return the date of YYYY-MM-DD or YYYYMMDD; ValueError otherwise."""
    digits = text.replace("-", "")
    if len(digits) != 8 or not digits.isdigit():
        raise ValueError(f"bad day {text!r} (YYYY-MM-DD or YYYYMMDD)")
    return datetime.date(int(digits[:4]), int(digits[4:6]), int(digits[6:]))


def month(text):
    """Return the first day of YYYY-MM or YYYYMM; ValueError otherwise."""
    digits = text.replace("-", "")
    if len(digits) != 6 or not digits.isdigit():
        raise ValueError(f"bad month {text!r} (YYYY-MM or YYYYMM)")
    return datetime.date(int(digits[:4]), int(digits[4:]), 1)


def period(args, today):
    """Return (since, until) dates (since None = from the first call) of the parsed arguments."""
    if args.week:
        start = day(args.week) if args.week != "today" else today
        start -= datetime.timedelta(days=start.weekday())
        return start, start + datetime.timedelta(days=6)
    if args.month:
        start = month(args.month) if args.month != "now" else today.replace(day=1)
        end = (start.replace(day=28) + datetime.timedelta(days=4)).replace(day=1) - datetime.timedelta(days=1)
        return start, end
    return (day(args.since) if args.since else None), (day(args.until) if args.until else today)


def bound(date):
    """Return the UTC ts of the local midnight starting a day."""
    return store.utc(datetime.datetime.combine(date, datetime.time()).astimezone().isoformat())


def project_of(project, task):
    """Return the project of a call: its label project, or the parent of its task key when finer (or alone)."""
    parent = task.rpartition("/")[0]
    return parent if parent and (not project or parent.startswith(project + "/")) else project


def item(project, task, paths):
    """Return the item of a call under the paths: its task or (direct) when its project is one of them, else the
    sub-project one level below (ending in /); "<path> (direct)" without task; at the root (no paths) the family, (none) without project."""
    base = max((p for p in paths if project == p or project.startswith(p + "/")), key=len, default="")
    if project == base:
        return (task or f"{base} (direct)") if base else NONE
    rest = project[len(base) + 1:] if base else project
    return f"{base}/{rest.split('/')[0]}/" if base else rest.split("/")[0] + "/"


def resolve(conn, names):
    """Return the project paths of the PROJECT arguments: a path or prefix of a known project as is, else the unique
    known project ending with it; ValueError when unknown or ambiguous."""
    known = set()
    for project, task in conn.execute("SELECT DISTINCT project, task FROM attributed"):
        parts = project_of(project, task).split("/")
        known.update("/".join(parts[:i]) for i in range(1, len(parts) + 1) if parts[0])
    result = []
    for name in parse_projects(",".join(names)):
        if name not in known:
            found = sorted(k for k in known if k.endswith("/" + name))
            if len(found) != 1:
                raise ValueError(f"ambiguous project {name!r}: {', '.join(found)}" if found
                                 else f"unknown project {name!r}")
            name = found[0]
        result.append(name)
    return result


def value(name, depth, day, project, path, phase, model, agent="", task="", paths=()):
    if name == "item":
        return item(project, task, paths)
    if name == "project":
        return "/".join(project.split("/")[:depth]) if project else NONE
    if name == "task":
        return task or NONE
    if name == "file":
        return export.short(path) if path else NONE
    if name == "week":
        year, week, _weekday = datetime.date.fromisoformat(day).isocalendar()
        return f"{year}-W{week:02d}"
    if name == "month":
        return day[:7]
    return {"day": day, "phase": phase or NONE, "model": model, "agent": agent}[name]


def parse_projects(text):
    """Return the project paths of a --project value (empty = all projects)."""
    return [p.strip().strip("/") for p in (text or "").split(",") if p.strip().strip("/")]


def selected(project, paths):
    """Tell if a project is one of the paths or under one of them (no paths = all)."""
    return not paths or any(project == p or project.startswith(p + "/") for p in paths)


def collect(conn, since, until, by, paths=()):
    """Return {key values: ({model: counters}, same for the passes after the first one)} of the period and projects
    (calls of phase _unknown split by the estimate of dispatch.py)."""
    lower = bound(since) if since else ""
    upper = bound(until + datetime.timedelta(days=1))
    agent = AGENT if "agent" in (name for name, _depth in by) else "''"  # one row per agent only when grouped by it
    query = (f"SELECT date(a.ts, 'localtime'), a.project, a.task, a.file, a.phase, a.pass > 1, a.model, {agent}, "
             f"{', '.join(f'SUM(a.{c})' for c in store.COUNTERS)} FROM attributed a "
             "WHERE a.ts >= ? AND a.ts < ? GROUP BY 1, 2, 3, 4, 5, 6, 7, 8")
    groups, shares = {}, {}
    for day, project, task, path, phase, again, model, kind, *counters in conn.execute(query, (lower, upper)):
        project = project_of(project, task)
        if not selected(project, paths):
            continue
        parts = {phase: counters}
        if phase == store.UNKNOWN and path:
            if path not in shares:
                shares[path] = dispatch.targets(path)
            parts = dispatch.split(counters, shares[path]) if shares[path] else parts
        for part, values in parts.items():
            keys = tuple(value(name, depth, day, project, path, part, model, kind, task, paths) for name, depth in by)
            for target in groups.setdefault(keys, ({}, {}))[:2 if again else 1]:
                target[model] = [a + b for a, b in zip(target.get(model, [0] * 5), values)]
    return groups


def build(conn, since, until, by, paths=()):
    """Return the report data: rows [{keys, api, reworkApi, pct?, sub?, reworkPct?, reworkSub?, share}], total,
    ratio {usdPerPct, pct, at} or None, unknown models, currency (amounts in it, see collect_usage.converter)."""
    prices, rate, month, currency = collect_usage.load_prices()
    ratio = store.get_meta(conn, "quota.ratio") or None
    amounts = collect_usage.converter((ratio or {}).get("usdPerPct"), rate, month)
    unknown = set()
    rows, total, rework_total = [], 0.0, 0.0
    for keys, (sums, rework) in collect(conn, since, until, by, paths).items():
        usd, rework_usd = collect_usage.cost(sums, prices, unknown), collect_usage.cost(rework, prices, unknown)
        total += usd
        rework_total += rework_usd
        rows.append({"keys": dict(zip((name for name, _depth in by), keys)), "usd": usd,
                     **amounts(usd), **amounts(rework_usd, "rework")})
    times = [name for name, _depth in by if name in TIME_KEYS]
    rows.sort(key=lambda r: ([r["keys"][name] for name in times], -r["usd"], list(r["keys"].values())))
    for row in rows:
        row["share"] = round(row.pop("usd") / total * 100, 1) if total else 0.0
    add_titles(rows)
    return {"since": since.isoformat() if since else None, "until": until.isoformat(),
            "by": [f"{name}:{depth}" if depth else name for name, depth in by], "projects": list(paths), "rows": rows,
            "total": {**amounts(total), **amounts(rework_total, "rework")},
            "ratio": ratio if (ratio or {}).get("usdPerPct") else None, "unknown": sorted(unknown), "currency": currency}


def add_titles(rows):
    """Set the title (task-status) of the rows whose item or task is a task."""
    names = [name for name in ("item", "task") if rows and name in rows[0]["keys"]]
    if not names:
        return
    tasks = status.tasks()["tasks"]
    for row in rows:
        title = (tasks.get(row["keys"][names[0]]) or {}).get("title")
        if title:
            row["title"] = title


def session_info(conn, sessions):
    """Return {session: (title, cwd)}: from session-labels, else from the transcript (sessions older than it)."""
    info = {}
    if "sessions_v1" in store.tables(conn, "ctx", "view"):
        for session in sessions:
            row = conn.execute("SELECT cwd, title FROM ctx.sessions_v1 WHERE session = ?", (session,)).fetchone()
            if row:
                info[session] = (row[1] or "", row[0] or "")
    paths = {os.path.basename(path)[:-len(".jsonl")]: path for (path,) in conn.execute("SELECT path FROM cursors")
             if "/subagents/" not in path}
    titles = store.transcript_titles([paths[s] for s in sessions if s not in info and s in paths])
    for session in sessions:
        if session not in info and session in paths:
            info[session] = (titles.get(paths[session], ""), transcript_cwd(paths[session]))
    return info


def transcript_cwd(path):
    """Return the first cwd of a transcript, or ''."""
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                if '"cwd"' in line:
                    try:
                        return json.loads(line).get("cwd") or ""
                    except ValueError:
                        continue
    except OSError:
        pass
    return ""


def unassigned(conn, since, until):
    """Return the data of the sessions without task, task file nor project over the period: rows [{session, api, first,
    last, title, cwd}] by cost, total, unknown models, currency."""
    prices, rate, month, currency = collect_usage.load_prices()
    amounts = collect_usage.converter(None, rate, month)
    lower = bound(since) if since else ""
    upper = bound(until + datetime.timedelta(days=1))
    query = (f"SELECT session, model, MIN(ts), MAX(ts), {', '.join(f'SUM({c})' for c in store.COUNTERS)} "
             "FROM attributed WHERE ts >= ? AND ts < ? AND task = '' AND file = '' AND project = '' GROUP BY session, model")
    sessions, unknown = {}, set()
    for session, model, first, last, *counters in conn.execute(query, (lower, upper)):
        row = sessions.setdefault(session, {"session": session, "usd": 0.0, "first": first, "last": last})
        row["usd"] += collect_usage.cost({model: counters}, prices, unknown)
        row["first"], row["last"] = min(row["first"], first), max(row["last"], last)
    info = session_info(conn, list(sessions))
    rows = sorted(sessions.values(), key=lambda r: (-r["usd"], r["session"]))
    total = amounts(sum(r["usd"] for r in rows))
    for row in rows:
        row["title"], row["cwd"] = info.get(row["session"], ("", ""))
        row["cwd"] = export.short(row["cwd"])
        for key in ("first", "last"):
            row[key] = local(row[key])
        row["api"] = amounts(row.pop("usd"))["api"]
    return {"since": since.isoformat() if since else None, "until": until.isoformat(), "rows": rows, "total": total,
            "unknown": sorted(unknown), "currency": currency}


def local(ts):
    """Return a UTC ts as local 'YYYY-MM-DD HH:MM'."""
    try:
        moment = datetime.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return ts
    return moment.astimezone().strftime("%Y-%m-%d %H:%M")


def unassigned_text(data):
    """Return the sessions without task, task file nor project as an aligned table."""
    head = ["session", f"{data['currency']} API", "first", "last", "title", "cwd"]
    table = [head] + [[r["session"][:8], f"{r['api']:.2f}", r["first"], r["last"], r["title"], r["cwd"]]
                      for r in data["rows"]]
    widths = [max(len(row[i]) for row in table) for i in range(len(head))]

    def fmt(row):
        return "  ".join(c.rjust(w) if i == 1 else c.ljust(w) for i, (c, w) in enumerate(zip(row, widths))).rstrip()

    lines = [f"{data['since'] or 'start'} .. {data['until']}, sessions without task, task file nor project",
             *(fmt(row) for row in table)]
    lines += ["-" * len(fmt(head)), f"total {data['total']['api']:.2f} {data['currency']} API, {len(data['rows'])} sessions"]
    if data["unknown"]:
        lines.append(f"models without a price (not counted): {', '.join(data['unknown'])}")
    return "\n".join(lines)


def text(data):
    """Return the report as an aligned table."""
    quota_cols = data["ratio"] is not None
    cur = data["currency"]
    names = [k.split(":")[0] for k in data["by"]]
    at = next((names.index(n) + 1 for n in ("item", "task") if n in names), 0)  # title column after the task key
    with_title = at and any(r.get("title") for r in data["rows"])
    head = names[:at] + (["title"] if with_title else []) + names[at:] + [f"{cur} API"] + ([f"{cur} sub", "% weekly"] if quota_cols else []) \
        + ["distribution"]

    def cells(keys, values, share):
        keys = list(keys)
        if with_title:
            title = values.get("title", "")
            keys.insert(at, title if len(title) <= TITLE_WIDTH else title[:TITLE_WIDTH - 1] + "…")
        line = keys + [f"{values['api']:.2f}"]
        if quota_cols:
            line += [f"{values['sub']:.2f}", f"{values['pct']:.1f}"]
        return line + [f"{share:.1f} %"]

    table = [head] + [cells(r["keys"].values(), r, r["share"]) for r in data["rows"]]
    table.append(cells(["total"] + [""] * (len(data["by"]) - 1), data["total"], 100.0 if data["rows"] else 0.0))
    keys = len(data["by"]) + bool(with_title)
    widths = [max(len(row[i]) for row in table) for i in range(len(head))]

    def fmt(row):
        return "  ".join(c.ljust(w) if i < keys else c.rjust(w) for i, (c, w) in enumerate(zip(row, widths))).rstrip()

    period = f"{data['since'] or 'start'} .. {data['until']}"
    if data.get("projects"):
        period += f", projects {', '.join(data['projects'])}"
    lines = [period, fmt(head)]
    lines += [fmt(row) for row in table[1:-1]] + ["-" * len(fmt(head)), fmt(table[-1])]
    if quota_cols:
        ratio = data["ratio"]
        lines.append(f"1 % of weekly quota ≈ {ratio['usdPerPct']:.2f} $ API (measured over {ratio['pct']} %, "
                     f"{datetime.date.fromtimestamp(ratio['at']).isoformat()})")
    else:
        lines.append(f"quota ratio not calibrated yet: API prices only ({cur})")
    if data["unknown"]:
        lines.append(f"models without a price (not counted): {', '.join(data['unknown'])}")
    return "\n".join(lines)


def run(conn, argv, today=None):
    """Return the report of the command line arguments (text or JSON); ValueError on bad arguments."""
    if {"-h", "--help"} & set(argv):
        return __doc__.strip()
    parser = argparse.ArgumentParser(prog="collect-usage", add_help=False)
    parser.add_argument("--since")
    parser.add_argument("--until")
    parser.add_argument("--week", nargs="?", const="today")
    parser.add_argument("--month", nargs="?", const="now")
    parser.add_argument("--by", default="item")
    parser.add_argument("--project")
    parser.add_argument("--unassigned", action="store_true")
    parser.add_argument("--json", action="store_true")
    args, rest = parser.parse_known_args(argv)
    for name, const in (("week", "today"), ("month", "now")):  # collect-usage --week odoo: odoo is a project
        given = getattr(args, name)
        if given and given != const and not given.replace("-", "").isdigit():
            rest.insert(0, given)
            setattr(args, name, const)
    unknown = [a for a in rest if a.startswith("-")]
    if unknown:
        raise ValueError(f"unknown arguments: {' '.join(unknown)} (see report.py)")
    since, until = period(args, today or datetime.date.today())
    if since is None:  # from the first call of the base
        first = conn.execute("SELECT date(MIN(ts), 'localtime') FROM calls").fetchone()[0]
        since = datetime.date.fromisoformat(first) if first else None
    if since and since > until:
        raise ValueError(f"empty period {since} .. {until}")
    if args.unassigned:
        data = unassigned(conn, since, until)
        return json.dumps(data, ensure_ascii=False, indent=1) if args.json else unassigned_text(data)
    data = build(conn, since, until, parse_by(args.by), parse_projects(args.project) + resolve(conn, rest))
    return json.dumps(data, ensure_ascii=False, indent=1) if args.json else text(data)
