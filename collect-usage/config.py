"""Settings files of the plugin, kept out of its folder (simple values: options.py).

Folder: $COLLECT_USAGE_CONFIG, else `<plugin data dir>/config` (e.g.
~/.claude/plugins/data/collect-usage-<marketplace>/config; `collect-usage config-dir` prints it), same layout as the
mod (prices.yaml). The former $XDG_CONFIG_HOME/collect-usage (default ~/.config/collect-usage) is moved there on first
use (user_dir(), never at import).
path(name): the user file if it exists, else the one of the mod (examples and defaults shipped with it).
"""
import os
import sys

import plugin_data

MOD = os.path.dirname(os.path.realpath(__file__))
_warned = []


def user_dir():
    """Return the user config dir: $COLLECT_USAGE_CONFIG, else `<plugin data dir>/config` (the former
    $XDG_CONFIG_HOME/collect-usage is moved there on first use). When it cannot be used: one warning on stderr and a
    path under which no file exists (= the files of the mod are used)."""
    folder = os.environ.get("COLLECT_USAGE_CONFIG")
    if folder:
        return folder
    legacy = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "collect-usage")
    try:
        return plugin_data.settings_dir("collect-usage", legacy)
    except OSError as exc:
        if not _warned:
            _warned.append(True)
            print(f"collect-usage: cannot use the config dir, the files of the plugin are used: "
                  f"{exc.strerror or exc}", file=sys.stderr)
        return os.devnull


def path(name):
    """Return the user file `name` (relative path) if it exists, else the one of the mod."""
    user = os.path.join(user_dir(), name)
    return user if os.path.exists(user) else os.path.join(MOD, name)
