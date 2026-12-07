# side-panel

**What for**: see at a glance, beside the chat, what the session is and what the other plugins know about it (task, phases, cost, PR, Odoo links). Install it if you want the pane; alone it shows the session title, folder, git branch, model, context fill and subscription quotas.

Claude Code plugin (TypeScript module only): a pane beside the chat, opened in **every** session, that other plugins fill with their own sections.

## Install

- `claude plugin install side-panel@odoo-ps-mods` (marketplace `odoo-ps-mods`, see the [top README](../README.md#quick-start))
- check, from the plugin folder: `claude plugin validate .`, `claude plugin test .`, `npx -p typescript tsc -p .` (no `tsc` on the PATH: see Prerequisites in the [top README](../README.md#prerequisites); the types are laid in `.claude-plugin/types/` by the engine)

## What it shows

- **base section** (zone `session`): session title, folder (`~` shortened) and git branch (one line joined by ` · `), a `Model` row (option `showModel`) heading the usage rows: the name as /model shows it, else the id, then the effort of the last main request (`Opus 5.5 (high)`, the effort known after the first answer), labels valid now (one row per label, sorted by key, key dim on the left; those the options leave shown; never `task` / `file` while a section fills the zone `head`); title and labels come from the `$.state` of session-labels (`{session-labels, now}`, read without a dependency: absent, they are not shown); branch / folder / model read at `session.start` and at each end of turn (the model name once per model, from a `summary` breakdown estimated locally), the effort at each main request (`turn.step`)
- **usage** (option `showUsage`), from the engine (`$.session.usage()`: `context`, `rateLimits`), read at `session.start`, at each `session.measure` (pushed by the engine after each turn of the main thread) and end of turn, and every 60 s (a long turn moves the context; the reset countdowns are computed when drawn; no process run):
  - context: percent of the window when known (right-aligned with the quota percents), then tokens in context now (`context.tokens`: input + cache creation + cache read of the last response) and window size; green, yellow from `ctxWarnK` with ` ! consider /compact`, red from `ctxAlertK` with ` !! /clear or /compact`
  - quotas: `5h` then `7d` when the subscription reports them: `<pct>%` green below `quotaWarnPct`, yellow below `quotaAlertPct`, else red, then `reset <d>d<h>h` / `<h>h<mm>` / `<m>min`; no subscription: no quota; unknown context: no context part
  - docked: rows `Context`, `5h`, `7d` under the `Model` row (the model sets the window and spends the quotas); inline: see below
- **pushed sections**, laid out by side-panel in zones; a plugin only picks its zone:
  - docked (fullscreen layout), in this order: `session`, `head` (title, meta), `links`, `status` (pills, progress, phases), `cost`, `next`, `details`; unknown zone at the end; within a zone, by `order`
  - inline (above the prompt), first a row drawn by side-panel itself, never cut: folder, model and usage (below), then `top` (rows of their own: phases), `line` (one wrapping row shared by every plugin: pills, count, cost, links, meta), `bottom` (next action, cut to one row); the base section adds nothing else there; with `showUsage` off, a session without a task shows nothing above the prompt
  - leaders, bars and legends: docked only; the sections of a zone follow each other, a dim rule across the width between zones
- closed by hand: stays closed for the session; `/panel` opens it again

What you see, docked, with task-status, gh-pr and collect-usage installed (zones from top to bottom, a dim rule between them; illustration):

```
Fix the recurring filter                       session   title of the session
~/work/acme · main                                       folder · branch
Model    Opus 5.5 (high)                                 model (effort), then Context / 5h / 7d
project   acme                                           labels valid now
──────────────────────────────────────────────
                                               head      task title (task-status): only when the session has no title
──────────────────────────────────────────────
PR  ↗ my-repo #12                              links     PR link, then its state pill (gh-pr)

[ Approved ]
──────────────────────────────────────────────
[ Your turn ]               2/4                status    pills and count, progress bar, phases
✓ Analysis ······················ 1.20 €
◆ Implementation ················ 0.80 €
──────────────────────────────────────────────
Total 2.00 €                                   cost      collect-usage
──────────────────────────────────────────────
▸ Next                                         next      framed next action
```

The docked base section also gets the model and usage rows, after the folder line, percents in one column (illustration, 123k tokens of a 1000k window, thresholds 100k / 200k):

```
~/work/acme · main
Model    Opus 5.5 (high)
Context  12%  123k/1000k  ! consider /compact
5h       16%  reset 3h10
7d       17%  reset 5d5h
```

Above the prompt, first row (folder blue bold, ` | ` dim, colors as above), then what plugins push: `top` (phases), `line` (pills, count, cost, links), `bottom` (`Next: ...`):

```
~/work/acme | Opus 5.5 (high) | ctx 12% 123k/1000k ! consider /compact | 5h 16% reset 3h10 | 7d 17% reset 5d5h
```

## Options

Plugin options (`userConfig`): how to set them is in the [top README](../README.md#options).

- `showFolder`, `showBranch`, `showModel` (on): folder, git branch, model of the base section (folder and model also in the inline row)
- `showUsage` (on): context fill and quotas, inline row and docked rows; off: the inline row is not drawn
- `ctxWarnK` (100), `ctxAlertK` (200): context thresholds in thousands of tokens (absolute, not a percent of the window): yellow + hint, red + hint
- `quotaWarnPct` (50), `quotaAlertPct` (75): quota percent from which it is yellow, red
- `showLabel<Key>`, one per label of the resolvers shipped: `showLabelProject`, `showLabelTask`, `showLabelFile`, `showLabelActivity` (on), `showLabelSubject`, `showLabelPhase`, `showLabelPass` (off: of no use to read, or shown on the phases of task-status); a label without an option is shown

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
| `rows` | `rows: {text, value, tone?}[]` | label on the left, value on the right (totals) | same |
| `callout` | `title`, `text`, `tone?` (default `accent`) | framed box, `▸ title` | one row `title: text` |
| `text` | `text`, `tone?`, `isBold?` | one text | same |

- tones: `default`, `dim`, `inactive`, `success`, `warning`, `error`, `active` (blue), `accent` (Claude orange), `pink`, `lavender`; side-panel alone turns them into colors (a pill with `default` tone is orange)
- zones, docked, in this order: `session` (side-panel's own), `head` (title, meta), `links`, `status` (pills, progress, phases), `cost`, `next`, `details`; any other name goes last; within a zone by `order`. Inline: `top`, `line`, `bottom`
- label keys read by the base section (`{session-labels, now}`): any, per the `showLabel<Key>` options; the table "Vocabulary consumed" of the [top README](../README.md#vocabulary-consumed) lists them

## Files

- `hooks/register.tsx`: `engine.create` (adds `$.panel`), zones (`sortSections`), base section, usage (`toUsage`, `contextSegments`, `quotaSegments`, inline row), pane, `/panel`
- `types/index.d.ts`: contract of `$.panel` and of the `$.state` values
- `tests/pane.test.tsx`: usage (inline row, thresholds and hints, durations, docked rows, `showUsage`, options), base section with and without session-labels / git, sections added / replaced / removed, sorted by zone (unknown zone last), labels hidden, options, drawing docked (zones, leaders and bars, `barScale`) and inline (usage row, zones), `/panel`

Overview of the pane and its providers (flow, zones): `STRUCTURE.md`.
