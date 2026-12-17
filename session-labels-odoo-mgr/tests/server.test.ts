import { expect, test } from 'claude-code/testing'

import { register, sectionsOf } from '../hooks/register'

declare function setTimeout(fn: () => void, ms: number): unknown

const URL = 'http://acme-4321.localhost:18101/odoo'
const server = (state: string) => ({ state, port: 18101, pid: null })
const rowOf = (local: object) => (sectionsOf({ url: URL, ...local } as never)[0]!.blocks[0] as { rows: { notes?: { text: string; tone: string }[]; actions?: { id: string; label: string }[] }[] }).rows[0]!

async function settled() {
  for (let i = 0; i < 20; i++) await new Promise<void>(resolve => setTimeout(resolve, 5))
}

test('each state: its dot, its word and its buttons', () => {
  const cases: [string, string, string, string[]][] = [
    ['running', '●', 'success', ['stop', 'restart', 'logs']],
    ['stopped', '○', 'dim', ['start']],
    ['starting', '●', 'warning', ['stop', 'logs']],
    ['failed', '✗', 'error', ['start', 'logs']],
    ['external', '●', 'success', []],
  ]
  for (const [state, dot, tone, ids] of cases) {
    const row = rowOf({ server: server(state) })
    expect(row.notes?.[0]).toEqual({ text: dot, tone })
    expect(row.actions?.map(one => one.id)).toEqual(ids)
  }
  expect(rowOf({ server: server('starting') }).notes?.[1]?.text).toBe('starting')
  expect(rowOf({ server: server('external') }).notes?.[1]?.text).toBe('external')
  expect(rowOf({ server: server('running') }).notes?.length).toBe(1)
  expect(rowOf({ server: server('running') }).actions?.map(one => one.label)).toEqual(['■', '↻', 'logs'])
  expect(rowOf({})).toEqual({ text: 'Local', tone: 'dim', value: 'acme-4321.localhost:18101/odoo', href: URL })
})

type Call = { argv: string[]; timeoutMs?: number }

// Engine with a scripted `odoo-local`: `answers` per verb, consumed in order (the last one repeats).
function setup(answers: Record<string, ({ state?: string; error?: string; code?: number; out?: string } | 'missing')[]>, odoo: { client?: string; taskId?: string } = { client: 'acme', taskId: '4321' }) {
  const hooks: Record<string, (...args: never[]) => Promise<unknown>> = {}
  register(((name: string, ...rest: never[]) => void (hooks[name] = rest.at(-1)!)) as never, {} as never)
  const calls: Call[] = []
  const toasts: string[] = []
  const opened: { id: string; title?: string }[] = []
  const state = new Map<string, unknown>([['session-labels-odoo/odoo', odoo]])
  const rows: unknown[] = []
  const queue = Object.fromEntries(Object.entries(answers).map(([verb, list]) => [verb, [...list]]))
  const $ = {
    plugin: { root: '/p' },
    session: { cwd: async () => '/repo' },
    clock: { sleep: async () => {} },
    state: {
      get: async (one: { plugin: string; key: string }) => ({ value: state.get(`${one.plugin}/${one.key}`) }),
      set: async (one: { plugin: string; key: string }, value: unknown) => void state.set(`${one.plugin}/${one.key}`, value),
    },
    process: {
      run: async (argv: string[], options?: { timeoutMs?: number }) => {
        calls.push({ argv: [...argv], timeoutMs: options?.timeoutMs })
        if (argv[0] !== 'odoo-local') return { exitCode: 0, stdout: JSON.stringify({ url: URL }), stderr: '' }
        const list = queue[argv[1]!] ?? []
        const one = list.length > 1 ? list.shift()! : list[0]
        if (one === 'missing' || !one) throw new Error('ENOENT')
        if (argv[1] === 'logs') return { exitCode: 0, stdout: one.out ?? '', stderr: '' }
        return { exitCode: one.code ?? (one.error ? 1 : 0), stdout: JSON.stringify(one.error ? { error: one.error } : server(one.state!)), stderr: '' }
      },
    },
    ui: { toast: (text: string) => void toasts.push(text), open: async (pane: { id: string; title?: string }) => (opened.push(pane), { isPlaced: true }), close: async () => {} },
    panel: { section: async (one: unknown) => void rows.push(one), remove: async () => {} },
  }
  const fire = async (name: string, event: object = {}) => {
    await hooks[name]!($ as never, event as never, (async (e: unknown) => e) as never)
    await settled()
  }
  const press = (action: string) => fire('state.set', { plugin: 'side-panel', key: 'action', value: { section: 'odoo-local', row: 'Local', action, nonce: 1 } })
  const last = () => (rows.at(-1) as { blocks: { rows: { notes?: { text: string }[]; actions?: { id: string }[] }[] }[] } | undefined)?.blocks[0]?.rows[0]
  const verbs = () => calls.filter(c => c.argv[0] === 'odoo-local').map(c => c.argv.slice(1, 3).join(' '))
  return { $, fire, press, calls, toasts, opened, state, last, verbs, hooks }
}

test('read at the end of a turn: status of client-task, row with buttons', async () => {
  const t = setup({ status: [{ state: 'running' }] })
  await t.fire('turn.complete')
  expect(t.verbs()).toEqual(['status acme-4321'])
  expect(t.last()?.actions?.map(one => one.id)).toEqual(['stop', 'restart', 'logs'])
})

test('missing command, or no task: plain link, no error', async () => {
  const missing = setup({ status: ['missing'] })
  await missing.fire('turn.complete')
  expect(missing.last()?.actions).toBeUndefined()
  expect(missing.toasts).toEqual([])
  const base = setup({ status: [{ state: 'running' }] }, { client: 'acme' })
  await base.fire('turn.complete')
  expect(base.verbs()).toEqual([])
  expect(base.last()?.actions).toBeUndefined()
})

test('start: command run, returned state shown, status polled until running, then stop', async () => {
  const polled = setup({ status: [{ state: 'stopped' }, { state: 'starting' }, { state: 'starting' }, { state: 'running' }], start: [{ state: 'starting' }] })
  await polled.fire('turn.complete') // status 1: stopped
  polled.calls.length = 0
  await polled.press('start')
  expect(polled.verbs()).toEqual(['start acme-4321', 'status acme-4321', 'status acme-4321', 'status acme-4321'])
  expect(polled.last()?.actions?.map(one => one.id)).toEqual(['stop', 'restart', 'logs'])
  const count = polled.calls.length
  await settled()
  expect(polled.calls.length).toBe(count) // stable: no more polling
})

test('stop and restart wait for the old server: long timeout, transitional text, no polling once stable', async () => {
  const t = setup({ status: [{ state: 'running' }], stop: [{ state: 'stopped' }] })
  await t.fire('turn.complete')
  t.calls.length = 0
  await t.press('stop')
  expect(t.calls[0]?.timeoutMs).toBeGreaterThanOrEqual(45_000)
  expect(t.verbs()).toEqual(['stop acme-4321'])
  expect(t.last()?.actions?.map(one => one.id)).toEqual(['start'])
  const r = setup({ status: [{ state: 'running' }], restart: [{ state: 'running' }] })
  await r.fire('turn.complete')
  r.calls.length = 0
  await r.press('restart')
  expect(r.calls[0]?.timeoutMs).toBeGreaterThanOrEqual(45_000)
})

test('a failed start stops the polling and a returned error is toasted', async () => {
  const failed = setup({ status: [{ state: 'stopped' }, { state: 'failed' }], start: [{ state: 'starting' }] })
  await failed.fire('turn.complete')
  failed.calls.length = 0
  await failed.press('start')
  expect(failed.verbs()).toEqual(['start acme-4321', 'status acme-4321'])
  expect(failed.last()?.actions?.map(one => one.id)).toEqual(['start', 'logs'])
  const bad = setup({ status: [{ state: 'external' }], start: [{ error: 'port busy' }] })
  await bad.fire('turn.complete')
  expect(bad.last()?.actions).toEqual([]) // external: no button
  bad.calls.length = 0
  await bad.press('start')
  expect(bad.toasts).toEqual(['port busy'])
  expect(bad.verbs()).toEqual(['start acme-4321', 'status acme-4321'])
})

test('a second press during an action is ignored', async () => {
  const t = setup({ status: [{ state: 'stopped' }, { state: 'starting' }, { state: 'running' }], start: [{ state: 'starting' }] })
  await t.fire('turn.complete')
  t.calls.length = 0
  const ev = { plugin: 'side-panel', key: 'action', value: { section: 'odoo-local', row: 'Local', action: 'start', nonce: 1 } }
  const hook = t.hooks['state.set']!
  const next = (async (e: unknown) => e) as never
  await Promise.all([hook(t.$ as never, ev as never, next), hook(t.$ as never, { ...ev, value: { ...ev.value, nonce: 2 } } as never, next)])
  await settled()
  expect(t.verbs().filter(v => v.startsWith('start'))).toEqual(['start acme-4321'])
})

test('a press of another section is ignored; the task changing stops the polling', async () => {
  const other = setup({ status: [{ state: 'stopped' }] })
  await other.fire('state.set', { plugin: 'side-panel', key: 'action', value: { section: 'task-status', row: 'Local', action: 'start', nonce: 1 } })
  expect(other.verbs()).toEqual([])
  const t = setup({ status: [{ state: 'stopped' }, { state: 'starting' }], start: [{ state: 'starting' }] })
  await t.fire('turn.complete')
  t.calls.length = 0
  t.$.clock.sleep = async () => void t.state.set('session-labels-odoo/odoo', { client: 'acme', taskId: '9999' })
  await t.press('start')
  expect(t.verbs()).toEqual(['start acme-4321']) // no status after the task changed
})

test('logs: read at the press, pane titled Logs <client>-<task>; no output -> no logs', async () => {
  const t = setup({ status: [{ state: 'running' }], logs: [{ out: 'a\nb\n' }] })
  await t.fire('turn.complete')
  await t.press('logs')
  expect(t.calls.at(-1)?.argv).toEqual(['odoo-local', 'logs', 'acme-4321', '-n', '200'])
  expect(t.opened).toEqual([{ id: 'odoo-local-logs', title: 'Logs acme-4321' }])
  expect(t.state.get('session-labels-odoo-mgr/logs')).toEqual({ key: 'acme-4321', text: 'a\nb' })
  const empty = setup({ status: [{ state: 'failed' }], logs: [{ out: '' }] })
  await empty.press('logs')
  expect(empty.state.get('session-labels-odoo-mgr/logs')).toEqual({ key: 'acme-4321', text: 'no logs' })
})

test('the logs pane shows the last lines, newest at the bottom', async ($, on) => {
  on('state.get', () => ({ value: { value: { key: 'acme-4321', text: 'l1\nl2\nl3\nl4' }, version: 1 } }))
  const ui = await $.ui.mount({
    plugin: 'session-labels-odoo-mgr', component: 'Pane', requestId: 'odoo-local-logs', surface: 'terminal',
    props: { title: 'Logs acme-4321', isFocused: false, bodyColumns: 40, placement: 'dock', scroll: { offset: 0, bodyRows: 4 }, view: {} },
  } as never)
  expect((await ui.find({ type: 'Text', text: /l4/ }))?.text).toBe('l4')
  expect(await ui.find({ type: 'Text', text: /l1/ })).toBeFalsy()
  await ui.unmount()
})
