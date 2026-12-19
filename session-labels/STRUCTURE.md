# Structure of session-labels

Internals, for changing the code (usage: `README.md`). Python 3 standard library only, plus a small TS module.

## Files

| file | role |
|---|---|
| `session_labels.py` | base, labels per time range, `observe` (hook), resolvers, backfill of old sessions, export / import (TSV), CLI, `link` (shim) |
| `session_title.py` | the session name set by the hook `title --hook` (reads the base and the layout, writes nothing) |
| `layout.py` | the layout (`layout.conf`): areas, projects, tasks, session names, keys of paths; API for other tools (README "Layout") |
| `resolvers/session_name.py` | built-in resolver `session-name`: labels from the session name and the cwd (through `layout.py`), no call to task-status |
| `hooks/hooks.json` | hooks `SessionStart` / `UserPromptSubmit`: `session_labels.py observe --hook` (async, timeout 60 s > lock wait 30 s + resolvers) and `title --hook` (synchronous, timeout 10 s, its stdout is the hook answer) |
| `hooks/register.ts` | module: publishes `$.state` `{session-labels, now}`, API `$.sessionLabels` (`resolvers`, `cli`), `$.pluginBackup.register` at `session.start` (not awaited, errors swallowed) |
| `types/index.d.ts` | contract `SessionLabelsNow`, declared in `PluginState` |
| `plugin_data.py` | data / config dir of the plugin (identical copy in each plugin: keep them in sync) |
| `layout.conf.example`, `resolvers.conf.example` | examples of the two files of the config dir |
| `bin/session-labels` | CLI wrapper (`session-labels link` writes a shim into `~/.local/bin`) |
| `tests/test_session_labels.py` | labels, observe, CLI, export / import |
| `tests/test_resolvers.py` | resolvers, `session-name`, backfill |
| `tests/test_session_title.py` | session name set by the hook: first prompt, later prompts, resume, free names, subject |
| `tests/test_layout.py` | layout conf, session names, `key_of`, folders of keys, CLI `key-of` |
| `tests/test_plugin_data.py` | data / config dir, move of the old folders |
| `tests/now.test.ts` | module |

`.claude-plugin/types/` holds the SDK types (git-ignored, not ours).

## Base

`session-labels.db` in the state dir (`state_dir()`): `$SESSION_LABELS_DIR`, else `<data>`, the Claude Code plugin data
dir (`plugin_data.py`, identical copy in each plugin; see [Data and settings](../README.md#data-and-settings)). The old
`legacy_dir()` (`$XDG_STATE_HOME/session-labels`, else `~/.local/state/session-labels`) is moved there on first use, and
is the dir itself where the plugin is not installed and `CLAUDE_PLUGIN_DATA` is unset; a dir that cannot be written -> one-line error, exit 1. WAL, one writer at a time
(`transaction` = `BEGIN IMMEDIATE`). `session-labels db` prints the path (and creates the base): this is how the other
components find it.

| table | columns | meaning |
|---|---|---|
| `labels` | `session, ts_from, key, value, origin` (PK `session, key, ts_from`) | one row per change of a key of a session |
| `sessions` | `session, transcript, cwd, pid, first_seen, last_seen` | sessions seen by `observe` (or added by backfill) |
| `titles` | `session, ts, title` | one row per change of title (session name) |
| `resolvers` | `source, path, priority, registered` (PK `source`) | resolvers registered by other plugins (`$.sessionLabels.resolvers`, CLI `resolvers --source`), refreshed at each registration; not exported |
| `meta` | `key, value` | `version` (`VERSION` = 1), written only when the base is created (no write on open); a base of an older version is refused (`RuntimeError`: migrate it with an older version of the plugin) |

| view | columns | meaning |
|---|---|---|
| `labels_v1` | `session, key, value, ts_from, ts_to, origin` | contract for the other plugins (README "Contract for readers"): every row of `labels`, `ts_to` = `ts_from` of the next row of the same session + key (`NULL` = still valid), value `''` = ended |
| `sessions_v1` | `session, cwd, title, first_seen, last_seen` | contract, same rules: one row per row of `sessions`, `title` = last title of `titles` (`''` before the first) |

Views (`VIEWS`) are created by `connect` after the tables, `CREATE VIEW IF NOT EXISTS`: no write when they exist, added
to a base made before them without a schema version change (older code ignores a view). A published view never
changes (another shape -> `labels_v2`); it references only tables of this base, so it works in an attached base.
`ts_to` is a correlated subquery on the primary key, computed only when read: the "latest row with `ts_from <= T`"
query on the view costs the same as on the table (about 100 ms for the 5 labels of 22k calls, `attributed` of
collect-usage; 150 ms with the `ts_to` range form; a `LEAD()` window view: 600 ms to 3 s, not used).

Time ranges of `labels`:
- a row is valid from `ts_from` to the next row of the same `session` + `key`; `ts_from` `''` = from the start of the
  session; `value` `''` = the label is ended from `ts_from` (hidden by `values_at`, kept by `labels_at`)
- timestamps are UTC `YYYY-MM-DDTHH:MM:SS.mmmZ` (`utc()`), sortable as text, same format as the calls of collect-usage
  -> "label valid at T" = row with `MAX(ts_from) <= T` (`labels_at`); collect-usage and task-status read it through
  the view `labels_v1`
- `origin`: `manual` (`MANUAL`, CLI default), resolver name (e.g. `task-status`, `odoo_labels`), `migrated`; `set_labels` with another
  origin skips a key that has a manual label valid at `ts` or starting after it; equal values are not rewritten
- usual keys: `project`, `task`, `file`, `phase`, `pass`, `subject`, `activity` (README "Vocabulary")

Env overrides used by the tests: `SESSION_LABELS_DIR` (base), `SESSION_LABELS_CONFIG` (`resolvers.conf`,
`layout.conf`; default `<data>/config/`, the old `$XDG_CONFIG_HOME/session-labels` (else `~/.config/session-labels`) moved there on
first use, and used as it is where the plugin is not installed and `CLAUDE_PLUGIN_DATA` is unset; `layout.config_dir()`:
never raises, on an unusable dir one warning and `os.devnull` = no config file), `CLAUDE_CONFIG_DIR` (transcripts for backfill,
`installed_plugins.json`), `CLAUDE_CODE_SESSION_ID` (default session of the CLI), `SESSION_LABELS_LINK_DIR` (`link`).

## Flows

```mermaid
flowchart LR
    HK["hooks SessionStart /<br/>UserPromptSubmit"] -- "observe --hook" --> OBS["observe()"]
    OBS --> SES[("sessions, titles")]
    OBS -- "same title, no manual label" --> INH["inherit() (/clear)"]
    OBS -- "title or cwd changed,<br/>or no file label" --> RES["resolve()"]
    RES --> RV["resolvers.conf<br/>session-name, others"]
    INH & RES --> LAB[("labels")]
    CLI["CLI set / unset<br/>(manual)"] --> LAB
    MOD["register.ts<br/>session.start / session.load (+3 s), turn.complete,<br/>Bash session-labels / task-status"] -- "now --json" --> LAB
    MOD --> ST["$.state session-labels/now"]
```

- `observe` (one transaction): upserts `sessions`, adds a `titles` row when the title changed (title from the
  transcript `custom-title`, else `-n` / `--name` of the `claude` process, `launch_name`; `claude_process` finds it
  through `/proc`, Linux only: without it no process, no launch name, `pid` 0), then `inherit`; resolvers run
  after the transaction. The CLI `observe` never fails (exit 0), so the hook never blocks a prompt.
- `title --hook` (`session_title.hook` -> `propose`): current name = `session_title` of the hook input, else the
  transcript title / launch name (as `observe`); a name `parse_name` does not read is left. Read-only: `labels_at`
  (labels written by the async `observe` of the previous prompts, so one prompt late), `Layout.locate` / `key_of`.
  Cited file: `PATH_RE` tokens ending `.md`, globbed, kept when `key_of` gives a task of the project of the cwd, used
  only when exactly one task matches. Subject: `clean` (first line, sentence end, `SUBJECT_MAX` at a word, no trailing
  stop word), `title_subject` (H1 without a leading task id). Phase: `label_phase` (label `phase` of the session when
  its `task` is the key, origin not `session-name`), or `asked_phase` (`ask` of the registered resolvers, built-in
  left out, `PHASE_TIMEOUT`, labels `{task, file}`; an answer about another task is ignored) for the first prompt
  and at `SessionStart`. Prints `{hookSpecificOutput: {hookEventName, sessionTitle}}` only when the name changes;
  any error: message on stderr (dropped by the hook command), exit 0.
- `resolve`: each resolver gets `{session, cwd, title, transcript}`; they run side by side (`ask`, threads, bounded by
  `RESOLVER_TIMEOUT`), first value of a key in conf order wins; labels written from the start of the current title
  (`title_start`), or from now for a key changed since; keys a listed resolver wrote before and no one gives anymore
  are ended now. A failed resolver (`call_resolver` -> `None`: error, exit code, timeout, bad output) is unknown this
  time: its labels stay open and a resolver after it does not replace them. A manual label is never replaced.
  Optimistic: the labels read before the resolvers run are checked again in the write transaction; if another writer changed them meanwhile, nothing is written and `resolve` starts again (2 retries, then gives up for this round).
- backfill (`resolve --all | <session>...`): `read_transcript` -> `ranges` (one per title) -> `proposals`; `compare`
  leaves out keys the session already has (reported as disagreements); `--apply`: `VACUUM INTO`
  `backup-before-resolve-<date>.db`, then one transaction (`write_plan`).
- module: `refresh` groups concurrent calls into one more read, writes `$.state` only when the JSON changed.

## Export / import

Backup of the base as text (e.g. kept with dotfiles), to rebuild it on another machine. `EXPORT` lists the tables
exported and their columns: `labels` (`session, ts_from, key, value, origin`: the format of the `labels.tsv` of
collect-usage, which therefore imports as is), `titles`, `sessions` (without `pid`, a process id of this machine);
`resolvers` (paths of this machine) and `meta` (version) are not exported.
- `export_text`: rows sorted (labels by session, key, ts_from; others by all columns), paths written with `~` by
  `short` (`HOME_COLUMNS`: transcript, cwd; value of a label of key `file`), values escaped by `tsv_escape` (same
  rules as task-status: `\\`, `\t`, `\n`, `\r`); `write_if_changed`: content compared, temp file + rename
- backup: the TS module registers the CLI to plugin-backup at `session.start` (`$.pluginBackup.register`, contract declared in `types/index.d.ts`, not awaited, errors swallowed); `export` needs DIR
- `import_tsv`: `INSERT OR IGNORE` per table (primary key; sessions by id, `pid` 0), `full` puts the home folder back;
  `rolled_back` = preview (transaction always rolled back); lines ending `\r\n` accepted, malformed lines and files
  without the expected columns skipped. A file value escaped differently (collect-usage does not escape) is read
  with the same rules: only a backslash in a value would differ

## What it publishes, what it reads

- `$.state` `{session-labels, now}` = `SessionLabelsNow` `{title, labels, error?}` (`types/index.d.ts`), read with
  `$.state.get` and followed by a `state.set` hook by task-status, collect-usage, side-panel, session-labels-odoo
- CLI `session-labels`: `get`, `set`, `unset`, `list`, `now`, `resolve`, `resolvers`, `relabel`, `observe`, `title`, `link`, `export`, `import`, `db`, `config-dir`, `key-of` (no base: the layout only)
- SQL: the view `labels_v1` (contract, README "Contract for readers"), read by collect-usage (base attached
  read-only as `ctx`) and task-status (read-only connection); and `sessions_v1` (title and cwd of collect-usage `--unassigned`); readers never read the tables
- reads from others: none (`session-name` no longer calls task-status: the task `project` comes from its resolver)

## Ownership rule and its exceptions

Rule: a component writes only to its own data; the others read its published state. session-labels writes only its
base. Writers of its base from outside:
- task-status writes none: it is a resolver (`task-status resolve`), and asks the CLI `resolve --session`, `relabel`, or `set|unset --origin manual` (only when an old manual label contradicts its answer)
- no other writer: collect-usage reads the views only (its backups leave the labels to `session-labels export` / `import`)

## Tests

From the plugin folder: `python3 -m unittest discover -s tests` and `claude plugin test .` (module).
- `test_session_labels.py`: no write when the base is opened (meta version, views), older schema refused, view
  `labels_v1` read through a read-only attach (rows and `ts_to`, value at T with both queries: before the first label,
  at a bound, after an end, label from `''`; added to a base without it; primary key seek), ranges, end of a label, manual wins, `utc`, observe (sessions, titles, `/clear` inherit),
  CLI (`set` / `get` / `unset` / `list` / `now`, `--session` prefix, `--at` / `--from`, bad usage, hook never fails),
  export / import (format, escaping, `~`, round trip into an empty base, idempotent import, never overwrites, dry
  run, write only on change, export without DIR is a usage error, `labels.tsv` of collect-usage,
  CRLF)
- `test_layout.py`: name grammar (2 / 3 segments, phase / subject split, former form, bad names, round trip with
  `format_name`, bare name resolved through the layout), defaults, projects (`<dir>/*`, fixed, wrong area, hidden,
  excluded), `key_of` (item, category, archive, not an item, attached, outside), task folders (`N/N.md`, other files of the folder, task folder in a category, `_items`), folders of keys, `item_file` (open first), CLI `key-of` (text, `--json`, exit 1 outside)
- `test_session_title.py`: first prompt (subject of the prompt, cited task file with or without a phase, glob, file of
  a fixed project, several / other project / missing files, commands, outside the layout, no layout), free names never
  touched, later prompts (task added, other project, phase updated, detail kept, phase of another task or of the name),
  `SessionStart` (phase asked to the resolvers, title from the transcript), `clean` / `title_subject`, CLI never fails
- `test_plugin_data.py`: data dir order (installed id, `CLAUDE_PLUGIN_DATA`, legacy), move of the old dirs, config dir
- `test_resolvers.py`: `resolvers.conf`, priority and origins, manual kept, failed resolver keeps its labels, side by
  side with a timeout, observe triggers, `session-name` (name with an item: open / archived / category file, no file
  yet; without an item: fuzzy only if read; no name: cwd, attached folder, the only file read; no layout), backfill (dated
  titles, preview then apply, disagreements, `--all`, CLI)
- `now.test.ts`: `$.state` written once for three reads, unknown session -> empty labels without error, read again
  for the new session after `session.load` (hook called directly: a test cannot answer `session.load`), registration to plugin-backup
  at `session.start` (not awaited, errors swallowed, works without plugin-backup)
