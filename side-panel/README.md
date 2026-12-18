# side-panel

**What for**: see at a glance, beside the chat, what the session is and what the other plugins know about it (task, phases, cost, PR, Odoo links). Install it if you want the pane; alone it shows the model, context fill, subscription quotas, labels, folder and git branch. It also replaces a custom status line: its first row above the prompt gives folder, model, context and quotas (remove `statusLine` from `settings.json` to avoid seeing them twice).

Claude Code plugin (TypeScript module only): a pane beside the chat, opened in **every** session, that other plugins fill with their own sections.

## Install

- `claude plugin install side-panel@claude-mods` (marketplace `claude-mods`, see the [top README](../README.md#quick-start))
- check, from the plugin folder: `claude plugin validate .`, `claude plugin test .`, `npx -p typescript tsc -p .` (no `tsc` on the PATH: see Prerequisites in the [top README](../README.md#prerequisites); the types are laid in `.claude-plugin/types/` by the engine)

## What it shows

- **usage section** (zone `usage`, first): a `Model` row (option `showModel`): the name as /model shows it, else the id, then the effort of the last main request (`Opus 5.5 (high)`, the effort known after the first answer); then the usage rows (below); other plugins may add rows to this zone (collect-usage: `Session`)
- **base section** (zone `session`): one row per label valid now (key capitalized, sorted; those the options leave shown; never `task` / `file` while a section fills the zone `head` or `status`, never `phase` / `pass` while one fills `status`, never `subject` when the title holds it), `Path` (folder, `~` shortened) and `Branch` (git); no session title (the terminal and the row above the prompt of Claude Code show it); title and labels come from the `$.state` of session-labels (`{session-labels, now}`, read without a dependency: absent, they are not shown); branch / folder / model read at `session.start` and at each end of turn (the model name once per model, from a `summary` breakdown estimated locally), the effort at each main request (`turn.step`)
- **usage** (option `showUsage`), from the engine (`$.session.usage()`: `context`, `rateLimits`), read at `session.start`, at each `session.measure` (pushed by the engine after each turn of the main thread) and end of turn, and every 60 s (a long turn moves the context; the reset countdowns are computed when drawn; no process run):
  - context: percent of the window when known, then tokens in context now (`context.tokens`: input + cache creation + cache read of the last response) and window size; green, yellow from `ctxWarnK` with `! consider /compact`, red from `ctxAlertK` with `!! /clear or /compact`
  - quotas: `5h` then `7d` when the subscription reports them: `<pct>%` green below `quotaWarnPct`, yellow below `quotaAlertPct`, else red, then `reset <d>d<h>h` / `<h>h<mm>` / `<m>min`; no subscription: no quota; unknown context: no context part
  - docked: rows `Context`, `5h`, `7d` under the `Model` row (the model sets the window and spends the quotas); inline: see below
- **one row per fact**: the `rows` blocks of every zone share one label column (the widest label, a third of the width at most, + 2), so all values start at the same column; a value too long is cut from the start
- **pushed sections**, laid out by side-panel in zones; a plugin only picks its zone:
  - docked (fullscreen layout), in this order: `usage`, `session`, `head` (rows of the task), `links` (more rows of the task), `server` (local server), `status` (pills, progress, phases), `cost`, `next`, `details`; unknown zone at the end; within a zone, by `order`; one docked row per label and value across the sections (the linked one, else the last: a `Branch` row of github-link hides the same one of the `session` zone)
  - inline (above the prompt), first a row drawn by side-panel itself, never cut: folder, model and usage (below), then `top` (rows of their own: phases), `line` (one wrapping row shared by every plugin: pills, count, cost, links, meta), `bottom` (next action, cut to one row); the base sections add nothing else there; with `showUsage` off, a session without a task shows nothing above the prompt
  - leaders, bars, legends and buttons: docked only; the sections of a zone follow each other; `head` and `links` are one block; between zones a dim rule across the width, or an empty row when the next zone opens on a progress bar (its count row included) or a frame, when the previous one ends on a frame, and between `session` and the `head` / `links` block
- closed by hand: stays closed for the session; `/panel` opens it again

What you see, docked, with session-labels, session-labels-odoo (-mgr), task-status, github-link and collect-usage installed (illustration; zone and provider on the right):

```
Model     Opus 5.5 (high)                      usage     side-panel
Context   12% 123k/1000k                                 side-panel (option showUsage)
5h        16% reset 3h10
7d         7% reset 4d2h
Session   ≈ 1.60 €                                       collect-usage
──────────────────────────────────────────────
Activity  dev                                  session   labels valid now
Project   odoo/acme
Path      ~/dev/odoo/worktrees/17.0-acme-4321
Branch    17.0-acme-4321-mgr

Task      #4321                                head      odoo.com link (session-labels-odoo)
Version   17.0                                           (session-labels-odoo)
Flow      staging                                        only when staging (session-labels-odoo)
PR        #88 Approved                         links     PR link and its state in color (github-link)
──────────────────────────────────────────────
Local server                                   server    state, link, buttons (session-labels-odoo-mgr)
● running  localhost:8069
[ ■ stop ] [ ↻ restart ] [ -u ] logs ↗

[ Your turn ]               2/4                status    pills and count, progress bar (task-status)
≈ 2.00 €          ■ orchestrator ■ agents      legend, total of the task
✓ Analysis ······················ 1.20 €                 phases, cost of each (collect-usage)
◆ Implementation ················ 0.80 €
──────────────────────────────────────────────
  No active phase ················ 0.12 €    cost      phases outside the task (collect-usage)

╭───────────────────────────────╮              next      framed next action (task-status)
│ ▸ Next                        │
╰───────────────────────────────╯
```

Above the prompt, first row (folder blue bold, ` | ` dim, colors as above), then what plugins push: `top` (phases), `line` (pills, count, cost, links), `bottom` (`Next: ...`):

```
~/work/acme | Opus 5.5 (high) | ctx 12% 123k/1000k ! consider /compact | 5h 16% reset 3h10 | 7d 17% reset 5d5h
```

## Options

Plugin options (`userConfig`): how to set them is in the [top README](../README.md#options).

- `showFolder`, `showBranch`, `showModel` (on): rows `Path`, `Branch`, `Model` (folder and model also in the inline row)
- `showUsage` (on): context fill and quotas, inline row and docked rows; off: the inline row is not drawn
- `ctxWarnK` (100), `ctxAlertK` (200): context thresholds in thousands of tokens (absolute, not a percent of the window): yellow + hint, red + hint
- `quotaWarnPct` (50), `quotaAlertPct` (75): quota percent from which it is yellow, red
- `showLabel<Key>`, one per label of the resolvers shipped: `showLabelProject`, `showLabelTask`, `showLabelFile`, `showLabelActivity`, `showLabelPhase`, `showLabelPass` (on), `showLabelSubject` (off: often in the title); a label without an option is shown; whatever the option, the labels the pane already shows are hidden (see base section)

## API for other plugins: `$.panel`

Contract in `types/index.d.ts` (`Panel`, `PanelSection`, `PanelBlock`). Data only (no function, no element), stored in `$.state` `{side-panel, sections}`, so every write redraws the pane.

```ts
// Soft call, without a dependency: no side-panel, nothing shown.
try { await $.panel.section({ id: 'task-status', zone: 'status', order: 0, blocks, inline: { zone: 'top', blocks: phases } }) } catch {}
try { await $.panel.remove({ id: 'task-status' }) } catch {}
```

- `section` adds a section or replaces the one with the same `id`; writes are queued, so sections pushed together are all kept
- `validate` wants the call spelled `$.panel.<method>(...)` at the call site; for the types, declare `panel?` locally in the caller's contract (no `dependencies`, so no contract copied by the engine)
- the zone names are the only link between plugins; a plugin that fills several zones pushes one section per zone
- a section may carry a `title` (docked: bold dim line above its blocks); `blocks` are drawn docked, `inline` (zone + blocks) above the prompt, no `inline`: not shown there; a section with no `blocks` is not drawn docked

### Contract for section providers

Consumers send data only; the vocabulary is fixed by `types/index.d.ts` (a provider declares locally the part it uses). Docked drawing / inline drawing:

| block | fields | docked | inline |
|---|---|---|---|
| `heading` | `text` | bold line | same |
| `meta` | `items: string[]` | dim, joined by ` · `, wraps | same, cut to one row |
| `links` | `links: {label, href, text}[]` | `label` dim in a column, then `↗ text` as a link | `label ↗` as a link, on one wrapping row |
| `pills` | `pills: {text, tone?}[]`, `right?`, `empty?` | colored pills, `right` (a count) on the right, `empty` text when no pill | same, `right` next to the pills |
| `progress` | `segments: {value, tone}[]`, `total` | one bar across the width, the rest of `total` dim | same |
| `items` | `items: {text, icon?, tone?, isBold?, notes?, value?, bar?}[]`, `leaders?`, `barScale?` | one row per item; `leaders`: dots up to `value`; `bar` (segments) at the start of the dots, one column and one width for the block, its tones split the item (orchestrator / agents); `barScale: 'amount'`: length follows the bar total, the largest full | texts only, on one wrapping row (no `value`, notes, bars) |
| `legend` | `text?`, `keys: {text, tone}[]` | text on the left, colored `■` keys on the right | not drawn |
| `rows` | `rows: {text, tone?, value, valueTone?, href?, notes?}[]` | `text` (label, usually `dim`) in the label column shared by the whole pane, then `value` (a link when `href`), then the `notes` (`{text, tone}`, e.g. the state of a PR); the way to show one fact per row | same |
| `state` | `icon`, `text`, `tone?`, `value?`, `href?`, `hover?: string[]` | `icon text` in its tone, then `value` (a link when `href`); `hover`: lines of a card shown above it under the pointer (a line `{text, href}` is a link) | same, without the card |
| `actions` | `actions: {id, label, tone?, isOn?, hover?, href?}[]` | buttons on one wrapping row, joined to a `state` before them, see "Buttons" | not drawn |
| `callout` | `title`, `text`, `tone?` (default `accent`) | framed box, `▸ title` | one row `title: text` |
| `text` | `text`, `tone?`, `isBold?` | one text | same |

- tones: `default`, `dim`, `inactive`, `success`, `warning`, `error`, `active` (blue), `accent` (Claude orange), `pink`, `lavender`; side-panel alone turns them into colors (a pill with `default` tone is orange)
- zones, docked, in this order: `usage` (side-panel's model and usage rows at order 0, then rows of others: cost of the session), `session` (side-panel's own), `head` and `links` (rows of the task, drawn as one block), `server` (local server), `status` (pills, progress, phases), `cost`, `next`, `details`; any other name goes last; within a zone by `order`. Inline: `top`, `line`, `bottom`
- label keys read by the base section (`{session-labels, now}`): any, per the `showLabel<Key>` options; the table "Vocabulary consumed" of the [top README](../README.md#vocabulary-consumed) lists them

### Buttons

An `actions` block holds `{id, label, tone?, isOn?, hover?, href?}[]`, drawn as buttons (`tone` colors the label; `isOn`: a toggle that is on, filled in its tone; `hover`: lines of a card shown above the row of buttons, from its left edge, under the pointer; a line `{text, href}` is a link), or as a link with `href` (opened by the terminal, no press; a `file://` link is plain text on desktop). side-panel runs nothing on a press: the owner of the section hears it with `ui.press` (no dependency), `e.element` = `<section id>/<action id>`, and ignores the presses of other sections. What the hook awaits (`$.ui.open`) counts as asked by the person, so a pane is placed at any terminal width; detached work does not.

```ts
on('ui.press', { plugin: 'side-panel' }, async ($, e, next) => {
  if (e.element === 'odoo-local/stop') void stopServer($)
  return next(e)
})
```

Declare `action` in the contract of the listener if its types need it: `interface PluginState { 'side-panel': { action: { section: string; row: string; action: string; nonce: number } | undefined } }`. Buttons are drawn docked and inline (wherever a `rows` block is); there is no disabled state: a mod pushes the section again without the buttons that do not apply.

## Files

- `hooks/register.tsx`: `engine.create` (adds `$.panel`), zones (`sortSections`, `byZone`, `isRuled`), usage section (`usageSection`, `toUsage`, `contextSegments`, `quotaSegments`, inline row), base section (`baseSection`), label column (`labelColumn`), pane, `/panel`
- `types/index.d.ts`: contract of `$.panel` and of the `$.state` values (`sections`, `base`, `usage`, `action`)
- `tests/pane.test.tsx`: usage (inline row, thresholds and hints, durations, docked rows, `showUsage`, options), base section with and without session-labels / git, sections added / replaced / removed, sorted by zone (unknown zone last), labels hidden, options, row buttons (press written to `{side-panel, action}`, heard by another plugin, identical presses), drawing docked (zones, leaders and bars, `barScale`) and inline (usage row, zones), `/panel`

Overview of the pane and its providers (flow, zones): `STRUCTURE.md`.
