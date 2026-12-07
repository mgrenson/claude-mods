"""Options of the plugin: the `userConfig` fields of .claude-plugin/plugin.json.

get(key): $CLAUDE_PLUGIN_OPTION_<KEY> (hooks, scripts run by the module), else pluginConfigs of the Claude settings
(CLI out of Claude Code: settings.json of $CLAUDE_CONFIG_DIR, else ~/.claude), else the default of plugin.json;
typed after the field (number -> float, boolean -> bool, else str).
Set with /plugin configure, /config, or `claude plugin configure <plugin>@<marketplace>`.
"""
import json
import os

HERE = os.path.dirname(os.path.realpath(__file__))


def _json(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def manifest():
    """Return the plugin.json of the plugin."""
    return _json(os.path.join(HERE, ".claude-plugin", "plugin.json"))


def stored(name):
    """Return the options saved in the Claude settings for the plugin `name` (any marketplace), or {}."""
    folder = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
    configs = _json(os.path.join(folder, "settings.json")).get("pluginConfigs") or {}
    for key, value in configs.items():
        if key == name or key.startswith(f"{name}@"):
            return (value or {}).get("options") or {}
    return {}


def typed(field, value):
    """Return a value as the type of its field."""
    kind = field.get("type")
    if kind == "number":
        try:
            return float(value)
        except (TypeError, ValueError):
            return float(field.get("default") or 0)
    if kind == "boolean":
        return value if isinstance(value, bool) else str(value).strip().lower() in ("true", "1", "yes", "on")
    return "" if value is None else str(value)


def get(key):
    """Return the value of an option (see the module docstring); KeyError for a field plugin.json does not declare."""
    data = manifest()
    field = (data.get("userConfig") or {})[key]
    for name in (f"CLAUDE_PLUGIN_OPTION_{key.upper()}", f"CLAUDE_PLUGIN_OPTION_{key}"):
        if name in os.environ:
            return typed(field, os.environ[name])
    saved = stored(data.get("name") or "")
    return typed(field, saved[key] if key in saved else field.get("default"))
