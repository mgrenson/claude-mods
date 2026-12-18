import { atom, read, update } from 'claude-code'
import type { EngineInterface, PluginOptions, Register, RenderElement, SessionUsage } from 'claude-code'

import type { PanelAction, PanelBase, PanelBlock, PanelHoverLine, PanelLimit, PanelInlineZone, PanelItem, PanelRow, PanelSection, PanelSegment, PanelText, PanelTone, PanelUsage, PanelZone } from '../types'

const PANE = 'side-panel'
const SECTIONS = { plugin: 'side-panel', key: 'sections' } as const
// Change the tag when PanelSection changes: it declines what an earlier version stored.
const SHAPE = 'sections-2'
const sections = atom(SECTIONS, [] as PanelSection[], { shape: SHAPE })
const base = atom({ plugin: 'side-panel', key: 'base' } as const, { cwd: '', branch: '', model: '' } as PanelBase)
// Context fill and rate limits (from $.session.usage()), reset times kept so the countdowns are computed at draw time.
const usageAtom = atom({ plugin: 'side-panel', key: 'usage' } as const, { limits: [] } as PanelUsage)
// Published by session-labels (its module), read without a dependency: absent, the base section has no labels.
const CONTEXT = { plugin: 'session-labels', key: 'now' } as const
type Context = { title?: string; labels?: Record<string, string> }

// Inline (main screen, above the prompt): compact rows; docked (fullscreen layout): a column beside the chat.
// Dock: about a third of a wide terminal (the engine caps it at 45%), drawn on the chat's own background.
const OPEN = { id: PANE, title: 'Session', rows: 6, columns: 64, backgroundColor: 'transparent' } as const
// Drawn across the width between two zones of the docked pane.
const RULE = '─'
const ACTIVE = '#2979ff' // electric blue: the orange of warnings stays for what needs attention
const COLORS: Record<PanelTone, string | undefined> = {
  default: undefined,
  dim: undefined,
  inactive: 'inactive',
  success: 'success',
  warning: 'warning',
  error: 'error',
  active: ACTIVE,
  accent: 'claude',
  pink: '#d7709f',
  lavender: '#b39ddb',
}
// Layout fixed here: docked zones in this order (unknown ones at the end); inline: top, line, bottom.
const ZONES: readonly PanelZone[] = ['usage', 'session', 'head', 'links', 'server', 'status', 'cost', 'next', 'details']
// Drawn docked only.
const DOCK_ONLY = new Set<PanelBlock['type']>(['legend', 'actions'])
// Width of the bars of an items block (orchestrator / agents split).
const BAR_CELLS = 10
// Hidden while a contribution shows the task (zone `head` or `status`), phase / pass while its phases are shown (`status`).
const TASK_LABELS = new Set(['task', 'file'])
const PHASE_LABELS = new Set(['phase', 'pass'])
// Room between the label column and the values; the column takes a third of the width at most.
const LABEL_GAP = 2

/**
 * Display options (userConfig of plugin.json, defaults filled in by the engine): folder, branch, model, the labels
 * hidden (option `showLabel<Key>` off; a label without an option is shown), and the usage display: `showUsage`,
 * context thresholds in thousands of tokens (absolute), quota thresholds in percent.
 */
export type Display = {
  showFolder: boolean
  showBranch: boolean
  showModel: boolean
  hiddenLabels: Set<string>
  showUsage: boolean
  ctxWarnK: number
  ctxAlertK: number
  quotaWarnPct: number
  quotaAlertPct: number
}
// Hidden by default: of no use to read.
const DISPLAY: Display = {
  showFolder: true,
  showBranch: true,
  showModel: true,
  hiddenLabels: new Set(['subject']),
  showUsage: true,
  ctxWarnK: 100,
  ctxAlertK: 200,
  quotaWarnPct: 50,
  quotaAlertPct: 75,
}
const LABEL_OPTION = /^showLabel([A-Z].*)$/

// Module state: starts over on a reload.
let display: Display = DISPLAY
let isClosedByPerson = false // closed by hand: reopened only by /panel
let isTicking = false // the 60 s timer that moves the reset countdowns runs
let lastEffort: string | undefined // last effort written by noteEffort: no state read per request
const TICK_MS = 60_000

/** Adds or replaces sections by id, one write at a time (sections pushed together are all kept). */
let writing: Promise<unknown> = Promise.resolve()
export function edit(
  get: () => Promise<{ value: unknown }>,
  set: (value: { shape: string; value: PanelSection[] }) => Promise<unknown>,
  change: (list: PanelSection[]) => PanelSection[],
): Promise<void> {
  const next = writing.then(async () => {
    const held = (await get()).value as { shape?: string; value?: PanelSection[] } | undefined
    const list = held?.shape === SHAPE && Array.isArray(held.value) ? held.value : []
    await set({ shape: SHAPE, value: change(list) })
  })
  writing = next.catch(() => undefined)
  return next
}

export function upsert(list: PanelSection[], section: PanelSection): PanelSection[] {
  return [...list.filter(one => one.id !== section.id), section]
}

/** Sorted sections grouped by zone, in order. */
export function byZone(list: PanelSection[]): PanelSection[][] {
  const groups: PanelSection[][] = []
  for (const one of list) {
    const last = groups.at(-1)
    if (last && groupOf(last[0]!.zone) === groupOf(one.zone)) last.push(one)
    else groups.push([one])
  }
  return groups
}

/** By rank of zone (unknown zones last), then by order within the zone. */
export function sortSections(list: PanelSection[]): PanelSection[] {
  const rank = (one: PanelSection) => {
    const at = ZONES.indexOf(one.zone as PanelZone)
    return at < 0 ? ZONES.length : at
  }
  return [...list].sort((a, b) => rank(a) - rank(b) || a.order - b.order)
}

/**
 * One docked row per label and value across the sections (Branch of side-panel, of a worktree, of github-link): the
 * linked one is kept, else the last one; a block left without rows is dropped.
 */
export function withoutRepeatedRows(list: PanelSection[]): PanelSection[] {
  const rows = list.flatMap(one => one.blocks.flatMap(block => (block.type === 'rows' ? block.rows : [])))
  const keyOf = (row: PanelRow) => `${row.text}\n${row.value}`
  const kept = new Map<string, PanelRow>()
  for (const row of rows) if (!kept.get(keyOf(row))?.href || row.href) kept.set(keyOf(row), row)
  return list.map(one => ({
    ...one,
    blocks: one.blocks
      .map(block => (block.type === 'rows' ? { ...block, rows: block.rows.filter(row => kept.get(keyOf(row)) === row) } : block))
      .filter(block => block.type !== 'rows' || block.rows.length > 0),
  }))
}

async function readBase($: EngineInterface): Promise<void> {
  const cwd = await $.session.cwd()
  const model = await $.session.model()
  let branch = ''
  try {
    const run = await $.process.run(['git', '-C', cwd, 'rev-parse', '--abbrev-ref', 'HEAD'], { timeoutMs: 5_000 })
    branch = run.exitCode === 0 ? run.stdout.trim() : ''
  } catch {
    branch = ''
  }
  const held = await read($, base)
  const label = await modelLabel($, model, held)
  // The effort is noted per request (noteEffort): kept as it stands when written.
  const value: PanelBase = { cwd, branch, model, ...(label ? { modelLabel: label } : {}) }
  const withEffort = (effort?: string) => (effort ? { ...value, effort } : value)
  if (JSON.stringify(held) !== JSON.stringify(withEffort(held.effort))) await update($, base, now => withEffort(now.effort))
}

// Name of the model as /model shows it, read once per model: a summary breakdown is estimated locally, without request.
async function modelLabel($: EngineInterface, model: string, held: PanelBase): Promise<string | undefined> {
  if (held.model === model && held.modelLabel) return held.modelLabel
  try {
    const breakdown = (await $.session.usage({ breakdown: 'summary' })).context.breakdown
    return breakdown?.model === model ? breakdown.modelLabel : undefined
  } catch {
    return undefined
  }
}

// Effort of the last main request (a level, or a number as sent); written only when it changes.
async function noteEffort($: EngineInterface, effort: string | number | undefined): Promise<void> {
  const value = effort === undefined ? undefined : String(effort)
  if (value === lastEffort) return
  lastEffort = value
  await update($, base, now => {
    const { effort: _, ...rest } = now
    return value === undefined ? rest : { ...rest, effort: value }
  })
}

/** Model as shown: its name (else its id), then the effort of the last main request. */
export function modelText(info: PanelBase): string {
  const name = info.modelLabel || info.model
  return name && info.effort ? `${name} (${info.effort})` : name
}

/** Usage as kept in the state: tokens in context now, window, percent, and the reset time of each quota window. */
export function toUsage(usage: SessionUsage): PanelUsage {
  const { tokens, window, percent } = usage.context
  const limits: PanelLimit[] = []
  for (const kind of ['five_hour', 'seven_day'] as const) {
    const limit = usage.rateLimits.find(one => one.kind === kind)
    if (!limit) continue
    const reset = limit.resetsAt ? Date.parse(limit.resetsAt) : NaN
    limits.push({ kind, percent: limit.percentUsed, ...(Number.isNaN(reset) ? {} : { resetsAt: reset }) })
  }
  return { ...(tokens === undefined ? {} : { tokens }), ...(window > 0 ? { window } : {}), ...(percent === undefined ? {} : { percent }), limits }
}

async function readUsage($: EngineInterface): Promise<void> {
  let value: PanelUsage
  try {
    value = toUsage(await $.session.usage())
  } catch {
    return
  }
  const held = await read($, usageAtom)
  if (JSON.stringify(held) !== JSON.stringify(value)) await update($, usageAtom, () => value)
}

// Reads the usage again (a long turn moves the context) and redraws: the countdowns are computed when drawn.
function tick($: EngineInterface): void {
  if (isTicking) return
  isTicking = true
  try {
    $.clock.every(TICK_MS, () => void readUsage($).finally(() => $.ui.invalidate('ui.render')))
  } catch {
    isTicking = false
  }
}

// No surface (claude -p): nothing to open.
async function open($: EngineInterface): Promise<void> {
  if (isClosedByPerson || (await $.session.surfaces()).length === 0) return
  await $.ui.open(OPEN).catch(() => undefined)
}

/** Display options from the plugin options (a missing or wrong value keeps its default). */
export function fromOptions(options: PluginOptions | undefined): Display {
  const values = (options ?? {}) as Record<string, unknown>
  const flag = (key: 'showFolder' | 'showBranch' | 'showModel') => (typeof values[key] === 'boolean' ? (values[key] as boolean) : DISPLAY[key])
  const hiddenLabels = new Set(DISPLAY.hiddenLabels)
  for (const [option, value] of Object.entries(values)) {
    const key = LABEL_OPTION.exec(option)?.[1]
    if (!key || typeof value !== 'boolean') continue
    const label = key.charAt(0).toLowerCase() + key.slice(1)
    if (value) hiddenLabels.delete(label)
    else hiddenLabels.add(label)
  }
  const count = (key: 'ctxWarnK' | 'ctxAlertK' | 'quotaWarnPct' | 'quotaAlertPct') => {
    const value = values[key]
    return typeof value === 'number' && Number.isFinite(value) && value > 0 ? value : DISPLAY[key]
  }
  return {
    showFolder: flag('showFolder'),
    showBranch: flag('showBranch'),
    showModel: flag('showModel'),
    hiddenLabels,
    showUsage: typeof values.showUsage === 'boolean' ? values.showUsage : DISPLAY.showUsage,
    ctxWarnK: count('ctxWarnK'),
    ctxAlertK: count('ctxAlertK'),
    quotaWarnPct: count('quotaWarnPct'),
    quotaAlertPct: count('quotaAlertPct'),
  }
}

export const register: Register = (on, options) => {
  display = fromOptions(options)
  on('engine.create', async ($, e, next) => {
    const beneath = await next(e)
    const get = () => beneath.state.get(SECTIONS)
    const set = (value: { shape: string; value: PanelSection[] }) => beneath.state.set(SECTIONS, value)
    const section = async (one: PanelSection) => edit(get, set, list => upsert(list, one))
    const remove = async (args: { id: string }) => edit(get, set, list => list.filter(one => one.id !== args.id))
    return { ...beneath, panel: { section, remove } }
  })

  on('session.start', async ($, e, next) => {
    const started = await next(e)
    await $.command.register({ name: 'panel', description: 'Show the side panel of the session (title, folder, labels, sections)' })
    void readBase($)
    void readUsage($)
    tick($)
    void open($)
    return started
  })

  // Pushed by the engine after each main-thread turn and when a rate-limit window moves a point.
  on('session.measure', async ($, e, next) => {
    const done = await next(e)
    void readUsage($)
    return done
  })

  // Main requests only: a subagent may run at another effort.
  on('turn.step', async function* ($, e, next) {
    if (e.agentId === undefined) void noteEffort($, e.effort).catch(() => undefined)
    return yield* next(e)
  })

  on('turn.complete', async ($, e, next) => {
    const done = await next(e)
    void readBase($)
    void readUsage($)
    tick($) // after a reload the timer is gone and no session.start follows
    return done
  })

  on('ui.close', async ($, e, next) => {
    if (e.id === PANE) isClosedByPerson = e.origin.kind === 'person'
    return next(e)
  })

  on('command.run', { command: 'panel' }, async $ => {
    isClosedByPerson = false
    await $.ui.open(OPEN)
    return { text: 'Side panel opened.' }
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const ui = $.ui.resolve(e)
    const { Box, Text } = ui
    const isInline = e.props.placement === 'inline'
    const width = Math.max(10, e.props.bodyColumns)
    const pushed = await read($, sections)
    const context = ((await $.state.get(CONTEXT as never)) as { value?: Context }).value ?? {}
    const home = await $.env.get('HOME')
    const fills = (zone: PanelZone) => pushed.some(one => one.zone === zone && one.blocks.length > 0)
    const info = await read($, base)
    const usage = await read($, usageAtom)
    const now = await $.clock.now().catch(() => Date.now())
    const shown = { hasHead: fills('head'), hasStatus: fills('status') }
    const all = withoutRepeatedRows(sortSections([usageSection(info, display, usage, now), baseSection(info, context, home, shown, display), ...pushed]))
    const column = labelColumn(all.flatMap(one => (isInline ? (one.inline?.blocks ?? []) : one.blocks)), width)
    const draw = (block: PanelBlock, owner: string) => drawBlock(ui, owner, block, isInline, width, column)

    if (isInline) {
      const blocksOf = (zone: PanelInlineZone) =>
        all.filter(one => one.inline?.zone === zone).flatMap(one => one.inline!.blocks.filter(block => !DOCK_ONLY.has(block.type)).map(block => ({ block, owner: one.id })))
      const [top, line, bottom] = [blocksOf('top'), blocksOf('line'), blocksOf('bottom')]
      const first = display.showUsage ? inlineRow(info, home, usage, now, display) : []
      return (
        <Box flexDirection="column">
          {first.length > 0 && <Box flexDirection="row" flexShrink={0}>{first.map(seg => <Text {...textProps(seg)}>{seg.text}</Text>)}</Box>}
          {top.map(one => draw(one.block, one.owner))}
          {line.length > 0 && <Box flexDirection="row" columnGap={2} flexWrap="wrap">{line.map(one => draw(one.block, one.owner))}</Box>}
          {bottom.map(one => draw(one.block, one.owner))}
        </Box>
      )
    }
    // Between zones a dim rule, or an empty row beside a bar or a frame (they mark the break themselves); the sections
    // of a zone follow each other (title then meta, links of several plugins).
    const zones = byZone(all.filter(one => one.blocks.length))
    return (
      <Box flexDirection="column">
        {zones.map((zone, at) => (
          <Box flexDirection="column">
            {at > 0 && (isRuled(zones[at - 1]!, zone) ? <Text dimColor>{RULE.repeat(width)}</Text> : <Text> </Text>)}
            {zone.map(one => (
              <Box flexDirection="column">
                {one.title && <Text bold dimColor>{one.title}</Text>}
                {one.blocks.map((block, index) => (
                  <Box flexDirection="column" marginTop={index > 0 && !isJoined(one.blocks[index - 1]!, block) ? 1 : 0}>{draw(block, one.id)}</Box>
                ))}
              </Box>
            ))}
          </Box>
        ))}
      </Box>
    )
  })
}

/** Zones drawn as one block: `links` follows `head` (rows of the task: Task, Version, Local, PR...). */
function groupOf(zone: PanelSection['zone']): PanelSection['zone'] {
  return zone === 'links' ? 'head' : zone
}

/** A count row (pills) and its progress bar, a state and its buttons: drawn together, without the empty row between blocks. */
export function isJoined(before: PanelBlock, block: PanelBlock): boolean {
  return (before.type === 'pills' && block.type === 'progress') || (before.type === 'state' && block.type === 'actions')
}

/**
 * Whether a rule separates two zones: not between the session and the rows of the task (`head` / `links`), nor when
 * the next one opens on a progress bar (its count row above it included) or a frame, nor when the previous one ends
 * on a frame.
 */
export function isRuled(before: PanelSection[], after: PanelSection[]): boolean {
  if (before[0]!.zone === 'session' && groupOf(after[0]!.zone) === 'head') return false
  const first = after[0]!.blocks
  const opensOnBar = first[0]?.type === 'progress' || (first[0]?.type === 'pills' && first[1]?.type === 'progress')
  return !opensOnBar && first[0]?.type !== 'callout' && before.at(-1)!.blocks.at(-1)?.type !== 'callout'
}

/** Hidden by the content of the pane: task / file when the task is in `head` or `status`, phase / pass when its phases are in `status`. */
export type Shown = { hasHead?: boolean; hasStatus?: boolean }

/** Label as drawn: its first letter in capital (`project` -> `Project`). */
export function labelText(key: string): string {
  return key.charAt(0).toUpperCase() + key.slice(1)
}

/**
 * Zone `usage`: Model, then Context, 5h and 7d (`showUsage`), one row each; nothing for what is unknown or hidden.
 * Docked only: the row above the prompt is drawn apart (inlineRow).
 */
export function usageSection(info: PanelBase, options: Display = DISPLAY, usage?: PanelUsage, now = 0): PanelSection {
  // Model first: it sets the context window and spends the quotas below it.
  const rows: PanelRow[] = options.showModel && info.model ? [{ text: 'Model', tone: 'dim', value: modelText(info), valueTone: 'default' }] : []
  for (const row of options.showUsage && usage ? usageRows(usage, now, options) : []) {
    const [first, ...rest] = row.segments
    if (!first) continue
    // the leading space of a hint / countdown is dropped (a note has its own gap), the padding of a percent kept
    rows.push({ text: row.label, tone: 'dim', value: first.text.trimEnd(), valueTone: first.tone ?? 'default', notes: rest.map(seg => ({ text: seg.text.trim(), tone: seg.tone ?? 'default' })) })
  }
  return { id: 'side-panel-usage', zone: 'usage', order: 0, blocks: rows.length ? [{ type: 'rows', rows }] : [] }
}

/**
 * Zone `session`: one row per label valid now (capitalized, sorted), Path and Branch; nothing for what is unknown or
 * hidden by the options or by the content of the pane (`shown`). The session title is not drawn (the terminal and the
 * row above the prompt show it); the subject is hidden when the title holds it (a title is often `<activity> : <subject>`).
 */
export function baseSection(info: PanelBase, context: Context, home?: string, shown: Shown = {}, options: Display = DISPLAY): PanelSection {
  const short = (value: string) => (home && (value === home || value.startsWith(`${home}/`)) ? `~${value.slice(home.length)}` : value)
  const hasTask = shown.hasHead || shown.hasStatus
  const isShown = ([key, value]: [string, string]) =>
    !options.hiddenLabels.has(key) &&
    !(hasTask && TASK_LABELS.has(key)) &&
    !(shown.hasStatus && PHASE_LABELS.has(key)) &&
    !(key === 'subject' && value && context.title?.includes(value))
  const labels = Object.entries(context.labels ?? {}).filter(isShown).sort()
  const rows: PanelRow[] = labels.map(([key, value]) => ({ text: labelText(key), tone: 'dim', value: short(value), valueTone: 'default' }))
  if (options.showFolder && info.cwd) rows.push({ text: 'Path', tone: 'dim', value: short(info.cwd), valueTone: 'default' })
  if (options.showBranch && info.branch) rows.push({ text: 'Branch', tone: 'dim', value: info.branch, valueTone: 'default' })
  const blocks: PanelBlock[] = rows.length ? [{ type: 'rows', rows }] : []
  // Nothing inline: a session without a task shows nothing above the prompt.
  return { id: 'session', zone: 'session', order: 0, blocks }
}

/** Cells of the label column shared by every row of the pane (gap included): the widest label, a third of the width at most. */
export function labelColumn(blocks: PanelBlock[], width: number): number {
  const widest = Math.max(0, ...blocks.flatMap(block => (block.type === 'rows' ? block.rows.map(row => cells(row.text)) : [])))
  return Math.min(widest, Math.floor(width / 3)) + LABEL_GAP
}

type Seg = { text: string; tone?: PanelTone; isBold?: boolean }

const SEP: Seg = { text: ' | ', tone: 'dim' }
const QUOTAS: Record<PanelLimit['kind'], string> = { five_hour: '5h', seven_day: '7d' }

/** `<d>d<h>h` from a day, `<h>h<mm>` from an hour, else `<m>min`. */
export function duration(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000))
  if (s >= 86_400) return `${Math.floor(s / 86_400)}d${Math.floor((s % 86_400) / 3600)}h`
  if (s >= 3600) return `${Math.floor(s / 3600)}h${String(Math.floor((s % 3600) / 60)).padStart(2, '0')}`
  return `${Math.floor(s / 60)}min`
}

/** Context part: percent of the window (padded to `width`), tokens and window, hint; none when the tokens are unknown. */
export function contextSegments(usage: PanelUsage, options: Display, width = 0): Seg[] {
  if (usage.tokens === undefined) return []
  const warn = options.ctxWarnK * 1000
  const alert = options.ctxAlertK * 1000
  const tone: PanelTone = usage.tokens >= alert ? 'error' : usage.tokens >= warn ? 'warning' : 'success'
  const hint = tone === 'error' ? ' !! /clear or /compact' : tone === 'warning' ? ' ! consider /compact' : ''
  const size = usage.window ? `/${Math.floor(usage.window / 1000)}k` : ''
  const tokens = `${Math.floor(usage.tokens / 1000)}k${size}`
  const segments: Seg[] =
    usage.percent === undefined ? [{ text: tokens, tone }] : [{ text: percentText(usage.percent).padStart(width), tone }, { text: ` ${tokens}`, tone }]
  if (hint) segments.push({ text: hint, tone })
  return segments
}

const percentText = (value: number) => `${Math.floor(value)}%`

/** Quota part: `<pct>%` colored by the thresholds, then the dim countdown to the reset. */
export function quotaSegments(limit: PanelLimit, now: number, options: Display, width = 0): Seg[] {
  const percent = Math.floor(limit.percent)
  const tone: PanelTone = percent < options.quotaWarnPct ? 'success' : percent < options.quotaAlertPct ? 'warning' : 'error'
  const segments: Seg[] = [{ text: percentText(limit.percent).padStart(width), tone }]
  if (limit.resetsAt !== undefined) segments.push({ text: ` reset ${duration(limit.resetsAt - now)}`, tone: 'dim' })
  return segments
}

/** Rows `Context`, `5h`, `7d`: the ones known now. */
function usageRows(usage: PanelUsage, now: number, options: Display): { label: string; segments: Seg[] }[] {
  const rows: { label: string; segments: Seg[] }[] = []
  // Percents right-aligned in one column, context included, so what follows them lines up (`7%` under `16%`)
  const percents = [...(usage.tokens === undefined || usage.percent === undefined ? [] : [usage.percent]), ...usage.limits.map(limit => limit.percent)]
  const width = Math.max(0, ...percents.map(value => percentText(value).length))
  const context = contextSegments(usage, options, width)
  if (context.length) rows.push({ label: 'Context', segments: context })
  for (const limit of usage.limits) rows.push({ label: QUOTAS[limit.kind], segments: quotaSegments(limit, now, options, width) })
  return rows
}

/**
 * First row above the prompt: folder, model, context, quotas, joined by a dim bar. Empty when nothing is known
 * (the session has no row until its base is read).
 */
export function inlineRow(info: PanelBase, home: string | undefined, usage: PanelUsage, now: number, options: Display = DISPLAY): Seg[] {
  const cwd = home && info.cwd.startsWith(home) ? `~${info.cwd.slice(home.length)}` : info.cwd
  const parts: Seg[][] = []
  if (options.showFolder && cwd) parts.push([{ text: cwd, tone: 'active', isBold: true }])
  if (options.showModel && info.model) parts.push([{ text: modelText(info) }])
  const context = contextSegments(usage, options)
  if (context.length) parts.push([{ text: 'ctx ' }, ...context])
  for (const limit of usage.limits) parts.push([{ text: `${QUOTAS[limit.kind]} ` }, ...quotaSegments(limit, now, options)])
  return parts.flatMap((part, at) => (at === 0 ? part : [SEP, ...part]))
}

type Ui = ReturnType<EngineInterface['ui']['resolve']>

function textProps(text: PanelText): Record<string, unknown> {
  const tone = text.tone ?? 'default'
  return { color: COLORS[tone], dimColor: tone === 'dim' || undefined, bold: text.isBold || undefined }
}

function drawBlock(ui: Ui, owner: string, block: PanelBlock, isInline: boolean, width: number, column: number): RenderElement {
  const { Box, Text, Link, Button } = ui
  const hoverLine = (line: PanelHoverLine) => (typeof line === 'string' ? <Text wrap="truncate-end">{line}</Text> : <Link href={line.href} label={line.text} />)
  switch (block.type) {
    case 'heading':
      return <Text bold wrap="truncate-end">{block.text}</Text>
    case 'meta':
      return <Text dimColor wrap={isInline ? 'truncate-end' : 'wrap'}>{block.items.join(' · ')}</Text>
    case 'text':
      return <Text {...textProps(block)}>{block.text}</Text>
    case 'links': {
      if (isInline) {
        return (
          <Box flexDirection="row" columnGap={2} flexWrap="wrap">
            {block.links.map(link => <Link href={link.href} label={`${link.label} ↗`} />)}
          </Box>
        )
      }
      const labelWidth = Math.max(0, ...block.links.map(link => link.label.length)) + 2
      return (
        <Box flexDirection="column">
          {block.links.map(link => (
            <Box flexDirection="row">
              <Box width={labelWidth} flexShrink={0}>
                <Text dimColor>{link.label}</Text>
              </Box>
              <Link href={link.href} label={`↗ ${link.text}`} />
            </Box>
          ))}
        </Box>
      )
    }
    case 'pills': {
      const pills = block.pills.map(pill => (
        <Text bold color="inverseText" backgroundColor={COLORS[pill.tone ?? 'default'] ?? 'claude'}>{` ${pill.text} `}</Text>
      ))
      const empty = block.empty ? <Text {...textProps(block.empty)}>{block.empty.text}</Text> : <Text> </Text>
      return (
        <Box flexDirection="row" justifyContent={isInline ? 'flex-start' : 'space-between'} columnGap={2}>
          <Box flexDirection="row" columnGap={1} flexWrap="wrap">{pills.length ? pills : empty}</Box>
          {block.right && <Text dimColor>{block.right}</Text>}
        </Box>
      )
    }
    case 'progress':
      return <Box flexDirection="row">{bar(ui, block.segments, block.total, width)}</Box>
    case 'items':
      if (isInline) {
        return (
          <Box flexDirection="row" columnGap={2} flexWrap="wrap">
            {block.items.map(item => <Text {...textProps(item)}>{itemText(item)}</Text>)}
          </Box>
        )
      }
      return block.leaders ? leaderItems(ui, block.items, width, block.barScale === 'amount') : (
        <Box flexDirection="column">
          {block.items.map(item => (
            <Box flexDirection="row" justifyContent="space-between">
              <Box flexDirection="row" columnGap={2}>
                <Text {...textProps(item)}>{itemText(item)}</Text>
                {(item.notes ?? []).map(note => <Text {...textProps({ tone: 'dim', ...note })}>{note.text}</Text>)}
              </Box>
              {item.value && <Text dimColor>{item.value}</Text>}
            </Box>
          ))}
        </Box>
      )
    case 'legend':
      return (
        <Box flexDirection="row" justifyContent="space-between" columnGap={2}>
          <Text bold>{block.text ?? ''}</Text>
          <Box flexDirection="row" columnGap={2}>
            {block.keys.map(key => (
              <Box flexDirection="row">
                <Text color={COLORS[key.tone ?? 'default']}>■ </Text>
                <Text dimColor>{key.text}</Text>
              </Box>
            ))}
          </Box>
        </Box>
      )
    case 'rows':
      return (
        <Box flexDirection="column">
          {block.rows.map(row => {
            const value = { text: row.value, tone: row.valueTone ?? row.tone, isBold: row.isBold }
            const shown = [
              row.href ? <Link href={row.href} label={row.value} /> : <Text {...textProps(value)} wrap="truncate-start">{row.value}</Text>,
              ...(row.notes ?? []).map(note => <Text {...textProps(note)}>{note.text}</Text>),
            ]
            return (
              <Box flexDirection="row">
                <Box width={column} flexShrink={0}>
                  <Text {...textProps(row)} wrap="truncate-end">{row.text}</Text>
                </Box>
                <Box flexDirection="row" columnGap={1} width={Math.max(1, width - column)} overflow="hidden">{shown}</Box>
              </Box>
            )
          })}
        </Box>
      )
    case 'state': {
      const line = (
        <Box flexDirection="row" columnGap={2}>
          <Box flexShrink={0}><Text {...textProps(block)}>{`${block.icon} ${block.text}`}</Text></Box>
          {block.value && (block.href ? <Link href={block.href} label={block.value} /> : <Text dimColor wrap="truncate-end">{block.value}</Text>)}
        </Box>
      )
      if (isInline || !block.hover?.length) return line
      // The card floats above the line (over what is drawn before it, never under the buttons) and moves nothing.
      return (
        <Box key={`${owner}/state`} flexDirection="column">
          {line}
          <Box position="absolute" bottom={1} left={2} display="none" hover={{ display: 'flex' }} flexDirection="column" borderStyle="round" borderColor="inactive" backgroundColor="userMessageBackground" paddingX={1}>
            {block.hover.map(hoverLine)}
          </Box>
        </Box>
      )
    }
    case 'actions': {
      // A card is placed against the whole row (left edge, just above it), not its button: a button on the right
      // would push it out of the pane. The button and its card share a hover scope.
      const scope = (action: PanelAction) => `${owner}/${action.id}`.slice(0, 64)
      const cards = block.actions.filter(action => !action.href && action.hover?.length)
      return (
        <Box flexDirection="column">
          <Box flexDirection="row" columnGap={1} flexWrap="wrap">
            {block.actions.map(action => {
              if (action.href) return <Link href={action.href} label={action.label} />
              const color = COLORS[action.tone ?? 'default']
              // Nothing to run here: the owner of the section answers `ui.press`, so what it opens counts as asked by the person
              const button = (
                <Button key={`${owner}/${action.id}`} onPress={() => undefined}>
                  {action.isOn
                    ? <Text bold color="inverseText" backgroundColor={color ?? 'claude'}>{action.label}</Text>
                    : <Text color={color}>{action.label}</Text>}
                </Button>
              )
              return action.hover?.length ? <Box hover={{ scope: scope(action) }}>{button}</Box> : button
            })}
          </Box>
          {cards.map(action => (
            <Box position="absolute" top={-(action.hover!.length + 2)} left={0} display="none" hover={{ scope: scope(action), display: 'flex' }} flexDirection="column" borderStyle="round" borderColor="inactive" backgroundColor="userMessageBackground" paddingX={1}>
              {action.hover!.map(hoverLine)}
            </Box>
          ))}
        </Box>
      )
    }
    case 'callout': {
      const color = COLORS[block.tone ?? 'accent'] ?? 'claude'
      if (isInline) return <Text wrap="truncate-end">{`${block.title}: ${block.text}`}</Text>
      return (
        <Box flexDirection="column" borderStyle="round" borderColor={color} paddingX={1}>
          <Text bold color={color}>{`▸ ${block.title}`}</Text>
          <Text>{block.text}</Text>
        </Box>
      )
    }
  }
}

function itemText(item: PanelItem): string {
  return item.icon ? `${item.icon} ${item.text}` : item.text
}

// Terminal cells of a text: one per character (the icons used are one cell wide).
function cells(text: string): number {
  return [...text].length
}

/**
 * Rows `text  notes  ━━━━━━━━━━ ········ value`. With bars, they all start on one column (after the widest text)
 * and have one width (`isScaled`: their length follows their total, the largest one full): their tones split the
 * item (orchestrator / agents), its amount is the value. The dots fill the rest of the row, from that column too.
 * Notes that do not fit on their row (bar, value and one dot kept) go on the next line, under the text, wrapped.
 */
function leaderItems(ui: Ui, items: PanelItem[], width: number, isScaled = false): RenderElement {
  const { Box, Text } = ui
  const GAP = 2 // between the text and each note, and before the bar column
  const MIN_BAR = 4 // bar cells kept when deciding whether the notes fit on the row
  const label = (item: PanelItem) => cells(itemText(item))
  const notesCells = (item: PanelItem) => (item.notes ?? []).reduce((sum, note) => sum + GAP + cells(note.text), 0)
  const valueCells = (item: PanelItem) => (item.value ? cells(item.value) + 1 : 0)
  const sum = (item: PanelItem) => (item.bar ?? []).reduce((total, seg) => total + seg.value, 0)
  const hasBars = items.some(item => sum(item) > 0)
  const maxValue = Math.max(0, ...items.map(valueCells))
  const reserved = (hasBars ? GAP + MIN_BAR + 1 : 1) + maxValue + 1
  const isInlineNotes = (item: PanelItem) => label(item) + notesCells(item) + reserved <= width
  const left = (item: PanelItem) => Math.min(width, label(item) + (isInlineNotes(item) ? notesCells(item) : 0))
  const column = hasBars ? Math.min(width, Math.max(...items.map(left)) + GAP) : 0
  // At most BAR_CELLS, half of the room left at most: the dots stay visible.
  const barCells = hasBars ? Math.max(0, Math.min(BAR_CELLS, Math.floor((width - column - maxValue) / 2))) : 0
  const largest = Math.max(0, ...items.map(sum))
  const noteText = (note: PanelText) => <Text {...textProps({ tone: 'dim', ...note })}>{note.text}</Text>
  return (
    <Box flexDirection="column">
      {items.map(item => {
        const isInline = isInlineNotes(item)
        const pad = hasBars ? Math.max(1, column - left(item)) : 1
        const cellsOf = isScaled ? Math.max(1, Math.round((sum(item) / largest) * barCells)) : barCells
        const shown = barCells > 0 && sum(item) > 0
        const dots = Math.max(0, width - left(item) - pad - (shown ? cellsOf + 1 : 0) - valueCells(item))
        const below = isInline ? [] : (item.notes ?? [])
        return (
          <Box flexDirection="column">
            <Box flexDirection="row" width={width} overflow="hidden">
              <Box flexShrink={0} width={Math.min(width, label(item))}>
                <Text {...textProps(item)} wrap="truncate-end">{itemText(item)}</Text>
              </Box>
              {isInline && (item.notes ?? []).map(note => <Text {...textProps({ tone: 'dim', ...note })}>{`${' '.repeat(GAP)}${note.text}`}</Text>)}
              <Text>{' '.repeat(pad)}</Text>
              {shown && bar(ui, item.bar!, sum(item), cellsOf)}
              {shown && <Text> </Text>}
              <Text color="inactive">{'·'.repeat(dots)}</Text>
              {item.value && <Text dimColor>{` ${item.value}`}</Text>}
            </Box>
            {below.length > 0 && (
              <Box flexDirection="row" flexWrap="wrap" columnGap={GAP} paddingLeft={item.icon ? 2 : 0} width={width}>
                {below.map(noteText)}
              </Box>
            )}
          </Box>
        )
      })}
    </Box>
  )
}

/** Segments in order over `width` cells, the rest of `total` drawn with `rest` (dim). */
function bar(ui: Ui, segments: PanelSegment[], total: number, width: number, rest = '─'): RenderElement[] {
  const { Text } = ui
  // Rounded on the running sum: segments that fill `total` fill `width` exactly.
  let reached = 0
  let used = 0
  const parts = segments.map(segment => {
    reached += segment.value
    const end = total > 0 ? Math.min(width, Math.round((reached / total) * width)) : 0
    const cells = Math.max(0, end - used)
    used += cells
    return <Text color={COLORS[segment.tone] ?? 'inactive'}>{'━'.repeat(cells)}</Text>
  })
  return [...parts, <Text color="inactive">{rest.repeat(Math.max(0, width - used))}</Text>]
}
