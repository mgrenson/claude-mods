import { expect, test } from 'claude-code/testing'
import type { TestBody } from 'claude-code/testing'

import { optionsEnv, register, sectionsOf } from '../hooks/register'

declare function setTimeout(fn: () => void, ms: number): unknown

async function settled() {
  for (let i = 0; i < 20; i++) await new Promise<void>(resolve => setTimeout(resolve, 10))
}

test('the local URL is a row Local (link) in the zone links', () => {
  const link = { label: 'Local', href: 'http://acme-4321.localhost:18101/odoo', text: 'acme-4321.localhost:18101/odoo' }
  expect(sectionsOf({ url: link.href })).toEqual([
    { id: 'odoo-local', zone: 'links', order: 1, blocks: [{ type: 'rows', rows: [{ text: 'Local', tone: 'dim', value: link.text, href: link.href }] }], inline: { zone: 'line', blocks: [{ type: 'links', links: [link] }] } },
  ])
  expect(sectionsOf({})).toEqual([])
})

function engine(on: Parameters<TestBody>[1], odoo: unknown, argvs: string[][], state: Map<string, unknown>) {
  state.set('session-labels-odoo/odoo', odoo)
  on('state.get', (_$, e) => ({ value: { value: state.get(`${e.plugin}/${e.key}`), version: 1 } as never }))
  on('state.set', (_$, e) => (state.set(`${e.plugin}/${e.key}`, e.value), { value: { isSet: true, version: 1 } as const }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('session.cwd', () => ({ value: '/w' }))
  const stdout = JSON.stringify({ url: 'http://acme-4321.localhost:18101/odoo' })
  on('process.run', (_$, e) => (argvs.push([...e.argv]), { value: { exitCode: 0, stdout, stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }))
}

test('read for the client and task of session-labels-odoo', async ($, on) => {
  const argvs: string[][] = []
  const state = new Map<string, unknown>()
  engine(on, { client: 'acme', taskId: '4321' }, argvs, state)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await settled()
  expect(argvs[0]?.slice(2)).toEqual(['acme', '4321', '--cwd', '/w'])
  expect(state.get('session-labels-odoo-mgr/local')).toEqual({ url: 'http://acme-4321.localhost:18101/odoo' })
})

test('outside Odoo: nothing read', async ($, on) => {
  const argvs: string[][] = []
  const state = new Map<string, unknown>()
  engine(on, {}, argvs, state)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await settled()
  expect(argvs).toEqual([])
  expect(state.get('session-labels-odoo-mgr/local')).toEqual({})
})

test('the options go to local_url.py as CLAUDE_PLUGIN_OPTION_<KEY>', () => {
  expect(optionsEnv({ odooTools: '/opt/tools' })).toEqual({ CLAUDE_PLUGIN_OPTION_ODOOTOOLS: '/opt/tools' })
  expect(optionsEnv(undefined)).toEqual({})
})

test('a section lost by side-panel: pushed again with the same content, at the next turn and after a swapped conversation', async () => {
  const hooks: Record<string, (...args: never[]) => Promise<unknown>> = {}
  register(((name: string, ...rest: never[]) => void (hooks[name] = rest.at(-1)!)) as never, {} as never)
  const state = new Map<string, unknown>([['session-labels-odoo/odoo', { client: 'acme', taskId: '4321' }]])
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
    process: { run: async () => ({ exitCode: 0, stdout: JSON.stringify({ url: 'http://acme-4321.localhost:18101/odoo' }), stderr: '' }) },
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
