# collect-usage

**What for**: know what your sessions and tasks cost (API prices, % of the weekly quota or subscription, in your currency), split per phase and between the main conversation and its agents. Install it for the cost in the pane and for reports over a week or a month.

Claude Code plugin: journals the tokens of every session in a SQLite base (`collect_usage.py`), with totals per period, project, phase and agent, and publishes the cost of the session and of its task (API prices, % of the weekly quota or subscription) for **side-panel** (zones `usage` and `cost`) and **task-status** (cost and orchestrator / agents bars on the phases). Requires the plugins **session-labels** (what each session works on; without it calls are counted but attached to nothing) and **task-status** (phases and profile; without it `_unknown` is not split). Optional: **side-panel** (without it the cost is published in `$.state` but not shown).

## Install

- marketplace `claude-mods` (see the [top README](../README.md#quick-start)):
  ```bash
  claude plugin marketplace add <path of the clone of this repository>
  claude plugin install session-labels@claude-mods
  claude plugin install task-status@claude-mods
  claude plugin install collect-usage@claude-mods
  claude plugin install side-panel@claude-mods      # optional
  ```
- CLI: run `collect-usage link [--dir D] [--force]` once from Claude's Bash tool (the plugin `bin/` is on its PATH there, not in a terminal). It writes a shim `D/collect-usage` (D: `$COLLECT_USAGE_LINK_DIR`, else `~/.local/bin`, to be in your `PATH`) that finds the installed plugin at each call; it replaces a symlink or an earlier shim, any other file only with `--force`. Details: [top README](../README.md#finding-another-plugins-cli)
- keep the transcripts longer than the default 30 days (history, recomputing): `"cleanupPeriodDays": 365` in `~/.claude/settings.json`
- restart `claude` (`/clear` does not reload plugins)
- check: `python3 -m unittest discover -s tests` (set `SESSION_LABELS_CLI` / `TASK_STATUS_CLI` when the plugins are not next to this one), `claude plugin validate .`, `claude plugin test .`, `tsc -p .`; then `collect-usage --week` prints totals (example in CLI)

## Options

Plugin options (`userConfig`), set at install from `/plugin`, then changed by `/plugin configure collect-usage@claude-mods`, one line per option in `/config` (titles prefixed `Usage: `), or `claude plugin configure collect-usage@claude-mods --values-stdin`; applied when Claude Code restarts. The CLI outside Claude Code reads them from `pluginConfigs` of the user settings (see [top README, Options](../README.md#options)).

| option | what | default |
|---|---|---|
| `costAs` | amounts as `subscription` (seat price x % of the weekly quota, `0.81 €`), `quota` (% of the weekly quota, `16 %`) or `api` (API prices, `43.04 € API`); the first two need the quota ratio: API prices until it is measured | `subscription` |
| `currency` | symbol of the amounts (`$`, `€`...) | `$` |
| `rate` | currency for 1 $ (API prices are in $); used only when the currency is not `$` | 1 |
| `seatPrice` | seat price per month, in the currency | 20 |

One form everywhere: zone `usage` (Session), zone `cost`, task-status phases, above the prompt. The quota ratio itself is in `collect-usage report`.

Optional file `prices.yaml` in the config dir (`collect-usage config-dir` prints it; see [top README, Data and settings](../README.md#data-and-settings)): replaces the API prices shipped with the plugin.

## What it does

- **cost**: every API call is read from the transcripts and noted in the base, once (by message id: forked sessions and fork subagents repeat calls of their parent); its task, phase and pass come from the labels `task` / `phase` / `pass` of the session (session-labels, written by task-status); phase redoes (KO, reopening: `pass:<phase>` events of task-status) are counted apart (rework)
- **task of the session**: given by task-status (`task-status show --json --session <id>`); phases and profile (`weights`: split of `_unknown`) come from there too
- **quota**: the plugin reads the % of the weekly quota of the session (Claude subscription) and computes the ratio $ API / % of quota over all sessions -> % of quota and subscription cost of a task; without a subscription only the API prices are shown
- **module** (`hooks/register.ts`): runs `collect_usage.py pane` at session start, at each end of turn, after a Bash `task-status` / `collect-usage` command, and when the label `task` (session-labels) or the phases (task-status) change; publishes `$.state` `{collect-usage, usage}` (contract in `types/index.d.ts`: cost of the session, of the task, per phase with orchestrator / agents share, quota ratio) and, with side-panel, the cost of the session in the zone `usage` (under the quotas), phases outside the task and models without a price in the zone `cost` (above the prompt: `≈ total` of the task)
- **collection**: besides the pane, the hooks `Stop` / `SessionEnd` (`hooks/hooks.json`) journal the session, so every session that loads the plugin is counted, panel or not; `export` also journals every session first
- **bases**: measure in `collect-usage.db` in the plugin data dir (`$COLLECT_USAGE_DIR` to override; see [top README, Data and settings](../README.md#data-and-settings); back it up with plugin-backup); labels in the session-labels base (attached read-only, read through its views `labels_v1` and `sessions_v1`, written through its CLI); task state in the task-status base (through its CLI); both CLIs are found by `store.peer_cli` ($SESSION_LABELS_CLI / $TASK_STATUS_CLI, else `claude plugin list --json`, cached in meta), never through the PATH; `collect --hook` calls no peer

## Backup

Install **plugin-backup**: collect-usage registers its `export DIR` / `import DIR [--apply]` with it at session start (restored after session-labels). See [top README, Backup](../README.md#backup) and the [plugin-backup README](../plugin-backup/README.md).

## CLI

`collect-usage ...` = `bin/collect-usage` (also `config-dir`: prints the config dir, and `link`, see Install); no command (options or a project first) = `report`; `--apply` writes, otherwise preview.

- `report [PROJECT...] [--since D] [--until D] [--week [D]] [--month [YYYY-MM]] [--by item,project[:N],task,file,phase,model,agent,day,week,month] [--project P1,P2] [--unassigned] [--json]`: totals over a period (default: all history), placed in PROJECT (none = all) and grouped by the level below (`item`): its sub-projects (ending in `/`), its tasks (with their task-status title, cut to 40 characters, full in `--json`) and `PROJECT (direct)` for its cost without task; PROJECT may be shortened to its last segments when unique (`bozar` -> `odoo/bozar`); with `--by`, PROJECT only filters (project = label `project` of the session, or parent of the label `task` when below it; dates `YYYY-MM-DD` or `YYYYMMDD`, months `YYYY-MM` or `YYYYMM`); `--project` keeps these projects and their sub-projects (`odoo` = `odoo/*`), total and shares included; `agent` = `main` (orchestrator), subagent type, `_hidden` (calls absent from the transcripts: classifier, titles)
- `pane --session <id> --transcript <path> [--json]`: cost of the session and of its task (JSON read by the module); also records the quota point (`$COLLECT_USAGE_QUOTA`) and the ratio
- `collect [--hook | transcript...]`: journals the new calls of every session (or of the given ones); `--hook` reads `transcript_path` on stdin (used by the `Stop` / `SessionEnd` hooks)
- `export DIR` / `import DIR [--apply]` (DIR mandatory): daily totals as text (backup; `export` journals the new calls of every session first) / rebuild of the base from these files (new machine). Labels are not part of it: `session-labels export` / `import` handle `labels.tsv`; on a new machine run `session-labels import` before `collect-usage import` (the rows get their attribution from the labels). A `labels.tsv` given to `import` is skipped with a report line

Example (values illustrative; the two last columns and the last line appear once the quota ratio is measured, else `quota ratio not calibrated yet: API prices only (€)`; columns in the currency of the options, here `€`):

```
$ collect-usage --week
2026-12-07 .. 2026-12-13
item     € API  € sub  % weekly  distribution
acme/    31.20  11.90      52.1        52.0 %
perso/   18.45   4.20      19.0        30.7 %
(none)   10.40   1.90       8.6        17.3 %
---------------------------------------------
total    60.05  18.00      79.7       100.0 %
1 % of weekly quota ≈ 0.52 $ API (measured over 100 %, 2026-12-05)
```

`(none)` = sessions without project; `--unassigned` lists them. Then `collect-usage acme --week` shows the projects under `acme`, `collect-usage acme/website --week` its tasks.

`/task` belongs to task-status, `/panel` to side-panel.

## Files

- `collect_usage.py`, `bin/collect-usage`: CLI, `pane`, prices and amounts
- `usage.py`, `quota.py`, `store.py`, `report.py`, `dispatch.py`, `export.py`, `status.py`, `options.py`, `config.py`, `yaml_subset.py`: collection, quota ratio, base, reports, split of `_unknown`, export / import, task-status reader, options, settings files
- `prices.yaml`: API prices ($ per million tokens by model prefix)
- `hooks/register.ts`, `hooks/hooks.json`, `types/index.d.ts`: module, collection hooks, `$.state` contract
- `plugin_data.py`: plugin data dir + move of the legacy dir (identical copy in each plugin)
- `tests/`: `test_state.py`, `test_state_dir.py`, `test_config.py`, `test_link.py`, `usage.test.ts`

Internals (flows, bases, schema): `STRUCTURE.md`.
