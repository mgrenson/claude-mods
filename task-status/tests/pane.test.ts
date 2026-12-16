import { expect, test } from 'claude-code/testing'
import type { TestBody } from 'claude-code/testing'

import { fromOptions, refresh, register, sectionsOf } from '../hooks/register'
import type { PanelSection, TaskPane } from '../types'

// An Odoo PS task in progress: KO on local validation, implementation again (2nd pass), a PR.
const ODOO: TaskPane = {
  task: 'odoo/acme/4321',
  title: 'Change recurring tasks',
  file: '/home/odoo/dev/odoo/clients/acme/tasks/4321-x.md',
  profile: 'odoo-ps',
  closed: '',
  phases: [
    { key: 'analysis', label: 'Analysis', state: 'done', passes: 1 },
    { key: 'implementation', label: 'Implementation', state: 'active', passes: 2 },
    { key: 'local-validation', label: 'Local validation', state: 'ko', passes: 1 },
    { key: 'uat', label: 'UAT', state: 'todo', passes: 1 },
  ],
  done: 1,
  total: 4,
  badges: ['KO: Local validation'],
  next: 'fix the filter',
  pr: 'odoo-ps/acme#12',
  prUrl: 'https://github.com/odoo-ps/acme/pull/12',
  description: 'Registered title',
}

const byId = (sections: PanelSection[]) => Object.fromEntries(sections.map(one => [one.id, one]))

test('a task in progress fills head, links, status, next and details', () => {
  const sections = byId(sectionsOf(ODOO))
  expect(Object.keys(sections).sort()).toEqual(['task-details', 'task-head', 'task-links', 'task-next', 'task-pills', 'task-status'])
  expect(sections['task-head']!.blocks).toEqual([{ type: 'heading', text: 'Change recurring tasks' }])
  expect(sections['task-links']!.blocks).toEqual([{ type: 'rows', rows: [{ text: 'PR', tone: 'dim', value: '#12', href: ODOO.prUrl! }] }])
  const [pills, progress, items] = sections['task-status']!.blocks
  expect(pills).toEqual({ type: 'pills', pills: [{ text: 'KO: Local validation', tone: 'error' }], right: '1/4', empty: { text: ' ' } })
  expect(progress).toEqual({ type: 'progress', segments: [{ value: 1, tone: 'success' }, { value: 1, tone: 'active' }], total: 4 })
  expect(items).toEqual({
    type: 'items',
    leaders: true,
    items: [
      { icon: '✓', text: 'Analysis', tone: 'success', isBold: undefined, notes: [] },
      { icon: '◆', text: 'Implementation', tone: 'active', isBold: true, notes: [{ text: '×2', tone: 'warning' }] },
      { icon: '✗', text: 'Local validation', tone: 'error', isBold: true, notes: [] },
      { icon: '○', text: 'UAT', tone: 'inactive', isBold: undefined, notes: [] },
    ],
  })
  expect(sections['task-status']!.inline?.zone).toBe('top')
  expect(sections['task-pills']!.inline).toEqual({
    zone: 'line',
    blocks: [{ type: 'pills', pills: [{ text: 'KO: Local validation', tone: 'error' }], right: '1/4' }],
  })
  expect(sections['task-next']!.blocks).toEqual([{ type: 'callout', title: 'Next action', text: 'fix the filter', tone: 'accent' }])
  expect(sections['task-next']!.inline?.zone).toBe('bottom')
  expect(sections['task-details']!.title).toBe('Description')
})

test('waits on phases are not pills docked; a finished task shows Done', () => {
  const waiting: TaskPane = {
    ...ODOO,
    phases: [{ key: 'uat', label: 'UAT', state: 'active', passes: 1, waiting: 'Waiting BA / client' }],
    badges: ['Waiting BA / client'],
    done: 0,
    total: 1,
  }
  const status = byId(sectionsOf(waiting))['task-status']!
  expect(status.blocks[0]).toEqual({ type: 'pills', pills: [], right: '0/1', empty: { text: ' ' } })
  expect((status.blocks[2] as { items: { notes: unknown[] }[] }).items[0]!.notes).toEqual([{ text: 'Waiting BA / client', tone: 'pink' }])

  const finished: TaskPane = { task: 'shared/x', title: 'X', phases: [{ key: 'a', label: 'A', state: 'done', passes: 1 }], done: 1, total: 1, badges: ['Done'], closed: '2026-12-04T10:00:00.000Z' }
  const sections = byId(sectionsOf(finished))
  expect(Object.keys(sections).sort()).toEqual(['task-head', 'task-pills', 'task-status'])
  expect(sections['task-head']!.blocks[1]).toEqual({ type: 'meta', items: ['closed 2026-12-04'] })
  expect(sections['task-status']!.blocks[0]).toEqual({ type: 'pills', pills: [], right: '1/1', empty: { text: 'Done', tone: 'success' } })
})

test('with the cost of the task: amount and bar on each phase, legend above the phases', () => {
  const usage = {
    task: {
      key: 'odoo/acme/4321',
      total: { text: '3.10 €' },
      phases: [
        { key: 'analysis', text: '1.00 €', orchestrator: 0.75, agents: 0.25 },
        { key: 'implementation', text: '2.10 €', orchestrator: 2.1, agents: 0 },
      ],
    },
  }
  const [, , legend, items] = byId(sectionsOf(ODOO, usage))['task-status']!.blocks
  expect(legend).toEqual({ type: 'legend', text: '≈ 3.10 €', keys: [{ text: 'orchestrator', tone: 'accent' }, { text: 'agents', tone: 'lavender' }] })
  const rows = (items as { items: { value?: string; bar?: unknown }[] }).items
  expect(rows.map(row => row.value)).toEqual(['1.00 €', '2.10 €', undefined, undefined])
  expect(rows[0]!.bar).toEqual([{ value: 0.75, tone: 'accent' }, { value: 0.25, tone: 'lavender' }])
  const inline = byId(sectionsOf(ODOO, usage))['task-status']!.inline!.blocks[0] as { items: object[] }
  expect(inline.items.some(row => 'value' in row || 'bar' in row)).toBe(false)
  // The cost of another task (the session changed task meanwhile): left out.
  expect(byId(sectionsOf(ODOO, { task: { ...usage.task, key: 'odoo/acme/9999' } }))['task-status']!.blocks.length).toBe(3)
})

test('options: bars by amount, one color without legend keys, pills / next / links / description hidden', () => {
  const usage = { task: { key: 'odoo/acme/4321', total: { text: '3.10 €' }, phases: [{ key: 'analysis', text: '1.00 €', orchestrator: 0.75, agents: 0.25 }] } }
  const options = fromOptions({ barScale: 'amount', showAgentSplit: false, showPills: false, showNext: false, showLinks: false, showDescription: false })
  const sections = byId(sectionsOf(ODOO, usage, false, options))
  expect(Object.keys(sections).sort()).toEqual(['task-head', 'task-status'])
  const [pills, , legend, items] = sections['task-status']!.blocks
  expect(pills).toEqual({ type: 'pills', pills: [], right: '1/4', empty: { text: ' ' } })
  expect(legend).toEqual({ type: 'legend', text: '≈ 3.10 €', keys: [] })
  expect((items as { barScale?: string }).barScale).toBe('amount')
  expect((items as { items: { bar?: unknown }[] }).items[0]!.bar).toEqual([{ value: 1, tone: 'accent' }])
  // Defaults: no barScale on the block (one width).
  expect('barScale' in byId(sectionsOf(ODOO, usage))['task-status']!.blocks[3]!).toBe(false)
})

test('fromOptions: defaults for what is missing or wrong', () => {
  const all = { barScale: 'same', showAgentSplit: true, showPills: true, showNext: true, showLinks: true, showDescription: true }
  expect(fromOptions(undefined)).toEqual(all)
  expect(fromOptions({ barScale: 'wide', showNext: 'no' })).toEqual(all)
  expect(fromOptions({ showNext: false })).toEqual({ ...all, showNext: false })
})

test('one title: the task title only when the session has none', () => {
  const titled = byId(sectionsOf(ODOO, undefined, false, undefined, 'outils : acme'))
  expect(titled['task-head']).toBeUndefined()
  expect(titled['task-status']).toBeDefined()
  const closed = byId(sectionsOf({ ...ODOO, closed: '2026-12-01T10:00:00' }, undefined, false, undefined, 'outils : acme'))
  expect(closed['task-head']!.blocks).toEqual([{ type: 'meta', items: ['closed 2026-12-01'] }])
})

test('no task, no phase, an error', () => {
  expect(sectionsOf({})).toEqual([])
  const bare = byId(sectionsOf({ task: 'shared/bare', title: 'shared/bare', phases: [], done: 0, total: 0, badges: ['Done'] }))
  expect((bare['task-status']!.blocks[1] as { total: number }).total).toBe(1)
  expect(sectionsOf({ error: 'boom' })).toEqual([{ id: 'task-head', zone: 'head', order: 0, blocks: [{ type: 'text', text: 'boom', tone: 'error' }] }])
})

type Run = { exitCode: number; stdout: string; stderr: string }

// Nothing beneath: $.state is a map; process.run answers by the CLI command (argv[2]).
function engine(on: Parameters<TestBody>[1], answers: Record<string, Run>, argvs: string[][] = [], state = new Map<string, unknown>()) {
  on('state.get', (_$, e) => ({ value: { value: state.get(`${e.plugin}/${e.key}`), version: 1 } as never }))
  on('state.set', (_$, e) => (state.set(`${e.plugin}/${e.key}`, e.value), { value: { isSet: true, version: 1 } as const }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('session.id', () => ({ value: 'abc-1' }))
  on('session.cwd', () => ({ value: '/home/odoo/dev/shared' }))
  on('command.register', () => ({ value: { command: 'task' } }))
  on('process.run', (_$, e) => {
    argvs.push([...e.argv])
    const run = answers[e.argv[2] ?? ''] ?? { exitCode: 2, stdout: '', stderr: 'task-status: unknown command' }
    return { value: { ...run, isStdoutTruncated: false, isStderrTruncated: false } }
  })
  return state
}

// /task typed by the person.
async function task($: Parameters<TestBody>[0], args: string): Promise<string> {
  const answer = await $.command.run({ command: 'task', args } as never)
  return (answer as { text?: string }).text ?? ''
}

const PANE_RUN = { exitCode: 0, stdout: JSON.stringify(ODOO), stderr: '' }

test('/task alone: summary, and the pane published', async ($, on) => {
  const argvs: string[][] = []
  const state = engine(on, { pane: PANE_RUN }, argvs)
  expect(await task($, '')).toBe('Change recurring tasks (/home/odoo/dev/odoo/clients/acme/tasks/4321-x.md): 1/4, KO: Local validation; next: fix the filter')
  expect(argvs.find(argv => argv[2] === 'pane')?.slice(2)).toEqual(['pane', '--json', '--session', 'abc-1'])
  expect(state.get('task-status/pane')).toEqual(ODOO)
})

test('/task <phase> <state> and /task use', async ($, on) => {
  const argvs: string[][] = []
  engine(on, { pane: PANE_RUN, set: { exitCode: 0, stdout: 'changed', stderr: '' }, use: { exitCode: 2, stdout: '', stderr: 'task-status: unknown task nope' } }, argvs)
  expect(await task($, 'local validation ko')).toBe('Local validation: ko (task-status)')
  expect(argvs[0]?.slice(2)).toEqual(['set', 'local validation=ko', '--origin', 'me', '--session', 'abc-1'])
  expect(await task($, 'use nope')).toBe('unknown task nope')
  expect(await task($, 'analysis maybe')).toContain('Usage: /task')
  expect(await task($, 'use')).toContain('Usage: /task')
})

// Lets the reads started without waiting (void refresh) settle.
async function settle(): Promise<void> {
  for (let i = 0; i < 500; i++) await Promise.resolve()
}

test('without side-panel the pane is still published at session start', async ($, on) => {
  const argvs: string[][] = []
  const state = engine(on, { pane: PANE_RUN }, argvs)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await settle()
  expect(argvs.find(argv => argv[2] === 'pane')?.slice(2)).toEqual(['pane', '--json', '--session', 'abc-1'])
  expect(state.get('task-status/pane')).toEqual(ODOO)
})

test('a profile not found: the warning is shown under the heading', () => {
  const warning = 'profile odoo-ps not found'
  const head = byId(sectionsOf({ ...ODOO, warning }))['task-head']!
  expect(head.blocks).toEqual([{ type: 'heading', text: 'Change recurring tasks' }, { type: 'text', text: warning, tone: 'warning' }])
})

test('with github-link there, the PR link is left to it', () => {
  const ids = sectionsOf(ODOO, undefined, true).map(one => one.id)
  expect(ids.includes('task-links')).toBe(false)
  expect(ids.includes('task-head')).toBe(true)
})


test('session start registers the resolver in session-labels (bin/task-status, priority 10), softly', async () => {
  const hooks: Record<string, (...args: never[]) => Promise<unknown>> = {}
  register(((name: string, fn: never) => void (hooks[name] = fn)) as never, {} as never)
  const calls: unknown[] = []
  const argvs: string[][] = []
  const $ = {
    plugin: { root: '/p' },
    sessionLabels: { resolvers: async (args: unknown) => void calls.push(args) },
    command: { register: async () => ({}) },
    session: { id: async () => 'abc-1', cwd: async () => '/' },
    state: { get: async () => ({ value: undefined }), set: async () => ({}) },
    process: { run: async (argv: string[]) => (argvs.push(argv), { exitCode: 0, stdout: '{}', stderr: '' }) },
    githubLink: { watch: async () => {} },
    panel: { section: async () => {}, remove: async () => {} },
  }
  await hooks['session.start']!($ as never, {} as never, (async () => ({})) as never)
  await settle()
  expect(calls).toEqual([{ source: 'task-status', path: '/p/bin/task-status', priority: 10 }])
  // the module itself never writes labels: its only CLI call is the read of the pane
  expect(argvs.map(argv => argv[2]).sort()).toEqual(['pane'])
  $.sessionLabels.resolvers = async () => {
    throw new Error('boom')
  }
  await hooks['session.start']!($ as never, {} as never, (async () => ({})) as never) // a failing registration does not break the start
  await settle()
})

test('taskStatus.cli() is the bin/task-status of the plugin', async () => {
  const hooks: Record<string, (...args: never[]) => Promise<unknown>> = {}
  register(((name: string, fn: never) => void (hooks[name] = fn)) as never, {} as never)
  const created = (await hooks['engine.create']!({} as never, {} as never, (async () => ({ plugin: { root: '/p' } })) as never)) as {
    taskStatus: { cli: () => string }
  }
  expect(created.taskStatus.cli().endsWith('/bin/task-status')).toBe(true)
  expect(created.taskStatus.cli()).toBe('/p/bin/task-status')
})

test('session start registers to plugin-backup, without waiting for it, errors swallowed', async () => {
  const hooks: Record<string, (...args: never[]) => Promise<unknown>> = {}
  register(((name: string, fn: never) => void (hooks[name] = fn)) as never, {} as never)
  const calls: unknown[] = []
  let isDone = false
  let release: () => void = () => {}
  const gate = new Promise<void>(resolve => (release = resolve))
  const $ = {
    plugin: { root: '/p' },
    sessionLabels: { resolvers: async () => {}, cli: () => '/sl' },
    command: { register: async () => ({}) },
    session: { id: async () => 'abc-1', cwd: async () => '/' },
    state: { get: async () => ({ value: undefined }), set: async () => ({}) },
    process: { run: async () => ({ exitCode: 0, stdout: '{}', stderr: '' }) },
    githubLink: { watch: async () => {} },
    panel: { section: async () => {}, remove: async () => {} },
    pluginBackup: {
      register: async (args: unknown) => {
        calls.push(args)
        await gate
        isDone = true
        throw new Error('boom')
      },
    },
  }
  await hooks['session.start']!($ as never, {} as never, (async () => ({})) as never)
  expect(isDone).toBe(false) // returned before the registration ended
  release()
  await settle()
  expect(isDone).toBe(true)
  expect(calls).toEqual([{ name: 'task-status', cli: '/p/bin/task-status' }])
})

test('session start works without plugin-backup', async () => {
  const hooks: Record<string, (...args: never[]) => Promise<unknown>> = {}
  register(((name: string, fn: never) => void (hooks[name] = fn)) as never, {} as never)
  const $ = {
    plugin: { root: '/p' },
    sessionLabels: { resolvers: async () => {}, cli: () => '/sl' },
    command: { register: async () => ({}) },
    session: { id: async () => 'abc-1', cwd: async () => '/' },
    state: { get: async () => ({ value: undefined }), set: async () => ({}) },
    process: { run: async () => ({ exitCode: 0, stdout: '{}', stderr: '' }) },
    githubLink: { watch: async () => {} },
    panel: { section: async () => {}, remove: async () => {} },
  }
  await hooks['session.start']!($ as never, {} as never, (async () => ({})) as never)
  await settle()
})

test('a cli() of session-labels answering a promise gives a plain env to process.run', async () => {
  const envs: unknown[] = []
  const $ = {
    plugin: { root: '/p' },
    sessionLabels: { cli: async () => '/sl' },
    session: { id: async () => 'abc-1', cwd: async () => '/' },
    state: { get: async () => ({ value: undefined }), set: async () => ({}) },
    // the engine clones the arguments: a promise in them is refused
    process: {
      run: async (_argv: string[], opts: { env: unknown }) => {
        envs.push(structuredClone(opts).env)
        return { exitCode: 0, stdout: '{}', stderr: '' }
      },
    },
    githubLink: { watch: async () => {} },
    panel: { section: async () => {}, remove: async () => {} },
  }
  expect(await refresh($ as never)).toEqual({})
  expect(envs).toEqual([{ SESSION_LABELS_CLI: '/sl' }])
})

test('the pr and the repo of the task are given to github-link once, again when they change', async () => {
  const watches: unknown[] = []
  let pane = { task: 'shared/claude-mods/x', pr: '', repo: 'mgrenson/claude-mods' }
  const $ = {
    plugin: { root: '/p' },
    sessionLabels: { cli: () => '/sl' },
    session: { id: async () => 'abc-1', cwd: async () => '/' },
    state: { get: async () => ({ value: undefined }), set: async () => ({}) },
    process: { run: async () => ({ exitCode: 0, stdout: JSON.stringify(pane), stderr: '' }) },
    githubLink: { watch: async (args: unknown) => void watches.push(args) },
    panel: { section: async () => {}, remove: async () => {} },
  }
  await refresh($ as never)
  await refresh($ as never)
  pane = { ...pane, pr: 'mgrenson/claude-mods#7' }
  await refresh($ as never)
  pane = { task: '', pr: '', repo: '' }
  await refresh($ as never)
  expect(watches).toEqual([
    { source: 'task-status', repo: 'mgrenson/claude-mods' },
    { source: 'task-status', ref: 'mgrenson/claude-mods#7', repo: 'mgrenson/claude-mods' },
    { source: 'task-status' },
  ])
})

test('a skill launched (Skill tool or typed): the pane is read once the command hooks are done', async () => {
  const hooks: Record<string, (...args: never[]) => Promise<unknown>> = {}
  register(((name: string, ...rest: never[]) => void (hooks[name] = rest.at(-1)!)) as never, {} as never)
  const order: string[] = []
  const $ = {
    plugin: { root: '/p' },
    sessionLabels: { cli: () => '/sl' },
    session: { id: async () => 'abc-1', cwd: async () => '/' },
    state: { get: async () => ({ value: undefined }), set: async () => ({}) },
    process: { run: async (argv: string[]) => (order.push(argv[2]!), { exitCode: 0, stdout: '{}', stderr: '' }) },
    githubLink: { watch: async () => {} },
    panel: { section: async () => {}, remove: async () => {} },
  }
  const below = async () => (await Promise.resolve(), order.push('hook'), {})
  for (const name of ['classic.PostToolUse', 'classic.UserPromptExpansion']) {
    order.length = 0
    await hooks[name]!($ as never, {} as never, below as never)
    await settle()
    expect(order).toEqual(['hook', 'pane'])
  }
})

test('a section lost by side-panel: pushed again with the same content, at the next turn and after a swapped conversation', async () => {
  const hooks: Record<string, (...args: never[]) => Promise<unknown>> = {}
  register(((name: string, ...rest: never[]) => void (hooks[name] = rest.at(-1)!)) as never, {} as never)
  const state = new Map<string, unknown>()
  const drawn: string[] = []
  const waits: (() => void)[] = []
  const held = () => ((state.get('side-panel/sections') as { value: { id: string }[] } | undefined)?.value ?? [])
  const $ = {
    plugin: { root: '/p' },
    sessionLabels: { cli: () => '/sl', resolvers: async () => {} },
    session: { id: async () => 'abc-1', cwd: async () => '/repo' },
    clock: { now: async () => 1_000_000, every: () => {}, sleep: () => new Promise<void>(resolve => void waits.push(resolve)) },
    state: {
      get: async (one: { plugin: string; key: string }) => ({ value: state.get(`${one.plugin}/${one.key}`) }),
      set: async (one: { plugin: string; key: string }, value: unknown) => void state.set(`${one.plugin}/${one.key}`, value),
    },
    process: { run: async () => ({ exitCode: 0, stdout: JSON.stringify(ODOO), stderr: '' }) },
    githubLink: { watch: async () => {} },
    panel: {
      section: async (one: { id: string }) => {
        drawn.push(one.id)
        state.set('side-panel/sections', { value: [...held().filter(other => other.id !== one.id), one] })
      },
      remove: async () => {},
    },
  }
  const fire = async (name: string) => {
    await hooks[name]!($ as never, {} as never, (async () => ({})) as never)
    await settle()
  }
  await fire('turn.complete')
  const count = drawn.length
  expect(count).toBeGreaterThan(0)
  await fire('turn.complete')
  expect(drawn.length).toBe(count) // still there: nothing pushed
  state.delete('side-panel/sections')
  await fire('turn.complete')
  expect(drawn.length).toBe(2 * count)
  await fire('session.load')
  expect(drawn.length).toBe(3 * count)
  state.delete('side-panel/sections') // lost after the push of the load
  for (const wake of waits) wake()
  await settle()
  expect(drawn.length).toBe(4 * count)
})
