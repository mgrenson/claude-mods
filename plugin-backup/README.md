# plugin-backup

**What for**: not lose the bases of the other plugins (labels, task states, usage) on an uninstall or a new machine. Install it once you rely on that history; it runs daily and can push the export to git.

Claude Code plugin: saves the state of the other plugins. Each plugin that wants a backup **registers** itself; plugin-backup runs that plugin's own CLI to export / import TSV files. **A plugin without plugin-backup installed is simply not backed up.** plugin-backup writes only to its own data (its base, the backup folder); it never touches another plugin's base, it only runs their CLI. Python 3, standard library only.

## Install

- `claude plugin install plugin-backup@odoo-ps-mods` (marketplace `odoo-ps-mods`, added from a clone of the repository: see the [top README, Quick start](../README.md#quick-start))
- CLI outside Claude: run `plugin-backup link [--dir D] [--force]` once from Claude's Bash tool (the plugin `bin/` is on its PATH there, not in a terminal). It writes a shim `D/plugin-backup` (D: `$PLUGIN_BACKUP_LINK_DIR`, else `~/.local/bin`, to be in your `PATH`) that finds the installed plugin at each call; it replaces a symlink or an earlier shim, any other file only with `--force`. Details: [top README](../README.md#finding-another-plugins-cli)
- check (from the plugin folder): `python3 -m unittest discover -s tests`, `claude plugin validate .`, `claude plugin test .`, `tsc -p .`

## Data

The base `plugin-backup.db` (registered plugins, last run) and `timer.log` (macOS timer) live in the plugin data dir; `$PLUGIN_BACKUP_DB` overrides the path of the base only. The data dir and the move of the old `~/.local/state/plugin-backup` into it on first use (entries already present there stay in the old folder): [top README, Data and settings](../README.md#data-and-settings). A data dir that cannot be created or written: one `plugin-backup: ...` line on stderr, exit 1. `plugin-backup db` prints the path of the base.

## Options (`userConfig`)

Set with `/plugin configure`, `/config` or `claude plugin configure plugin-backup@odoo-ps-mods` (see [top README, Options](../README.md#options)); the CLI reads `$CLAUDE_PLUGIN_OPTION_<KEY>`, else the user settings, else the default.

| option | default | meaning |
|---|---|---|
| `backupDir` (folder) | `<plugin data>/backups` (next to the base; empty = the same) | `~` and a leading `<plugin data>` (the data dir of the plugin, known only at run time) expanded; one sub-folder per plugin, created on the fly. The data dir is deleted by `claude plugin uninstall` unless `--keep-data`: to keep the backups off the machine, use `afterCommand` or a `backupDir` elsewhere (see [top README, Backup](../README.md#backup)) |
| `afterCommand` (string) | empty = nothing | shell command run in `backupDir` (env `PLUGIN_BACKUP_DIR`) after a run where every plugin succeeded, e.g. a git commit + push or an rsync (the copy off the machine); its failure is reported, meta `after.pending` stays set (shown by `plugin-backup list`) and `run --due` retries it (without exporting again) until it exits 0 |

## How a plugin registers

Its CLI must offer `<cli> export DIR` and `<cli> import DIR [--apply]` (without `--apply`: report only). From a module:

```ts
await $.pluginBackup.register({ name: 'collect-usage', cli: `${root}/bin/collect-usage`, after: ['session-labels'] })
```

(types in `types/index.d.ts`; kept in the base, so it is known out of a session; an empty `cli` removes it). Without a session: `plugin-backup register --name N --cli PATH [--after A,B]`. `after` = names this plugin's import must follow.

## CLI

- `plugin-backup run [--due] [--dir D]`: `<cli> export <backupDir>/<name>` for each plugin (300 s each). A plugin whose cli no longer exists (uninstalled) is reported and skipped, not a failure; exit 1 if an export failed. One run at a time (lock file beside the base). `--due`: exports once a day (`meta` `run.day`, set only when every plugin succeeded, so a failure is retried next time). `afterCommand` runs only when every plugin succeeded; `meta` `after.pending` stays set until it exits 0, and `--due` retries it the same day without exporting again. A backup folder that cannot be created or written: one line (`backup folder unusable, run skipped: ...`), exit 1, `run.day` not set (retried). Never an exception out of the session hook (its result is ignored)
- `plugin-backup restore DIR [--apply]`: `<cli> import DIR/<name> [--apply]` for each sub-folder of DIR matching a registered plugin, each output under a header `== name`; works on a fresh machine before any session: `run` writes `<name>/plugin-backup.json` (`name`, `cli` as `bin/<file>` relative to the plugin root, `after`), and a sub-folder with that file and no registry entry is imported through the installed plugin of that name (`claude plugin list --json`, enabled; cli = its root + stored path; not installed: `skipped: plugin <name> not installed`, exit 1); the registry wins when both exist; other sub-folders are listed as skipped; without `--apply` only a report
- `plugin-backup list [--json]`: plugins, cli, after, cli present or not, backup dir, last run day, afterCommand pending (`afterPending` in JSON)
- `plugin-backup timer install|remove|status [--time HH:MM] [--dry-run]`: see Timer
- `plugin-backup register --name N --cli PATH [--after A,B]`: see above
- `plugin-backup link [--dir D] [--force]` (see Install), `plugin-backup db` (path of the base)

## Timer

The `session.start` trigger already runs `run --due` at the first Claude session of each day, with no timer. Install the timer only if you want the backup on days without a session, or at a fixed hour.

- `plugin-backup timer install [--time HH:MM]` (default 12:00): Linux = systemd user units `plugin-backup.service` + `plugin-backup.timer` (`Persistent=true`: a missed run happens at next boot / login) in `${XDG_CONFIG_HOME:-~/.config}/systemd/user`; macOS = launchd agent `~/Library/LaunchAgents/local.plugin-backup.plist` (a missed run happens at wake-up, log `timer.log` in the plugin data dir). Re-running it rewrites the files and reloads
- command run: the shim `~/.local/bin/plugin-backup` if it exists (`plugin-backup link`; folder `$PLUGIN_BACKUP_LINK_DIR`, else `~/.local/bin`), else this plugin's `bin/plugin-backup`; `PATH` of the install call is stored in the unit so `python3` and `claude` are found
- `timer remove` disables and deletes the files; `timer status` shows files, command, enabled / next run; `--dry-run` prints files and commands without writing or running anything
- other platforms (Windows included for now): `timer: not supported on <platform>`, exit 2

## Restore order

Topological on `after` (a plugin is imported after the ones it names; names unknown or without a sub-folder in DIR are ignored; a cycle is broken alphabetically, no loop). Otherwise alphabetical.

## Module

`hooks/register.ts`: API `$.pluginBackup` (`register`, `cli()`), and at `session.start` `plugin-backup run --due` in the background (errors ignored, options passed as env).
