# claude-mods

Claude Code plugins for coding on projects with several sessions open all day.
They answer, at a glance: **What am I working on? Where is my task at? What's next? What does it cost?**

Marketplace `claude-mods` (`.claude-plugin/marketplace.json`).

## What you get

| without | with these plugins |
|---|---|
| 4 terminals open: which one is on which task? | each session shows its project, task and phase in a pane beside the chat |
| after `/clear`, explain again where you were | the new session gets back the phase, the next action and the file of its task |
| "what was the next step already?" | the next action, framed, always visible |
| the weekly quota runs out, no idea on what | cost per session, per task, per phase, main conversation vs agents |
| a status line with folder and model | context fill and 5h / 7d quotas, colored, above the prompt |
| PR reviewed, phases updated by hand | review phases follow the PR |

## How to work with it: one file per task

Keep the memory of each task in a Markdown file, its state in task-status:

```
clients/acme/tasks/4321-sepa-export.md     what was found, decided, dropped (file:line), next step
clients/acme/tasks/resources/4321-*.sql    scripts, queries, logs of the task
clients/acme/tasks/archive/                finished tasks
```

1. `claude -n "odoo/acme/4321 : implementation - sepa export"`: the session is tied to task 4321 (the name starts with its key `<area>/<project>/<task>`)
2. Claude writes the file: the task is created with its phases (analysis, dev, review...) - path on a `track` pattern of task-status, else `task-status new` ([task files](task-status/README.md#task-files-optional))
3. at each milestone Claude updates the file and the phase; the pane follows
4. end of a phase: `/clear`, the next session gets the state and the path of the file, and resumes from there
5. task done: the file goes to `archive/`; `collect-usage --by task` tells what it cost

Without files it works too: sessions are still counted per project, from their name or folder.
To make Claude work this way: [CLAUDE.md snippet](#claudemd-snippet).

## Which plugins for what

| I want... | plugin | in the pane | needs | commands |
|---|---|---|---|---|
| a pane beside the chat, and the row above the prompt in place of a custom status line: folder, branch, model, context fill, 5h / 7d quotas | [side-panel](side-panel/README.md) | the usage rows (Model, Context, 5h, 7d), the labels, Path, Branch, and the sections of the others; above the prompt: the usage row first | - | `/panel` |
| to know what each session works on, even without a task file, and fix it by hand; the session named from the layout (`<area>/<project>/<task> : <phase> - <subject>`) | [session-labels](session-labels/README.md) | labels of the session (Activity, Project...) | - | CLI `session-labels` |
| to follow the phases of a task, what I wait for, the next action | [task-status](task-status/README.md) | phases with progress, pills, next action; task title only when the session has no name | session-labels | CLI `task-status`, skill, `/task` |
| the cost of my sessions and tasks (€ API, % of the weekly quota, € of subscription), reports | [collect-usage](collect-usage/README.md) | cost of the session / task, per phase, main conversation / agents | session-labels, task-status | CLI `collect-usage` |
| not to lose the bases above (uninstall, new machine) | [plugin-backup](plugin-backup/README.md) | - | - | CLI `plugin-backup` |
| the GitHub repo and PR of the session | [github-link](github-link/README.md) | rows `Repo`, `Branch` (links), `PR` (link, state in color); with task-status, the review phases follow it | the `gh` program | - |
| Odoo PS sessions: task of a worktree, client vars (version, branch), context at session start, odoo.com link | [session-labels-odoo](session-labels-odoo/README.md) | rows of the task: odoo.com link, version, flow, branch | session-labels | - |
| the phases of an Odoo PS client task | [task-status-odoo-ps](task-status-odoo-ps/README.md) | PS phases | task-status | - |
| to give an odoo.com task to Claude: description, images, Excalidraw boards | [task-paste](task-paste/README.md) | - | `wl-paste` or `xclip`, Chrome | CLI `task-paste`, `/task-paste` |
| to be called MGR (then: the link to the local Odoo instance of the session, through MGR's own helper scripts, its state and buttons to start / stop it) | [session-labels-odoo-mgr](session-labels-odoo-mgr/README.md) | local URL, local server | session-labels-odoo | - |

"needs" = `dependencies` of `plugin.json`, installed with the plugin. Everything else is optional: a missing peer means less shown, never an error. side-panel, session-labels, plugin-backup and github-link work alone (github-link is shown only with side-panel).

A good start is the generic set (level 1 of the Quick start below); add the Odoo plugins when you work on Odoo PS tasks.

## What the pane looks like

<!-- TODO screenshots, in docs/img/, one per state:
  1. side-panel alone: title, folder, branch, model
  2. labels, no task
  3. task without phases (profile with no phase)
  4. task with phases in progress: cost bars main conversation / agents, pills, next action
  5. KO and new pass of a phase
  6. Odoo session: client, links, local URL
  7. PR followed (github-link)
-->

side-panel owns the layout: a fixed list of zones, in this order. It fills some rows itself (native: shown with side-panel alone) and draws in each zone the sections the other plugins push with `$.panel.section({zone, order, blocks})` (marked `‹ ›`). Real pane: no zone names, a thin rule or a blank row between zones; details in the [side-panel README](side-panel/README.md#what-it-shows) and its [STRUCTURE](side-panel/STRUCTURE.md#zones).

Docked pane (beside the chat):

```
┌─ usage ───────────────────────────────────────────────┐
│ Model     Opus 5.5 (high)                    native   │  option showModel
│ Context   12% 123k/1000k ! consider /compact native   │  option showUsage, ctxWarnK / ctxAlertK
│ 5h        16% reset 3h10                     native   │  quotaWarnPct / quotaAlertPct
│ 7d         7% reset 4d2h                     native   │  (subscription only)
│ ‹ Session ≈ 1.60 $ ›                  collect-usage   │
├─ session ─────────────────────────────────────────────┤
│ Activity  dev                                native   │  labels valid now (needs session-labels),
│ Project   odoo/acme                          native   │  options showLabel<Key>
│ Path      ~/dev/odoo/worktrees/17.0-acme-4321  native │  option showFolder
│ Branch    17.0-acme-4321-mgr                 native   │  option showBranch
├─ head ────────────────────────────────────────────────┤
│ ‹ Task, Version, Flow ›   session-labels-odoo, task-status
├─ links ───────────────────────────────────────────────┤
│ ‹ Local, Repo, Branch, PR › session-labels-odoo-mgr, github-link
├─ status ──────────────────────────────────────────────┤
│ ‹ pills, bar, phases with cost ›   task-status (+ collect-usage)
├─ cost ────────────────────────────────────────────────┤
│ ‹ No active phase ›       collect-usage
├─ next ────────────────────────────────────────────────┤
│ ‹ Next action ›           task-status
├─ details ─────────────────────────────────────────────┤
│ ‹ Description ›           task-status
└───────────────────────────────────────────────────────┘
  ‹ any other zone ›  drawn last
```

Above the prompt (classic mode), one row per zone:

```
native     ~/work/acme | Opus 5.5 (high) | ctx 12% 123k/1000k | 5h 16% reset 3h10 | 7d 7% reset 4d2h
           (replaces a custom status line: always first, never cut)
‹ top ›    phases on one wrapping row                      task-status
‹ line ›   pills, count, ≈ total, links on one shared row  task-status, collect-usage, -odoo, github-link
‹ bottom › Next: ... truncated                             task-status
```

## Prerequisites

- Claude Code with mods (plugins with a TypeScript module: `$.state`, `$.panel`, `claude plugin test`); the minimal version is not stated anywhere in the plugins (not verified)
- Python 3.9+, standard library only (`str.removeprefix` is the newest feature used; SQLite 3.24+ for `ON CONFLICT ... DO UPDATE`). Not guaranteed on Windows
- `git`; `gh` logged in for github-link only
- Linux and macOS are supported; Linux is the tested platform, macOS is not tested yet (POSIX shell, BSD `grep`, Python 3.9 of the Xcode tools). Windows is not supported. Known gap on macOS: session-labels reads `/proc` to find the launch name of a session (`claude -n`), so on macOS a session named at launch has no title until its first `/rename`. The plugin-backup timer: systemd (Linux) or launchd (macOS)
- contributors only: `claude plugin validate .`, `claude plugin test .`, `tsc -p .` (no `tsc` on the PATH: `npx -p typescript tsc -p .`)

## Quick start

```bash
claude plugin marketplace add <path of the clone of this repository>
```

Then install the plugins of your level (`claude plugin install <plugin>@claude-mods`; dependencies come along):

1. generic: `side-panel`, `session-labels`, `task-status`, `collect-usage`, `plugin-backup`, `github-link`
2. Odoo: level 1 + `session-labels-odoo` (copy its `odoo.conf.example` to its config dir, see Data), `task-status-odoo-ps`, `task-paste`
3. personal conventions: level 2 + `session-labels-odoo-mgr`. It needs the option `odooTools`: a folder of the author's Odoo helper scripts (the default path is the author's). Without it (default folder missing) the plugin does not stay silent: `local_url.py` fails and the pane shows its error text in the `links` zone. Do not install it without those tools

Then:

- restart Claude Code (`/clear` does not reload plugins); the pane is shown in every session, `/panel` reopens it after a manual close
- terminal CLIs: once, from Claude's Bash tool (its `bin/` is on the PATH there), run `session-labels link`, `task-status link`, `collect-usage link`, `plugin-backup link`: shims in `~/.local/bin`, which must be on your `PATH` (`--dir D` to choose, `--force` to overwrite another file)
- check: `session-labels now` (title and labels of the session), `task-status show` (task of the session, `{}` without one), `collect-usage --week` (totals), `plugin-backup list` (registered plugins, last run)

Each plugin has its own `README.md` (usage, options, CLI) and, for the larger ones, a `STRUCTURE.md` (internals).

## Starting with existing sessions

Your past sessions can be counted and attributed too, from their transcripts (`~/.claude/projects`):

```bash
collect-usage collect                     # counts the calls of every session, old ones included
session-labels resolve --all              # preview of the labels the resolvers give them (session name, folder)
session-labels resolve --all --apply      # writes them (backup of the base first)
collect-usage report --unassigned         # sessions still without a project
session-labels set project=... --session <id> --from start   # fix one by hand
collect-usage --month --by project        # check
```

Claude Code deletes transcripts after 30 days: set `"cleanupPeriodDays": 365` in `~/.claude/settings.json` as soon as possible to keep more.

## How it works

- **measure apart from meaning**: collect-usage counts the tokens of every call of every session, without knowing anything about tasks
- **labels per time range**: session-labels puts `key=value` labels on a session from a given time (`project=odoo/acme`, `task=odoo/acme/4321`, `phase=analysis`); a session that changes task is counted on each in turn; a label fixed later applies backwards
- **resolvers give the labels**: the session name, task-status (task and phase), session-labels-odoo (Odoo client and task)
- **one plugin, one job, its own data**: each works alone, a missing peer means less shown, never an error

## CLAUDE.md snippet

To make Claude follow the method, add to your `CLAUDE.md` (adapt the path):

```
- each task has its file `clients/<client>/tasks/<id>-<name>.md`: update it at each milestone
  (facts `file:line`, leads dropped, decisions, current state, next step)
- state of the task (phases, waiting, next): skill `task-status`
- end of a phase: say so and suggest `/clear` + resume from the file
```

## Glossary

- **session**: one Claude Code conversation (a `/clear` starts a new one)
- **label**: `key=value` on a session over a time range (keys: `project`, `task`, `file`, `activity`, `subject`, `phase`, `pass`...); only session-labels writes them
- **resolver**: a command that answers the labels of a session (task-status, session-labels-odoo, the built-in `session-name`); lower priority number runs first
- **phase / pass**: a step of a task (analysis, review...) / one more round of a phase after a KO or reopening
- **profile**: the list of phases and fields of a kind of task (task-status; `odoo-ps` here)
- **section**: a block of the pane pushed by a plugin into a zone (`$.panel.section`)
- **`$.state`**: values a plugin publishes in a session for the others (`{plugin, key}`)

## Vocabulary consumed

| consumer | label keys read | how |
|---|---|---|
| side-panel | any; `project`, `task`, `file`, `activity` shown by default, `subject`, `phase`, `pass` hidden | options `showLabel<Key>`; `task` / `file` never shown while a `head` section exists |
| collect-usage | `project`, `task`, `file`, `phase`, `pass` | reports by project level (`collect-usage [PROJECT]`), `--by item,project,task,file,phase,model,agent,day,week,month`, `--project` |
| task-status | `task`, `file` | task of a session (also answers `task`, `file`, `project`, `phase`, `pass` as a resolver) |
| session-labels-odoo | `project`, `task` | `{client, taskId, ...}` state (plus `flow` read from `{task-status, pane}`); answers `project`, `task`, `file` for a cwd in a task worktree |
| session-labels | `file`, origin `manual` | resolvers run again while `file` is missing; a manual label is never replaced by a resolver |

## Data and settings

- each plugin's data dir: `${CLAUDE_CONFIG_DIR:-~/.claude}/plugins/data/<plugin>-claude-mods/` (`plugin_data.py`); bases live there, settings files in its `config/` sub-folder
- bases: `session-labels.db`, `task-status.db`, `collect-usage.db`, `plugin-backup.db`; the other plugins keep no data
- overrides: `SESSION_LABELS_DIR`, `TASK_STATUS_DIR`, `COLLECT_USAGE_DIR`, `PLUGIN_BACKUP_DB` (bases); `SESSION_LABELS_CONFIG`, `TASK_STATUS_CONFIG`, `COLLECT_USAGE_CONFIG`, `SESSION_LABELS_ODOO_CONFIG` (settings)
- the old `~/.local/state/<plugin>` and `~/.config/<plugin>` are moved there on first access
- `claude plugin uninstall` deletes the data dir unless `--keep-data`: use plugin-backup
- print a settings dir: `session-labels config-dir`, `task-status config-dir`, `collect-usage config-dir`; session-labels-odoo has no shim: `python3 <plugin>/odoo_labels.py config-dir`
- files you write (all optional except the Odoo one): `session-labels`: `resolvers.conf`, `layout.conf`; `session-labels-odoo`: `odoo.conf` (no file: inactive); `task-status`: `keys.conf`, `profiles/`; `collect-usage`: `prices.yaml`

## Options

Plugin options (`userConfig`): asked when installing from `/plugin`, changed by `/plugin configure <plugin>@claude-mods` or one line per option in `/config` (titles prefixed by plugin), applied when Claude Code restarts. In a session, the plugins get them as `CLAUDE_PLUGIN_OPTION_<KEY>`. The CLIs out of a session read only the user scope, `pluginConfigs` of `<config dir>/settings.json` (`options.py`); options set in a project or local scope are not seen by them.

| plugin | prefix | options |
|---|---|---|
| collect-usage | `Usage:` | `costAs`, `currency`, `rate`, `seatPrice` |
| task-status | `Task:` | `barScale`, `showAgentSplit`, `showPills`, `showNext`, `showLinks`, `showDescription` |
| plugin-backup | `Backup:` | `backupDir`, `afterCommand` |
| side-panel | `Panel:` | `showFolder`, `showBranch`, `showModel`, `showLabel<Key>`, `showUsage`, `ctxWarnK`, `ctxAlertK`, `quotaWarnPct`, `quotaAlertPct` |
| session-labels-odoo-mgr | `Odoo:` | `odooTools` |

## Backup

plugin-backup exports the bases of the plugins that register with it (session-labels, task-status, collect-usage; each at session start, only when plugin-backup is installed) as TSV files, one sub-folder per plugin. The others (github-link, side-panel, the Odoo ones) hold no base.

- folder: option `backupDir`, default `<plugin-backup data dir>/backups/<plugin>/` (deleted with the plugin by uninstall: set `backupDir` or `afterCommand`)
- `afterCommand`: shell command run in the folder after a fully successful run (env `PLUGIN_BACKUP_DIR`), retried until it exits 0, e.g. `git add -A && git commit -m backup && git push`; keep the folder in a versioned folder
- runs: `plugin-backup run --due` at the first session of each day; `plugin-backup timer install [--time HH:MM]` adds a systemd (Linux) or launchd (macOS) timer for days without session
- restore (new machine, plugins installed): `plugin-backup restore DIR` (dry run: reports only), then `plugin-backup restore DIR --apply`; order follows `after` (session-labels first)

## For contributors

### Rule between plugins

**A plugin writes only to its own data. The others read the state it publishes, and only the plugin that reads it decides what to do with it.**

- publish: `$.state` `{<plugin>, <key>}` in a session, written only when it changed; a CLI (`--json`) out of a session; for bulk reads by SQL, a read-only view of its base, versioned (`<name>_v1`, never changed: a new shape is `_v2`) and documented as a contract in its README
- read: `$.state.get` and a `state.set` hook to follow changes, or the CLI; by SQL only through a published view, base attached read-only (`file:<path>?mode=ro`), never its tables, never writing; never the code of another plugin
- give something to another plugin: through its API (`$.panel`, `$.githubLink`, `$.taskStatus`), called softly (`try { ... } catch {}`) when it is not a declared dependency
- nothing of the user's setup in a plugin (command, skill, script, path, git config key): the plugin has the mechanism, the conf of the user gives the names
- every plugin works alone: a missing peer means less shown, never an error

session-labels is the only writer of labels (it exports and imports them itself: `session-labels export` / `import`, `labels.tsv`; collect-usage `import` skips that file and needs `session-labels import` first): task-status gives its answers through a resolver and only asks session-labels to run again (`resolve --session`, `relabel`) or, when an old manual label contradicts it, to record the choice (`set --origin manual`).

### Links

```mermaid
flowchart LR
    SL["session-labels<br/>now"]
    SLO["session-labels-odoo<br/>odoo"]
    SLM["session-labels-odoo-mgr<br/>local"]
    TS["task-status<br/>pane"]
    TSO["task-status-odoo-ps"]
    CU["collect-usage<br/>usage"]
    GH["github-link<br/>pr, repo, watches"]
    SP["side-panel<br/>sections, base"]
    PB["plugin-backup<br/>register"]

    SLO -- "resolver (20)" --> SL
    TS -- "resolver (10)" --> SL
    SL -. "now" .-> SLO & TS & CU & SP
    SLO -. "odoo" .-> SLM
    TS -. "pane" .-> CU & SLO
    CU -. "usage" .-> TS
    GH -. "pr" .-> TS
    TSO -- "$.taskStatus.profiles" --> TS
    TS & SLO -- "$.githubLink.watch" --> GH
    TS & CU & SLO & SLM & GH -- "$.panel.section" --> SP
    SL & TS & CU -- "$.pluginBackup.register" --> PB
    TS -. "resolve / relabel / set manual (CLI)" .-> SL
```

Dotted: `$.state` read (and followed by a `state.set` hook); plain: API call or resolver. Out of a session, the CLIs read each other the same way: collect-usage -> `task-status show --json`, `session-labels db`; task-status -> the CLI of session-labels (`resolve --session`, `relabel`, `set|unset --origin manual`, `observe --hook`, `db`); plugin-backup -> `export` / `import` of each registered plugin; session-labels runs the resolver `task-status resolve`.

#### Finding another plugin's CLI

No lookup in the `PATH` or next to the plugin (installed plugins are copies, and a shim would find itself). The consumer's Python takes, in order:
- `SESSION_LABELS_CLI` / `TASK_STATUS_CLI` when set, even empty (empty = peer absent, no lookup): in a session, the module passes the path given by the peer's `cli()`
- out of a session (timer, terminal, command hooks): the path kept in its meta `cli.<plugin>` while it exists and `<config dir>/plugins/installed_plugins.json` is not newer; else `claude plugin list --json` (first enabled entry, `readFromFolder` else `installPath`), kept in meta (a failure for 10 min)
- `collect --hook` calls no other plugin: labels base of the path kept in meta, else an empty stand-in

Terminal: `<cli> link [--dir D] [--force]` writes a shim `~/.local/bin/<cli>` that finds the installed plugin at each call (cache `$XDG_CACHE_HOME/<plugin>/cli`, same rule); it replaces a symlink or an earlier shim, any other file only with `--force`.

#### Published views (SQL)

| view | owner | shape | read by |
|---|---|---|---|
| `labels_v1` | session-labels | `(session, key, value, ts_from, ts_to, origin)`: one row per label change, `ts_to` `NULL` = still valid, value `''` = ended | collect-usage (`attributed`, `labels_at`, export), task-status (`session_labels`, `bind_start`) |
| `sessions_v1` | session-labels | `(session, cwd, title, first_seen, last_seen)`: one row per session seen, `title` = last title (`''` before the first) | collect-usage (`report --unassigned`) |

Contract and queries: [session-labels README, "Contract for readers"](session-labels/README.md#contract-for-readers). A reader that finds no view (no base, or a base made by an older owner) reads no labels: an empty stand-in, never an error.

#### Published state (`$.state`)

| key | producer | value | read by |
|---|---|---|---|
| `{session-labels, now}` | session-labels | `{title, labels}` valid now | side-panel, task-status, collect-usage, session-labels-odoo |
| `{task-status, pane}` | task-status | task of the session: title, phases, badges, next, PR, flow | session-labels-odoo; collect-usage (change trigger only, data through `task-status show --json`) |
| `{collect-usage, usage}` | collect-usage | cost of the session, of its task, per phase (orchestrator / agents), texts | task-status |
| `{session-labels-odoo, odoo}` | session-labels-odoo | `{client, taskId, version, flow, worktree, branch, links}` | session-labels-odoo-mgr |
| `{session-labels-odoo-mgr, local}` | session-labels-odoo-mgr | `{url, server}` of the local instance (`server`: state of the local server) | - |
| `{session-labels-odoo-mgr, logs}` | session-labels-odoo-mgr | `{key, text}`: last lines of the server log, for its pane | - |
| `{github-link, pr}`, `{github-link, repo}`, `{github-link, watches}` | github-link | PR followed, repo + branch of the folder, watch requests | task-status (`pr`) |
| `{side-panel, sections}`, `{side-panel, base}` | side-panel | sections pushed, cwd / branch / model (id, name, effort) | side-panel; session-labels-odoo (`base`: branch shown) |
| `{side-panel, action}` | side-panel | `{section, row, action, nonce}`: last press of a row button | session-labels-odoo-mgr |
| `{side-panel, usage}` | side-panel | `{tokens, window, percent, limits}`: context now, quotas 5h / 7d `{kind, percent, resetsAt}` (from `$.session.usage()`) | side-panel |

Contracts: `types/index.d.ts` of each producer; a consumer declares locally the part it reads.

#### APIs

| API | given by | used by | what |
|---|---|---|---|
| `$.panel.section({id, zone, order, blocks, inline})`, `$.panel.remove({id})` | side-panel | task-status, collect-usage, github-link, session-labels-odoo, session-labels-odoo-mgr | a section of the pane, in a zone: `usage`, `session`, `head`, `links`, `status`, `cost`, `next`, `details` (docked), `top`, `line`, `bottom` (inline) |
| `$.githubLink.watch({source, ref?, dir?, repo?})` | github-link | task-status (`ref` from the field `pr`, `repo` from the field `repo`), session-labels-odoo (`dir` = worktree, else `repo` of the client) | which PR to follow; `repo`: the repo shown when no folder has a GitHub `origin` |
| `$.taskStatus.profiles({source, dir})` | task-status | task-status-odoo-ps | a folder of profiles |
| `$.sessionLabels.resolvers({source, path, priority?})` | session-labels | task-status (priority 10), session-labels-odoo (`odoo_labels.py`, priority 20) | registers a resolver (`<command> resolve`, JSON in / out: labels of a session); lower priority first, `session-name` = 1000; CLI `session-labels resolvers`; protocol in the session-labels README |
| `$.pluginBackup.register({name, cli, after?})` | plugin-backup | session-labels, task-status, collect-usage | registers the CLI (`export DIR` / `import DIR [--apply]`) to back up; `after` = restore order |
| `$.sessionLabels.cli()`, `$.taskStatus.cli()` | session-labels, task-status | task-status, collect-usage | path of the CLI of the installed plugin (`<root>/bin/<cli>`), passed as `SESSION_LABELS_CLI` / `TASK_STATUS_CLI` to the consumer's Python |

### Checks

From each plugin folder: `claude plugin validate .`, `claude plugin test .` (TS module), `tsc -p .`, and `python3 -m unittest discover -s tests` for the plugins with Python.
