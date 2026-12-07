"""Estimate of the calls of phase `_unknown` (calls of old sessions whose phase was not deduced, kept as is in the
journal): split, when computed (pane, report), between the phases of their task.

Split: between the phases the task reached (done / active / ko in task-status) in proportion to the `weights` of its
profile, renormalized over these phases; each counter is cut in integer shares, the rest going to the biggest one.
Profile without weights: everything on the current phase (first active one, else the last one reached, else the
first one). The journal keeps `_unknown`: the estimate follows the state (a phase reached later gets its share).
"""
import status
import store
import usage


def split(counters, weights):
    """Return {phase: counters} of counters cut in proportion to {phase: weight} (integers, rest on the biggest)."""
    total = sum(weights.values())
    biggest = max(weights, key=weights.get)
    shares = {phase: [int(c) * w // total for c in counters] for phase, w in weights.items()}
    shares[biggest] = [int(c) - sum(s[i] for p, s in shares.items() if p != biggest) for i, c in enumerate(counters)]
    return shares


def current(order, phases):
    """Return the current phase: first active one in order, else the last one reached (done / ko), else the first."""
    active = next((key for key in order if phases.get(key) == "active"), None)
    reached = [key for key in order if phases.get(key) in ("done", "ko")]
    return active or (reached[-1] if reached else order[0] if order else "_none")


def weights(profile, phases):
    """Return {phase: weight} to split `_unknown` between, for a profile and the current phases of a task."""
    order = [p["key"] for p in profile["phases"]]
    known = {k: int(w) for k, w in (profile.get("weights") or {}).items() if k in order and int(w) > 0}
    reached = {k: w for k, w in known.items() if phases.get(k) in ("done", "active", "ko")}
    return reached or known or {current(order, phases): 1}


def targets(path):
    """Return the weights of the task of a file (state of task-status), or None (no task)."""
    st, profile = status.of_file(path)
    return weights(profile, st["phases"]) if st else None


def spread(sums, shares):
    """Return {phase: {model: counters}} with `_unknown` split by the weights shares (None: kept as is)."""
    if store.UNKNOWN not in sums or not shares:
        return sums
    result = {phase: {model: list(values) for model, values in models.items()}
              for phase, models in sums.items() if phase != store.UNKNOWN}
    for model, counters in sums[store.UNKNOWN].items():
        for phase, values in split(counters, shares).items():
            usage.add(result.setdefault(phase, {}), model, values)
    return result
