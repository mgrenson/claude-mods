"""Plugin data dir of Claude Code, with one-time move of a legacy dir.

identical copy in each plugin: collect-usage, session-labels, session-labels-odoo, task-status, plugin-backup;
keep them in sync.
Stdlib only.
"""
import json
import os
import re
import shutil


def config_dir():
    """Return $CLAUDE_CONFIG_DIR, else ~/.claude."""
    return os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")


def plugin_id(name):
    """Return the `<name>@<marketplace>` key of installed_plugins.json whose part before `@` is name (the first in
    sorted order when several), None when not installed or the file is unreadable."""
    path = os.path.join(config_dir(), "plugins", "installed_plugins.json")
    try:
        with open(path, encoding="utf-8") as handle:
            plugins = json.load(handle).get("plugins", {})
        found = sorted(key for key in plugins if key.partition("@")[0] == name)
    except (OSError, ValueError, AttributeError):
        return None
    return found[0] if found else None


def data_dir(name, legacy=None):
    """Return the data dir of plugin name (not created).

    Order: the installed id first, because a `--plugin-dir` session gets the id `<name>@inline` and another
    CLAUDE_PLUGIN_DATA, and CLIs run by the Bash tool do not get CLAUDE_PLUGIN_DATA at all; then CLAUDE_PLUGIN_DATA;
    then the legacy dir when given, else `<config_dir>/plugins/data/<name>`.
    """
    found = plugin_id(name)
    if found:
        return os.path.join(config_dir(), "plugins", "data", re.sub(r"[^A-Za-z0-9_-]", "-", found))
    if os.environ.get("CLAUDE_PLUGIN_DATA"):
        return os.environ["CLAUDE_PLUGIN_DATA"]
    return legacy or os.path.join(config_dir(), "plugins", "data", name)


def migrate(legacy, target):
    """Move each entry of legacy into target once; return the names skipped because target already has them
    (left in legacy). Idempotent, safe when two processes run it at the same time."""
    if not os.path.isdir(legacy):
        return []
    try:
        names = sorted(os.listdir(legacy))
    except FileNotFoundError:
        return []
    if not names:
        _rmdir(legacy)
        return []
    os.makedirs(target, exist_ok=True)
    skipped = []
    for entry in names:
        source, dest = os.path.join(legacy, entry), os.path.join(target, entry)
        if os.path.lexists(dest):
            skipped.append(entry)
            continue
        try:
            try:
                os.replace(source, dest)
            except OSError:  # other device
                if not os.path.lexists(source):
                    raise FileNotFoundError(source)
                shutil.move(source, dest)
        except FileNotFoundError:
            continue  # moved by the other process
    _rmdir(legacy)
    return skipped


def _rmdir(path):
    try:
        os.rmdir(path)
    except OSError:  # not empty, already removed
        pass


def ensure(name, legacy):
    """Return the data dir of plugin name, created, after moving legacy into it when they differ.
    OSError propagates to the caller."""
    target = data_dir(name, legacy)
    if os.path.abspath(target) != os.path.abspath(legacy):
        migrate(legacy, target)
    os.makedirs(target, exist_ok=True)
    return target


def settings_dir(name, legacy):
    """Return the config dir of plugin name: `<its data dir>/config`, created, after moving legacy into it. Without a
    data dir of its own (not installed, no CLAUDE_PLUGIN_DATA) return legacy unchanged, not created.
    OSError propagates to the caller."""
    base = data_dir(name, legacy)
    if os.path.abspath(base) == os.path.abspath(legacy):
        return legacy
    target = os.path.join(base, "config")
    migrate(legacy, target)
    os.makedirs(target, exist_ok=True)
    return target
