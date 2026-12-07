"""Daily totals of the usage journal as text: backup of the base (e.g. with dotfiles) and rebuild with `import`.

Files (sorted, tab separated, header line; the home folder written `~`, so that another account can import them):
  usage-YYYY-MM.tsv  per month (local days): day, session, ts, model, the 5 counters [input, cache 5 min, cache 1 h,
                     cache read, output]; one row per day, session, model and labels file / phase / pass (ts = first
                     call of the row: the labels valid at ts give its attribution back)
Export: `collect_usage.py export DIR` (journals the new calls of every session first; run by plugin-backup); a file is only rewritten when its content
changes, never when it holds more tokens than the base (base not imported yet: `import` first). The message
ids of the calls are not exported (rows are daily totals): a restored row has none.
The labels are not exported here: session-labels exports and imports them itself (`session-labels export` / `import`,
file labels.tsv). Import skips a labels.tsv (one report line).
Import: per row, adds what the files hold beyond the base (rows with agent '_import'); running it again adds nothing.
The attribution of a row (file, phase, pass) is read from the session-labels base (`store.labels_at`): on a new
machine run `session-labels import` before `collect-usage import`. Meant for a base that lost its calls (new machine):
the collection would count again the sessions whose transcripts are there.
"""
import glob
import os

import store

HOME = os.path.expanduser("~")
COLUMNS = ["day", "session", "ts", "model"] + store.COUNTERS
LABELS_FILE = "labels.tsv"  # owned by session-labels
IMPORT_AGENT = "_import"


def short(path):
    return "~" + path[len(HOME):] if path == HOME or path.startswith(HOME + "/") else path


def rows(conn):
    """Return the daily totals of the base {month: [row]} (row = COLUMNS values)."""
    months = {}
    query = (f"SELECT date(ts, 'localtime') AS day, session, MIN(ts), model, "
             f"{', '.join(f'SUM({c})' for c in store.COUNTERS)} FROM attributed WHERE day IS NOT NULL "
             "GROUP BY day, session, model, file, phase, pass")
    for day, session, *rest in conn.execute(query):
        months.setdefault(day[:7], []).append([day, session, *rest])
    for values in months.values():
        values.sort(key=lambda r: [str(v) for v in r[:4]])
    return months


def text(columns, values):
    return "\t".join(columns) + "\n" + "".join("\t".join(str(v) for v in row) + "\n" for row in values)


def read(path):
    """Return (columns, rows) of an export file (counters as int; unreadable lines skipped)."""
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return [], []
    columns = lines[0].split("\t") if lines else []
    counted = columns[-5:] == store.COUNTERS
    result = []
    for line in lines[1:]:
        cells = line.split("\t")
        if len(cells) != len(columns):
            continue
        try:
            if counted:
                cells = cells[:-5] + [int(v) for v in cells[-5:]]
        except ValueError:
            continue
        result.append(cells)
    return columns, result


def tokens(values):
    return sum(sum(row[-5:]) for row in values)


def write(path, content):
    """Write a file when its content changed; return True when written."""
    try:
        with open(path, encoding="utf-8") as f:
            if f.read() == content:
                return False
    except OSError:
        pass
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        f.write(content)
    os.replace(path + ".tmp", path)
    return True


def export(conn, folder):
    """Write the files that changed into folder; return the report lines."""
    os.makedirs(folder, exist_ok=True)
    lines = []
    for month, values in sorted(rows(conn).items()):
        path = f"{folder}/usage-{month}.tsv"
        if tokens(read(path)[1]) > tokens(values):
            lines.append(f"{month}: skipped, the file holds more tokens than the base (import it first)")
        elif write(path, text(COLUMNS, values)):
            lines.append(f"{month}: {len(values)} rows written")
    return lines or ["nothing to write"]


def add(target, key, counters):
    target[key] = [a + b for a, b in zip(target.get(key, [0] * 5), counters)]


def import_(conn, paths, apply=False):
    """Add to the base what the export files (or folders) hold beyond it; return the report lines.

    Done in one transaction, rolled back without apply. A labels.tsv is skipped: session-labels imports it (the
    attribution of the rows reads its base, so `session-labels import` comes first). Without session-labels (labels
    base in memory), the rows are attributed without labels: reported."""
    files = []
    for path in paths:
        files += sorted(glob.glob(f"{path}/*.tsv")) if os.path.isdir(path) else [path]
    skipped = [path for path in files if os.path.basename(path) == LABELS_FILE]
    files = [path for path in files if path not in skipped]
    lines = [f"{path}: skipped, labels are imported by `session-labels import` (run it before this one)"
             for path in skipped]
    content = {path: read(path) for path in files}
    return lines + _import(conn, files, content, apply)


def _import(conn, files, content, apply):
    conn.execute("BEGIN IMMEDIATE")
    try:
        have = {}
        query = (f"SELECT date(ts, 'localtime'), session, model, file, phase, pass, "
                 f"{', '.join(f'SUM({c})' for c in store.COUNTERS)} FROM attributed GROUP BY 1, 2, 3, 4, 5, 6")
        for day, session, model, path, phase, passage, *counters in conn.execute(query):
            have[(day, session, model, path, phase, passage)] = counters
        wanted, first = {}, {}
        for columns, values in content.values():
            if columns == COLUMNS:
                for day, session, ts, model, *counters in values:
                    labels_ = store.labels_at(conn, session, ts)
                    key = (day, session, model, labels_.get("file", ""), labels_.get("phase", ""),
                           int(labels_.get("pass") or 1))
                    add(wanted, key, counters)
                    first[key] = min(first.get(key, ts), ts)
        missing = []
        for key, counters in sorted(wanted.items()):
            delta = [max(0, a - b) for a, b in zip(counters, have.get(key, [0] * 5))]
            if any(delta):
                missing.append({"ts": first[key], "session": key[1], "agent": IMPORT_AGENT, "model": key[2],
                                "usage": delta})
        store.insert_calls(conn, missing)
        days = sorted({store.utc(m["ts"])[:10] for m in missing})
        lines = [f"{len(files)} files read, {len(missing)} rows to add"
                 + (f" ({days[0]} .. {days[-1]}, {sum(sum(m['usage']) for m in missing)} tokens)" if days else "")
                 + ("" if store.attached(conn) else " (session-labels not found: labels not kept)")]
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT" if apply else "ROLLBACK")
    if apply and missing:
        lines.append("imported")
    return lines
