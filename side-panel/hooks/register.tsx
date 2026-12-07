import { atom, read, update } from 'claude-code'
import type { EngineInterface, PluginOptions, Register, RenderElement } from 'claude-code'

import type { PanelBase, PanelBlock, PanelInlineZone, PanelItem, PanelSection, PanelSegment, PanelText, PanelTone, PanelZone } from '../types'

const PANE = 'side-panel'
const SECTIONS = { plugin: 'side-panel', key: 'sections' } as const
// Change the tag when PanelSection changes: it declines what an earlier version stored.
const SHAPE = 'sections-2'
const sections = atom(SECTIONS, [] as PanelSection[], { shape: SHAPE })
const base = atom({ plugin: 'side-panel', key: 'base' } as const, { cwd: '', branch: '', model: '' } as PanelBase)
// Published by session-labels (its module), read without a dependency: absent, the base section has no labels.
const CONTEXT = { plugin: 'session-labels', key: 'now' } as const
type Context = { title?: string; labels?: Record<string, string> }

// Inline (main screen, above the prompt): compact rows; docked (fullscreen layout): a column beside the chat.
// Dock: about a third of a wide terminal (the engine caps it at 45%), drawn on the chat's own background.
const OPEN = { id: PANE, title: 'Session', rows: 6, columns: 64, backgroundColor: 'transparent' } as const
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
const ZONES: readonly PanelZone[] = ['session', 'head', 'links', 'status', 'cost', 'next', 'details']
// Drawn docked only.
const DOCK_ONLY = new Set<PanelBlock['type']>(['legend'])
// Width of the bars of an items block (orchestrator / agents split).
const BAR_CELLS = 10
// Hidden while a contribution fills the zone `head` (the task is shown there).
const TASK_LABELS = new Set(['task', 'file'])

/**
 * Display options (userConfig of plugin.json, defaults filled in by the engine): folder, branch, model, and the labels
 * hidden (option `showLabel<Key>` off; a label without an option is shown).
 */
export type Display = { showFolder: boolean; showBranch: boolean; showModel: boolean; hiddenLabels: Set<string> }
// Hidden by default: of no use to read, or already shown elsewhere (phase / pass: on the phases of task-status).
const DISPLAY: Display = { showFolder: true, showBranch: true, showModel: true, hiddenLabels: new Set(['subject', 'phase', 'pass']) }
const LABEL_OPTION = /^showLabel([A-Z].*)$/

// Module state: starts over on a reload.
let display: Display = DISPLAY
let isClosedByPerson = false // closed by hand: reopened only by /panel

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
    if (last && last[0]!.zone === one.zone) last.push(one)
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
  const value = { cwd, branch, model }
  const held = await read($, base)
  if (JSON.stringify(held) !== JSON.stringify(value)) await update($, base, () => value)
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
  return { showFolder: flag('showFolder'), showBranch: flag('showBranch'), showModel: flag('showModel'), hiddenLabels }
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
    void open($)
    return started
  })

  on('turn.complete', async ($, e, next) => {
    const done = await next(e)
    void readBase($)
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
    const hasHead = pushed.some(one => one.zone === 'head' && one.blocks.length > 0)
    const all = sortSections([baseSection(await read($, base), context, home, hasHead, display), ...pushed])
    const draw = (block: PanelBlock) => drawBlock(ui, block, isInline, width)

    if (isInline) {
      const blocksOf = (zone: PanelInlineZone) =>
        all.filter(one => one.inline?.zone === zone).flatMap(one => one.inline!.blocks.filter(block => !DOCK_ONLY.has(block.type)))
      const [top, line, bottom] = [blocksOf('top'), blocksOf('line'), blocksOf('bottom')]
      return (
        <Box flexDirection="column">
          {top.map(draw)}
          {line.length > 0 && <Box flexDirection="row" columnGap={2} flexWrap="wrap">{line.map(draw)}</Box>}
          {bottom.map(draw)}
        </Box>
      )
    }
    // One gap between zones; the sections of a zone follow each other (title then meta, links of several plugins).
    return (
      <Box flexDirection="column" gap={1}>
        {byZone(all.filter(one => one.blocks.length)).map(zone => (
          <Box flexDirection="column">
            {zone.map(one => (
              <Box flexDirection="column">
                {one.title && <Text bold dimColor>{one.title}</Text>}
                <Box flexDirection="column" gap={1}>{one.blocks.map(draw)}</Box>
              </Box>
            ))}
          </Box>
        ))}
      </Box>
    )
  })
}

/**
 * Zone `session`: session title, folder, branch, model, labels valid now (without task / file when `hasHead`: a
 * contribution shows the task); nothing for what is unknown or hidden by the options.
 */
export function baseSection(info: PanelBase, context: Context, home?: string, hasHead = false, options: Display = DISPLAY): PanelSection {
  const cwd = home && info.cwd.startsWith(home) ? `~${info.cwd.slice(home.length)}` : info.cwd
  const short = (value: string) => (home && value.startsWith(`${home}/`) ? `~${value.slice(home.length)}` : value)
  const isShown = (key: string) => !options.hiddenLabels.has(key) && !(hasHead && TASK_LABELS.has(key))
  const labels = Object.entries(context.labels ?? {}).filter(([key]) => isShown(key)).sort()
  const meta = [options.showFolder && cwd, options.showBranch && info.branch, options.showModel && info.model].filter((one): one is string => Boolean(one))
  const blocks: PanelBlock[] = []
  if (context.title) blocks.push({ type: 'heading', text: context.title })
  if (meta.length) blocks.push({ type: 'meta', items: meta })
  if (labels.length) blocks.push({ type: 'rows', rows: labels.map(([key, value]) => ({ text: key, tone: 'dim', value: short(value) })) })
  // Nothing inline: a session without a task shows nothing above the prompt.
  return { id: 'session', zone: 'session', order: 0, blocks }
}

type Ui = ReturnType<EngineInterface['ui']['resolve']>

function textProps(text: PanelText): Record<string, unknown> {
  const tone = text.tone ?? 'default'
  return { color: COLORS[tone], dimColor: tone === 'dim' || undefined, bold: text.isBold || undefined }
}

function drawBlock(ui: Ui, block: PanelBlock, isInline: boolean, width: number): RenderElement {
  const { Box, Text, Link } = ui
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
          {block.rows.map(row => (
            <Box flexDirection="row" justifyContent="space-between" columnGap={2}>
              <Text {...textProps(row)}>{row.text}</Text>
              <Text {...textProps({ ...row, text: row.value })} wrap="truncate-start">{row.value}</Text>
            </Box>
          ))}
        </Box>
      )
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
 */
function leaderItems(ui: Ui, items: PanelItem[], width: number, isScaled = false): RenderElement {
  const { Box, Text } = ui
  const GAP = 2 // between the text and each note, and before the bar column
  const left = (item: PanelItem) => cells(itemText(item)) + (item.notes ?? []).reduce((sum, note) => sum + GAP + cells(note.text), 0)
  const valueCells = (item: PanelItem) => (item.value ? cells(item.value) + 1 : 0)
  const sum = (item: PanelItem) => (item.bar ?? []).reduce((total, seg) => total + seg.value, 0)
  const hasBars = items.some(item => sum(item) > 0)
  const column = hasBars ? Math.max(...items.map(left)) + GAP : 0
  // At most BAR_CELLS, half of the room left at most: the dots stay visible.
  const barCells = hasBars ? Math.min(BAR_CELLS, Math.floor((width - column - Math.max(...items.map(valueCells))) / 2)) : 0
  const largest = Math.max(0, ...items.map(sum))
  return (
    <Box flexDirection="column">
      {items.map(item => {
        const pad = hasBars ? Math.max(1, column - left(item)) : 1
        const cellsOf = isScaled ? Math.max(1, Math.round((sum(item) / largest) * barCells)) : barCells
        const shown = barCells > 0 && sum(item) > 0
        const dots = Math.max(0, width - left(item) - pad - (shown ? cellsOf + 1 : 0) - valueCells(item))
        return (
          <Box flexDirection="row">
            <Text {...textProps(item)}>{itemText(item)}</Text>
            {(item.notes ?? []).map(note => <Text {...textProps({ tone: 'dim', ...note })}>{`${' '.repeat(GAP)}${note.text}`}</Text>)}
            <Text>{' '.repeat(pad)}</Text>
            {shown && bar(ui, item.bar!, sum(item), cellsOf)}
            {shown && <Text> </Text>}
            <Text color="inactive">{'·'.repeat(dots)}</Text>
            {item.value && <Text dimColor>{` ${item.value}`}</Text>}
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
