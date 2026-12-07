import { expect, test } from 'claude-code/testing'
import type { TestBody } from 'claude-code/testing'

import { register } from '../hooks/register'

const NOW = { title: 'outils : abc', labels: { project: 'shared/abc', task: 'shared/abc' } }

const TURN = { answer: '', durationMs: 1, isAborted: false, turnId: 't1', reason: 'answer' } as const

declare function setTimeout(fn: () => void, ms: number): unknown

// The reads run in the background: wait until they are done.
async function settled() {
  for (let i = 0; i < 20; i++) await new Promise<void>(resolve => setTimeout(resolve, 10))
}

function engine(on: Parameters<TestBody>[1], run: { exitCode: number; stdout: string; stderr: string }, argvs: string[][] = [], written: unknown[] = [], id = () => 'abc-1') {
  // Nothing beneath: $.state is answered here, its writes kept in `written`.
  on('state.get', () => ({ value: { value: written.at(-1), version: written.length } as never }))
  on('state.set', (_$, e) => (written.push(e.value), { value: { isSet: true, version: written.length } as const }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('turn.complete', () => ({ text: '' }))
  on('session.id', () => ({ value: id() }))
  on('clock.sleep', () => ({ value: undefined }))
  on('process.run', (_$, e) => (argvs.push([...e.argv]), { value: { ...run, isStdoutTruncated: false, isStderrTruncated: false } }))
}

test('the labels valid now are published in $.state', async ($, on) => {
  const argvs: string[][] = []
  const written: unknown[] = []
  engine(on, { exitCode: 0, stdout: JSON.stringify({ session: 'abc-1', ...NOW }), stderr: '' }, argvs, written)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await $.turn.complete(TURN)
  await settled()
  expect(written).toEqual([NOW]) // read 3 times (start, retry, end of turn), written once
  expect(argvs.find(argv => argv[2] === 'now')?.slice(2)).toEqual(['now', '--json', '--session', 'abc-1'])
})

test('a session not noted yet has no labels and no error', async ($, on) => {
  const written: unknown[] = []
  engine(on, { exitCode: 0, stdout: JSON.stringify({ session: 'abc-1', title: '', labels: {} }), stderr: '' }, [], written)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await $.turn.complete(TURN)
  await settled()
  expect(written).toEqual([{ title: '', labels: {} }])
})

// session.load cannot be answered by a test (its { id } is core's alone): its hook is called directly here.
test('after /clear the labels of the new session are published', async () => {
  const hooks: Record<string, Function> = {}
  register(((name: string, fn: Function) => void (hooks[name] = fn)) as never, {} as never)
  let id = 'abc-1'
  const argvs: string[][] = []
  const written: unknown[] = []
  const $ = {
    session: { id: async () => id },
    plugin: { root: '/p' },
    process: { run: async (argv: string[]) => (argvs.push(argv), { exitCode: 0, stdout: JSON.stringify({ title: id, labels: {} }), stderr: '' }) },
    state: { get: async () => ({ value: written.at(-1) }), set: async (_k: unknown, v: unknown) => void written.push(v) },
    clock: { sleep: async () => undefined },
  }
  const loaded = await hooks['session.load']!($, { messages: [] }, async () => ((id = 'def-2'), { id }))
  await settled()
  expect(loaded).toEqual({ id: 'def-2' })
  expect(argvs.at(-1)?.slice(2)).toEqual(['now', '--json', '--session', 'def-2'])
  expect(written).toEqual([{ title: 'def-2', labels: {} }])
  await hooks['session.load']!($, {}, async () => ({ skip: 'on hold' }))
  await settled()
  expect(argvs.length).toBe(2) // a refused swap reads nothing more (load + its retry before)
})

// engine.create is the engine's own: its hook is called directly, with a fake engine beneath.
test('$.sessionLabels.resolvers registers through the CLI, once per source and arguments', async () => {
  const hooks: Record<string, Function> = {}
  register(((name: string, fn: Function) => void (hooks[name] = fn)) as never, {} as never)
  const argvs: string[][] = []
  let exitCode = 0
  const beneath = {
    plugin: { root: '/p' },
    process: { run: async (argv: string[]) => (argvs.push(argv), { exitCode, stdout: '', stderr: 'boom' }) },
  }
  const engine = await hooks['engine.create']!({}, {}, async () => beneath)
  await engine.sessionLabels.resolvers({ source: 'odoo', path: '/o/odoo_labels.py', priority: 50 })
  await engine.sessionLabels.resolvers({ source: 'odoo', path: '/o/odoo_labels.py', priority: 50 }) // same: no call
  expect(argvs).toEqual([['python3', '/p/session_labels.py', 'resolvers', '--source', 'odoo', '--path', '/o/odoo_labels.py', '--priority', '50']])
  await engine.sessionLabels.resolvers({ source: 'other', path: '/x.py' })
  expect(argvs.at(-1)).toEqual(['python3', '/p/session_labels.py', 'resolvers', '--source', 'other', '--path', '/x.py'])
  exitCode = 2
  let error = ''
  await engine.sessionLabels.resolvers({ source: 'odoo', path: '' }).catch((e: Error) => (error = e.message))
  expect(error).toBe('session-labels resolvers: boom')
})

test('$.sessionLabels.cli() is the CLI of the installed plugin', async () => {
  const hooks: Record<string, Function> = {}
  register(((name: string, fn: Function) => void (hooks[name] = fn)) as never, {} as never)
  const engine = await hooks['engine.create']!({}, {}, async () => ({ plugin: { root: '/p' } }))
  expect(engine.sessionLabels.cli()).toBe('/p/bin/session-labels')
  expect(engine.sessionLabels.cli().endsWith('/bin/session-labels')).toBe(true)
})

function startEngine(pluginBackup?: { register: (args: unknown) => Promise<void> }) {
  const hooks: Record<string, Function> = {}
  register(((name: string, fn: Function) => void (hooks[name] = fn)) as never, {} as never)
  const $ = {
    session: { id: async () => 'abc-1' },
    plugin: { root: '/p' },
    process: { run: async () => ({ exitCode: 0, stdout: JSON.stringify({ title: '', labels: {} }), stderr: '' }) },
    state: { get: async () => ({ value: undefined }), set: async () => undefined },
    clock: { sleep: async () => undefined },
    ...(pluginBackup ? { pluginBackup } : {}),
  }
  return () => hooks['session.start']!($, { cwd: '/' }, async () => ({ cwd: '/' }))
}

test('session.start registers to plugin-backup, without waiting for it', async () => {
  const calls: unknown[] = []
  let isDone = false
  const start = startEngine({
    register: async args => {
      calls.push(args)
      await new Promise<void>(resolve => setTimeout(resolve, 50))
      isDone = true
      throw new Error('boom') // swallowed
    },
  })
  await start()
  expect(isDone).toBe(false) // returned before the registration ended
  await settled()
  expect(calls).toEqual([{ name: 'session-labels', cli: '/p/bin/session-labels' }])
})

test('session.start works without plugin-backup', async () => {
  const start = startEngine()
  await start()
  await settled()
})
