# session-labels-odoo

**What for**: Odoo PS sessions recognized by themselves: client, odoo.com task, version, branch, from the session name or the folder. Install it if you work on Odoo client tasks; it gives the labels and the rows of the task in the pane (odoo.com link, version, flow, branch).

Claude Code plugin (Python + TypeScript module): what an Odoo session works on - client, odoo.com task, worktree, version - as labels of session-labels, as a `$.state` other plugins read, and in side-panel. Shared facts (data and config dirs, backup, rule between plugins, `$.state`, APIs): [top README](../README.md).

## Install

- `claude plugin install session-labels-odoo@claude-mods` (marketplace `claude-mods`: [Quick start](../README.md#quick-start)); needs session-labels
- conf: copy `odoo.conf.example` to `<data>/config/odoo.conf` (`<data>` = the plugin data dir, or `$SESSION_LABELS_ODOO_CONFIG` for the folder itself: [Data and settings](../README.md#data-and-settings)) and adapt it; no conf (or no `task` line): inactive, no error. The plugin has no CLI shim and no `link`: `python3 <plugin dir>/odoo_labels.py config-dir` prints the dir (exit 1 and a warning when it cannot be used). The former `~/.config/session-labels-odoo` is moved there on first use
- every key of the conf is explained in `odoo.conf.example` and in the docstring of `odoo_labels.py`; lines are `<key> <value>`, `#` comment lines, unknown keys ignored
- resolver: registered automatically in session-labels (source `session-labels-odoo`, priority 20, before `session-name`); a line naming `odoo_labels.py` in `resolvers.conf` replaces the registered one and is run from that line
- check: [Checks](../README.md#checks)

## What it does

- **resolver** (`odoo_labels.py resolve`, called by session-labels; JSON in / out, [protocol](../session-labels/README.md#resolver-protocol)): client and task from the session name (`session` regex, e.g. `[<task_id>] <client> : <activity> - <subject>`; the client must be a folder under the folder of the clients, the part of `task` before `{client}`), else from the worktree of the cwd, else from the cwd under the folder of a client -> labels `project` (`project` of the conf, default `odoo/<client>`), `task` (`<project>/<task_id>`), `activity` (when it matches the `activity` regex of the conf, if set), `subject`, `file` (task file, if it exists); works without a task (`<client> : <subject>`: release notes, checks)
- **state** (`odoo_labels.py state --labels '<json>'`; without `--labels`: no labels, `{}`): from the labels `project` / `task` (the only ones it reads) -> `{client, taskId?, version?, flow?, repo?, worktree?, branch?, links}` or `{}`; on an exception `{error}`; `version` / `flow` / `repo` from the `- VAR : value` lines of the client file (`client_file`, `client_var`; `repo`: `<org>/<repo>` of the GitHub `origin` of the first folder, e.g. `client_var repo ADDONS_PATH`); the branch is read on the worktree while it exists; writes nothing anywhere
- **module** (`hooks/register.ts`): registers the resolver with `$.sessionLabels.resolvers` at `session.start` (soft call, not awaited); `$.state` `{session-labels-odoo, odoo}` = the state above, read at `session.start`, at each end of turn and when the labels `project` / `task` change (`state.set` of `{session-labels, now}`); written only when it changed. A change of the `flow` of `{task-status, pane}` only redraws the sections
  - side-panel (soft call, `$.panel.section`): zone `head`, order 1 (after the title of the task), one section `odoo-head` of rows: `Task` (`#id`, link to odoo.com), `Version`, `Flow` (only `staging`; flow of the task in `{task-status, pane}` first, else the client's), `Branch` (branch of the worktree, only when side-panel shows none or another: `{side-panel, base}` read without a dependency, sections pushed again when it changes); the client is not shown (the `Project` label says it); inline: `#id` link in the zone `line`
  - github-link (soft call): `$.githubLink.watch({ source: 'session-labels-odoo', dir: <worktree> })` -> the PR of the branch of the worktree; before the worktree, `{ repo }` -> row `Repo` of the client

## Vocabulary

- produced (resolver, origin `odoo_labels`): `project`, `task`, `activity`, `subject`, `file`; it reads no label, only the title and the cwd of the session
- read (state): `project`, `task` from `{session-labels, now}`; `flow` of `{task-status, pane}`
- consistent with [Vocabulary consumed](../README.md#vocabulary-consumed)

## Limits

- the client, the task and the worktree are found from folders on disk: a client without a folder under the folder of the clients is not an Odoo session for the plugin
- the branch is read with `git -C <worktree> branch --show-current` (`git` on the PATH), at each refresh

## Files

- `odoo_labels.py`: conf, `resolve`, `state`, `config-dir`, `find_task` (task of a session name or cwd, importable by other scripts)
- `plugin_data.py`: data / config dir of the plugin (identical copy in each plugin)
- `odoo.conf.example`: keys `task`, `archive`, `worktree`, `session`, `activity`, `project`, `task_url`, `client_file`, `client_var`
- `hooks/register.ts`, `types/index.d.ts` (`OdooSession`)
- `tests/test_odoo_labels.py` (conf, resolve by name / worktree / cwd, state, client vars), `tests/odoo.test.ts` (sections, state published)
