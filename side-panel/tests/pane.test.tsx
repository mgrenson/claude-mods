import { expect, test } from 'claude-code/testing'
import type { TestBody } from 'claude-code/testing'

import { baseSection, byZone, isJoined, isRuled, modelText, contextSegments, duration, edit, fromOptions, inlineRow, labelColumn, labelText, quotaSegments, sortSections, toUsage, upsert, usageSection, withoutRepeatedRows } from '../hooks/register'
import type { PanelSection, PanelUsage } from '../types'

const PANE = {
  plugin: 'side-panel',
  component: 'Pane',
  requestId: 'side-panel',
  props: {
    title: 'Session',
    isFocused: false,
    bodyColumns: 60,
    placement: 'dock',
    scroll: { offset: 0, bodyRows: 40 },
    view: {},
  },
} as const

const CONTEXT = {
  title: 'outils : composants usage',
  labels: {
    project: 'shared/composants',
    task: 'shared/composants-usage',
    subject: 'composants usage',
    file: '/home/odoo/dev/shared/plan.md',
    phase: 'implementation',
    pass: '2',
  },
}

declare function setTimeout(fn: () => void, ms: number): unknown

// Background work (base read, pane opening): wait until it is done.
async function settled() {
  for (let i = 0; i < 20; i++) await new Promise<void>(resolve => setTimeout(resolve, 10))
}

// Nothing beneath: $.state is a map here, session-labels's value included.
// `sections`: what $.panel stored (the test's $ has no noun a plugin adds: section() / remove() are tested on edit()).
const ticks: number[] = []
const NOW = Date.parse('2026-12-07T10:00:00Z')
// Subscription: 5h at 16% (resets in 3h10), 7d at 17% (resets in 5d5h); context 123k of 1000k.
const USAGE = {
  startedAt: NOW,
  context: { tokens: 123_456, window: 1_000_000, percent: 12 },
  rateLimits: [
    { kind: 'seven_day', percentUsed: 17.4, resetsAt: new Date(NOW + (5 * 24 + 5) * 3600_000).toISOString() },
    { kind: 'five_hour', percentUsed: 16, resetsAt: new Date(NOW + (3 * 60 + 10) * 60_000).toISOString() },
  ],
}

function engine(on: Parameters<TestBody>[1], context: unknown = CONTEXT, opened: string[] = [], sections?: PanelSection[], branch = 'main\n', usage: unknown = USAGE) {
  const state = new Map<string, unknown>([['session-labels/now', context]])
  if (sections) state.set('side-panel/sections', { shape: 'sections-2', value: sections })
  on('state.get', (_$, e) => ({ value: { value: state.get(`${e.plugin}/${e.key}`), version: 1 } as never }))
  on('state.set', (_$, e) => (state.set(`${e.plugin}/${e.key}`, e.value), { value: { isSet: true, version: 1 } as const }))
  on('command.register', () => ({ value: { command: 'panel' } }))
  on('ui.open', (_$, e) => (opened.push(e.id), { value: { isPlaced: true } }))
  on('env.get', () => ({ value: '/home/odoo' }))
  on('session.cwd', () => ({ value: '/home/odoo/dev/shared' }))
  on('session.surfaces', () => ({ value: ['terminal'] as const }))
  on('session.model', () => ({ value: 'claude-opus-5-5' }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  // A summary breakdown names the model, as /model shows it.
  on('session.usage', (_$, e) =>
    ({ value: (e.breakdown ? { ...(usage as object), context: { ...(usage as { context: object }).context, breakdown: { model: 'claude-opus-5-5', modelLabel: 'Opus 5.5' } } } : usage) as never }))
  on('clock.now', () => ({ value: NOW }))
  on('clock.every', (_$, e) => (ticks.push((e as { ms: number }).ms), { value: {} as never }))
  on('process.run', () => ({ value: { exitCode: branch ? 0 : 128, stdout: branch, stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }))
  return state
}

// What task-status pushes: one contribution per zone.
const HEAD: PanelSection = { id: 'task-head', zone: 'head', order: 0, blocks: [{ type: 'heading', text: '[6154011] Change recurring tasks' }] }
const STATUS: PanelSection = {
  id: 'task-status',
  zone: 'status',
  order: 0,
  blocks: [
    { type: 'pills', pills: [{ text: 'KO: Review', tone: 'error' }], right: '6/9' },
    { type: 'progress', segments: [{ value: 6, tone: 'success' }, { value: 1, tone: 'active' }], total: 9 },
    { type: 'legend', text: '22.84 $', keys: [{ text: 'orchestrator', tone: 'accent' }, { text: 'agents', tone: 'lavender' }] },
    {
      type: 'items',
      leaders: true,
      items: [
        { icon: '✓', text: 'Analysis', tone: 'success', value: '1.20 €', bar: [{ value: 3, tone: 'accent' }, { value: 1, tone: 'lavender' }] },
        { icon: '✗', text: 'Review', tone: 'error', isBold: true, notes: [{ text: '×2', tone: 'warning' }, { text: 'Your turn', tone: 'warning' }] },
        { icon: '○', text: 'Tests', tone: 'inactive' },
      ],
    },
    { type: 'rows', rows: [{ text: 'Total', isBold: true, value: '≈ 5.20 €' }] },
  ],
  inline: {
    zone: 'top',
    blocks: [
      { type: 'items', leaders: true, items: [{ icon: '✗', text: 'Review', tone: 'error', value: '1 €' }] },
      { type: 'legend', text: 'hidden inline', keys: [] },
    ],
  },
}
const PILLS: PanelSection = { id: 'task-pills', zone: 'status', order: 1, blocks: [], inline: { zone: 'line', blocks: [{ type: 'pills', pills: [{ text: 'KO', tone: 'error' }], right: '6/9' }] } }
const NEXT: PanelSection = {
  id: 'task-next',
  zone: 'next',
  order: 0,
  blocks: [{ type: 'callout', title: 'Next action', text: 'Fix the review comments' }],
  inline: { zone: 'bottom', blocks: [{ type: 'callout', title: 'Next', text: 'Fix the review comments' }] },
}
const COST: PanelSection = { id: 'usage', zone: 'cost', order: 0, blocks: [{ type: 'text', text: 'usage' }], inline: { zone: 'line', blocks: [{ type: 'text', text: '≈ 5.20 €' }] } }
const TASK = [NEXT, STATUS, HEAD, PILLS]

test('the pane opens in every session with the base section', async ($, on) => {
  const opened: string[] = []
  engine(on, CONTEXT, opened)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await settled()
  expect(opened).toEqual(['side-panel'])

  for (const surface of ['terminal', 'desktop'] as const) {
    const ui = await $.ui.mount({ ...PANE, surface })
    // No session title: the terminal and the row above the prompt show it
    expect(await ui.find({ type: 'Text', text: /^outils : composants usage$/ })).toBeFalsy()
    expect((await ui.find({ type: 'Text', text: /^~\/dev\/shared$/ }))?.text).toBe('~/dev/shared')
    expect((await ui.find({ type: 'Text', text: /^Branch$/ }))?.text).toBe('Branch')
    expect((await ui.find({ type: 'Text', text: /^main$/ }))?.text).toBe('main')
    expect((await ui.find({ type: 'Text', text: /^Opus/ }))?.text).toBe('Opus 5.5')
    expect((await ui.find({ type: 'Text', text: /plan.md/ }))?.text).toBe('~/dev/shared/plan.md')
    expect((await ui.find({ type: 'Text', text: /^Task$/ }))?.text).toBe('Task')
    // No phases in the pane: the labels phase and pass are shown
    expect((await ui.find({ type: 'Text', text: /^Phase$/ }))?.text).toBe('Phase')
    expect(await ui.find({ type: 'Text', text: /^Subject$/ })).toBeUndefined()
    await ui.unmount()
  }
})

test('without session-labels nor git, the base section keeps what is known', async ($, on) => {
  engine(on, undefined, [], undefined, '')
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await settled()
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /^~\/dev\/shared$/ }))?.text).toBe('~/dev/shared')
  expect(await ui.find({ type: 'Text', text: /^Branch$/ })).toBeUndefined()
  expect((await ui.find({ type: 'Text', text: /^Opus/ }))?.text).toBe('Opus 5.5')
  await ui.unmount()
})

test('sections are added, replaced and removed', async () => {
  let stored: unknown
  const get = async () => ({ value: stored })
  const set = async (value: unknown) => (stored = value)
  await edit(get, set, list => upsert(list, HEAD))
  await Promise.all([
    edit(get, set, list => upsert(list, { id: 'usage', zone: 'cost', order: 0, blocks: [{ type: 'text', text: 'usage one' }] })),
    edit(get, set, list => upsert(list, { id: 'odoo', zone: 'head', order: 5, blocks: [] })),
  ])
  await edit(get, set, list => upsert(list, { id: 'usage', zone: 'cost', order: 0, blocks: [{ type: 'text', text: 'usage two' }] }))
  const ids = () => (stored as { value: PanelSection[] }).value.map(one => one.id)
  expect(ids()).toEqual(['task-head', 'odoo', 'usage'])
  expect(JSON.stringify(stored)).toContain('usage two')
  await edit(get, set, list => list.filter(one => one.id !== 'odoo'))
  expect(ids()).toEqual(['task-head', 'usage'])
  stored = { shape: 'sections-1', value: [HEAD] } // an earlier version: declined
  await edit(get, set, list => upsert(list, COST))
  expect(ids()).toEqual(['usage'])
})

test('sections are sorted by zone, then by order; unknown zones last', async () => {
  const odoo: PanelSection = { id: 'odoo', zone: 'head', order: 5, blocks: [] }
  const extra: PanelSection = { id: 'extra', zone: 'somewhere', order: 0, blocks: [] }
  const ids = sortSections([extra, ...TASK, COST, odoo]).map(one => one.id)
  expect(ids).toEqual(['task-head', 'odoo', 'task-status', 'task-pills', 'usage', 'task-next', 'extra'])
})

test('docked, the zones are drawn in order with their blocks', async ($, on) => {
  const extra: PanelSection = { id: 'extra', zone: 'somewhere', order: 0, title: 'Extra', blocks: [{ type: 'text', text: 'extra one' }] }
  engine(on, CONTEXT, [], [extra, COST, ...TASK])
  for (const surface of ['terminal', 'desktop'] as const) {
    const ui = await $.ui.mount({ ...PANE, surface })
    const texts = (await ui.findAll({ type: 'Text', text: /^(outils : composants usage|\[6154011\].*|usage|▸ Next action|Extra)$/ })).map(one => one.text)
    expect(texts).toEqual(['[6154011] Change recurring tasks', 'usage', '▸ Next action', 'Extra'])
    expect((await ui.find({ type: 'Text', text: /KO: Review/ }))?.text).toBe(' KO: Review ')
    expect((await ui.find({ type: 'Text', text: /^6\/9$/ }))?.text).toBe('6/9')
    expect((await ui.find({ type: 'Text', text: /Review$/ }))?.text).toBe('✗ Review')
    expect((await ui.find({ type: 'Text', text: /Your turn/ }))?.text).toBe('  Your turn')
    expect((await ui.find({ type: 'Text', text: /5.20/ }))?.text).toBe('≈ 5.20 €')
    // The task is in the zone head, its phases in the zone status: labels task / file / phase / pass not repeated.
    for (const hidden of [/^Task$/, /plan.md/, /^Phase$/, /^Pass$/]) expect(await ui.find({ type: 'Text', text: hidden })).toBeUndefined()
    expect((await ui.find({ type: 'Text', text: /^Project$/ }))?.text).toBe('Project')
    expect((await ui.find({ type: 'Text', text: /^22.84/ }))?.text).toBe('22.84 $')
    expect((await ui.find({ type: 'Text', text: /^agents$/ }))?.text).toBe('agents')
    // Zones session, head, status, cost, next, somewhere (usage empty: no base read): a rule across the width between
    // status and cost; an empty row between session and head (rows of the task), before status (opens on its bar),
    // and around next (a frame)
    expect((await ui.findAll({ type: 'Text', text: /^─{60}$/ })).length).toBe(1)
    await ui.unmount()
  }
})

test('leaders fill each row up to the value; bars share one column and one width', async ($, on) => {
  engine(on, CONTEXT, [], [STATUS])
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  // 60 columns; widest text '✗ Review' (8) '  ×2' (4) '  Your turn' (11) = 23 -> column 25; bars 10 cells
  // '✓ Analysis' (10) + 15 spaces, bar 10 + ' ', dots, ' 1.20 €' (7) -> 60 - 25 - 11 - 7 = 17; no bar -> 60 - 25 = 35
  const dots = (await ui.findAll({ type: 'Text', text: /^·+$/ })).map(one => one.text.length)
  expect(dots).toEqual([17, 35, 35])
  const pads = (await ui.findAll({ type: 'Text', text: /^ {2,}$/ })).map(one => one.text.length)
  expect(pads).toEqual([15, 2, 18])
  const bars = (await ui.findAll({ type: 'Text', text: /^━+$/ })).map(one => one.text.length)
  expect(bars.slice(2, 4)).toEqual([8, 2]) // 3 / 1 of 10 cells, after the progress bar (40, 7)
  expect((await ui.find({ type: 'Text', text: /1.20/ }))?.text).toBe(' 1.20 €')
  await ui.unmount()
})

test('leaders: a note too long for its row goes below the text, the column ignores it', async ($, on) => {
  const wait = 'Waiting réponse BA : analytique des factures créées depuis un projet API (bug 1)'
  engine(on, CONTEXT, [], [{
    id: 'task-status',
    zone: 'status',
    order: 0,
    blocks: [{
      type: 'items',
      leaders: true,
      items: [
        { icon: '✓', text: 'Brainstorming', value: '2 $', bar: [{ value: 1, tone: 'accent' }] },
        { icon: '◆', text: 'Implementation', value: '36.28 $', notes: [{ text: wait, tone: 'warning' }], bar: [{ value: 4, tone: 'accent' }] },
        { icon: '○', text: 'Local validation' },
      ],
    }],
  }])
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  // Labels whole; column = '○ Local validation' (18) + 2 = 20; bars 10; values 8 -> dots 60 - 20 - 11 - 4 = 25, 60 - 20 - 11 - 8 = 21, 60 - 20 = 40
  for (const text of ['✓ Brainstorming', '◆ Implementation', '○ Local validation']) expect(await ui.find({ type: 'Text', text })).toBeTruthy()
  expect((await ui.findAll({ type: 'Text', text: /^·+$/ })).map(one => one.text.length)).toEqual([25, 21, 40])
  expect((await ui.find({ type: 'Text', text: wait }))?.text).toBe(wait)
  await ui.unmount()
})

// Two items with bars (4 / 1), docked: lengths of the bars and of the dots.
function scaled(barScale?: 'amount'): PanelSection {
  return {
    id: 'task-status',
    zone: 'status',
    order: 0,
    blocks: [{
      type: 'items',
      leaders: true,
      barScale,
      items: [
        { text: 'Analysis', value: '4 €', bar: [{ value: 3, tone: 'accent' }, { value: 1, tone: 'lavender' }] },
        { text: 'Tests', value: '1 €', bar: [{ value: 1, tone: 'accent' }] },
      ],
    }],
  }
}

async function lengths($: Parameters<TestBody>[0]) {
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const bars = (await ui.findAll({ type: 'Text', text: /^━+$/ })).map(one => one.text.length)
  const dots = (await ui.findAll({ type: 'Text', text: /^·+$/ })).map(one => one.text.length)
  await ui.unmount()
  return { bars, dots }
}

test('bars have one width by default', async ($, on) => {
  engine(on, CONTEXT, [], [scaled()])
  // 60 columns, column 10, values 4 cells: bars of 10 -> dots 60 - 10 - 11 - 4 = 35
  expect(await lengths($)).toEqual({ bars: [8, 2, 10], dots: [35, 35] })
})

test('barScale amount: the bars follow their totals, the dots fill the rest', async ($, on) => {
  engine(on, CONTEXT, [], [scaled('amount')])
  // Tests: 1 of 4 -> 3 cells (rounded), 7 more dots
  expect(await lengths($)).toEqual({ bars: [8, 2, 3], dots: [35, 42] })
})

test('inline, the usage row comes first, then the blocks of their inline zone', async ($, on) => {
  engine(on, CONTEXT, [], [COST, ...TASK])
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await settled()
  const ui = await $.ui.mount({ ...PANE, props: { ...PANE.props, placement: 'inline' }, surface: 'terminal' })
  const texts = (await ui.findAll({ type: 'Text', text: /./ })).map(one => one.text)
  expect(ticks).toContain(60_000) // the countdowns move every minute
  expect(texts.join('')).toContain('~/dev/shared | Opus 5.5 | ctx 12% 123k/1000k ! consider /compact | 5h 16% reset 3h10 | 7d 17% reset 5d5h')
  expect(texts.slice(texts.indexOf('7d ') + 3)).toEqual(['✗ Review', ' KO ', '6/9', '≈ 5.20 €', 'Next: Fix the review comments'])
  await ui.unmount()
})

test('inline, a session without a task shows nothing', async ($, on) => {
  engine(on, CONTEXT, [], [])
  const ui = await $.ui.mount({ ...PANE, props: { ...PANE.props, placement: 'inline' }, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /./ })).toBeUndefined()
  await ui.unmount()
})

test('/panel opens the pane', async ($, on) => {
  const opened: string[] = []
  engine(on, CONTEXT, opened)
  const answer = await $.command.run({ command: 'panel', args: '' } as never)
  expect(JSON.stringify(answer)).toContain('Side panel opened')
  expect(opened).toEqual(['side-panel'])
})

test('a rule between zones, not beside a progress bar or a frame; a count row joined to its bar', () => {
  const zone = (...blocks: PanelSection['blocks']): PanelSection[] => [{ id: 'x', zone: 'x', order: 0, blocks }]
  const text = { type: 'text' as const, text: 'a' }
  const pills = { type: 'pills' as const, pills: [], right: '2/4' }
  const progress = { type: 'progress' as const, segments: [], total: 4 }
  const callout = { type: 'callout' as const, title: 'Next', text: 'b' }
  expect(isRuled(zone(text), zone(text))).toBe(true)
  expect(isRuled(zone(text), zone(pills, progress, text))).toBe(false)
  expect(isRuled(zone(text), zone(progress))).toBe(false)
  expect(isRuled(zone(text), zone(pills, text))).toBe(true)
  expect(isRuled(zone(text), zone(callout))).toBe(false)
  expect(isRuled(zone(callout), zone(text))).toBe(false)
  expect(isRuled(zone(text), zone({ type: 'state', icon: '●', text: 'running' }, { type: 'actions', actions: [] }))).toBe(true)
  const at = (name: string): PanelSection[] => [{ id: 'x', zone: name as never, order: 0, blocks: [text] }]
  expect(isRuled(at('session'), at('head'))).toBe(false)
  expect(isRuled(at('session'), at('links'))).toBe(false)
  expect(isRuled(at('session'), at('cost'))).toBe(true)
  expect(isJoined(pills, progress)).toBe(true)
  expect(isJoined(progress, pills)).toBe(false)
  expect(isJoined({ type: 'state', icon: '●', text: 'running' }, { type: 'actions', actions: [] })).toBe(true)
})

test('sections are grouped by zone, in order; links joined to head', () => {
  const a: PanelSection = { id: 'a', zone: 'head', order: 0, blocks: [] }
  const b: PanelSection = { id: 'b', zone: 'head', order: 1, blocks: [] }
  const c: PanelSection = { id: 'c', zone: 'links', order: 0, blocks: [] }
  const d: PanelSection = { id: 'd', zone: 'status', order: 0, blocks: [] }
  expect(byZone([a, b, c, d]).map(group => group.map(one => one.id))).toEqual([['a', 'b', 'c'], ['d']])
})

test('options: folder, branch, model and labels shown or hidden', () => {
  const info = { cwd: '/home/odoo/dev/shared', branch: 'main', model: 'opus' }
  const rows = (section: PanelSection) =>
    (section.blocks.find(one => one.type === 'rows') as { rows: { text: string; value: string }[] } | undefined)?.rows.map(row => `${row.text}=${row.value}`)
  const model = (section: PanelSection) => rows(section)?.find(row => row.startsWith('Model='))
  const plain = baseSection(info, CONTEXT, '/home/odoo')
  expect(rows(plain)).toEqual(['File=~/dev/shared/plan.md', 'Pass=2', 'Phase=implementation', 'Project=shared/composants', 'Task=shared/composants-usage', 'Path=~/dev/shared', 'Branch=main'])
  expect(model(usageSection(info))).toBe('Model=opus')
  const options = fromOptions({ showFolder: false, showModel: false, showLabelSubject: true, showLabelProject: false, showLabelPhase: false, showLabelOther: 'x' })
  const set = baseSection(info, { ...CONTEXT, labels: { ...CONTEXT.labels, client: 'acme' } }, '/home/odoo', {}, options)
  // A label without an option (client) is shown; the subject is in the title: hidden
  expect(rows(set)).toEqual(['Client=acme', 'File=~/dev/shared/plan.md', 'Pass=2', 'Task=shared/composants-usage', 'Branch=main'])
  expect(usageSection(info, options).blocks).toEqual([])
  expect(baseSection(info, {}, '/home/odoo', {}, fromOptions({ showFolder: false, showBranch: false })).blocks).toEqual([])
})

test('the task and its phases shown by other plugins hide their labels', () => {
  const info = { cwd: '/home/odoo', branch: '', model: '' }
  const keys = (shown: { hasHead?: boolean; hasStatus?: boolean }) =>
    (baseSection(info, CONTEXT, '/home/odoo', shown).blocks[0] as { rows: { text: string }[] }).rows.map(row => row.text)
  expect(keys({})).toEqual(['File', 'Pass', 'Phase', 'Project', 'Task', 'Path'])
  expect(keys({ hasHead: true })).toEqual(['Pass', 'Phase', 'Project', 'Path'])
  expect(keys({ hasStatus: true })).toEqual(['Project', 'Path'])
  expect(keys({ hasHead: true, hasStatus: true })).toEqual(['Project', 'Path'])
  expect(labelText('project')).toBe('Project')
  // The subject is hidden when the title holds it
  const subject = fromOptions({ showLabelSubject: true })
  const labels = (title: string) =>
    (baseSection(info, { title, labels: { subject: 'composants usage' } }, '/home/odoo', {}, subject).blocks[0] as { rows: { text: string }[] }).rows.map(row => row.text)
  expect(labels('outils : composants usage')).toEqual(['Path'])
  expect(labels('outils : autre chose')).toEqual(['Subject', 'Path'])
})

test('one label column for the whole pane: the widest label, a third of the width at most', () => {
  const rows = (...labels: string[]) => ({ type: 'rows' as const, rows: labels.map(text => ({ text, value: 'x' })) })
  expect(labelColumn([rows('Model', 'Context'), { type: 'text', text: 'a much longer text' }, rows('Branch')], 60)).toBe(9)
  expect(labelColumn([rows('A label longer than a third of the width')], 30)).toBe(12)
  expect(labelColumn([], 60)).toBe(2)
})

const D = fromOptions(undefined)
const INFO = { cwd: '/home/odoo/dev/shared', branch: 'main', model: 'Opus 5.5' }
const usageOf = (tokens?: number, limits: PanelUsage['limits'] = []): PanelUsage => ({ ...(tokens === undefined ? {} : { tokens }), window: 1_000_000, percent: 12, limits })
const line = (segments: { text: string }[]) => segments.map(one => one.text).join('')

test('usage options: defaults and overrides', () => {
  expect(D).toMatchObject({ showUsage: true, ctxWarnK: 100, ctxAlertK: 200, quotaWarnPct: 50, quotaAlertPct: 75 })
  const set = fromOptions({ showUsage: false, ctxWarnK: 50, ctxAlertK: 'x', quotaWarnPct: 0, quotaAlertPct: 90 })
  expect(set).toMatchObject({ showUsage: false, ctxWarnK: 50, ctxAlertK: 200, quotaWarnPct: 50, quotaAlertPct: 90 })
})

test('the usage of the engine becomes tokens in context, window and quota windows in order', () => {
  expect(toUsage(USAGE as never)).toEqual({
    tokens: 123_456,
    window: 1_000_000,
    percent: 12,
    limits: [
      { kind: 'five_hour', percent: 16, resetsAt: NOW + 190 * 60_000 },
      { kind: 'seven_day', percent: 17.4, resetsAt: NOW + 125 * 3600_000 },
    ],
  })
  expect(toUsage({ startedAt: 0, context: { window: 200_000 }, rateLimits: [] })).toEqual({ window: 200_000, limits: [] })
})

test('inline row: full, without quotas, without context', () => {
  const full = toUsage(USAGE as never)
  expect(line(inlineRow(INFO, '/home/odoo', full, NOW, D))).toBe('~/dev/shared | Opus 5.5 | ctx 12% 123k/1000k ! consider /compact | 5h 16% reset 3h10 | 7d 17% reset 5d5h')
  expect(line(inlineRow(INFO, '/home/odoo', usageOf(10_000), NOW, D))).toBe('~/dev/shared | Opus 5.5 | ctx 12% 10k/1000k')
  expect(line(inlineRow(INFO, '/home/odoo', usageOf(undefined, full.limits), NOW, D))).toBe('~/dev/shared | Opus 5.5 | 5h 16% reset 3h10 | 7d 17% reset 5d5h')
  expect(line(inlineRow(INFO, '/home/odoo', usageOf(), NOW, D))).toBe('~/dev/shared | Opus 5.5')
  const [folder, sep] = inlineRow(INFO, '/home/odoo', full, NOW, D)
  expect(folder).toEqual({ text: '~/dev/shared', tone: 'active', isBold: true })
  expect(sep).toEqual({ text: ' | ', tone: 'dim' })
})

test('context thresholds: colors and hints', () => {
  const at = (tokens: number) => contextSegments(usageOf(tokens), D)
  expect(at(99_999)).toEqual([{ text: '12%', tone: 'success' }, { text: ' 99k/1000k', tone: 'success' }])
  expect(at(100_000)).toEqual([{ text: '12%', tone: 'warning' }, { text: ' 100k/1000k', tone: 'warning' }, { text: ' ! consider /compact', tone: 'warning' }])
  expect(at(200_000)).toEqual([{ text: '12%', tone: 'error' }, { text: ' 200k/1000k', tone: 'error' }, { text: ' !! /clear or /compact', tone: 'error' }])
  expect(at(900_000)[1]!.text).toBe(' 900k/1000k')
  const custom = fromOptions({ ctxWarnK: 10, ctxAlertK: 20 })
  expect(contextSegments(usageOf(15_000), custom)[2]).toEqual({ text: ' ! consider /compact', tone: 'warning' })
  expect(contextSegments({ tokens: 5000, limits: [] }, D)).toEqual([{ text: '5k', tone: 'success' }])
})

test('quota thresholds and durations', () => {
  const tone = (percent: number) => quotaSegments({ kind: 'five_hour', percent }, NOW, D)[0]
  expect(tone(49.9)).toEqual({ text: '49%', tone: 'success' })
  expect(tone(50)).toEqual({ text: '50%', tone: 'warning' })
  expect(tone(74)).toEqual({ text: '74%', tone: 'warning' })
  expect(tone(75)).toEqual({ text: '75%', tone: 'error' })
  expect(quotaSegments({ kind: 'five_hour', percent: 5, resetsAt: NOW + 600_000 }, NOW, D)[1]).toEqual({ text: ' reset 10min', tone: 'dim' })
  expect(duration(5 * 3600_000 + 5 * 60_000)).toBe('5h05')
  expect(duration(24 * 3600_000)).toBe('1d0h')
  expect(duration(3600_000 - 1000)).toBe('59min')
  expect(duration(-5000)).toBe('0min')
})

test('docked, the zone usage gets Model, Context, 5h and 7d rows; showUsage off keeps Model alone', () => {
  const full = toUsage(USAGE as never)
  type Rows = { rows: { text: string; value: string; valueTone?: string; notes?: { text: string; tone: string }[] }[] }
  const rowsOf = (section: PanelSection) => (section.blocks[0] as Rows).rows
  const section = usageSection(INFO, D, full, NOW)
  expect(section).toMatchObject({ zone: 'usage', order: 0 })
  const rows = rowsOf(section)
  expect(rows.map(one => one.text)).toEqual(['Model', 'Context', '5h', '7d'])
  expect(rows[0]).toEqual({ text: 'Model', tone: 'dim', value: 'Opus 5.5', valueTone: 'default' })
  expect(rows[1]).toMatchObject({ value: '12%', valueTone: 'warning', notes: [{ text: '123k/1000k', tone: 'warning' }, { text: '! consider /compact', tone: 'warning' }] })
  expect(rows[2]).toMatchObject({ value: '16%', valueTone: 'success', notes: [{ text: 'reset 3h10', tone: 'dim' }] })
  // A 1-digit percent is right-aligned under a 2-digit one, so the countdowns line up
  const mixed = { ...full, limits: [{ ...full.limits[0]!, percent: 7 }, full.limits[1]!] }
  expect(rowsOf(usageSection(INFO, D, mixed, NOW)).map(one => one.value)).toEqual(['Opus 5.5', '12%', ' 7%', '17%'])
  expect(rowsOf(usageSection(INFO, D, { ...full, percent: 5 }, NOW))[1]!.value).toBe(' 5%')
  expect(rowsOf(usageSection(INFO, fromOptions({ showUsage: false }), full, NOW)).map(one => one.text)).toEqual(['Model'])
  expect(rowsOf(usageSection(INFO, D, usageOf(), NOW)).map(one => one.text)).toEqual(['Model'])
  // No title in the zone session (the terminal and the row above the prompt show it): rows only
  expect(baseSection(INFO, CONTEXT, '/home/odoo').blocks.map(one => one.type)).toEqual(['rows'])
})

test('docked pane shows the usage rows', async ($, on) => {
  engine(on)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await settled()
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /^Context$/ }))?.text).toBe('Context')
  expect((await ui.find({ type: 'Text', text: /^reset 5d5h$/ }))?.text).toBe('reset 5d5h')
  await ui.unmount()
})

test('inline, showUsage off: the usage row is not drawn', { options: { showUsage: false } }, async ($, on) => {
  engine(on, CONTEXT, [], [COST])
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await settled()
  const ui = await $.ui.mount({ ...PANE, props: { ...PANE.props, placement: 'inline' }, surface: 'terminal' })
  expect((await ui.findAll({ type: 'Text', text: /./ })).map(one => one.text)).toEqual(['≈ 5.20 €'])
  await ui.unmount()
})

test('model: its name, else its id; the effort after it', () => {
  const info = { cwd: '/', branch: '', model: 'claude-opus-5-5' }
  expect(modelText(info)).toBe('claude-opus-5-5')
  expect(modelText({ ...info, modelLabel: 'Opus 5.5' })).toBe('Opus 5.5')
  expect(modelText({ ...info, modelLabel: 'Opus 5.5', effort: 'high' })).toBe('Opus 5.5 (high)')
  expect(modelText({ ...info, model: '', effort: 'high' })).toBe('')
})

test("the Model row: the name, then the effort of the last main request; not a subagent's", async ($, on) => {
  engine(on, undefined)
  on('turn.step', async function* (_$, e) {
    return { turnId: e.turnId, index: e.index, answer: '', toolUses: [] } as never
  })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await settled()
  const meta = async () => {
    const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
    const text = (await ui.find({ type: 'Text', text: /^Opus/ }))?.text
    await ui.unmount()
    return text
  }
  expect(await meta()).toBe('Opus 5.5')
  const step = { turnId: 't', index: 0, model: 'claude-opus-5-5', messageCount: 1 }
  for await (const _ of $.turn.step({ ...step, effort: 'high' } as never)) void _
  await settled()
  expect(await meta()).toBe('Opus 5.5 (high)')
  for await (const _ of $.turn.step({ ...step, effort: 'low', agentId: 'a1' } as never)) void _
  await settled()
  expect(await meta()).toBe('Opus 5.5 (high)')
})

test('repeated rows: one per label and value, the linked one kept, else the last', () => {
  const row = (value: string, href?: string) => ({ text: 'Branch', tone: 'dim' as const, value, ...(href ? { href } : {}) })
  const base: PanelSection = { id: 'session', zone: 'session', order: 0, blocks: [{ type: 'rows', rows: [{ text: 'Path', tone: 'dim', value: '~/x' }, row('fix')] }] }
  const odoo: PanelSection = { id: 'odoo-head', zone: 'head', order: 1, blocks: [{ type: 'rows', rows: [row('fix')] }] }
  const github: PanelSection = { id: 'github-link', zone: 'links', order: 5, blocks: [{ type: 'rows', rows: [row('fix', 'https://g/tree/fix')] }] }
  const [b, o, g] = withoutRepeatedRows([base, odoo, github])
  expect(b?.blocks).toEqual([{ type: 'rows', rows: [{ text: 'Path', tone: 'dim', value: '~/x' }] }])
  expect(o?.blocks).toEqual([])
  expect(g?.blocks).toEqual(github.blocks)
  const [b2, o2] = withoutRepeatedRows([base, odoo])
  expect(b2?.blocks).toEqual([{ type: 'rows', rows: [{ text: 'Path', tone: 'dim', value: '~/x' }] }])
  expect(o2?.blocks).toEqual(odoo.blocks)
  expect(withoutRepeatedRows([base, { ...odoo, blocks: [{ type: 'rows', rows: [row('other')] }] }])[0]?.blocks).toEqual(base.blocks)
})

// A state and its buttons: the local server of session-labels-odoo-mgr.
const LOCAL: PanelSection = {
  id: 'odoo-local',
  zone: 'server',
  order: 0,
  title: 'Local server',
  blocks: [
    { type: 'state', icon: '●', text: 'updating (1 module)', tone: 'warning', value: 'localhost:18105', hover: ['sale_x 1.0 -> 1.1'] },
    { type: 'actions', actions: [{ id: 'stop', label: '■ stop', tone: 'error' }, { id: 'debug', label: 'debug', tone: 'active', isOn: true, hover: ['debug on :18305', { text: '... 3 more ↗', href: 'file:///tmp/a.plan' }] }, { id: 'logs', label: 'logs' }, { id: 'file', label: 'file ↗', href: 'file:///tmp/a.log' }] },
  ],
  inline: { zone: 'line', blocks: [{ type: 'actions', actions: [{ id: 'stop', label: '■ stop' }] }] },
}

// Listens like a contributing mod: the presses of its own section, kept in its own $.state value.
const LISTENER = {
  name: 'listener',
  register(on: Parameters<TestBody>[1]) {
    on('ui.press', { plugin: 'side-panel' }, async ($, e, next) => {
      const log = { plugin: 'listener', key: 'heard' } as never
      const held = ((await $.state.get(log)) as { value?: string[] }).value ?? []
      await $.state.set(log, [...held, e.element] as never)
      return next(e)
    })
  },
}

test('a state with its hover card and its buttons; a press is heard by another plugin; no button inline', { plugins: [LISTENER] }, async ($, on) => {
  const state = engine(on, CONTEXT, [], [LOCAL])
  for (const surface of ['terminal', 'desktop'] as const) {
    const ui = await $.ui.mount({ ...PANE, surface })
    expect((await ui.find({ type: 'Text', text: /^● / }))?.text).toBe('● updating (1 module)')
    expect((await ui.find({ type: 'Text', text: /^localhost:18105$/ }))?.text).toBe('localhost:18105')
    expect((await ui.find({ type: 'Text', text: /^sale_x/ }))?.text).toBe('sale_x 1.0 -> 1.1')
    expect((await ui.find({ key: 'odoo-local/stop' }))?.text).toContain('■ stop')
    expect((await ui.find({ type: 'Text', text: /^debug$/ }))?.props).toMatchObject({ bold: true, color: 'inverseText' }) // on: filled
    expect((await ui.find({ type: 'Text', text: /^debug on/ }))?.text).toBe('debug on :18305') // its hover card
    if (surface === 'terminal') expect((await ui.find({ type: 'Link', text: /more/ }))?.props).toMatchObject({ href: 'file:///tmp/a.plan' }) // a link line
    // The desktop draws a link to a file as plain text
    if (surface === 'terminal') expect((await ui.find({ type: 'Link', text: /^file/ }))?.props).toMatchObject({ href: 'file:///tmp/a.log' })
    expect(await ui.find({ key: 'odoo-local/file' })).toBeFalsy()
    await ui.unmount()
  }
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await ui.press({ key: 'odoo-local/stop' })
  await ui.press({ key: 'odoo-local/stop' })
  await ui.press({ key: 'odoo-local/logs' })
  await ui.press({ key: 'odoo-local/debug' }) // a button with a hover card
  expect(state.get('listener/heard')).toEqual(['odoo-local/stop', 'odoo-local/stop', 'odoo-local/logs', 'odoo-local/debug'])
  await ui.unmount()
  const inline = await $.ui.mount({ ...PANE, props: { ...PANE.props, placement: 'inline' }, surface: 'terminal' })
  expect(await inline.find({ type: 'Button' })).toBeUndefined()
  await inline.unmount()
})
