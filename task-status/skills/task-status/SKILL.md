---
name: task-status
description: >-
  State of a task (phases, waiting, next action) kept by the task-status CLI and shown by the task pane. Use at each
  milestone of a tracked task (task file, task bound by /task use): phase started or done, KO, waiting, reopening,
  creation of the task.
---

# State of a task (task-status)

The state lives in the task-status base, not in the file: the .md keeps the notes in prose (dated history, detailed
current state). Summary of the task of the session given at start (`Task (task-status): ...`).

## Commands (Bash tool)

- `task-status show`: state of the task of the session (`--task <key or unique part>` for another one)
- `task-status set <phase>=<state>... [next=...] [waiting=...] [<field>=...]`: **one call per milestone**, all in one
  transaction
- `task-status new [<key>] [--file F] [--profile P] [--title T]`: no task ("no task for this session") -> create it;
  key from the file or the session when omitted, profile from `keys.conf`
- `task-status use <key|file>`: bind the session to an existing task (from the start of the session when it had none,
  else from now); `task-status list [<prefix>] [--open]`
- `task-status file <path>`: file of the task created after it, or moved

A task file written with the Write tool is handled by a hook (context line `task-status: ...`): attached to its task,
or task created for the patterns marked `track` in `keys.conf` -> no `new` / `file` needed then.

## Profile

- phases, actors and boundaries (`done` = when the phase is done): `<config dir>/profiles/<profile>.yaml` (`task-status config-dir`) if
  it exists, else `../../profiles/<profile>.yaml` (relative to the folder of this skill) -> read it before the first
  update of the session; its `notes` and `fields` apply
- profile fixed at creation (`show` prints it between brackets)

## Values

- phase: key, label or unique start (`local`, `impl`); state: `todo` | `active` | `done` (`ok`) | `ko` | `skipped`
  (`skip`); several `active` allowed; finished = all `done` / `skipped`
- `waiting`: empty by default (waiting deduced from the actor of the active phases); a value (`me`, `client`...) forces
  it; `waiting=` clears it
- `due`: date `YYYY-MM-DD` of a dated wait; `next`: one sentence (~100 characters), the next action, in the language of
  the file, details in the file; `title=`: goal of the task
- `repo`: `<org>/<repo>` of the GitHub repo of the task, when the session runs in a folder without it (e.g. a
  `claude-mods` task from its notes folder); `repo=` clears it
- fields of the profile (`flow`, `pr`...): `<field>=<value>`; an unknown name is refused (list in the error)

## Rules

- at each milestone (phase done, started, KO, waiting), with `next`, without waiting for the end of the session
- each `next` belongs to a phase: when it goes beyond the active one, advance the phases in the same `set`
- automatic (origin `task-status`, values given in the `set` win): a phase set `active` / `done` -> the `todo` / `active`
  phases before it in the flow `done`; a phase set `done` with no phase left active -> the next `todo` / `ko` phase(s)
  `active` (a
  group of parallel phases: all of them) -> set only what is not deduced (`skipped`, `ko`, a phase to keep `todo`)
- a skill of the `skills` of the profile launched -> its phase `active`, when it is `todo` and no later phase is started
  -> no `set` for the start of that phase; its end stays a `set`
- new task or task arriving midway (existing file, review, resume): set the current phase active, earlier phases to
  skip `skipped`
- KO or reopening of a finished task: the phase to redo `active` again, the next ones to redo `todo`, in the same `set`
  (unless a note of the profile says otherwise)
- on my side: `/task <phase> ok|ko|skip|active|todo`, `/task use <key|file>`; GitHub (plugin github-link) also sets the
  phases of the `github` keys of the profile and the field `pr`, once per change of the PR
