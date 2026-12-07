# Structure of collect-usage

One layer, plus three separate plugins for labels, task state and the panel:

| layer | files | role |
|---|---|---|
| usage (collect-usage) | `collect_usage.py`, `usage.py`, `quota.py`, `store.py`, `plugin_data.py`, `report.py`, `dispatch.py`, `export.py`, `status.py` (task-status reader), `options.py`, `config.py`, `yaml_subset.py`, `hooks/register.ts`, `hooks/hooks.json`, `bin/collect-usage`, `prices.yaml` | collection of every session, costs, totals, export / import; module: published cost (`$.state` `usage`, zones `usage` and `cost` of side-panel) |
| labels (plugin **session-labels**, `../session-labels/`) | `session_labels.py`, `resolvers/`, `bin/session-labels`, hooks | what each session works on, per time range (`task`, `file`, `phase`, `pass`, `project`...), titles, carry-over after `/clear` |
| task state (plugin **task-status**, `../task-status/`) | `task_status.py`, `bin/task-status`, `profiles/`, skill, hook, module | registry of tasks, phases, fields, events; resolver giving `task` / `phase` / `pass` to session-labels; `/task` and task sections in side-panel |
| panel (plugin **side-panel**, `../side-panel/`) | `hooks/register.tsx` | Pane, `$.panel` (zones filled by the other plugins), session section |

Three bases:
- `collect-usage.db` in the plugin data dir (`$COLLECT_USAGE_DIR` to override; see [top README, Data and settings](../README.md#data-and-settings); back it up with plugin-backup): `calls`, `cursors`, `samples`, `meta` -> the **measure**;
- `session-labels.db` in the plugin data dir of session-labels (path given by `session-labels db`): view `labels_v1(session, key, value, ts_from, ts_to, origin)` -> the **attribution**; view `sessions_v1(session, cwd, title, first_seen, last_seen)` -> title and cwd of `report --unassigned`;
- `task-status.db` in the plugin data dir of task-status: `tasks`, `phases`, `fields`, `events` -> the **task state**.

collect-usage never imports the code of the two plugins:
- session-labels: **read** by SQL through its published views `ctx.labels_v1` and `ctx.sessions_v1` only (contract: session-labels README, "Contract for readers"), base attached as `ctx` (path given once by `session-labels db`, kept in `meta`; the CLI itself: `$SESSION_LABELS_CLI`, else `store.peer_cli`; `collect --hook` calls no peer, only the cached `context.db`), always read-only; a base without a view is opened once by `session-labels db` (which adds them), else replaced by the in-memory stand-in; the view `attributed` (calls + labels valid at their time: latest `labels_v1` row with `ts_from <= ts`) is a `TEMP` view of each connection; labels are written only by session-labels (`session-labels import` restores them on a new machine, before `collect-usage import`);
- task-status: read through its CLI only (`status.py`; `$TASK_STATUS_CLI`, else `store.peer_cli`: meta `cli.task-status`, else `claude plugin list --json`): `show --json --session <id>` (state + full profile) at each cost computation, `list --full` (reports, estimate of `dispatch.py`); in a session its `$.state` `pane` is watched (phases changed -> cost recomputed).

Without session-labels (or with a base that lacks a view), `ctx` is an empty in-memory base with the same `labels`, `sessions`, `titles` tables and `labels_v1`, `sessions_v1` views (`MEMORY_LABELS`): calls are counted, nothing is attached, every query still works. Without task-status, no profile: `_unknown` is not split. Without side-panel, the cost is published but not shown.

Collection starts from the module (`pane`), from the hooks `Stop` / `SessionEnd` (`collect_usage.py collect --hook`) and from `export` (run by plugin-backup); usage depends on the labels (task and phase of each call), not on the panel.

## Cost in the panel (module, at each trigger)

```mermaid
flowchart LR
    subgraph CC["Claude Code"]
        EV["session start, end of turn,<br/>Bash task-status / collect-usage"]
        ST["state.set: label task (session-labels),<br/>phases (task-status pane)"]
    end

    REG["hooks/register.ts"]
    PANE["collect_usage.py pane"]

    subgraph JRN["usage (collect-usage)"]
        QUOTA["quota.py<br/>point + ratio $ API / % quota"]
        USAGE["usage.py<br/>tokens of the transcripts"]
        DB[("collect-usage.db<br/>via store.py")]
    end

    TCLI["task-status show"]
    CTX[("session-labels.db")]
    STATE["$.state collect-usage/usage"]
    SP["side-panel: zone cost"]
    TS["task-status: cost and bars<br/>on the phases"]

    EV -- "1" --> REG
    ST -- "1" --> REG
    REG -- "2 python3 + COLLECT_USAGE_QUOTA" --> PANE
    PANE -- "3" --> QUOTA --> DB
    PANE -- "4" --> USAGE --> DB
    PANE -- "5" --> TCLI
    DB -. "ATTACH (read)" .-> CTX
    REG -- "6" --> STATE
    REG -- "7 $.panel.section" --> SP
    STATE -- "8 state.set" --> TS
```

1. **Trigger**: session start, end of turn, Bash command `task-status` / `collect-usage`, change of the label `task` (`$.state` `now` of session-labels) or of the phases (`$.state` `pane` of task-status: the split of `_unknown` depends on it). Reads are grouped (one more if called while reading).
2. **Call**: `register.ts` runs `python3 collect_usage.py pane --session <id> --transcript <path> --json`, with the % of the weekly quota of the session in `COLLECT_USAGE_QUOTA` (empty without a subscription).
3. **Quota**: quota point noted for any session, with or without a task; ratio $ API / % recomputed at most once a minute across all sessions (`quota.refresh`, collection of all sessions for 5 s at most, under a lease).
4. **Tokens**: new calls of the session collected; session cost = its calls; with a label `task`, `usage.track` also collects the earlier sessions of the task and sums per phase / model, with the subagents share (`store.totals`, column `agent`).
5. **Task**: `task-status show` gives profile, phases and file; `_unknown` split by `dispatch.py` (same shares for subagents); phases in profile order, `extra` for those outside the task state. 
6. **Publication**: `$.state` `{collect-usage, usage}` (amounts in the currency of the options + their text: one form after `costAs`, subscription or `%` once the ratio is calibrated, else `... API`), written only when it changes.
7. **Zones of side-panel** (soft call): `usage` (section `collect-usage-session`, after the quotas): Session, then the quota ratio (with `costAs` `subscription` / `quota`); `cost` (section `usage`): phases outside the task, models without a price, error; above the prompt: `≈ total` of the task.
8. **Phases**: task-status hears the `state.set` and pushes its sections again with, per phase, the amount and an orchestrator (orange) / agents (lavender) bar, and a legend above.

## CLI and backup

```mermaid
flowchart LR
    CLI["bin/collect-usage &lt;command&gt;<br/>(default: report)"]
    HK["hooks Stop / SessionEnd"]

    subgraph CMDS["commands"]
        COL["collect<br/>usage.collect"]
        REPORT["report.py<br/>totals per period"]
        EXP["export.py<br/>export / import"]
        LNK["link<br/>shim in the PATH"]
    end

    DB[("collect-usage.db")]
    CTX[("session-labels.db<br/>labels")]
    TSV[("DIR/usage-YYYY-MM.tsv")]
    BK["plugin-backup<br/>(daily run)"]
    CZ["backup folder<br/>(plugin-backup)"]

    CLI --> COL & REPORT & EXP & LNK
    HK -- "f" --> COL
    COL -- "f" --> DB
    REPORT -- "a" --> DB
    EXP <-- "d, e" --> DB
    EXP <-- "d, e" --> TSV
    DB -. "ATTACH: a, d, e" .-> CTX
    BK -- "d, f" --> EXP
    TSV -- "d" --> CZ
```

- **a. `report`**: reads the journal (view `attributed` = calls + labels of `ctx` valid at their time; task state through `task-status list --full` for the estimate of `_unknown`) and computes totals over a period, per project (label `project` of the session, or parent of the label `task` when below it: `perso/x/y/<task>` -> `perso/x/y`), task, file, phase, model, agent (`main`, subagent type, `_hidden`) or day / week / month; `(none)` = sessions without task, file or project, listed by `--unassigned` (cost, dates, title and cwd from `sessions_v1`, else from the transcript).
- **c. phase `_unknown`**: calls whose phase was not deduced (old resumed sessions); kept as is in the base, split at computation time (`pane`, `report`) between the phases reached according to the profile `weights` (`dispatch.py`, state and profile read from task-status).
- **d. backup**: `export.py` writes the daily totals per session as TSV, one file per month. Labels are not exported here (`session-labels export` writes its own `labels.tsv`). `export DIR` journals the new calls of every session first, then writes the files; plugin-backup runs it daily (collect-usage registers `export DIR` / `import DIR` with `$.pluginBackup.register` at `session.start`, restored after session-labels).
- **e. restore**: `import` rebuilds the base from the TSV files (a `labels.tsv` in the folder is skipped with a report line: `session-labels import` restores the labels, and must run first because the rows are attributed through `ctx`), e.g. on a new machine. Running it again adds nothing. The files hold daily totals, not message ids: imported rows have `msg` `''` (never merged).
- **f. `collect`**: journals the new calls (cursors per transcript, one transaction per session); `--hook` = the session of the hook (`transcript_path` on stdin), silent; no argument = all sessions. A call is journaled once (column `msg` = message id, unique index): the copies of a forked session (calls of its parent), the first call of a fork subagent (the call of its parent) and a transcript read again from its start are skipped, the first one collected kept (main transcript before its subagents). A cursor holds the offset, the id of the last message and the inode / size seen at the last reading (0 = unknown): a transcript shorter than the offset, or whose inode changed (file replaced), is read again from its start; a source counts as grown when its inode or size differs from the cursor (a last line that never ends costs no write once seen). The cursor sums behind the `_hidden` estimate count a skipped call only when another session holds it (the cost-state of a forked session includes the calls of its parent).

`import` without `--apply` only previews.

Schema (`store.py`, version 7): a new base is created at this schema; a base at version 6 is migrated in place at open (`cursors` gets `ino` and `size`); a base whose `meta` `version` is older is refused at open (error: migrate it first with an older version of the plugin, one that still holds the migrations).

## Settings

- plugin options (`userConfig` of `plugin.json`): `options.py` -> `CLAUDE_PLUGIN_OPTION_<KEY>` (hooks; the module passes them to the scripts), else `pluginConfigs` of the user settings (CLI outside Claude Code), else default of `plugin.json`; `eurPerUsd` / `seatEurMonth` (`collect_usage.load_prices`), `showWeeklyPct` / `showSeatCost` / `showApiCost` (module: text of the amounts, ratio line)
- file (`config.py`): `prices.yaml` (API prices), looked up in the config dir (`$COLLECT_USAGE_CONFIG`, else `<plugin data dir>/config/`; `collect-usage config-dir` prints it; see [top README, Data and settings](../README.md#data-and-settings)), else taken from the plugin

Profiles and keys of the tasks: settings of task-status (`task-status config-dir` prints the folder).
