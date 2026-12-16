import { expect, test } from 'claude-code/testing'
import type { TestBody } from 'claude-code/testing'

import { register, sectionsOf } from '../hooks/register'
import type { OdooSession } from '../types'

const TASK: OdooSession = {
  client: 'acme',
  taskId: '4321',
  version: '18.0',
  flow: 'branch',
  worktree: '/wt/acme-4321',
  branch: 'acme-4321-x',
  links: [{ label: 'Task', href: 'https://www.odoo.com/odoo/project.task/4321', text: '#4321' }],
}

declare function setTimeout(fn: () => void, ms: number): unknown

async function settled() {
  for (let i = 0; i < 20; i++) await new Promise<void>(resolve => setTimeout(resolve, 10))
}

const TASK_ROW = { text: 'Task', tone: 'dim', value: '#4321', href: TASK.links![0]!.href }
const row = (text: string, value: string) => ({ text, tone: 'dim', value, valueTone: 'default' })

test('a task session: rows Task (link), Version, Branch in head (inline: #id)', () => {
  const [head, ...rest] = sectionsOf(TASK)
  expect(rest).toEqual([])
  expect(head?.zone).toBe('head')
  expect(head?.blocks).toEqual([{ type: 'rows', rows: [TASK_ROW, row('Version', '18.0'), row('Branch', 'acme-4321-x')] }])
  expect(head?.inline).toEqual({ zone: 'line', blocks: [{ type: 'links', links: [{ ...TASK.links![0]!, label: '#4321' }] }] })
})

test('the branch shown by side-panel is not repeated', () => {
  expect(sectionsOf(TASK, '', 'acme-4321-x')[0]?.blocks).toEqual([{ type: 'rows', rows: [TASK_ROW, row('Version', '18.0')] }])
  expect(sectionsOf(TASK, '', 'main')[0]?.blocks).toEqual([{ type: 'rows', rows: [TASK_ROW, row('Version', '18.0'), row('Branch', 'acme-4321-x')] }])
})

test('the flow of the task wins over the one of the client; shown only when staging', () => {
  const flowRow = row('Flow', 'staging')
  expect(sectionsOf(TASK, 'staging', 'acme-4321-x')[0]?.blocks).toEqual([{ type: 'rows', rows: [TASK_ROW, row('Version', '18.0'), flowRow] }])
  expect(sectionsOf({ ...TASK, flow: 'staging' }, '', 'acme-4321-x')[0]?.blocks).toEqual([{ type: 'rows', rows: [TASK_ROW, row('Version', '18.0'), flowRow] }])
})

test('a client session without task: Version only; outside Odoo: nothing', () => {
  expect(sectionsOf({ client: 'acme', version: '18.0', links: [] })).toEqual([
    { id: 'odoo-head', zone: 'head', order: 1, blocks: [{ type: 'rows', rows: [row('Version', '18.0')] }] },
  ])
  expect(sectionsOf({ client: 'acme', links: [] })).toEqual([])
  expect(sectionsOf({})).toEqual([])
})

function engine(on: Parameters<TestBody>[1], labels: Record<string, string>, stdout: string, argvs: string[][], state: Map<string, unknown>) {
  state.set('session-labels/now', { title: '', labels })
  on('state.get', (_$, e) => ({ value: { value: state.get(`${e.plugin}/${e.key}`), version: 1 } as never }))
  on('state.set', (_$, e) => (state.set(`${e.plugin}/${e.key}`, e.value), { value: { isSet: true, version: 1 } as const }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('process.run', (_$, e) => (argvs.push([...e.argv]), { value: { exitCode: 0, stdout, stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }))
}

test('the state is read from the labels and published', async ($, on) => {
  const argvs: string[][] = []
  const state = new Map<string, unknown>()
  const labels = { project: 'odoo/acme', task: 'odoo/acme/4321' }
  engine(on, labels, JSON.stringify(TASK), argvs, state)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await settled()
  expect(state.get('session-labels-odoo/odoo')).toEqual(TASK)
  expect(argvs[0]?.slice(2)).toEqual(['state', '--labels', JSON.stringify(labels)])
})

test('no project label: empty state, no process', async ($, on) => {
  const argvs: string[][] = []
  const state = new Map<string, unknown>()
  engine(on, {}, '{}', argvs, state)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await settled()
  expect(state.get('session-labels-odoo/odoo')).toEqual({})
  expect(argvs).toEqual([])
})

test('session start registers the resolver in session-labels (priority 20), softly', async () => {
  const hooks: Record<string, (...args: never[]) => Promise<unknown>> = {}
  register(((name: string, fn: never) => void (hooks[name] = fn)) as never, {} as never)
  const calls: unknown[] = []
  const $ = {
    plugin: { root: '/p' },
    sessionLabels: { resolvers: async (args: unknown) => void calls.push(args) },
    state: { get: async () => ({ value: undefined }), set: async () => ({}) },
    process: { run: async () => ({ exitCode: 0, stdout: '{}', stderr: '' }) },
    githubLink: { watch: async () => {} },
    panel: { section: async () => {}, remove: async () => {} },
  }
  await hooks['session.start']!($ as never, {} as never, (async () => ({})) as never)
  await settled()
  expect(calls).toEqual([{ source: 'session-labels-odoo', path: '/p/odoo_labels.py', priority: 20 }])
  $.sessionLabels.resolvers = async () => {
    throw new Error('boom')
  }
  await hooks['session.start']!($ as never, {} as never, (async () => ({})) as never) // a failing registration does not break the start
})

test('github-link watches the worktree of the task, else the repo of the client; called again only on a change', async () => {
  const hooks: Record<string, (...args: never[]) => Promise<unknown>> = {}
  register(((name: string, fn: never) => void (hooks[name] = fn)) as never, {} as never)
  const watches: unknown[] = []
  let odoo: object = { client: 'acme', repo: 'odoo-ps/psbe-acme' }
  const $ = {
    plugin: { root: '/p' },
    sessionLabels: { resolvers: async () => {} },
    state: {
      get: async (one: { key: string }) => ({ value: one.key === 'now' ? { labels: { project: 'odoo/acme' } } : undefined }),
      set: async () => ({}),
    },
    process: { run: async () => ({ exitCode: 0, stdout: JSON.stringify(odoo), stderr: '' }) },
    githubLink: { watch: async (args: unknown) => void watches.push(args) },
    panel: { section: async () => {}, remove: async () => {} },
  }
  const turn = async () => {
    await hooks['turn.complete']!($ as never, {} as never, (async () => ({})) as never)
    await settled()
  }
  await turn()
  await turn()
  odoo = { client: 'acme', repo: 'odoo-ps/psbe-acme', worktree: '/wt/psbe-acme-1', branch: '18.0-1' }
  await turn()
  expect(watches).toEqual([
    { source: 'session-labels-odoo', repo: 'odoo-ps/psbe-acme' },
    { source: 'session-labels-odoo', dir: '/wt/psbe-acme-1' },
  ])
})

test('a swapped conversation (session.load): sections and watch given again, not on a skipped load', async () => {
  const hooks: Record<string, (...args: never[]) => Promise<unknown>> = {}
  register(((name: string, fn: never) => void (hooks[name] = fn)) as never, {} as never)
  const watches: unknown[] = []
  const pushed: unknown[] = []
  const $ = {
    plugin: { root: '/p' },
    sessionLabels: { resolvers: async () => {} },
    state: {
      get: async (one: { key: string }) => ({ value: one.key === 'now' ? { labels: { project: 'odoo/acme', task: 'odoo/acme/4321' } } : one.key === 'sections' ? { value: pushed } : undefined }),
      set: async () => ({}),
    },
    process: { run: async () => ({ exitCode: 0, stdout: JSON.stringify(TASK), stderr: '' }) },
    clock: { sleep: () => new Promise<void>(() => {}) },
    githubLink: { watch: async (args: unknown) => void watches.push(args) },
    panel: { section: async (one: unknown) => void pushed.push(one), remove: async () => {} },
  }
  const fire = async (name: string, result: object = {}) => {
    await hooks[name]!($ as never, {} as never, (async () => result) as never)
    await settled()
  }
  await fire('turn.complete')
  await fire('turn.complete')
  expect([pushed.length, watches.length]).toEqual([1, 1])
  await fire('session.load', { skip: true })
  expect([pushed.length, watches.length]).toEqual([1, 1])
  await fire('session.load')
  expect([pushed.length, watches.length]).toEqual([2, 2])
  expect(watches[1]).toEqual({ source: 'session-labels-odoo', dir: '/wt/acme-4321' })
})

test('a section lost by side-panel: pushed again with the same content, at the next turn and after a swapped conversation', async () => {
  const hooks: Record<string, (...args: never[]) => Promise<unknown>> = {}
  register(((name: string, ...rest: never[]) => void (hooks[name] = rest.at(-1)!)) as never, {} as never)
  const state = new Map<string, unknown>([['session-labels/now', { labels: { project: 'odoo/acme', task: 'odoo/acme/4321' } }]])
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
    process: { run: async () => ({ exitCode: 0, stdout: JSON.stringify(TASK), stderr: '' }) },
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
    await settled()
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
  await settled()
  expect(drawn.length).toBe(4 * count)
})
