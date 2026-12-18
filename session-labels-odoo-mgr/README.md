# session-labels-odoo-mgr

**What for**: if your name is MGR, open the local Odoo instance of the session from the pane. If it is not, this plugin needs MGR's helper scripts (option `odooTools`) and you probably want something else.

Claude Code plugin (Python + TypeScript module) for the author's own Odoo setup: the link to the local Odoo instance of the session, beside the odoo.com link of session-labels-odoo. It only works with a folder of helper scripts that you provide (option `odooTools`, below); do not install it without them. Shared facts (options, rule between plugins, `$.state`, APIs): [top README](../README.md).

## Install

- `claude plugin install session-labels-odoo-mgr@claude-mods` (marketplace `claude-mods`: [Quick start](../README.md#quick-start)); needs session-labels-odoo
- needs the folder of the option `odooTools`: it must hold the Odoo helper scripts that `local_url.py` imports, see below
- check: [Checks](../README.md#checks)

## Options

`odooTools` (type `directory`, prefix `Odoo:` in `/config`, default as set in `.claude-plugin/plugin.json`): a folder holding the Odoo helper scripts `local_url.py` imports. It adds that folder to `sys.path` and imports the module `statusline_odoo`, calling `statusline_odoo.local_url(cwd, name)`, which must return the URL of the local instance, or an empty value for none (the module name and call come from `local_url.py`; what that script does with the task DB and run configurations is not part of this plugin). Set when installing from `/plugin`, then changed by `/plugin configure session-labels-odoo-mgr@claude-mods`, one line per option in `/config`, or `claude plugin configure session-labels-odoo-mgr@claude-mods --values-stdin` (JSON on stdin, e.g. `{"odooTools": "~/my-odoo-tools"}`); applied when Claude Code restarts. Options in general, and how the CLI out of a session reads them (user scope only): [Options](../README.md#options).

Without that folder (default missing, or no `statusline_odoo` in it) the plugin does not stay silent: the import fails, `local_url.py` prints `{"error": ...}` and the pane shows that error text (error tone) in the `links` zone, order 1 (`hooks/register.tsx`, `sectionsOf`).

## What it does

- `local_url.py <client> [<task_id>] [--cwd <dir>]` -> `{url}`, `{}` (no local instance) or `{error}`: the URL given by `statusline_odoo.local_url(cwd, name)` with `name` = `odoo/<client>/<task_id> : local` (or `odoo/<client> : local` without a task; the subject is required, session-labels reads no name without one); the rule that finds the instance lives in that helper, not here
- module: reads `{session-labels-odoo, odoo}` (client, task) at `session.start`, at each end of turn (the task DB may be created meanwhile), when its client / task change and after a swapped conversation (`session.load`: /clear, /resume, /branch, rewind; once more 3 s later); a row side-panel no longer holds is pushed again at the next read; runs `local_url.py` with the options as `CLAUDE_PLUGIN_OPTION_<KEY>`; no client -> `{}`; `$.state` `{session-labels-odoo-mgr, local}` (`{url}`, written only when it changed); side-panel (soft call): row `Local` (value = the URL without `http(s)://`, as a link) in the zone `links`, order 1; inline: `Local` link in the zone `line`
- local server (only with a task and a URL; the command `odoo-local` on the PATH, else the plain link stays, no error): `odoo-local status <client>-<task> --json` -> `{state: stopped|updating|starting|running|failed|external, port, pid, error?, modules?, debug?, debug_wait?, log?}`, read where the row is read (no timer); the block `Local server` (zone `server`) replaces the row:

| state | after it | buttons |
|---|---|---|
| `○ stopped` | link | `▶ start` `-u` `debug` `debug wait` |
| `● updating (N modules)` | - | `■ stop` (`debug`) `logs ↗` |
| `● starting` | link | `■ stop` (`debug`) `logs ↗` |
| `● running` | link | `■ stop` `↻ restart` `-u` `debug` (`debug wait`) `logs ↗` |
| `✗ failed` | error | `▶ start` `-u` `debug` `debug wait` `logs ↗` |
| `● external` (port used by another process) | link | none |

- modules of an update, running or failed: card under the pointer (12 lines at most)
- next update: the status is read with `--plan` (`session.start`, end of turn, once the server settled after an action other than stop) -> `-u (N)` when N modules lag, card of `-u` = a summary line then what it would update (lagging first; a long list ends with a link `... N more ↗` to `<target>.plan.txt`, the full list), card of `▶ start` / `↻ restart` = the lagging modules they update first; DB unreadable -> the error in the card of `-u`
- start / restart update the modules by themselves when the code is ahead of the DB (done by `odoo-local`); `-u` forces it (`restart --update`), for a change without a version bump
- `debug`: a toggle; off: `restart --debug`, Odoo under debugpy, `● running (debug :<port>)`, to attach PyCharm (config `<client>-<task>.localhost:<port> : <subject>`, "Attach to DAP" on the server port + 200, written by `odoo-task-db new|configs`) or VS Code; on (filled, shown while starting / updating too): `restart` without debug; kept by `↻ restart` and `-u`; its card says which port and what a press does
- `debug wait` (`restart --debug --wait`, hidden while in debug; its card: what waits, for which code): same, debugpy waiting for the debugger before the module update if any (attach again to the server that follows), else before the server; `● debug wait :<port>` (`debug_wait` of the status) until it attaches
- press (`ui.press` of side-panel, `odoo-local/<action>`): `odoo-local start|stop|restart <client>-<task> --json` (stop / restart wait for the old server: timeout 60 s, `stopping` / `restarting` without buttons meanwhile), the returned state is shown, then status is read every second while `starting`, every 3 s while `updating`, 30 min at most (a failed read is retried, 5 in a row end it); another action or a task change ends it; a press while a command runs is ignored; an `error` returned is a toast and the block shows the real state
- `logs ↗`: link `file://` to the log file (`log` of the status), opened by the terminal in the default editor (ctrl+click), also from a sandbox; no `log` -> no link
- the inline form (zone `line`) keeps the link only, without state or buttons

## Files

- `local_url.py`, `options.py` (identical copy of the one of collect-usage: env `CLAUDE_PLUGIN_OPTION_<KEY>`, then `pluginConfigs` of the user settings, then the default of `plugin.json`), `hooks/register.tsx`, `types/index.d.ts` (`OdooLocal`, `OdooServer`), `tests/local.test.ts`, `tests/server.test.ts`, `tests/test_local_url.py`
