# Structure of plugin-backup

Internals, for changing the code (usage: `README.md`). Python 3 standard library only, plus a small TS module.

## Files

| file | role |
|---|---|
| `plugin_backup.py` | base, `register`, `run`, `restore` (+ `order`), `list`, `link` (shim), `timer` (systemd / launchd), CLI |
| `options.py` | reads an option: `$CLAUDE_PLUGIN_OPTION_<KEY>`, else `pluginConfigs`, else the `plugin.json` default (copy of session-labels) |
| `plugin_data.py` | plugin data dir and move of the legacy dir (identical copy in each plugin) |
| `bin/plugin-backup` | sh wrapper of the CLI |
| `hooks/hooks.json` | declares the module only |
| `hooks/register.ts` | module: `$.pluginBackup` (`register`, `cli`), `run --due` at `session.start` |
| `types/index.d.ts` | API type, `declare module 'claude-code'` |
| `.claude-plugin/plugin.json` | manifest, `userConfig` (`backupDir`, `afterCommand`) |
| `.claude-plugin/types/` | SDK types (not ours) |
| `tsconfig.json` | TS check (`tsc -p .`) |
| `tests/test_plugin_backup.py`, `tests/test_timer.py`, `tests/test_state_dir.py`, `tests/register.test.ts` | CLI, timer, data dir and module tests |

## Base

`plugin-backup.db` in the plugin data dir (`state_dir()` via `plugin_data.ensure`; layout and uninstall: [top README, Data and settings](../README.md#data-and-settings)). `$PLUGIN_BACKUP_DB` overrides the path of the base only (`db_path()`; `backup_dir()` still uses the data dir). The former `$XDG_STATE_HOME/plugin-backup` (default `~/.local/state/plugin-backup`, `legacy_dir()`) is moved into the data dir on first use by `plugin_data.migrate` (an entry already present in the target stays in the old folder); `timer.log` of the macOS timer lives in the data dir too. A `plugin_data.py` copy is shared with the other plugins. An unusable dir: `StateDirError`, one stderr line `plugin-backup: ...`, exit 1.

| table | columns | meaning |
|---|---|---|
| `plugins` | `name` (PK), `cli`, `after` (comma separated; JSON list accepted on input), `registered` | one row per registered plugin |
| `meta` | `key, value` | `version` (1, other refused), `run.day` (last day where the exports fully succeeded), `after.pending` (`1` from the successful exports until `afterCommand` exits 0; empty otherwise) |

The default backup folder is `backups/` under that same data dir (`backup_dir()` -> `state_dir()`); the option `backupDir` and `--dir` come first.

## Flows

- register: module -> `plugin_backup.py register` -> row in `plugins` (empty cli deletes)
- run: `session.start` -> `run --due` (one at a time: `flock` on `<base>.lock`; skipped when `run.day` = today) -> for each plugin (cli gone: skipped, not a failure) `<cli> export <backupDir>/<name>` -> folder unusable (`usable_folder`): one line, exit 1, `run.day` untouched; all ok: `run.day` set, then `run_after` sets `after.pending`, runs `afterCommand` (cwd backupDir, env `PLUGIN_BACKUP_DIR`) and clears the flag on exit 0; `run --due` with `run.day` = today only reruns `run_after` while the flag is set
- restore: sub-folders of DIR registered or described, ordered by `after` (DFS), `<cli> import DIR/<name> [--apply]`; a sub-folder with `plugin-backup.json` (written by `run` via `write_descriptor`, only when changed) and no registry entry resolves its cli through `installed_plugins()` (`claude plugin list --json`, replaced in tests) + stored `bin/<file>`; not installed: skipped, failed; others listed as skipped
- timer: `timer install` (Linux: systemd user units; macOS: launchd agent; else exit 2) -> `timer_contents` (unit / plist text, `PATH` of the call) -> `write_atomic` (temp + `os.replace`) -> `run_system` (systemctl / launchctl). Test hooks: `platform_name()` and `run_system(argv)` (module level, replaced in tests), env `PLUGIN_BACKUP_TIMER_DIR` (files folder), `PLUGIN_BACKUP_LINK_DIR` (shim folder)
