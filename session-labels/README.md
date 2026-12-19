# session-labels

**What for**: know what each session works on (project, task, phase...), even a session without a task file, and fix it by hand when it is wrong. Install it as the base of the others: collect-usage counts costs per label, task-status and session-labels-odoo feed it.

Claude Code plugin: what each session works on, as **labels per time range** (`project`, `task`, `file`, `phase`, `pass`...). Used to attribute usage (collect-usage joins calls with the labels valid at call time) and by the side panel. Python 3, standard library only. Shared facts (data and config dirs, options, backup, `link`, rule between plugins, published views, `$.state`, APIs) are in the [top README](../README.md).

## Install

- `claude plugin install session-labels@claude-mods` (marketplace `claude-mods`, added from a clone of this repository: [Quick start](../README.md#quick-start))
- CLI in a terminal: run `session-labels link` once, from Claude's Bash tool (the plugin `bin/` is on its PATH there, not in a terminal); it writes a shim `~/.local/bin/session-labels` that finds the installed plugin at each call (see "CLI" below)
- check (from the plugin folder): [Checks](../README.md#checks)

## What it does

- database `session-labels.db` in `<data>`, the plugin data dir (`$SESSION_LABELS_DIR` overrides; the old `~/.local/state/session-labels` is moved there on first use; deleted by `claude plugin uninstall` unless `--keep-data`: back it up with plugin-backup). Details: [Data and settings](../README.md#data-and-settings). Where the plugin is not installed and `CLAUDE_PLUGIN_DATA` is unset, the old folder is used as it is
- tables: `labels`, `sessions`, `titles`, `resolvers` (registered resolvers), `meta` (schema version)
- `labels(session, ts_from, key, value, origin)` (read by the other plugins through the view `labels_v1`, see "Contract for readers"): valid from `ts_from` to the next label of the same key (empty `ts_from` = start of session, empty value = end of the label); UTC times `YYYY-MM-DDTHH:MM:SS.mmmZ`
- `origin`: `manual` (set by hand), a resolver name (e.g. `task-status`, `odoo_labels`), `migrated`; a write of another origin never replaces a `manual` label
- `SessionStart` and `UserPromptSubmit` hooks (async) -> `observe --hook`: notes the session (`sessions`: transcript, cwd, pid) and each title change (`titles`: transcript title, else the `-n` / `--name` of the launch, read from the `claude` process in `/proc`: see "Limits")
- session name set by a hook (`title --hook`, synchronous, short timeout, always exit 0, prints only when the name changes; `session_title.py`), in the grammar of the layout (`<area>/<project>/<task> : <phase> - <subject>`, without a task `<area>/<project> : <subject>`, see "Layout"):
  - a name outside that grammar (a free name) is never touched; no layout, or a cwd outside it: nothing
  - first prompt of a session without a name: a task file of the project of the cwd cited in the prompt (absolute, `~`, relative to the cwd or to the project folder, `*` allowed, one file only) -> `<task key> : <phase> - <H1 of the file>` (H1 without the task at its start); else `<project key> : <start of the prompt>` (first line, markdown marks removed, lowercase, cut at a word within 50 characters); a prompt starting with `/` or `<`: nothing
  - later prompts: a name without a task and a label `task` of the same project -> the task key is added (subject kept); a name with a task, label `task` = that key and its label `phase` changed -> phase replaced (a phase that only details it is kept: `review pull/7` for `review`)
  - phase: the label `phase` of the session (given by a resolver such as task-status, not the one `session-name` reads from the name); for a task cited in the first prompt, and at `SessionStart` (resume: the labels may be old), the registered resolvers are asked with the labels `{task, file}` (3 s); none -> no phase. So session-labels names sessions without task-status, phases left out
  - after `/clear` the name stays: the next prompts take over
- resolvers (below): run again by `observe` when the title or the cwd changes, or while the session has no `file` label
- after `/clear` (new session, same title): a session without a `manual` label gets, from its start, the current `manual` labels of the latest session with the same title
- TS module (`hooks/register.ts`): publishes `$.state` `{session-labels, now}` = `{title, labels}` (`session-labels now --json`: current title, labels valid now; contract in `types/index.d.ts`). Read at `session.start` (+ 3 s, so the async `observe` hook has noted the session), at each end of turn and after a Bash command `session-labels` / `task-status`; written only when changed. Other plugins read it without a dependency (`$.state.get`, automatic redraw) or follow it with a `state.set` hook

## Vocabulary

Keys are free text; the plugins agree on these (consumers: [Vocabulary consumed](../README.md#vocabulary-consumed)).

- produced by the built-in resolver `session-name`: `project`, `task`, `file`, `subject`, `phase` (it reads no label: only the session title, cwd and transcript)
- layout (`layout.conf`, "Layout" below): `project` = `<area>/<project>` (area = the first level, e.g. `odoo`, `perso`, `tools`; no label of its own), `task` = `<area>/<project>/<task>` (also the task-status key), `file` = the task file
- produced by the resolvers of other plugins: task-status (`task`, `file`, `project`, `phase`, `pass`), session-labels-odoo (`project`, `task`, `activity`, `subject`, `file`)
- by hand: any key, `session-labels set key=value`
- read by session-labels itself: `file` (the resolvers run again at each prompt while the session has none) and the origin `manual` (kept over any resolver, inherited after `/clear`)

## Limits

- Linux only for the launch name: `claude_process` walks `/proc/<pid>/cmdline` and `stat` up from the hook process to find the `claude` command line (`-n` / `--name`). Without `/proc` (macOS: to do, e.g. `sysctl` `KERN_PROCARGS2`) it finds none and goes on: the title then comes only from the transcript (`custom-title`), so a session named at launch but not yet renamed has no title, and `sessions.pid` is 0
- transcripts are read with `grep` (titles, files read by `session-name`): `grep` must be on the PATH
- an unwritable data dir: one-line error, exit 1 (`observe` never fails, exit 0)

## Backup (export / import)

- install plugin-backup: session-labels registers itself at `session.start` (`$.pluginBackup.register`, no dependency: without plugin-backup nothing happens) and is exported / restored by it, first in the restore order. Manual: `session-labels export DIR` / `import DIR [--apply]`
- `session-labels export DIR`: one TSV per table into DIR (DIR mandatory: usage error without it): `labels.tsv` (`session, ts_from, key, value, origin`, the format collect-usage exports), `titles.tsv` (`session, ts, title`), `sessions.tsv` (`session, transcript, cwd, first_seen, last_seen`, no `pid`). Not `resolvers` (machine specific), not `meta`. Header line, rows sorted, the home folder written `~` (transcript, cwd, value of a `file` label), values escaped (`\t`, `\n`, `\r`, `\\`); a file is rewritten only when its content changes (temp file, renamed)
- `session-labels import DIR [--apply]`: adds what the files hold beyond the base (labels and titles by primary key, sessions by id), never overwrites; `~` expanded back to the home folder; without `--apply` one transaction rolled back, the report says what would be added; a second run adds nothing. A `labels.tsv` exported by collect-usage imports as is

## Contract for readers

Other plugins read the base by SQL only through the published view, never through its tables, never writing. Attach it read-only (path: `session-labels db`):

```sql
ATTACH DATABASE 'file:<path>?mode=ro' AS ctx;   -- sqlite3.connect(..., uri=True)
```

**`labels_v1(session, key, value, ts_from, ts_to, origin)`** - one row per change of a key of a session:

| column | meaning |
|---|---|
| `session` | Claude session id |
| `key` | `project`, `task`, `file`, `phase`, `pass`, `subject`, `activity`... |
| `value` | value from `ts_from`; `''` = the label is ended (no value from then on) |
| `ts_from` | start, UTC `YYYY-MM-DDTHH:MM:SS.mmmZ` (sortable as text); `''` = from the start of the session |
| `ts_to` | end (excluded) = `ts_from` of the next row of the same session + key; `NULL` = still valid |
| `origin` | `manual`, resolver name, `migrated` |

Value of key K for session S at time T (`''` or no row = no label):

```sql
-- cheapest (primary key seek), the one to use in a join over many rows (one lookup per row)
SELECT value FROM ctx.labels_v1 WHERE session = :s AND key = :k AND ts_from <= :t ORDER BY ts_from DESC LIMIT 1;
-- same answer, one row or none; also for ranges and overlaps (ts_to is computed for each row read: slower)
SELECT value FROM ctx.labels_v1 WHERE session = :s AND key = :k AND ts_from <= :t AND (ts_to IS NULL OR :t < ts_to);
```

All the labels of S at T: the second form without `key = :k`. Labels valid now: `ts_to IS NULL`.

Rules:
- created by session-labels when it opens its base (`CREATE VIEW IF NOT EXISTS`, no write when it is there), so any base opened by this version has it; a reader that finds no view (base made by an older version, or no base) treats it as no labels: an empty stand-in in memory with the same columns, never the tables
- `labels_v1` never changes; another shape is published as `labels_v2`, `labels_v1` kept while readers use it
- it references only tables of this base: queried as `ctx.labels_v1` in an attached base
- readers today: collect-usage (`store.py`: `attributed`, `labels_at`, `sessions_of`, `totals`; `export.py`), task-status (`session_labels`, `bind_start`)

**`sessions_v1(session, cwd, title, first_seen, last_seen)`** - one row per session seen by `observe` (or added by `resolve --all`): `title` = the last title (`''` before the first), `first_seen` / `last_seen` UTC like `ts_from`. Same rules as `labels_v1` (created at open, never changed, only this base's tables). Reader today: collect-usage (`report.py`, `--unassigned`: title and cwd of a session).

## Layout

Areas, projects and tasks on disk, and the session names: `layout.conf` in the config dir (example `layout.conf.example`; without it: no layout), one directive per line (words split on spaces, `#` comments, `~` allowed):

| directive | meaning |
|---|---|
| `items <folder>` | folder of the task files in a project folder (default `tasks`) |
| `archive <folder>` | sub-folder of the items folder with the closed tasks (default `archive`) |
| `project <area> <dir>/*` | every folder of `<dir>` is a project of `<area>` (hidden ones left out) |
| `project <area>/<name> <dir>` | `<dir>` is the project `<name>` |
| `attach <area>/<name> <dir>` | extra folder of a project (a cwd there -> the project; no items) |
| `exclude <dir>` | not a project (e.g. code under a `<dir>/*` folder) |
| `item <area>[/<name>] <regex>` | task (item) of a file name = the regex matched at its start, then `-<slug>` or nothing (default `.+`: the whole name); a project line wins |

- the most specific folder wins (`attach` / `project` / `exclude` inside a `<dir>/*`); project names are unique across areas (a former session name gives the name only, the area is deduced)
- item file, under `<project folder>/<items>/`, `N` = `<item>[-<slug>]`: `N/N.md` (folder of the task: its other files, `plan.md`, `resources/`..., are not items), `N.md`, or the same in a category `<category>/` (a sub-folder without `<category>.md`, not in the key); `README.md`, `CLAUDE.md` never items; closed: the same under `<items>/<archive>/`
- session name, starting with the full key (as task-status, side-panel, collect-usage): `<area>/<project>/<task> : <phase> - <subject>` (= the task-status key), without a task `<area>/<project> : <subject>` (= the project label); no space around `/`, a segment holds no space, `/`, `:`, `[`, `]`; 2 segments = area / project, 3 = area / project / task, anything else is not a session name. With a task the first ` - ` ends the phase (the subject may hold others, the phase cannot) and without ` - ` there is no phase; without a task all the rest is the subject (`odoo/acme : review pull/312 - export`: subject only). Phase = free text, lowercase (the task-status phase key: `analysis`, `review pull/12`). E.g. `odoo/acme/4321 : implementation - sepa export`, `perso/home-assistant/dashboard : analysis - energy view` (the category folder is not in the key), `perso/home-assistant : zigbee down`. Former names `[<task>] <project> : ...` (`<project>` = name or `<area>/<name>`) are still read (same rules, area deduced through the layout); `format_name` writes the current form
- API (`layout.py`, standard library; `sys.path.insert(0, <plugin root>)`, `import layout`): `load(path=None) -> Layout` (falsy without conf), `parse_name(title) -> {area, project, item, phase, subject} | None` (`project` = the name, `area` '' for a former name), `name_ref(parsed) -> <area>/<project> | former project` (for `Layout.project`), `format_name(project, subject, item="", phase="")` (`project` = the key `<area>/<project>`; a bare name gets its area from `load()`); `Layout`: `projects()`, `project(name_or_key) -> Project(area, name, folder) | None`, `key_of(path) -> {area, project, task, item, file, archived} | None`, `locate(path) -> (Project | None, attached)`, `project_folder(key)`, `items_folder(key)`, `archive_folder(key)`, `item_files(key, archived=False)`, `item_file(task_key)`, `item_of(key, filename)`

## Resolvers

Scripts that deduce the labels of a session: `<command> resolve`, JSON on stdin -> `{labels: {...}}` on stdout (`{}` for nothing); protocol below.

- plugins register their resolver with `$.sessionLabels.resolvers({source, path, priority?})` (lower priority first, default 100; `session-name` = 1000; kept in the base, a `path` that no longer exists is skipped; CLI `session-labels resolvers` lists the order, `resolvers --source S --path P [--priority N]` registers, an empty path removes); without `resolvers.conf` the registered ones run by priority. With it, the registered ones it does not name run first, then its lines in order; a line with the source name of a registered resolver places it there, and it runs once; registered today (source -> origin): `task-status` (10), `session-labels-odoo` -> `odoo_labels` (20), built-in `session-name` (1000)
- `$.sessionLabels.cli()` returns the path of the session-labels CLI of the installed plugin (`<plugin root>/bin/session-labels`); consumers pass it as env `SESSION_LABELS_CLI` to their Python
- `resolvers.conf` in `<data>/config/` (`$SESSION_LABELS_CONFIG` overrides; `session-labels config-dir` prints it; the old `~/.config/session-labels` is moved there on first use; [Data and settings](../README.md#data-and-settings)), optional, example `resolvers.conf.example`: one command per line (split on spaces, no quoting; empty lines and lines starting with `#` ignored), in priority order (first value per key wins; they run side by side, 10 s each at most; a failing one keeps its labels this time); a command is run as `<command> resolve`, `~` expanded, `.py` run by `python3`; a line with only `session-name` = the built-in resolver, with only a source name = that registered resolver; a command with the file name of a registered resolver runs instead of it, from this line. Without registered resolvers nor file: `session-name` only
- label valid from the start of the current title (start of session for the 1st title, else the rename time; from now for a key changed meanwhile); a key no resolver gives any more -> ended; a `manual` label is never replaced

- **session-name** (`resolvers/session_name.py`): from the layout ("Layout" below; without `layout.conf` it gives nothing). A session name of a known project -> `project`, `subject`, `phase`; with a task: `task` and `file` = its item file (open, else archived); without: `file` = the item file of the project closest to the subject (name, 1st `# ` title) **among the ones read in the session** (path in the transcript: absolute, with `~` or relative to the cwd), and its `task`. Otherwise, a cwd in a project or attached folder -> `project`, and `file` / `task` of the only item file of the project read in the session. No call to task-status
- **old sessions** (`resolve --all | <session>...`): transcripts of `~/.claude/projects` (`$CLAUDE_CONFIG_DIR`) read again; resolvers called once per title (time of a title = last dated entry before it; no title: cwd only), labels from the start of the range, a key no longer given ends at the next title; `--all` = sessions without any resolver label; a key the session already has (any origin) is never written, another proposed value is reported ("kept"); unknown session added to `sessions` / `titles`; preview by default, `--apply`: one transaction, backup `backup-before-resolve-<date>.db` first
- external example: `odoo_labels.py` of the plugin session-labels-odoo (`project`, `task`, `activity`, `subject`, `file`)

### Resolver protocol

- stdin: `{session, cwd, title, transcript, labels}`; `labels` = the labels the session holds, without those this resolver gave
- stdout: `{labels: {key: value}, since?}`; a resolver must not echo back a key it received unchanged
- value `''` = "not this label": ends it and blocks the lower-priority resolvers for that key
- `since` (ISO time) = its labels never start before that time (e.g. a binding made then)
- a key a resolver no longer gives ends its labels (those of its origin)
- origin of its labels = file name of the command without extension (`task-status`, `odoo_labels`)
- 2nd pass: when the answers change the labels, every resolver is asked once more with the new ones (a resolver reading labels, like task-status for the task of a file, sees them)
- a failing resolver (error, exit code, timeout, bad JSON) is unknown this time: its labels are kept
- a `manual` label is never replaced; a resolver that wants one changed asks by `set` / `unset --origin manual`
- to write one: any executable (or `.py`) that handles the argument `resolve`; stdout must be one JSON object (nothing or bad JSON = failed). Minimal:

```python
#!/usr/bin/env python3
import json, sys

if sys.argv[1:2] == ["resolve"]:
    data = json.load(sys.stdin)  # {session, cwd, title, transcript, labels}
    print(json.dumps({"labels": {"project": "demo"} if data["cwd"].endswith("/demo") else {}}))
```

Register it with a line in `resolvers.conf`, or from a plugin module with `$.sessionLabels.resolvers`; try it with `session-labels resolve --dry-run`.

## CLI

Session: `--session <id or unique prefix>`, else `$CLAUDE_CODE_SESSION_ID` (set by Claude Code for its Bash commands).

```bash
session-labels get [key...] [--at <time>] [--json]            # labels valid now (or at the given time)
session-labels set key=value... [--from start|now|<time>] [--origin manual]
session-labels unset key... [--origin manual]                 # ends the labels from now
session-labels list [--json]                                  # all labels of the session and its titles
session-labels now [--json]                                   # current title and labels valid now (state of the TS module)
session-labels resolve [--dry-run] [--json]                   # runs the resolvers again, shows their answers and the writes
session-labels resolve --all | <session>... [--apply] [--json]   # old sessions, from their transcripts (preview without --apply)
session-labels resolvers [--source S --path P [--priority N]] [--json]   # lists the resolvers in order; with --source registers (empty --path removes)
session-labels relabel <key> <old> <new>                      # replaces a value in every label of every session (task renamed, file moved)
session-labels observe --hook                                 # the hook command (JSON on stdin), never fails
session-labels title --hook                                   # the naming hook (JSON on stdin): prints {hookSpecificOutput: {sessionTitle}} when the name changes, never fails
session-labels link [--dir D] [--force]                      # writes the shim D/session-labels (D: $SESSION_LABELS_LINK_DIR, else ~/.local/bin; mode 755)
session-labels export DIR                                     # labels.tsv, titles.tsv, sessions.tsv into DIR
session-labels import DIR [--apply]                           # adds the rows missing from the base (preview without --apply)
session-labels db                                             # path of the database, created (or given its views) if needed (read-only ATTACH by readers)
session-labels config-dir                                     # path of the config dir (exit 1 and a warning when it cannot be used)
session-labels key-of <file|folder> [--json]                  # key of a path in the layout (exit 1, nothing printed, outside it)
```

Without a command: `get`. `set` / `unset` write with origin `manual` unless `--origin` says otherwise. `set` / `unset` / `get` / `list` / `now` / `resolve` need a session (`--session` or `$CLAUDE_CODE_SESSION_ID`: so, from Claude's Bash tool or with `--session`); `relabel`, `resolvers`, `export`, `import`, `db`, `config-dir`, `key-of` do not.

`key-of`: the task key of an item file (archived or not), else the project key of a path in a project or attached folder. `--json`: `{area, project, task, item, file, archived}` (`task`, `item`, `file` `''` when not an item file; `file` = real path; `archived` = under the archive folder = closed).

Time: ISO 8601, local time when without a zone.

`link`: run it once from Claude's Bash tool (the plugin `bin/` is on its PATH there; in a terminal the command does not exist yet), then `~/.local/bin` must be on your `PATH`. It writes a POSIX sh shim (temp file in D, then renamed) that looks up the enabled plugin with `claude plugin list --json` (cached in `$XDG_CACHE_HOME/session-labels/cli`, else `~/.cache/session-labels/cli`; refreshed when `~/.claude/plugins/installed_plugins.json` is newer: the shim does not read `$CLAUDE_CONFIG_DIR`) and runs its `bin/session-labels`; exit 127 when the plugin is not installed. It replaces a symlink or a former shim; any other file is an error unless `--force`.

## Files

- `session_labels.py`: database, `observe`, resolvers, export / import, CLI
- `session_title.py`: the session name set by the hook `title --hook`
- `plugin_data.py`: data / config dir of the plugin (identical copy in each plugin)
- `layout.py`: the layout (conf, session names, keys and folders), importable by other tools
- `resolvers/session_name.py`: built-in resolver
- `layout.conf.example`, `resolvers.conf.example`: copy to `<data>/config/` and adapt
- `hooks/hooks.json`: `observe` (async) and `title` (synchronous) on `SessionStart` / `UserPromptSubmit`; `hooks/register.ts`: `$.state` `now`, registers to plugin-backup
- `bin/session-labels`: CLI launcher; `types/index.d.ts`: `SessionLabelsNow`
- `tests/`: `test_session_labels.py`, `test_resolvers.py`, `test_layout.py`, `test_session_title.py`, `test_plugin_data.py`, `now.test.ts`

Internals: `STRUCTURE.md`
