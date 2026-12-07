"""Weekly quota ratio: $ at API prices per % of the weekly quota of the subscription.

Spend: the calls of the journal (every session, collected by usage.collect; subagents and hidden calls included),
priced and summed per minute.
Samples: weekly quota points [ts, pct, reset] of the table `samples`, kept KEEP_S -> the window spans the weekly resets;
one per rise of the % (at most one decimal; a lower % in the same weekly window is a stale one, from a session
idle since its last API response, and is ignored), given by the pane at each refresh (env QUOTA_ENV, set by the hooks
module from the session rate limits: "<pct> <reset epoch>"); a reset ts moving by up to RESET_SLACK_S keeps the last one.
Ratio (meta `quota.ratio`) = spend between consecutive samples of a same weekly window / their % increase, summed
over the samples of the last WINDOW_S; kept from the last computation while the window holds less than MIN_PCT %.
One session collects the transcripts at a time, at most every REFRESH_S and for BUDGET_S at most: lease in meta
`quota.lease` (end ts, LEASE_S), time of the last reading in meta `quota.at`.
"""
import datetime
import time

import store
import usage

QUOTA_ENV = "COLLECT_USAGE_QUOTA"
RESET_SLACK_S = 3600
WINDOW_S = 7 * 86400
KEEP_S = 8 * 86400
MIN_PCT = 5
REFRESH_S = 60    # sessions refresh the pane every 30 s each: read the transcripts once a minute at most
BUDGET_S = 5      # collection time per refresh (the first ones read every transcript, most recent first)
LEASE_S = 60      # a reading that did not end in LEASE_S (killed process) lets another session read
WEEKS_PER_MONTH = 4.35


def parse(text):
    """Return (pct, reset) of a QUOTA_ENV value, or None."""
    try:
        pct, reset = text.split()
        return round(float(pct), 1), int(reset)
    except (AttributeError, ValueError):
        return None


def sample(conn, point, now=None):
    """Add the point (pct, reset) to the samples when the % rose since the last one of the same weekly window."""
    if not point:
        return
    pct, reset = point
    now = int(now or time.time())
    with store.transaction(conn):
        last = conn.execute("SELECT pct, reset FROM samples ORDER BY ts DESC LIMIT 1").fetchone()
        if last and abs(last[1] - reset) <= RESET_SLACK_S:
            if pct <= last[0]:
                return
            reset = last[1]
        conn.execute("INSERT OR REPLACE INTO samples VALUES (?, ?, ?)", (now, pct, reset))


def spend(conn, price, since):
    """Return {minute ts: $} of the calls of the journal since a ts."""
    result = {}
    rows = conn.execute(f"SELECT CAST(strftime('%s', ts) AS INTEGER) / 60 * 60 AS minute, model, "
                        f"{', '.join(f'SUM({c})' for c in store.COUNTERS)} FROM calls WHERE ts >= ? "
                        "GROUP BY minute, model", (store.utc(datetime.datetime.fromtimestamp(
                            since, datetime.timezone.utc).isoformat()),))
    for minute, model, *counters in rows:
        if minute is not None:
            result[minute] = result.get(minute, 0.0) + price({model: counters})
    return result


def compute(samples, spend, now):
    """Return ($, % increase) over the samples of the last WINDOW_S."""
    window = [s for s in samples if s[0] >= now - WINDOW_S]
    minutes = sorted(spend.items())
    usd = pct = 0.0
    for (t0, p0, r0), (t1, p1, r1) in zip(window, window[1:]):
        if r0 != r1:
            continue  # weekly reset in between: the % restarts from 0
        pct += p1 - p0
        usd += sum(v for t, v in minutes if t0 <= t < t1)
    return usd, pct


def refresh(conn, price, now=None):
    """Return the ratio {usdPerPct, pct, usd, at} (last one computed if another session reads or if recent), or None
    until calibrated.

    price: {model: counters} -> $."""
    now = now or time.time()
    with store.transaction(conn):
        ratio = store.get_meta(conn, "quota.ratio")
        if now - (store.get_meta(conn, "quota.at") or 0) < REFRESH_S or (store.get_meta(conn, "quota.lease") or 0) > now:
            return ratio
        store.set_meta(conn, "quota.lease", now + LEASE_S)
    try:
        complete = usage.collect(conn, budget=BUDGET_S)
    except BaseException:
        with store.transaction(conn):
            store.set_meta(conn, "quota.lease", None)
        raise
    with store.transaction(conn):
        conn.execute("DELETE FROM samples WHERE ts < ?", (now - KEEP_S,))
        samples = [list(row) for row in conn.execute("SELECT ts, pct, reset FROM samples ORDER BY ts")]
        usd, pct = compute(samples, spend(conn, price, now - KEEP_S), now)
        if complete and pct >= MIN_PCT:  # partial collection (first ones): spend too low
            ratio = {"usdPerPct": round(usd / pct, 4), "pct": pct, "usd": round(usd, 2), "at": int(now)}
            store.set_meta(conn, "quota.ratio", ratio)
        store.set_meta(conn, "quota.at", now)
        store.set_meta(conn, "quota.lease", None)
    return ratio
