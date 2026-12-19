# task-status

**What for**: follow where a task is at (phases done, the current one, what you wait for, the next action), the same in every session on it and after `/clear`. Install it if you work by tasks with steps; it gives the pane the phases and the next action.

State of the tasks (phases, waiting, next, fields of a profile) in a SQLite base, keyed by a stable task id. A task
file is optional: see [Task files](#task-files-optional); the method that uses them: [top README](../README.md#how-to-work-with-it-one-file-per-task).

```bash
claude plugin install task-status@claude-mods    # installs session-labels with it
```

Shared facts (data dir, options, backup, `link`, rules between plugins, glossary): [top README](../README.md).

- CLI `task-status` (`bin/`, or the shim of `task-status link`, see below) - usage in the docstring of `task_status.py`
- skill `task-status`: when and how Claude updates the state
- hook `SessionStart`: summary of the task of the session (phase, waiting, next) as context
- hook `PostToolUse` (`Write`): a task file written by Claude, see [Task files](#task-files-optional)
- hooks `PostToolUse` (`Skill`) and `UserPromptExpansion` (`/skill` typed): a skill launched turns a phase active, see
  [Skill triggers](#skill-triggers)

Requires the plugin **session-labels**, and never writes its base. Task of a session: its binding (`use`, `new`,
kept in the base of task-status), else its label `task` if registered, else the task of its label `file`.
task-status is a resolver of session-labels (`task-status resolve`, registered by the module at session start, source
`task-status`, priority 10): it answers `task`, `file`, `project` (field of the task), `phase` / `pass` (current phase of the task) of a session, and
session-labels writes them (origin `task-status`) -> the calls of the session are counted per phase (collect-usage).
After a change of these answers (`new`, `use`, a phase changed by `set` / `github`, `file`, `rename`) it asks
`session-labels resolve --session <id>`; a task renamed or a file moved: `session-labels relabel`. `use` / `new` in a
session holding a manual label of another task / file (an old `/task use`): the choice goes to session-labels as
manual input (`set` / `unset --origin manual`), since a resolver never replaces a manual label. Labels read through its
view `labels_v1`; CLI: `$SESSION_LABELS_CLI`, else the enabled plugin found by `claude plugin list --json` (kept in meta).

Read by collect-usage through the CLI only: `show --json --session <id>` (state + profile), `list --full`.

## Task files (optional)

A task lives in the base; a Markdown file is only attached to it. Without a file everything works (`task-status new
<key>`, phases, pane, cost). What an attached file brings:

- **its key**, from its path: the work item of the session-labels layout (`session-labels key-of`, its
  `layout.conf`: `~/work/customers/acme/tasks/4321-fix/4321-fix.md` -> `work/acme/4321`); a path outside the layout, or
  session-labels missing / failing (one warning on stderr): the `file` lines of `keys.conf`. Fixed at creation, a
  moved file or a new title keeps it
- **its title**: the `# ` line, without the id in front (`4321 - Fix` -> `Fix`); it wins over the registered title
- **the label `file`** of the sessions on the task (`collect-usage --by file`), and its path in the summary given at
  session start (resume after `/clear`)
- **automatic creation**: an open work item file written by Claude (or a file on a `track` line of `keys.conf`)
  creates its task (profile from `keys.conf`) and binds the session; a file written for an existing task without a file (or whose file is gone:
  renamed) is attached to it

The file never holds the state (phases, waiting, next): editing it changes only the title shown, deleting it does not
delete the task. Outside the layout and without a `file` line no file is recognized: attach one by hand (`task-status new <key> --file <path>`,
`/task use <file>`). Without a file, the key comes from the labels of the session (`task`, else `project` + `subject`),
else `session/<id>`; a key missing from the register never creates a task by itself.

## Module (pane, side-panel)

Overview of the pane and its providers (flow, zones): `STRUCTURE.md` of side-panel. Internals of task-status: `STRUCTURE.md`.
What it pushes uses the block vocabulary of side-panel ([README](../side-panel/README.md#contract-for-section-providers)).

`hooks/register.ts`, reading and pushing only when the plugin **side-panel** is loaded (soft call, no dependency):

- `session.start`: registers the resolver (`$.sessionLabels.resolvers({ source: 'task-status', path: bin/task-status,
  priority: 10 })`, soft call); the origin of its labels is the name of that command file
- `$.state` `{task-status, pane}` = `task-status pane --json` (title, phases in the order of the flow with passes and
  waits, badges, next, PR; `{}` without a task), contract in `types/index.d.ts`; read again at session start, at the
  end of each turn, after a Bash `task-status` command, after a skill launched and when the labels `task` / `file` of session-labels change,
  and after a swapped conversation (`session.load`: /clear, /resume, /branch, rewind; once more 3 s later); a section side-panel no longer holds is pushed again at the next read
- sections pushed to side-panel (`$.panel.section`): zones `head` (task title, only when the session has no title: `$.state` `{session-labels, now}`; `closed`, warning), `links` (PR), `status` (pills, progress,
  phases; inline: phases on top, pills and count on the shared line), `next` (next action; inline: bottom), `details`
  (registered title when another one is shown); removed when the session has no task
- with the cost of the task published by collect-usage (`$.state` `{collect-usage, usage}`, read without a
  dependency, followed by a `state.set` hook): amount and bar orchestrator / agents on each phase, legend (total) above
  the phases; absent: no cost
- `/task` (summary, `use <file|key>|none`, `<phase> ok|ko|skip|active|todo`), e.g. `/task`, `/task use 4321-fix/4321-fix.md`, `/task use none`,
  `/task analysis ok`, `/task implementation ko` (the phase: key, label or unique start; sets with origin `me`)
- with the plugin **github-link** (soft call, no dependency): `$.githubLink.watch({ source: 'task-status', ref: <field pr>, repo: <field repo> })`
  (`repo`: `<org>/<repo>`, shown by github-link when no folder of the session has a GitHub remote); at each
  change of `{github-link, pr}` (found from a ref or from a folder given by a plugin, not from the cwd):
  `task-status github --json '<pr>'` -> phases of the `github` mapping of the profile (`pr` open -> done, review
  APPROVED -> done / CHANGES_REQUESTED -> ko, release MERGED -> done), field `pr` when it is a new PR, origin `github`;
  applied once per change of the PR, so a state set by hand afterwards stays; the PR link is then left to github-link
- a phase before the `pr` phase of the mapping turns active again (UAT feedback, reopening) while the PR of the field
  `pr` is merged / closed (or the release phase is done): field `pr` emptied (origin `task-status`, event `pr-dropped`)
  -> github-link looks again at the branch and finds the next PR; the old one, still the head of a reused branch, is
  ignored while not open
- API for the plugins that extend it: `$.taskStatus.profiles({ source, dir })` gives a folder of profiles, kept in the
  base (meta `profiles.dirs`, one folder per source) so the CLI finds it out of Claude Code too
- API `$.taskStatus.cli()`: path of the task-status CLI of the installed plugin (`<plugin root>/bin/task-status`);
  consumers pass it as env `TASK_STATUS_CLI` to their Python
- `task-status link [--dir D] [--force]`: run it once from Claude's Bash tool (the plugin `bin/` is on its PATH there, not
  in a terminal). Writes the shim `D/task-status` (D: `$TASK_STATUS_LINK_DIR`, else `~/.local/bin`, which must be on your
  `PATH`), a POSIX sh script that finds the installed plugin at each call (cache in `$XDG_CACHE_HOME/task-status/cli`).
  Replaces a symlink or an earlier shim, any other file only with `--force` ([top README](../README.md#finding-another-plugins-cli))

Phases deduced from the flow (`set`, `/task`, `github`; origin `task-status`, the values given win): a phase set active
or done -> the `todo` / `active` phases before it done; a phase set done with no phase left active -> the `todo` /
`ko` phases of the next unfinished step active. Flow: `flows.<field flow>` of the profile (no `flow` field: the first of `flows`), else the order of `phases`; a nested list is
a group of parallel phases (`[..., pr, [uat, review], release]`): a phase never closes its siblings.

Title: see [Task files](#task-files-optional), else the registered title, else the key. `set` (or `github`) that finishes the task without `next=`: `next` = `done_next` of the profile,
placeholders filled from the key by the first `keys.conf` template it matches (`odoo/{client}/{id}` -> `{client}`),
the others left out.

A `set` of the agent with a `next` and no phase ends its output with a reminder: the active phases with their `done`, to
advance when `next` goes beyond them (none active: set the current one active); none once the task is finished.

### Skill triggers

`skills` of a profile: skill -> phase to activate when it is launched, by Claude or typed, in a session with a task:

```yaml
skills:
  my-review: quality
```

- for a profile given by a plugin: a line `skill <profile> my-review quality` in `keys.conf`, no copy of the profile
- name without prefix: `my-review` matches `plugin:my-review` and `path:my-review` too
- forward only: the phase is `todo`, belongs to the flow of the task, and all phases of the later steps are `todo` or
  `skipped`; else nothing changes. Written like a `set` (earlier phases closed), origin `task-status`
- the launch only: the end of a skill cannot be observed, the skill itself calls `task-status set`

## CLI

Session: `--session <id>` (default `$CLAUDE_CODE_SESSION_ID`); task: `--task <key or unique part>` (default: task of the session). Full list: docstring of `task_status.py`.

```bash
task-status show                          # task of the session ({} with --json when none)
task-status new odoo/acme/4321 --file ~/work/clients/acme/tasks/4321-fix/4321-fix.md --title "Fix"   # register and bind
task-status set analysis=done implementation=active next="write the tests" waiting=me
task-status use odoo/acme/4321            # bind the session to an existing task (key or file; `none` to unbind)
task-status list work/ --open             # tasks under a prefix, not closed
task-status close                         # `--undo` reopens
task-status config-dir                    # where profiles/ and keys.conf go
```

## Options

Plugin options (`userConfig`): how to set them is in the [top README](../README.md#options).

| option | what | default |
|---|---|---|
| `barScale` | cost bars of the phases: `same` (one width, only the split) or `amount` (length follows the cost) | `same` |
| `showAgentSplit` | bar in two colors orchestrator / agents, with a legend; off: one color | on |
| `showPills` | status pills (KO, your turn, waiting...) | on |
| `showNext` | next action | on |
| `showLinks` | PR link (when github-link does not show it) | on |
| `showDescription` | description (docked) | on |

## Base

`task-status.db` in `$TASK_STATUS_DIR`, else `<data>` = the plugin data dir ([top README](../README.md#data-and-settings); the old `~/.local/state/task-status` is moved there on first use; deleted by `claude plugin uninstall` unless `--keep-data`: back it up with plugin-backup): `tasks` (register), `phases`, `fields`, `events`
(every change, with session and origin; `pass:<phase>` when a phase turns active again), `bindings` (task given to
a session, `''` = none; filled once from the labels `task` of session-labels of origin `task-status` / `manual`). Backup: install plugin-backup, task-status registers itself; manual: `task-status export
<dir>` (`<dir>` mandatory; TSV, one per table; only the files whose content changed are rewritten), `task-status import <dir> [--apply]` (adds the missing tasks, events and bindings of sessions not bound yet, never overwrites). A base of an older schema is refused: migrate it first
with an older version of the plugin.

## Settings

In the config dir (`$TASK_STATUS_CONFIG`, else `<data>/config/`; the old `~/.config/task-status` is moved there on first use, deleted by uninstall unless `--keep-data`; `task-status config-dir` prints it):

- `profiles/<name>.yaml`: phases of a profile; else the folders other plugins give (`$.taskStatus.profiles`, e.g.
  `odoo-ps` of [task-status-odoo-ps](../task-status-odoo-ps/README.md); `task-status profiles` lists them), else
  `profiles/` of the plugin (`default`)
- `keys.conf`: profile of a new task (`profile` lines), your own commands and skills added to a profile (`done_next <profile>
  <text>`, `skill <profile> <skill> <phase>`; they win over the profile), key of a task file outside the session-labels layout (`file`
  lines, also the fallback when session-labels is missing): copy `keys.conf.example` (in the plugin folder) there and adapt it:
  `cp <plugin folder>/keys.conf.example "$(task-status config-dir)/keys.conf"`

## Tests

`python3 -m unittest discover -s tests` (temporary bases; `$SESSION_LABELS_CLI`, by default `../session-labels/bin/session-labels`; skipped without it);
`claude plugin test .` (module, `tests/pane.test.ts`); type check: `npx -p typescript tsc -p .` (see Prerequisites in the [top README](../README.md#prerequisites)).
