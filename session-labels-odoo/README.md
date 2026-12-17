# session-labels-odoo

**What for**: the Odoo side of a session: the task of a worktree, the client values (version, flow, repo, DB, base branch), the odoo.com link, and a start context telling Claude where to work. Install it if you work on Odoo client tasks; client and task come from the session name and the layout of session-labels.

Claude Code plugin (Python + TypeScript module): what an Odoo session works on - client, odoo.com task, worktree, version - as labels of session-labels, as a `$.state` other plugins read, and in side-panel. Shared facts (data and config dirs, backup, rule between plugins, `$.state`, APIs): [top README](../README.md).

## Install

- `claude plugin install session-labels-odoo@claude-mods` (marketplace `claude-mods`: [Quick start](../README.md#quick-start)); needs session-labels
- conf: copy `odoo.conf.example` to `<data>/config/odoo.conf` (`<data>` = the plugin data dir, or `$SESSION_LABELS_ODOO_CONFIG` for the folder itself: [Data and settings](../README.md#data-and-settings)) and adapt it; no conf (or no known key): inactive, no error. The plugin has no CLI shim and no `link`: `python3 <plugin dir>/odoo_labels.py config-dir` prints the dir (exit 1 and a warning when it cannot be used). The former `~/.config/session-labels-odoo` is moved there on first use
- every key of the conf is explained in `odoo.conf.example` and in the docstring of `odoo_labels.py`; lines are `<key> <value>`, `#` comment lines, unknown keys ignored
- layout: client folders and task files come from `layout.py` / `layout.conf` of session-labels (e.g. `project odoo ~/odoo/clients/*`, `items tasks`, `item odoo [0-9]+`); `layout.py` is found with `$SESSION_LABELS_ROOT` (authoritative, `''` = none), else the sibling folder `session-labels`, else its `installPath` in `installed_plugins.json`; without it: no task file, a client is a client with its `client_file`
- resolver: registered automatically in session-labels (source `session-labels-odoo`, priority 20, before `session-name`); a line naming `odoo_labels.py` in `resolvers.conf` replaces the registered one and is run from that line
- check: [Checks](../README.md#checks)

## What it does

- **resolver** (`odoo_labels.py resolve`, called by session-labels; JSON in / out, [protocol](../session-labels/README.md#resolver-protocol)): only what the session name cannot say: a cwd inside a task worktree (`worktree`) -> `project` (`project` of the conf, default `odoo/<client>`), `task` (`<project>/<task_id>`), `file` (task file of the layout, if any). Client of the worktree: the client whose main repo (`client_var repo`) is the git common dir of the worktree; clients sharing that repo -> the one with a task file of that id; no repo match -> the only client with that task file. A session name naming a project of the layout decides (resolver `session-name`): nothing given, unless it names the client of the worktree without a task
- **state** (`odoo_labels.py state --labels '<json>'`; without `--labels`: `{}`): from the labels `project` / `task` (the only ones it reads) -> `{client, taskId?, version?, flow?, repo?, worktree?, branch?, links}` or `{}`; on an exception `{error}`; `version` / `flow` / `repo` from the `- VAR : value` lines of the client file (`repo`: `<org>/<repo>` of the GitHub `origin` of the first folder); the branch is read on the worktree while it exists; writes nothing anywhere
- **start context** (`SessionStart` hook, sources startup / resume / clear / compact: `odoo_labels.py context`): task of the session from its name (custom title of the transcript, else `claude -n`) or its worktree, else from the labels of session-labels (`session-labels now`); with a task -> `additionalContext`: task, task file, worktree and branch (work and commit only there, never in the main repo), the line `worktree_hint` of the conf (e.g. a command of yours; `{db}` = `client_var db`, default `odoo<version>_<client>`), base branch of the task when stacked on another branch (git config key `stacked_base` of the conf, ignored once gone from origin), else of a shared repo (`client_var branch`), or without worktree in the main repo a warning (never commit on its default branch), and the session name already set (no `/rename`). No task: nothing. Always exit 0, errors on stderr, git calls bounded (3 s each, hook timeout 20 s)
- **module** (`hooks/register.ts`): registers the resolver with `$.sessionLabels.resolvers` at `session.start` (soft call, not awaited); `$.state` `{session-labels-odoo, odoo}` = the state above, read at `session.start`, at each end of turn and when the labels `project` / `task` change (`state.set` of `{session-labels, now}`); written only when it changed. After a swapped conversation (`session.load`: /clear, /resume, /branch, rewind), sections and github-link watch given again, read once more 3 s later; a section side-panel no longer holds is pushed again at the next read. A change of the `flow` of `{task-status, pane}` only redraws the sections
  - side-panel (soft call, `$.panel.section`): zone `head`, order 1 (after the title of the task), one section `odoo-head` of rows: `Task` (`#id`, link to odoo.com), `Version`, `Flow` (only `staging`; flow of the task in `{task-status, pane}` first, else the client's), `Branch` (branch of the worktree, only when side-panel shows none or another: `{side-panel, base}` read without a dependency, sections pushed again when it changes); the client is not shown (the `Project` label says it); inline: `#id` link in the zone `line`
  - github-link (soft call): `$.githubLink.watch({ source: 'session-labels-odoo', dir: <worktree> })` -> the PR of the branch of the worktree; before the worktree, `{ repo }` -> row `Repo` of the client

## Vocabulary

- produced (resolver, origin `odoo_labels`): `project`, `task`, `file`, only for a cwd in a task worktree; it reads no label, only the title and the cwd of the session
- read (state): `project`, `task` from `{session-labels, now}`; `flow` of `{task-status, pane}`
- consistent with [Vocabulary consumed](../README.md#vocabulary-consumed)

## Limits

- a client is a project of the layout or a client with its `client_file`; a worktree whose repo matches no client (and no single task file) gives no task
- the branch is read with `git -C <worktree> branch --show-current` (`git` on the PATH), at each refresh

## Files

- `odoo_labels.py`: conf, `resolve`, `state`, `context`, `config-dir`, `find_task(cwd, name)` (client and task of a session name or task worktree, importable by other scripts)
- `plugin_data.py`: data / config dir of the plugin (identical copy in each plugin)
- `odoo.conf.example`: keys `worktree`, `project`, `task_url`, `client_file`, `client_var`, `stacked_base`, `worktree_hint`
- `hooks/hooks.json` (`SessionStart` context, module), `hooks/register.ts`, `types/index.d.ts` (`OdooSession`)
- `tests/test_odoo_labels.py` (conf, clients, worktree -> task, find_task, state, client vars, start context), `tests/odoo.test.ts` (sections, state published)
