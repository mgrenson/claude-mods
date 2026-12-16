#!/usr/bin/env python3
"""session-labels-odoo-mgr: local URL of the Odoo instance of a session, given by the helper module statusline_odoo
of the folder of the option odooTools (added to sys.path) - JSON on stdout.

Usage: local_url.py <client> [<task_id>] [--cwd <dir>]  -> {url} or {} (no local instance)
Calls statusline_odoo.local_url(cwd, name) with name `odoo/<client>/<task_id> : local` (`odoo/<client> : local` without
a task; session-labels reads no name without a subject); the rule that finds the instance is in that helper.
Without the folder or the module: {"error": "..."} (shown by the pane).
"""
import json
import os
import sys

import options


def local_url(client, task_id="", cwd=""):
    sys.path.insert(0, os.path.expanduser(options.get("odooTools")))
    import statusline_odoo  # noqa: E402

    name = f"odoo/{client}/{task_id} : local" if task_id else f"odoo/{client} : local"
    url = statusline_odoo.local_url(cwd, name)
    return {"url": url} if url else {}


if __name__ == "__main__":
    args = sys.argv[1:]
    cwd = args[args.index("--cwd") + 1] if "--cwd" in args else ""
    words = [a for i, a in enumerate(args) if a != "--cwd" and (i == 0 or args[i - 1] != "--cwd")]
    try:
        result = local_url(words[0], words[1] if len(words) > 1 else "", cwd) if words else {}
    except Exception as exc:  # never break the pane
        result = {"error": f"{type(exc).__name__}: {exc}"}
    print(json.dumps(result))
