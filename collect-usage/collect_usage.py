#!/usr/bin/env python3
"""collect-usage: token usage of the Claude sessions, journaled in the base (store.py) and summed per period.

Usage: collect_usage.py [report] [PROJECT...] [--since|--until|--week|--month] [--by item,project[:N],task,file,phase,
                          model,agent,day,week,month] [--project P1,P2] [--unassigned] [--json]
                                                     (totals over a period, level below PROJECT, see report.py; bin/collect-usage)
       collect_usage.py pane --session ID --transcript PATH [--json]
                                                     (cost of the session and of its task, see pane(); quota point
                                                      of $COLLECT_USAGE_QUOTA; module hooks/register.ts)
       collect_usage.py collect [--hook | transcript...]  (journal the new calls: every session, the given ones, or the
                                                      transcript_path of the hook input on stdin, silent)
       collect_usage.py export DIR                        (journals the new calls, then writes the daily totals as text, see
                                                      export.py; no labels: session-labels exports them)
       collect_usage.py import DIR [--apply]                (add the exported totals missing from the base; labels.tsv
                                                      skipped: run `session-labels import` first)
       collect_usage.py config-dir                        (prints the config dir: prices.yaml, see config.py)
       collect_usage.py link [--dir D] [--force]          (writes the shim D/collect-usage: D is $COLLECT_USAGE_LINK_DIR,
                                                      else ~/.local/bin; finds the installed plugin at each call)

Collection: usage.collect journals the calls of every session (table calls), from `pane` (the session and the
earlier ones of its task), from quota.py (every session, at each quota point), from the hooks
Stop / SessionEnd (hooks/hooks.json: the session, without the pane) and from `export DIR` (every session,
run daily by plugin-backup). Task, phase and pass of a call: labels of its session in session-labels (written by
session-labels from its resolvers, task-status giving its own, see store.py). Backup: plugin-backup runs
`export DIR` / `import DIR` (registered by hooks/register.ts). Cost: API prices of prices.yaml, currency, rate and
seat price of the options (options.py); % of the weekly quota and subscription once the quota ratio is calibrated (quota.py).
"""
import argparse
import json
import os
import sqlite3
import sys
import tempfile

import config
import dispatch
import export
import options
import quota
import status
import store
import usage
import yaml_subset


def load_prices():
    """Return ({model prefix: 5 prices in $ per token} of prices.yaml, currency for 1 $, seat price per month in the
    currency or 0, currency) from the options: the rate counts only for a currency other than `$`."""
    data = yaml_subset.parse_yaml(yaml_subset.read(config.path("prices.yaml")))
    models = {model: [float(v) / 1e6 for v in values] for model, values in (data.get("models") or {}).items()}
    currency = options.get("currency").strip() or "$"
    rate = 1.0 if currency == "$" else options.get("rate") or 1.0
    return models, rate, options.get("seatPrice") or 0.0, currency


def cost(sums, prices, unknown):
    """Return the $ cost of {model: counters} (models without a price are added to unknown)."""
    total = 0.0
    for model, counts in sums.items():
        key = max((k for k in prices if model.startswith(k)), key=len, default=None)
        if key is None:
            unknown.add(model)
            continue
        total += sum(int(c) * price for c, price in zip(counts, prices[key]))
    return total


def converter(per_pct, rate, month):
    """Return amounts(usd, prefix='') -> {api, pct, sub}: API prices in the currency (rate = currency for 1 $) and,
    once the quota ratio is calibrated (per_pct = $ per % of the weekly quota), % of the weekly quota and subscription
    in the currency (month = seat price per month) (keys prefixed: reworkApi...)."""
    def amounts(usd, prefix=""):
        values = {"api": round(usd * rate, 2)}
        if per_pct:
            pct = usd / per_pct
            values.update(pct=round(pct, 3), sub=round(pct / 100 * month / quota.WEEKS_PER_MONTH, 4))
        return {prefix + key[0].upper() + key[1:] if prefix else key: value for key, value in values.items()}
    return amounts


OUT_OF_PROFILE = {"_none": "No active phase", store.UNKNOWN: "Unknown phase"}


def pane(session, transcript, point=None):
    """Return the cost the pane shows for a session: {currency, rate, session: Amount, task?: {key, total: Amount,
    orchestrator, agents, phases: [{key, label, extra?, ...Amount, orchestrator, agents}]}, ratio?: {usdPerPct, pct},
    unknown: [models without a price]}.

    Amount = {api, pct?, sub?}: API prices in the currency and, once the quota ratio is calibrated, % of the weekly
    quota and subscription in the currency; orchestrator / agents: API prices in the currency of the main session
    (hidden calls included) and of the subagents; rate: currency for 1 $. Phases of the task in the order of its
    profile, then the others; `_unknown` split by dispatch.py;
    `extra`: phase out of the state of the task (`_none`, `_unknown` left, phase removed from the profile).
    Side effects, never failing the pane: quota point (point = (pct, reset)), quota ratio refreshed (collects every
    session, see quota.refresh)."""
    conn = store.db()
    try:
        quota.sample(conn, point)
    except sqlite3.Error:
        pass
    prices, rate, month, currency = load_prices()
    unknown = set()
    try:
        ratio = quota.refresh(conn, lambda sums: cost(sums, prices, set()))
    except (OSError, sqlite3.Error):
        ratio = None
    per_pct = (ratio or {}).get("usdPerPct")
    amounts = converter(per_pct, rate, month)
    if transcript:
        usage.collect(conn, [transcript])
    sums = {}
    for model, *counters in conn.execute(f"SELECT model, {', '.join(f'SUM({c})' for c in store.COUNTERS)} FROM calls "
                                         "WHERE session = ? GROUP BY model", (session,)):
        sums[model] = counters
    result = {"currency": currency, "rate": rate, "session": amounts(cost(sums, prices, unknown))}
    key = store.labels_at(conn, session).get("task") if session else ""
    if key:
        result["task"] = task_cost(conn, session, transcript, key, prices, rate, amounts, unknown)
    if per_pct:
        result["ratio"] = {"usdPerPct": per_pct, "pct": ratio["pct"]}
    result["unknown"] = sorted(unknown)
    return result


def task_cost(conn, session, transcript, key, prices, rate, amounts, unknown):
    """Return the task part of pane() (see there)."""
    tracked = usage.track(conn, transcript, key)
    try:
        st = status.show(session)
    except (OSError, ValueError):
        st = {}
    if st.get("key") != key:
        st = {}
    profile = st.get("profile_def") or {"phases": []}
    states = st.get("phases") or {}
    shares = dispatch.weights(profile, states) if store.UNKNOWN in tracked["usage"] and profile["phases"] else None
    spread, agents = dispatch.spread(tracked["usage"], shares), dispatch.spread(tracked["agents"], shares)
    labels = {p["key"]: p.get("label", p["key"]) for p in profile["phases"]}
    phases, total, sub_total = [], 0.0, 0.0
    for phase in [k for k in labels if k in spread] + sorted(set(spread) - set(labels)):
        sums = spread[phase]
        usd, sub = cost(sums, prices, unknown), cost(agents.get(phase) or {}, prices, unknown)
        total, sub_total = total + usd, sub_total + sub
        phases.append({"key": phase, "label": labels.get(phase) or OUT_OF_PROFILE.get(phase, phase),
                       **({"extra": True} if phase not in states else {}), **amounts(usd),
                       "orchestrator": round((usd - sub) * rate, 2), "agents": round(sub * rate, 2)})
    return {"key": key, "total": amounts(total), "orchestrator": round((total - sub_total) * rate, 2),
            "agents": round(sub_total * rate, 2), "phases": phases}


def collect(args):
    """Journal the new calls of every session, of the given transcripts or of the hook input (stdin); return a line."""
    conn = store.db(hook=args[:1] == ["--hook"])
    if args[:1] == ["--hook"]:
        try:
            paths = [json.load(sys.stdin).get("transcript_path") or ""]
        except ValueError:
            return ""
        usage.collect(conn, paths)
        return ""
    before = conn.execute("SELECT COUNT(*) FROM calls").fetchone()[0]
    usage.collect(conn, args or None)
    return f"{conn.execute('SELECT COUNT(*) FROM calls').fetchone()[0] - before} new calls"


def run_export(args):
    """`export DIR`: journal the new calls of every session (a failure is reported, the export goes on), then write
    the files; print the report; return the exit code (2 usage, 1 failure)."""
    parser = argparse.ArgumentParser(prog="collect-usage export")
    parser.add_argument("dir")
    folder = os.path.expanduser(parser.parse_args(args).dir)
    lines = []
    try:
        conn = store.db()
        try:
            usage.collect(conn, None)
        except Exception as exc:  # the export still runs on what the journal holds
            lines.append(f"collect failed: {type(exc).__name__}: {exc}")
        lines += export.export(conn, folder)
    except (OSError, sqlite3.Error) as exc:
        print("\n".join(lines + [f"export: {exc}"]), file=sys.stderr)
        return 1
    print("\n".join(lines))
    return 0


def run_import(args):
    """`import DIR [--apply]`: print the report; return the exit code (2 usage, 1 failure)."""
    parser = argparse.ArgumentParser(prog="collect-usage import")
    parser.add_argument("dir")
    parser.add_argument("--apply", action="store_true")
    opts = parser.parse_args(args)
    try:
        print("\n".join(export.import_(store.db(), [os.path.expanduser(opts.dir)], apply=opts.apply)))
    except (OSError, sqlite3.Error) as exc:
        print(f"import: {exc}", file=sys.stderr)
        return 1
    return 0


SHIM_MARK = "# collect-usage shim (written by `collect-usage link`): finds the installed plugin at each call"
SHIM = """#!/bin/sh
""" + SHIM_MARK + """
c="${XDG_CACHE_HOME:-$HOME/.cache}/collect-usage/cli"; p=$(cat "$c" 2>/dev/null)
if [ ! -x "$p" ] || [ "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/plugins/installed_plugins.json" -nt "$c" ]; then
  p=$(claude plugin list --json 2>/dev/null | python3 -c 'import json,sys
for e in json.load(sys.stdin):
    if e.get("id","").split("@")[0]=="collect-usage" and e.get("enabled"): print((e.get("readFromFolder") or e.get("installPath") or "")+"/bin/collect-usage"); break' 2>/dev/null)
  [ -x "$p" ] || { echo "collect-usage: plugin not installed (claude plugin list)" >&2; exit 127; }
  mkdir -p "${c%/*}" && printf %s "$p" >"$c"
fi
exec "$p" "$@"
"""


def link(directory, force):
    """Write the shim <dir>/collect-usage (temp file in dir, then rename); return its path."""
    directory = os.path.expanduser(directory or os.environ.get("COLLECT_USAGE_LINK_DIR") or "~/.local/bin")
    path = os.path.join(directory, "collect-usage")
    if os.path.lexists(path) and not os.path.islink(path) and not force:
        try:
            with open(path) as f:
                f.readline()
                mine = f.readline().rstrip("\n") == SHIM_MARK
        except (OSError, UnicodeDecodeError):
            mine = False
        if not mine:
            raise ValueError(f"{path} exists and is not a collect-usage shim (--force to replace it)")
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".collect-usage-", dir=directory)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(SHIM)
        os.chmod(tmp, 0o755)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return path


COMMANDS = {"report", "pane", "collect", "export", "import", "config-dir", "link"}


def main(args):
    """Run the CLI command; exit code via sys.exit."""
    if not args or args[0] not in COMMANDS:  # options or PROJECT: the report
        args = ["report"] + args
    if args[:1] == ["report"]:
        import report
        try:
            print(report.run(store.db(), args[1:]))
        except ValueError as exc:
            print(f"report: {exc}", file=sys.stderr)
            sys.exit(2)
    elif args[:1] == ["pane"]:
        parser = argparse.ArgumentParser(prog="collect-usage pane")
        parser.add_argument("--session", default="")
        parser.add_argument("--transcript", default="")
        parser.add_argument("--json", action="store_true")
        opts = parser.parse_args(args[1:])
        session = opts.session or (usage.session_id(opts.transcript) if opts.transcript else "")
        try:
            result = pane(session, opts.transcript, quota.parse(os.environ.get(quota.QUOTA_ENV)))
        except Exception as exc:  # never break the pane: report the error in it
            result = {"error": f"{type(exc).__name__}: {exc}"}
        print(json.dumps(result, ensure_ascii=False) if opts.json else json.dumps(result, ensure_ascii=False, indent=1))
    elif args[:1] == ["collect"]:
        line = collect(args[1:])
        if line:
            print(line)
    elif args[:1] == ["export"]:
        sys.exit(run_export(args[1:]))
    elif args[:1] == ["import"]:
        sys.exit(run_import(args[1:]))
    elif args[:1] == ["config-dir"]:
        folder = config.user_dir()
        if folder == os.devnull:
            print("config-dir: the config dir cannot be used (see the warning above)", file=sys.stderr)
            sys.exit(1)
        print(folder)
    elif args[:1] == ["link"]:
        parser = argparse.ArgumentParser(prog="collect-usage link")
        parser.add_argument("--dir", default="")
        parser.add_argument("--force", action="store_true")
        opts = parser.parse_args(args[1:])
        try:
            print(link(opts.dir, opts.force))
        except (OSError, ValueError) as exc:
            print(f"link: {exc}", file=sys.stderr)
            sys.exit(2)
    else:
        print(__doc__.split("\n\n")[1], file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except store.StateDirError as exc:
        print(f"collect-usage: {exc}", file=sys.stderr)
        sys.exit(1)
