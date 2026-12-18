import { expect, test } from 'claude-code/testing'

import { register, sectionsOf } from '../hooks/register'

declare function setTimeout(fn: () => void, ms: number): unknown

const URL = 'http://acme-4321.localhost:18101/odoo'
const server = (state: string) => ({ state, port: 18101, pid: null, log: '/l/acme-4321.log' })
type Block = { type: string; icon?: string; text?: string; tone?: string; value?: string; hover?: string[]; actions?: { id: string; label: string }[] }
const partsOf = (section: unknown) => {
  const blocks = (section as { blocks: Block[] } | undefined)?.blocks ?? []
  return { state: blocks.find(one => one.type === 'state'), ids: blocks.find(one => one.type === 'actions')?.actions?.map(one => one.id) }
}
const shown = (extra: object) => partsOf(sectionsOf({ url: URL, server: extra } as never)[0])

async function settled() {
  for (let i = 0; i < 20; i++) await new Promise<void>(resolve => setTimeout(resolve, 5))
}

test('each state: its icon, its text and its buttons', () => {
  const cases: [string, string, string, string[] | undefined][] = [
    ['running', '●', 'success', ['stop', 'restart', 'update', 'debug', 'wait', 'logs']],
    ['stopped', '○', 'dim', ['start', 'update', 'debug', 'wait']],
    ['updating', '●', 'warning', ['stop', 'logs']], // debug off: no toggle while it moves
    ['starting', '●', 'warning', ['stop', 'logs']],
    ['failed', '✗', 'error', ['start', 'update', 'debug', 'wait', 'logs']],
    ['external', '●', 'success', undefined],
  ]
  for (const [state, icon, tone, ids] of cases) {
    const parts = shown(server(state))
    expect(parts.state).toMatchObject({ icon, tone, text: state })
    expect(parts.ids).toEqual(ids)
  }
  expect(shown(server('running')).state?.value).toBe('acme-4321.localhost:18101')
  expect(shown({ ...server('failed'), error: 'exit code 1' }).state?.value).toBe('exit code 1')
  // The modules of an update: counted, listed in the card, cut when there are many
  expect(shown({ ...server('updating'), modules: ['a 1 -> 2', 'b (new)'] }).state).toMatchObject({ text: 'updating (2 modules)', hover: ['a 1 -> 2', 'b (new)'] })
  const many = shown({ ...server('updating'), modules: Array.from({ length: 30 }, (_, i) => `m${i}`) }).state?.hover
  expect(many?.length).toBe(12)
  expect(many?.at(-1)).toBe('... 19 more')
  // Without a state: the plain link
  expect(sectionsOf({ url: URL })[0]?.blocks).toEqual([{ type: 'rows', rows: [{ text: 'Local', tone: 'dim', value: 'acme-4321.localhost:18101/odoo', href: URL }] }])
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
  const press = (action: string) => fire('ui.press', { plugin: 'side-panel', element: `odoo-local/${action}` })
  const last = () => partsOf(rows.at(-1))
  const verbs = () => calls.filter(c => c.argv[0] === 'odoo-local').map(c => c.argv.slice(1, -1).join(' ')) // without --json
  return { $, fire, press, calls, toasts, opened, state, last, verbs, hooks }
}

test('read at the end of a turn: status of client-task, row with buttons', async () => {
  const t = setup({ status: [{ state: 'running' }] })
  await t.fire('turn.complete')
  expect(t.verbs()).toEqual(['status --plan acme-4321']) // with the next update, for the buttons
  expect(t.last().ids).toEqual(['stop', 'restart', 'update', 'debug', 'wait', 'logs'])
})

test('missing command, or no task: plain link, no error', async () => {
  const missing = setup({ status: ['missing'] })
  await missing.fire('turn.complete')
  expect(missing.last().ids).toBeUndefined()
  expect(missing.toasts).toEqual([])
  const base = setup({ status: [{ state: 'running' }] }, { client: 'acme' })
  await base.fire('turn.complete')
  expect(base.verbs()).toEqual([])
  expect(base.last().ids).toBeUndefined()
})

test('start: command run, returned state shown, status polled until running, then stop', async () => {
  const polled = setup({ status: [{ state: 'stopped' }, { state: 'starting' }, { state: 'starting' }, { state: 'running' }], start: [{ state: 'starting' }] })
  await polled.fire('turn.complete') // status 1: stopped
  polled.calls.length = 0
  await polled.press('start')
  expect(polled.verbs()).toEqual(['start acme-4321', 'status acme-4321', 'status acme-4321', 'status acme-4321', 'status --plan acme-4321']) // settled: plan read again
  expect(polled.last().ids).toEqual(['stop', 'restart', 'update', 'debug', 'wait', 'logs'])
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
  expect(t.last().ids).toEqual(['start', 'update', 'debug', 'wait'])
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
  expect(failed.verbs()).toEqual(['start acme-4321', 'status acme-4321', 'status --plan acme-4321'])
  expect(failed.last().ids).toEqual(['start', 'update', 'debug', 'wait', 'logs'])
  const bad = setup({ status: [{ state: 'external' }], start: [{ error: 'port busy' }] })
  await bad.fire('turn.complete')
  expect(bad.last().ids).toBeUndefined() // external: no button
  bad.calls.length = 0
  await bad.press('start')
  expect(bad.toasts).toEqual(['port busy'])
  expect(bad.verbs()).toEqual(['start acme-4321', 'status acme-4321'])
})

test('a second press during an action is ignored', async () => {
  const t = setup({ status: [{ state: 'stopped' }, { state: 'starting' }, { state: 'running' }], start: [{ state: 'starting' }] })
  await t.fire('turn.complete')
  t.calls.length = 0
  const ev = { plugin: 'side-panel', element: 'odoo-local/start' }
  const hook = t.hooks['ui.press']!
  const next = (async (e: unknown) => e) as never
  await Promise.all([hook(t.$ as never, ev as never, next), hook(t.$ as never, ev as never, next)])
  await settled()
  expect(t.verbs().filter(v => v.startsWith('start'))).toEqual(['start acme-4321'])
})

test('a press of another section is ignored; the task changing stops the polling', async () => {
  const other = setup({ status: [{ state: 'stopped' }] })
  await other.fire('ui.press', { plugin: 'side-panel', element: 'task-status/start' })
  expect(other.verbs()).toEqual([])
  const t = setup({ status: [{ state: 'stopped' }, { state: 'starting' }], start: [{ state: 'starting' }] })
  await t.fire('turn.complete')
  t.calls.length = 0
  t.$.clock.sleep = async () => void t.state.set('session-labels-odoo/odoo', { client: 'acme', taskId: '9999' })
  await t.press('start')
  expect(t.verbs()).toEqual(['start acme-4321']) // no status after the task changed
})

test('-u restarts with the update, then follows updating and starting until running', async () => {
  const t = setup({ status: [{ state: 'stopped' }, { state: 'updating' }, { state: 'starting' }, { state: 'running' }], restart: [{ state: 'updating' }] })
  await t.fire('turn.complete')
  t.calls.length = 0
  await t.press('update')
  expect(t.calls[0]?.argv).toEqual(['odoo-local', 'restart', '--update', 'acme-4321', '--json'])
  expect(t.verbs()).toEqual(['restart --update acme-4321', 'status acme-4321', 'status acme-4321', 'status acme-4321', 'status --plan acme-4321'])
  expect(t.last().state?.text).toBe('running')
})

test('stop works while the start is followed, and ends that follow', async () => {
  const t = setup({ status: [{ state: 'stopped' }, { state: 'starting' }], start: [{ state: 'starting' }], stop: [{ state: 'stopped' }] })
  await t.fire('turn.complete')
  const waits: (() => void)[] = []
  t.$.clock.sleep = () => new Promise<void>(resolve => void waits.push(resolve))
  await t.press('start')
  expect(t.last().ids).toEqual(['stop', 'logs'])
  await t.press('stop')
  t.calls.length = 0
  for (const wake of waits) wake()
  await settled()
  expect(t.calls).toEqual([])
  expect(t.last().state?.text).toBe('stopped')
})

test('logs: link to the log file, left out without one', () => {
  const logs = (log?: string) => {
    const block = sectionsOf({ url: URL, server: { state: 'running', port: 18101, pid: 1, log } })[0]?.blocks[1]
    return block?.type === 'actions' ? block.actions.find(one => one.id === 'logs') : undefined
  }
  expect(logs('/home/a b/acme-4321.log')).toEqual({ id: 'logs', label: 'logs ↗', href: 'file:///home/a%20b/acme-4321.log' })
  expect(logs()).toBeUndefined()
})

const buttons = (extra: object) => {
  const block = sectionsOf({ url: URL, server: extra } as never)[0]?.blocks.find(one => one.type === 'actions')
  return Object.fromEntries((block?.type === 'actions' ? block.actions : []).map(one => [one.id, one]))
}

test('debug: a toggle, on while under debugpy, its port in the card', () => {
  expect(buttons(server('running')).debug).toMatchObject({ label: 'debug', hover: ['click: restart under debugpy (attach on :18301)', 'restart and -u keep it'] })
  expect(buttons(server('running')).debug?.isOn).toBeUndefined()
  expect(buttons({ ...server('running'), debug: 18301 }).debug).toMatchObject({ isOn: true, tone: 'active', hover: ['under debugpy, attach on :18301', 'click: restart without debug'] })
  expect(shown({ ...server('starting'), debug: 18301, debug_wait: true }).ids).toEqual(['stop', 'debug', 'logs'])
  // debug wait: what waits, the update when modules lag
  expect(buttons(server('running')).wait?.hover).toEqual(['waits for PyCharm before the server starts', 'for code run once at startup'])
  expect(buttons({ ...server('stopped'), plan: { modules: ['a 1 -> 2', 'b'], behind: 1 } }).wait?.hover?.[0]).toBe('waits for PyCharm before the -u (1 module)')
})

test('-u: the modules of the next update in its card, the lagging ones counted and shown on start / restart', () => {
  const plan = { modules: ['b 1 -> 2', 'c (new)', 'a'], behind: 2 }
  const lagging = buttons({ ...server('running'), plan })
  expect(lagging.update).toMatchObject({ label: '-u (2)', hover: ['2 behind the code or new, then the other installed ones', 'b 1 -> 2', 'c (new)', 'a'] })
  expect(lagging.restart?.hover).toEqual(['updates first:', 'b 1 -> 2', 'c (new)'])
  expect(buttons({ ...server('stopped'), plan }).start?.hover).toEqual(['updates first:', 'b 1 -> 2', 'c (new)'])
  const upToDate = buttons({ ...server('running'), plan: { modules: ['a'], behind: 0 } })
  expect(upToDate.update).toMatchObject({ label: '-u', hover: ['all 1 installed custom module', 'a'] })
  expect(upToDate.restart?.hover).toBeUndefined()
  expect(buttons({ ...server('running'), plan: { modules: [], behind: 0 } }).update?.hover).toEqual(['no custom module installed'])
  expect(buttons({ ...server('running'), plan_error: 'cannot read' }).update?.hover).toEqual(['cannot read'])
  expect(buttons(server('running')).update).toEqual({ id: 'update', label: '-u' }) // no plan read
  // A long list: its start, then a link to the full list
  const many = Array.from({ length: 30 }, (_, i) => `m${i}`)
  const long = buttons({ ...server('running'), plan: { modules: many, behind: 0, file: '/s/a b.plan' } }).update?.hover
  expect(long?.length).toBe(13)
  expect(long?.at(-1)).toEqual({ text: '... 19 more ↗', href: 'file:///s/a%20b.plan' })
  expect(buttons({ ...server('running'), plan: { modules: many, behind: 0 } }).update?.hover?.at(-1)).toBe('... 19 more') // no file: plain text
})

test('debug: started under debugpy, its port shown, kept by restart and -u, left by the toggle', async () => {
  const parts = shown({ ...server('running'), debug: 18301 })
  expect(parts.state?.text).toBe('running (debug :18301)')
  expect(parts.ids).toEqual(['stop', 'restart', 'update', 'debug', 'logs'])
  const t = setup({ status: [{ state: 'running' }], restart: [{ state: 'running' }] })
  await t.fire('turn.complete')
  const restarts = () => t.calls.filter(one => one.argv[1] === 'restart').map(one => one.argv.slice(2).join(' '))
  await t.press('debug')
  await t.press('restart')
  t.state.set('session-labels-odoo-mgr/local', { url: URL, server: { ...server('running'), debug: 18301 } })
  await t.press('restart')
  t.state.set('session-labels-odoo-mgr/local', { url: URL, server: { ...server('running'), debug: 18301 } })
  await t.press('update')
  t.state.set('session-labels-odoo-mgr/local', { url: URL, server: { ...server('running'), debug: 18301 } })
  await t.press('debug') // on: off
  expect(restarts()).toEqual(['--debug acme-4321 --json', 'acme-4321 --json', '--debug acme-4321 --json', '--update --debug acme-4321 --json', 'acme-4321 --json'])
})

test('debug wait: restart --debug --wait, waiting state shown with the debug port', async () => {
  expect(shown({ ...server('starting'), debug: 18301, debug_wait: true }).state?.text).toBe('debug wait :18301')
  const update = shown({ ...server('updating'), debug: 18301, debug_wait: true, modules: ['a 1 -> 2'] })
  expect(update.state?.text).toBe('debug wait :18301 (1 module)')
  expect(update.ids).toEqual(['stop', 'debug', 'logs']) // the toggle, on
  const t = setup({ status: [{ state: 'stopped' }], restart: [{ state: 'starting' }] })
  await t.fire('turn.complete')
  await t.press('wait')
  expect(t.calls.filter(one => one.argv[1] === 'restart').map(one => one.argv.slice(2).join(' '))).toEqual(['--debug --wait acme-4321 --json'])
})

test('a failed read of the status does not end the follow, five in a row do', async () => {
  const once = setup({ status: [{ state: 'stopped' }, 'missing', { error: 'busy' }, { state: 'running' }], start: [{ state: 'starting' }] })
  await once.fire('turn.complete')
  await once.press('start')
  expect(once.last().state?.text).toBe('running')
  const gone = setup({ status: [{ state: 'stopped' }, 'missing'], start: [{ state: 'starting' }] })
  await gone.fire('turn.complete')
  gone.calls.length = 0
  await gone.press('start')
  expect(gone.verbs().filter(one => one.startsWith('status')).length).toBe(5)
})
