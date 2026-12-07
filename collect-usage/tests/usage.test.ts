import { expect, test } from 'claude-code/testing'
import type { TestBody } from 'claude-code/testing'

import { fromOptions, refresh, register, sectionsOf, withText } from '../hooks/register'
import type { Display } from '../hooks/register'

// What collect_usage.py pane prints for a task, quota ratio calibrated, in € (rate 0.92).
const RAW = {
  currency: '€',
  rate: 0.92,
  session: { api: 1.4, pct: 0.524, sub: 0.0265 },
  task: {
    key: 'shared/composants-usage',
    total: { api: 43.04, pct: 16.092, sub: 0.8138 },
    orchestrator: 40.03,
    agents: 3.01,
    phases: [
      { key: 'analysis', label: 'Analysis', api: 2.46, pct: 0.921, sub: 0.0466, orchestrator: 2.45, agents: 0.01 },
      { key: 'implementation', label: 'Implementation', api: 40.57, pct: 15.171, sub: 0.7654, orchestrator: 37.57, agents: 3 },
      { key: '_none', label: 'No active phase', extra: true, api: 0.01, pct: 0.004, sub: 0.0002, orchestrator: 0.01, agents: 0 },
    ],
  },
  ratio: { usdPerPct: 2.9164, pct: 70 },
  unknown: ['mystery'],
}

const as = (costAs: Display['costAs']): Display => ({ costAs })

test('amounts get one text after costAs: subscription (default), % of quota, API prices; API prices until calibrated', () => {
  const usage = withText(RAW)
  expect(usage.session?.text).toBe('0.03 €')
  expect(usage.task?.total.text).toBe('0.81 €')
  expect(usage.task?.phases.map(phase => phase.text)).toEqual(['0.05 €', '0.77 €', '<0.01 €'])
  expect(withText(RAW, as('quota')).task?.phases.map(phase => phase.text)).toEqual(['0.9 %', '15 %', '<0.1 %'])
  expect(withText(RAW, as('api')).task?.total.text).toBe('43.04 € API')
  for (const costAs of ['subscription', 'quota', 'api'] as const) {
    expect(withText({ session: { api: 1.234 }, unknown: [] }, as(costAs))).toEqual({ currency: '$', session: { api: 1.234, text: '1.23 $ API' }, unknown: [] })
  }
})

test('zone usage: session then quota ratio (in the currency); zone cost: phases out of the task, models without a price', () => {
  const [session, cost] = sectionsOf(withText(RAW))
  expect(session).toEqual({
    id: 'collect-usage-session',
    zone: 'usage',
    order: 1,
    blocks: [{
      type: 'rows',
      rows: [
        { text: 'Session', tone: 'dim', value: '≈ 0.03 €', valueTone: 'default' },
        { text: '', tone: 'dim', value: '1 % of quota ≈ 2.68 € API (over 70 %)' },
      ],
    }],
  })
  expect(cost?.zone).toBe('cost')
  expect(cost?.blocks).toEqual([
    { type: 'rows', rows: [{ text: 'No active phase', tone: 'dim', value: '≈ <0.01 €', valueTone: 'default' }] },
    { type: 'text', text: 'No price for mystery (prices.yaml)', tone: 'warning' },
  ])
  expect(cost?.inline).toEqual({ zone: 'line', blocks: [{ type: 'text', text: '≈ 0.81 €', tone: 'dim' }] })
})

test('API prices: no quota ratio row; options read costAs, a wrong value keeps the default', () => {
  const [session] = sectionsOf(withText(RAW, as('api')), as('api'))
  expect(session?.blocks).toEqual([{ type: 'rows', rows: [{ text: 'Session', tone: 'dim', value: '≈ 1.40 € API', valueTone: 'default' }] }])
  expect(fromOptions({ costAs: 'quota', currency: '€' })).toEqual({
    display: { costAs: 'quota' },
    env: { CLAUDE_PLUGIN_OPTION_COSTAS: 'quota', CLAUDE_PLUGIN_OPTION_CURRENCY: '€' },
  })
  expect(fromOptions({ costAs: 'nope' }).display).toEqual({ costAs: 'subscription' })
})

test('without a task: the session only, nothing in the zone cost nor inline; an error goes to the zone cost', () => {
  const [session, cost] = sectionsOf(withText({ session: { api: 2 }, unknown: [] }))
  expect(session?.blocks).toEqual([{ type: 'rows', rows: [{ text: 'Session', tone: 'dim', value: '≈ 2.00 $ API', valueTone: 'default' }] }])
  expect(cost?.blocks).toEqual([])
  expect(cost?.inline).toBeUndefined()
  const [none, failed] = sectionsOf({ error: 'boom' })
  expect(none?.blocks).toEqual([])
  expect(failed?.blocks).toEqual([{ type: 'text', text: 'boom', tone: 'error' }])
})

type Run = { exitCode: number; stdout: string; stderr: string }

// Nothing beneath: $.state is a map; process.run answers with `run`.
function engine(on: Parameters<TestBody>[1], run: Run, calls: { argv: string[]; env?: Record<string, string> }[]) {
  const state = new Map<string, unknown>()
  on('state.get', (_$, e) => ({ value: { value: state.get(`${e.plugin}/${e.key}`), version: 1 } as never }))
  on('state.set', (_$, e) => (state.set(`${e.plugin}/${e.key}`, e.value), { value: { isSet: true, version: 1 } as const }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('session.id', () => ({ value: 'abc-1' }))
  on('session.info', () => ({ value: { transcriptPath: '/t/abc-1.jsonl' } as never }))
  on('session.usage', () => ({ value: { rateLimits: [{ kind: 'seven_day', percentUsed: 12.5, resetsAt: '2026-12-07T00:00:00Z' }] } as never }))
  on('process.run', (_$, e) => {
    calls.push({ argv: [...e.argv], env: e.init?.env as Record<string, string> | undefined })
    return { value: { ...run, isStdoutTruncated: false, isStderrTruncated: false } }
  })
  return state
}

declare function setTimeout(fn: () => void, ms: number): unknown

async function settled() {
  for (let i = 0; i < 20; i++) await new Promise<void>(resolve => setTimeout(resolve, 10))
}

test('at session start the cost is read with the quota point and published, side-panel or not', async ($, on) => {
  const calls: { argv: string[]; env?: Record<string, string> }[] = []
  const state = engine(on, { exitCode: 0, stdout: JSON.stringify(RAW), stderr: '' }, calls)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await settled()
  expect(calls[0]?.argv.slice(2)).toEqual(['pane', '--session', 'abc-1', '--transcript', '/t/abc-1.jsonl', '--json'])
  expect(calls[0]?.env?.COLLECT_USAGE_QUOTA).toBe(`12.5 ${Date.parse('2026-12-07T00:00:00Z') / 1000}`)
  expect(calls[0]?.env?.SESSION_LABELS_CLI).toBe('') // peers absent: no lookup on the Python side
  expect(calls[0]?.env?.TASK_STATUS_CLI).toBe('')
  expect(calls[0]?.env?.CLAUDE_PLUGIN_OPTION_COSTAS).toBe('subscription') // options of plugin.json, for options.py
  expect((state.get('collect-usage/usage') as { task?: { total: { text: string } } }).task?.total.text).toBe('0.81 €')
})

test('a broken output is published as an error', async ($, on) => {
  const state = engine(on, { exitCode: 1, stdout: '', stderr: 'Traceback: boom' }, [])
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await settled()
  expect(state.get('collect-usage/usage')).toEqual({ error: 'collect_usage.py pane: Traceback: boom' })
})

function startHook(pluginBackup?: { register: (args: unknown) => Promise<void> }) {
  const hooks: Record<string, (...args: never[]) => Promise<unknown>> = {}
  register(((name: string, fn: never) => void (hooks[name] = fn)) as never, {} as never)
  const $ = {
    plugin: { root: '/p' },
    session: { id: async () => 'abc-1', info: async () => ({ transcriptPath: '/t/abc-1.jsonl' }), usage: async () => ({ rateLimits: [] }) },
    state: { get: async () => ({ value: undefined }), set: async () => ({}) },
    process: { run: async () => ({ exitCode: 0, stdout: JSON.stringify({ unknown: [] }), stderr: '' }) },
    sessionLabels: { cli: () => '/sl' },
    taskStatus: { cli: () => '/ts' },
    panel: { section: async () => {}, remove: async () => {} },
    ...(pluginBackup ? { pluginBackup } : {}),
  }
  return () => hooks['session.start']!($ as never, {} as never, (async () => ({})) as never)
}

test('session start registers to plugin-backup after session-labels, not awaited, errors swallowed', async () => {
  const calls: unknown[] = []
  let isDone = false
  let release: () => void = () => {}
  const gate = new Promise<void>(resolve => (release = resolve))
  const start = startHook({
    register: async args => {
      calls.push(args)
      await gate
      isDone = true
      throw new Error('boom')
    },
  })
  await start()
  expect(isDone).toBe(false) // returned before the registration ended
  release()
  await settled()
  expect(isDone).toBe(true)
  expect(calls).toEqual([{ name: 'collect-usage', cli: '/p/bin/collect-usage', after: ['session-labels'] }])
})

test('session start works without plugin-backup', async () => {
  await startHook()()
  await settled()
})

test('cli() of the peers answering a promise gives a plain env to process.run', async () => {
  const envs: Record<string, unknown>[] = []
  const $ = {
    plugin: { root: '/p' },
    session: { id: async () => 'abc-1', info: async () => ({ transcriptPath: '/t/abc-1.jsonl' }), usage: async () => ({ rateLimits: [] }) },
    state: { get: async () => ({ value: undefined }), set: async () => ({}) },
    // the engine clones the arguments: a promise in them is refused
    process: {
      run: async (_argv: string[], opts: { env: Record<string, unknown> }) => {
        envs.push(structuredClone(opts).env)
        return { exitCode: 0, stdout: JSON.stringify({ unknown: [] }), stderr: '' }
      },
    },
    sessionLabels: { cli: async () => '/sl' },
    taskStatus: { cli: async () => '/ts' },
    panel: { section: async () => {}, remove: async () => {} },
  }
  await refresh($ as never)
  expect(envs.length).toBe(1)
  expect([envs[0]!.SESSION_LABELS_CLI, envs[0]!.TASK_STATUS_CLI]).toEqual(['/sl', '/ts'])
})
