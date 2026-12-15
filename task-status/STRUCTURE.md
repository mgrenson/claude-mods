# Structure of task-status

Internals, for changing the code (usage: `README.md`). Python 3 standard library only, plus a TS module.

## Files

| file | role |
|---|---|
| `task_status.py` | base, profiles and `keys.conf`, bindings, session task, resolver of session-labels, set / pane / GitHub, export / import, hooks, CLI |
| `profiles/default.yaml` | profile `default` (phases, actors, `done`, `fields`, `weights`) |
| `keys.conf.example` | `profile <key glob> <profile>`, `file <pattern> <key template> [closed] [track]` (outside the layout) |
| `skills/task-status/SKILL.md` | skill: when and how Claude calls the CLI |
| `hooks/hooks.json` | `SessionStart`, `PostToolUse` (`Write`, `Skill`) and `UserPromptExpansion` -> `task_status.py hook` |
| `hooks/register.ts` | module: resolver registration, `$.state` `pane`, side-panel sections, `/task`, github-link, API `$.taskStatus.profiles` |
| `types/index.d.ts` | contracts `TaskPane`, `TaskUsage`, `TaskStatusApi`, contracts of session-labels (`resolvers`), side-panel and github-link |
| `bin/task-status` | CLI wrapper (`task-status link` writes a shim to it, see README); path of the resolver (its name = origin `task-status`) |
| `plugin_data.py` | plugin data dir + move of the legacy dir (identical copy in each plugin) |
| `tests/test_state_dir.py` | state dir: env, plugin data dir, legacy move, CLI exit 1 |
| `tests/test_task_status.py` | Python tests |
| `tests/pane.test.ts` | module tests |

`.claude-plugin/types/` holds the SDK types (git-ignored, not ours).

## Base

`task-status.db` in the state dir: `$TASK_STATUS_DIR`, else the Claude Code plugin data dir
(`<data>`, see the top README "Data and settings"; `plugin_data.py`; `~/.local/state/task-status` is moved there on
first use; deleted by `claude plugin uninstall` unless `--keep-data`: back it up with plugin-backup) - `state_dir()`;
a dir that cannot be written -> one-line error, exit 1. WAL, `transaction` = `BEGIN IMMEDIATE` (`rollback=True` for previews).
`connect` writes nothing on an existing base (`meta` `version` only at creation): a read command takes no write lock.
A base whose `version` is older than `VERSION` is refused (`RuntimeError`: migrate it with an older version of the plugin).

| table | columns | meaning |
|---|---|---|
| `tasks` | `key, profile, title, file, created, closed` | register; `key` fixed at creation; `file` unique when set (`tasks_file`); `closed` = date or `''` |
| `phases` | `task, phase, state` | current state of every phase of the profile (`STATES`: todo, active, done, ko, skipped) |
| `fields` | `task, name, value` | `COMMON_FIELDS` (waiting, next, due, project, repo) + `fields` of the profile (flow, pr...) |
| `events` | `task, ts, session, name, value, origin` | every change: `created`, `phase:<k>`, `pass:<k>` (phase active again, value = why: `reprise`), fields, `title`, `file`, `closed`, `github` (PR snapshot) |
| `bindings` | `session, task, ts` | task given to a session (`use`, `new`), `task` `''` = none (`use none`); `ts` = start of the binding (`''` = from the start of the session) |
| `meta` | `key, value` | `version`, `context.db` (path of the session-labels base), `context.db.at` (when it was asked; asked again when `installed_plugins.json` is newer), `profiles.dirs` (`{source: dir}`), `bindings.seeded` |

Export / import: one TSV per table (`tasks`, `phases`, `fields`, `events`, `bindings`), `\t` `\n` `\r` `\` escaped; import reads `\n` or `\r\n` line ends.
`export <dir>` (dir mandatory: usage error without it) writes each TSV only when its
content changed (`write_if_changed`: temp file + rename) and reports `<table>.tsv: N rows written` / `nothing to write`. Import adds a binding only for a session without one (`INSERT OR IGNORE`); an export without `bindings.tsv` still imports. The module registers to plugin-backup on `session.start`
(`$.pluginBackup.register({ name, cli })`, not awaited, errors swallowed; contract declared in `types/index.d.ts`).

`bindings` (no version bump: `CREATE TABLE IF NOT EXISTS`) is filled once (`seed_bindings`, at the first read or
write of a binding, when `meta` `bindings.seeded` is missing): current label `task` of every session in `labels_v1`
of origin `task-status` (value set) or `manual` (ended -> bound to none), from its `ts_from`; only the base of
task-status is written; skipped and tried again while the base or its view is missing. `rename` renames the bindings
too. A session without binding (/clear: new id, same title) copies, once and from its start, the binding (even none)
of the most recent other session of the same `sessions_v1` title that has one (`inherit_binding`). Not exported (session data).

Flow of a task (`flow_steps`): `flows.<field flow>` of the profile (empty: the first of `flows`), else `phases`; steps = [[phase]], a nested list =
one step of parallel phases; `order_of` flattens it (phases left out at the end). `apply_set` adds `cascade()`
(written with origin `task-status`, after the given values, which win): active / done -> todo / active phases of earlier
steps done; done with no active phase after -> todo / ko phases of the first unfinished step from its own on active; then
`done_next` when the set finishes the task (`set`, `github`).

Passes are not stored: `state()` counts the `pass:<k>` events. Origins: `claude` (CLI default), `me` (`/task`),
`github`, `task-status` (hooks); `migrated` in the events of older versions.

Settings (`$TASK_STATUS_CONFIG`, else `<plugin data dir>/config/`, moved from `$XDG_CONFIG_HOME/task-status` on first use by `plugin_data.settings_dir`; unusable -> one stderr warning, no settings read; `task-status config-dir` prints it; nothing writes there): `profiles/<name>.yaml`, `keys.conf`. Profile lookup
(`profile_dirs`): user folder, then folders given by other plugins (`meta` `profiles.dirs`), then `profiles/` of the
plugin. YAML read by the own subset parser `parse_yaml`.

Env overrides used by the tests: `TASK_STATUS_DIR`, `TASK_STATUS_CONFIG`, `XDG_CONFIG_HOME`, `SESSION_LABELS_DIR` /
`SESSION_LABELS_CONFIG` (session-labels on a temporary base), `SESSION_LABELS_CLI`, `CLAUDE_CODE_SESSION_ID`.

## Flows

```mermaid
flowchart LR
    SS["hook SessionStart"] -- "hook()" --> SUM["summary as context"]
    PW["hook PostToolUse Write"] -- "written()" --> NEWF["file / new (track)"]
    SK["hook PostToolUse Skill,<br/>UserPromptExpansion"] -- "launched()" --> DB
    CLI["CLI new / set / use / link / show / pane / file"] --> DB[("task-status.db")]
    SUM & NEWF --> DB
    CLI -- "refresh_labels(), relabel(),<br/>give_by_hand()" --> SL["session-labels CLI<br/>resolve, relabel, set/unset manual"]
    SL -- "task-status resolve" --> RES["resolver_answer()"]
    RES --> DB
    SS -. "no task / file label:<br/>observe --hook" .-> SL
    DB -. "labels read-only<br/>(context_db)" .-> SLDB[("session-labels.db")]
    MOD["register.ts: session.start, turn.complete,<br/>Bash task-status, skill launched, state.set"] -- "pane --json" --> CLI
    MOD -- "$.sessionLabels.resolvers" --> SL
    MOD --> ST["$.state task-status/pane"]
    MOD --> SP["side-panel sections"]
    GH["$.state github-link/pr"] -- "github --json" --> CLI
    COST["$.state collect-usage/usage"] -- "repush" --> SP
```

- task of a session (`choose_task`, `session_task`): binding (`''` = none), else label `task` if registered, else
  the task of label `file`; an unknown key never creates a task; read only
- resolver (`task-status resolve` -> `resolver_answer`, called by session-labels as `bin/task-status resolve`, JSON on
  stdin, base read only, no CLI call, error -> exit code 2): bound -> `task`, `file` (when the task has one), `project` (its field, when set, also bound to none),
  `phase` / `pass` (`current_phase`: first active, else last reached, else first), `since` = binding start (none when
  `''`); bound to none -> all `''`; not bound -> `phase` / `pass`, and `task` / `file` only when the input labels do not
  hold them (session-labels asks a second time without the labels this resolver gave: an answer resting on its own
  label would vanish then); no task -> `{}`
- requests (`refresh_labels`: `session-labels resolve --session <id>`, once): `new`, `use`, `set` / `github` when a
  phase changed (only for a session working on that task), `file` (moved or attached), `rename`; `relabel`
  (`session-labels relabel task|file <old> <new>`) for `rename` and a moved file; `show`, `pane` and the hook ask
  nothing (read only, apart from the one-time seed of `bindings`)
- `give_by_hand` (`use`, `new` not from the hook): a manual label of the session holding another task / file blocks the
  resolver -> the choice is passed as manual input (`set task=... [file=...] --origin manual`, from the start or now
  like the binding; `unset` for what is now empty); without such a label, nothing but the binding
- `hook` (`SessionStart`, synchronous): no `task` / `file` label yet -> runs `session-labels observe --hook` first;
  all the session-labels calls of a hook run share `HOOK_BUDGET` (15 s, then skipped), base busy timeout 5 s ->
  `timeout` of `hooks.json` (30 s) stays above the whole run
- key of a task file (`file_rule`): `session-labels key-of <path> --json` (`layout_key`, answer kept per path in the
  process): `task` set -> key, closed = `archived`, track = open; in the layout without `task` -> no task; exit 1
  (outside the layout) -> `file` lines of `keys.conf`; CLI missing / failing / timeout -> same, one stderr warning
  per process
- `written` (`PostToolUse`): task file (`file_rule`), not closed -> `file` for a task without a live file, or `new`
  for a tracked file
- `launched` (`PostToolUse` of `Skill`: `tool_input.skill`; `UserPromptExpansion`: `command_name`, a typed `/skill` does
  not go through the Skill tool): last segment of the name in `skills` of the profile -> `apply_set` of that phase
  active, when it is todo and the later steps of `flow_steps` hold only todo / skipped phases; no output
- profile of a task not found (plugin giving it uninstalled): `task_profile` returns a stand-in with the phases stored
  for the task (name kept, nothing added or lost), warning on stderr once per process and `warning` in `state()` /
  `pane()` / `show` / summary; `load_profile` of an unknown name (new task) -> `default` with the same warning
- module: `refresh` reads the pane and publishes it, gives the PR to github-link and pushes sections when side-panel answers
  (`hasPanel`): a missing consumer is skipped, never the publishing; groups concurrent calls; `session.start` and
  `session.load` (/clear, /resume...: caches reset) -> `refresh`; `state.set` of
  `{session-labels, now}` (task / file changed) -> `refresh`; `classic.PostToolUse` of `Skill` and
  `classic.UserPromptExpansion` -> `refresh` after `next` (the command hooks run inside it); `{collect-usage, usage}` -> `repush` (sections only);
  `{github-link, pr}` -> `applyGithub` (not when found via `cwd`)

## What it publishes, its API, what it reads

- `$.state` `{task-status, pane}` = `TaskPane` (`pane()` output, `{}` without task, `error` on failure, `warning`),
  with or without side-panel. Read by collect-usage (`state.set` hook: phases changed -> cost recomputed)
- side-panel sections `task-head`, `task-links`, `task-status`, `task-pills`, `task-next`, `task-details` (`IDS`),
  built by `sectionsOf`; command `/task` (`taskCommand`)
- API `$.taskStatus.profiles({ source, dir })` (`TaskStatusApi`, added at `engine.create`): runs
  `task_status.py profiles --source S --dir D` -> `give_dirs` in `meta`; empty `dir` removes the source
- CLI read by others: collect-usage (`show --json --session <id>`, `list --full`), `session-name` resolver of
  session-labels (`list --full`), session-labels (`bin/task-status resolve`, the resolver)
- reads: session-labels base in SQL, read-only, through its published view `labels_v1` only (`session_labels`,
  `bind_start`; contract: session-labels README, "Contract for readers"; a base without the view -> no labels; path
  from `session-labels db`, kept in `meta` `context.db`); `$.state` of session-labels, collect-usage (`TaskUsage`), github-link; soft calls `$.panel.*`,
  `$.githubLink.watch`

## Ownership

A component writes only to its own data; the others read its published state. task-status writes only its base:
the labels of session-labels come from its resolver, or from requests to the session-labels CLI (`context()`,
`ask_labels()`; `peer_cli()`: `$SESSION_LABELS_CLI`, else meta cli.session-labels, else `claude plugin list --json`): `resolve`,
`relabel`, and `set` / `unset --origin manual` for a choice typed by the person (`give_by_hand`). A test fails on any
label write in the source (`UPDATE labels`, `set_labels`, `write_labels`...).

Nothing outside writes the task-status base: collect-usage, session-labels and github-link only go through its CLI.

## Tests

From the plugin folder: `python3 -m unittest discover -s tests`, `claude plugin test .` (module) and `npx -p typescript tsc -p .` (types). The Python tests
need the session-labels CLI (`$SESSION_LABELS_CLI`, by default `../session-labels/bin/session-labels`; skipped without it) and the profile `odoo-ps` of
`../task-status-odoo-ps/profiles` (given with `give_dirs`).
- `test_task_status.py`: given profile folders, keys from `key-of` (layout.conf: open / archived item, cache,
  fallback to `keys.conf` when the CLI is missing / fails / times out, warning once), `keys.conf` keys and profiles, create / set / passes / unknown names,
  `find_task`, `list`, `pane` (badges, waits, `done_next`, title without key prefix), cascade of the flow (nested flows,
  groups, earlier todo / active closed, next step active, KO, given values win, phases out of the flow, `done_next`, github), GitHub mapping (field pr emptied when going back before pr with a merged PR), session task,
  `new_key`, labels through the view `labels_v1` (value at T, ended left out, `bind_start`, base without the view),
  CLI `new` / `use` / `set`, resolver answers (binding, by label `task` / `file`, none, phase / pass, `since`, errors),
  seed of `bindings` from `labels_v1` (once, read only, waits for the view, no CLI call in the resolver), `use` over
  an old manual label, no label write (source grep, requests logged by a fake CLI: `resolve`, `relabel`), `rename`,
  `file`, hooks (`hook`, `written`, `launched`, observe run), export /
  import round trip (and `\r\n`, bindings, idempotent, old export without bindings), write only on change, export without dir -> usage error, base opened without write lock, older schema refused,
  `context.db` revalidated, hook budget vs `hooks.json` timeouts, profile not found (stand-in, warnings)
- `pane.test.ts`: resolver registered at session start (soft), `sectionsOf` (zones, waits vs pills, cost bars and legend, options, github-link link), `fromOptions`, plugin-backup registration (not awaited, errors swallowed, absent plugin-backup tolerated),
  `/task`, pane read after a skill launched, pane published without side-panel, warning under the heading
