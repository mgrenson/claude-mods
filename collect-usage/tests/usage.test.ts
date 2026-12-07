import { expect, test } from 'claude-code/testing'
import type { TestBody } from 'claude-code/testing'

import { fromOptions, refresh, register, sectionOf, withText } from '../hooks/register'
import type { Display } from '../hooks/register'

// What collect_usage.py pane prints for a task, quota ratio calibrated.
const RAW = {
  session: { eur: 1.4, pct: 0.524, subEur: 0.0265 },
  task: {
    key: 'shared/composants-usage',
    total: { eur: 43.04, pct: 16.092, subEur: 0.8138 },
    orchestrator: 40.03,
    agents: 3.01,
    phases: [
      { key: 'analysis', label: 'Analysis', eur: 2.46, pct: 0.921, subEur: 0.0466, orchestrator: 2.45, agents: 0.01 },
      { key: 'implementation', label: 'Implementation', eur: 40.57, pct: 15.171, subEur: 0.7654, orchestrator: 37.57, agents: 3 },
      { key: '_none', label: 'No active phase', extra: true, eur: 0.01, pct: 0.004, subEur: 0.0002, orchestrator: 0.01, agents: 0 },
    ],
  },
  ratio: { usdPerPct: 2.9164, pct: 70 },
  unknown: ['mystery'],
}

test('amounts get their text: % of quota and € of subscription once calibrated, else € API', () => {
  const usage = withText(RAW)
  expect(usage.session?.text).toBe('0.5 % · 0.03 €')
  expect(usage.task?.total.text).toBe('16 % · 0.81 €')
  expect(usage.task?.phases.map(phase => phase.text)).toEqual(['0.9 % · 0.05 €', '15 % · 0.77 €', '<0.1 % · <0.01 €'])
  expect(withText({ session: { eur: 1.234 }, unknown: [] })).toEqual({ session: { eur: 1.234, text: '1.23 € API' }, unknown: [] })
})

test('zone cost: phases out of the task, total, session, ratio, models without a price', () => {
  const section = sectionOf(withText(RAW))
  expect(section.zone).toBe('cost')
  expect(section.blocks).toEqual([
    {
      type: 'rows',
      rows: [
        { text: '  No active phase', tone: 'dim', value: '<0.1 % · <0.01 €' },
        { text: 'Task', isBold: true, value: '≈ 16 % · 0.81 €' },
        { text: 'Session', tone: 'dim', value: '≈ 0.5 % · 0.03 €' },
      ],
    },
    { type: 'text', text: '1 % of quota ≈ 2.92 $ API (measured over 70 %)', tone: 'dim' },
    { type: 'text', text: 'No price for mystery (prices.yaml)', tone: 'warning' },
  ])
  expect(section.inline).toEqual({ zone: 'line', blocks: [{ type: 'text', text: '≈ 16 % · 0.81 €', tone: 'dim' }] })
})

test('options: each part of an amount on its own; € API when nothing else can be shown', () => {
  const only = (options: Partial<Display>) => withText(RAW, { showWeeklyPct: false, showSeatCost: false, showApiCost: false, ...options }).task?.total.text
  expect(only({ showWeeklyPct: true })).toBe('16 %')
  expect(only({ showSeatCost: true })).toBe('0.81 €')
  expect(only({ showApiCost: true })).toBe('43.04 € API')
  expect(only({})).toBe('43.04 € API')
  expect(only({ showWeeklyPct: true, showSeatCost: true, showApiCost: true })).toBe('16 % · 0.81 € · 43.04 € API')
  // € API only: no quota ratio line.
  const api: Display = { showWeeklyPct: false, showSeatCost: false, showApiCost: true }
  const euro = sectionOf(withText(RAW, api), api)
  expect(euro.blocks[0]).toEqual({
    type: 'rows',
    rows: [
      { text: '  No active phase', tone: 'dim', value: '0.01 € API' },
      { text: 'Task', isBold: true, value: '≈ 43.04 € API' },
      { text: 'Session', tone: 'dim', value: '≈ 1.40 € API' },
    ],
  })
  expect(euro.blocks.some(block => block.type === 'text' && block.text.startsWith('1 % of quota'))).toBe(false)
  expect(fromOptions({ showApiCost: true, eurPerUsd: 0.9 })).toEqual({
    display: { showWeeklyPct: true, showSeatCost: true, showApiCost: true },
    env: { CLAUDE_PLUGIN_OPTION_SHOWAPICOST: 'true', CLAUDE_PLUGIN_OPTION_EURPERUSD: '0.9' },
  })
})

test('without a task: the session only, nothing inline; an error is shown', () => {
  const section = sectionOf(withText({ session: { eur: 2 }, unknown: [] }))
  expect(section.blocks).toEqual([{ type: 'rows', rows: [{ text: 'Session', tone: 'dim', value: '≈ 2.00 € API' }] }])
  expect(section.inline).toBeUndefined()
  expect(sectionOf({ error: 'boom' }).blocks).toEqual([{ type: 'text', text: 'boom', tone: 'error' }])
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
  expect(calls[0]?.env?.CLAUDE_PLUGIN_OPTION_EURPERUSD).toBe('0.917') // options of plugin.json, for options.py
  expect((state.get('collect-usage/usage') as { task?: { total: { text: string } } }).task?.total.text).toBe('16 % · 0.81 €')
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
