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
  links: [{ label: 'Odoo', href: 'https://www.odoo.com/odoo/project.task/4321', text: '#4321' }],
}

declare function setTimeout(fn: () => void, ms: number): unknown

async function settled() {
  for (let i = 0; i < 20; i++) await new Promise<void>(resolve => setTimeout(resolve, 10))
}

test('a task session: meta in head, link of the task in links (inline: #id)', () => {
  const [head, links] = sectionsOf(TASK)
  expect(head).toEqual({ id: 'odoo-head', zone: 'head', order: 1, blocks: [{ type: 'meta', items: ['#4321', 'acme', '18.0', 'acme-4321-x'] }] })
  expect(links?.blocks).toEqual([{ type: 'links', links: TASK.links }])
  expect(links?.inline).toEqual({ zone: 'line', blocks: [{ type: 'links', links: [{ ...TASK.links![0]!, label: '#4321' }] }] })
})

test('the flow of the task wins over the one of the client', () => {
  expect(sectionsOf(TASK, 'staging')[0]?.blocks).toEqual([{ type: 'meta', items: ['#4321', 'acme', '18.0', 'acme-4321-x', 'staging flow'] }])
  expect(sectionsOf({ ...TASK, flow: 'staging' })[0]?.blocks[0]).toEqual({ type: 'meta', items: ['#4321', 'acme', '18.0', 'acme-4321-x', 'staging flow'] })
})

test('a client session without task: meta only; outside Odoo: nothing', () => {
  expect(sectionsOf({ client: 'acme', version: '18.0', links: [] })).toEqual([
    { id: 'odoo-head', zone: 'head', order: 1, blocks: [{ type: 'meta', items: ['acme', '18.0'] }] },
  ])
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
    ghPr: { watch: async () => {} },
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
