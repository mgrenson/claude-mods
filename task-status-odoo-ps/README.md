# task-status-odoo-ps

**What for**: the steps of an Odoo PS client task (brainstorming to release, with local validation, PR, UAT and review) ready to use in task-status. Install it with session-labels-odoo if you work on Odoo PS tasks.

Profile `odoo-ps` of [task-status](../task-status/README.md): the phases of an Odoo PS client task.

- install: `claude plugin install task-status-odoo-ps@claude-mods` (installs task-status too)
- check: `claude plugin validate .`, `npx -p typescript tsc -p .` (no `tsc` on the PATH: see Prerequisites in the [top README](../README.md#prerequisites))

## What it does

- `profiles/odoo-ps.yaml`: phases (brainstorming, analysis, implementation, quality, local-validation, pr, uat, review,
  release), two `flows` (`branch`, `staging`: order of the phases; `branch` with the group `[uat, review]` in parallel), fields (`flow`, `waiting`, `next`, `pr`), notes for
  Claude, `github` mapping (state of the PR -> phases `pr`, `review`, `release`, through github-link) and `weights`; it names
  no command and no skill: yours go in `keys.conf`, see [Customizing](#customizing)
- at each session start, gives its `profiles/` folder to task-status (`$.taskStatus.profiles`); task-status keeps it in
  its base, so `task-status` in a terminal finds the profile too (`task-status profiles` lists the folders)
- tasks get the profile from `keys.conf` of task-status (a line such as `profile odoo/* odoo-ps`, see its
  `keys.conf.example`) or `task-status new --profile odoo-ps`

```bash
task-status new odoo/acme/4321 --profile odoo-ps --title "Fix the filter"
task-status set analysis=done implementation=active flow=branch next="write the tests"
```

or, in the session, `/task analysis ok` (see [task-status](../task-status/README.md)).

## Customizing

Your own tools, in `keys.conf` of task-status:

```
done_next odoo-ps my-cleanup {project}
skill odoo-ps my-analysis brainstorming
skill odoo-ps my-review quality
```

`done_next`: next action written when the last phase is done; `skill`: phase activated when the skill is launched.

A profile of the same name in the config dir of task-status (`<data>/config/profiles/`, `task-status config-dir` prints
the folder; see the [top README](../README.md#data-and-settings)) wins over this one: copy `profiles/odoo-ps.yaml` there
and edit it.
