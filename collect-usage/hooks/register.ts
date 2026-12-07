import type { EngineInterface, PluginOptions, Register } from 'claude-code'

import type { Amount, PanelBlock, PanelSection, PanelText, UsagePane } from '../types'

// Read by any plugin with $.state.get({ plugin: 'collect-usage', key: 'usage' }), followed by a state.set hook.
const USAGE = { plugin: 'collect-usage', key: 'usage' } as const
// Contribution to the zone `cost` of side-panel.
const SECTION = 'usage'
// A Bash command that may change the task of the session, its phases or the journal.
const COMMAND = /\b(task-status|collect-usage)\b/

/** Display options (userConfig of plugin.json, defaults filled in by the engine). */
export type Display = { showWeeklyPct: boolean; showSeatCost: boolean; showApiCost: boolean }
const DISPLAY: Display = { showWeeklyPct: true, showSeatCost: true, showApiCost: false }

// Module state: starts over on a reload.
let display: Display = DISPLAY
let optionEnv: Record<string, string> = {} // options for the scripts, as CLAUDE_PLUGIN_OPTION_<KEY> (options.py)
let isReading = false
let isAgain = false
let pushed = '' // JSON of the section pushed last ('' : none since the load)

// side-panel adds $.panel (validate refuses to read it as a value): one soft call tells, once per module load.
let isPanel: Promise<boolean> | undefined
async function hasPanel($: EngineInterface): Promise<boolean> {
  isPanel ??= (async () => {
    try {
      await $.panel.remove({ id: 'collect-usage-probe' })
      return true
    } catch {
      return false
    }
  })()
  return isPanel
}

// Weekly quota point for the $ / % ratio (quota.py): "<percent used> <reset epoch>", empty off a subscription.
async function quotaEnv($: EngineInterface): Promise<Record<string, string>> {
  try {
    const week = (await $.session.usage()).rateLimits.find(limit => limit.kind === 'seven_day')
    const reset = week?.resetsAt ? Math.round(Date.parse(week.resetsAt) / 1000) : NaN
    return { COLLECT_USAGE_QUOTA: week && !Number.isNaN(reset) ? `${week.percentUsed} ${reset}` : '' }
  } catch {
    return { COLLECT_USAGE_QUOTA: '' }
  }
}

// CLIs of session-labels and task-status for the Python side: the ones of the installed plugins, given by their APIs
// ('' when one is missing: no lookup on the Python side).
// Awaited: a call on another plugin's noun may answer a promise; anything but a string -> '' (no peer).
async function peerCli(get: () => string | Promise<string>): Promise<string> {
  try {
    const cli: unknown = await get()
    return typeof cli === 'string' ? cli : ''
  } catch {
    return ''
  }
}

type Raw = Omit<UsagePane, 'session' | 'task'> & {
  session?: Omit<Amount, 'text'>
  task?: Omit<NonNullable<UsagePane['task']>, 'total' | 'phases'> & {
    total: Omit<Amount, 'text'>
    phases: (Omit<NonNullable<UsagePane['task']>['phases'][number], 'text'>)[]
  }
}

/** The amounts of `collect_usage.py pane` with their text (% of quota, € of subscription, € API, after the options). */
export function withText(raw: Raw, options: Display = DISPLAY): UsagePane {
  const usage: UsagePane = { ...raw, session: undefined, task: undefined }
  const text = (value: { eur: number; pct?: number; subEur?: number }) => amount(value, options)
  if (raw.session) usage.session = { ...raw.session, text: text(raw.session) }
  if (raw.task) {
    usage.task = {
      ...raw.task,
      total: { ...raw.task.total, text: text(raw.task.total) },
      phases: raw.task.phases.map(phase => ({ ...phase, text: text(phase) })),
    }
  }
  if (!usage.session) delete usage.session
  if (!usage.task) delete usage.task
  return usage
}

async function readUsage($: EngineInterface): Promise<UsagePane> {
  const { transcriptPath } = await $.session.info()
  const argv = ['python3', `${$.plugin.root}/collect_usage.py`, 'pane', '--session', await $.session.id(), '--transcript', transcriptPath, '--json']
  const peers = { SESSION_LABELS_CLI: await peerCli(() => $.sessionLabels.cli()), TASK_STATUS_CLI: await peerCli(() => $.taskStatus.cli()) }
  const run = await $.process.run(argv, { timeoutMs: 45_000, env: { ...optionEnv, ...peers, ...(await quotaEnv($)) } })
  try {
    if (run.exitCode !== 0 || !run.stdout.trim()) throw new Error('no output')
    return withText(JSON.parse(run.stdout) as Raw, display)
  } catch {
    return { error: `collect_usage.py pane: ${(run.stderr || run.stdout).slice(0, 300)}` }
  }
}

// Reads the cost (quota point and collection on the way, panel or not), publishes it when it changed and pushes its
// section; calls made while it runs are grouped into one more read.
export async function refresh($: EngineInterface): Promise<UsagePane | undefined> {
  if (isReading) {
    isAgain = true
    return undefined
  }
  isReading = true
  let usage: UsagePane = {}
  try {
    do {
      isAgain = false
      usage = await readUsage($)
      const previous = (await $.state.get(USAGE)).value
      if (JSON.stringify(previous) !== JSON.stringify(usage)) await $.state.set(USAGE, usage)
      if (await hasPanel($)) await push($, sectionOf(usage, display))
    } while (isAgain)
  } finally {
    isReading = false
  }
  return usage
}

async function push($: EngineInterface, section: PanelSection): Promise<void> {
  const json = JSON.stringify(section)
  if (json === pushed) return
  try {
    await $.panel.section(section)
    pushed = json
  } catch {
    // side-panel gone: nothing to show
  }
}

/**
 * Zone `cost`: phases out of the task, total of the task, cost of the session, quota ratio (when an amount uses it),
 * models without a price; inline (line): `≈ total` of the task.
 */
export function sectionOf(usage: UsagePane, options: Display = DISPLAY): PanelSection {
  const section: PanelSection = { id: SECTION, zone: 'cost', order: 0, blocks: [] }
  if (usage.error) {
    section.blocks.push({ type: 'text', text: usage.error, tone: 'error' })
    return section
  }
  const rows: (PanelText & { value: string })[] = []
  const task = usage.task
  const inQuota = Boolean(usage.ratio) && (options.showWeeklyPct || options.showSeatCost)
  if (task) {
    rows.push(...task.phases.filter(phase => phase.extra).map(phase => ({ text: `  ${phase.label}`, tone: 'dim' as const, value: phase.text })))
    rows.push({ text: 'Task', isBold: true, value: `≈ ${task.total.text}` })
  }
  if (usage.session) rows.push({ text: 'Session', tone: 'dim', value: `≈ ${usage.session.text}` })
  if (rows.length) section.blocks.push({ type: 'rows', rows })
  if (inQuota) {
    const { usdPerPct, pct } = usage.ratio!
    section.blocks.push({ type: 'text', text: `1 % of quota ≈ ${usdPerPct.toFixed(2)} $ API (measured over ${pct} %)`, tone: 'dim' })
  }
  if (usage.unknown?.length) section.blocks.push({ type: 'text', text: `No price for ${usage.unknown.join(', ')} (prices.yaml)`, tone: 'warning' })
  // Above the prompt: only with a task (a session without one shows nothing there).
  if (task) section.inline = { zone: 'line', blocks: [{ type: 'text', text: `≈ ${task.total.text}`, tone: 'dim' } satisfies PanelBlock] }
  return section
}

/** Display options and the environment of the scripts from the plugin options. */
export function fromOptions(options: PluginOptions | undefined): { display: Display; env: Record<string, string> } {
  const values = options ?? {}
  const env = Object.fromEntries(Object.entries(values).map(([key, value]) => [`CLAUDE_PLUGIN_OPTION_${key.toUpperCase()}`, String(value)]))
  const flag = (key: keyof Display) => (typeof values[key] === 'boolean' ? (values[key] as boolean) : DISPLAY[key])
  return { display: { showWeeklyPct: flag('showWeeklyPct'), showSeatCost: flag('showSeatCost'), showApiCost: flag('showApiCost') }, env }
}

export const register: Register = (on, options) => {
  ;({ display, env: optionEnv } = fromOptions(options))
  on('session.start', async ($, e, next) => {
    const started = await next(e)
    void refresh($)
    // Backup by plugin-backup (types/index.d.ts): not awaited, errors swallowed; without plugin-backup nothing happens.
    // Its import reads the labels: session-labels is restored first.
    void (async () => {
      try {
        await $.pluginBackup.register({ name: 'collect-usage', cli: `${$.plugin.root}/bin/collect-usage`, after: ['session-labels'] })
      } catch {
        // plugin-backup missing or failing: not backed up
      }
    })()
    return started
  })

  on('turn.complete', async ($, e, next) => {
    const done = await next(e)
    void refresh($)
    return done
  })

  on('tool.call', async ($, e, next) => {
    const ran = await next(e)
    if (e.tool === 'Bash' && 'command' in e && COMMAND.test(String(e.command))) void refresh($)
    return ran
  })

  // The task of the session follows its label task (session-labels); the split of _unknown follows the phases (task-status).
  on('state.set', async ($, e, next) => {
    const set = await next(e)
    const write = e as { plugin?: string; key?: string; value?: unknown; previous?: unknown }
    const isTask = write.plugin === 'session-labels' && write.key === 'now' && pick(write.previous, 'labels', 'task') !== pick(write.value, 'labels', 'task')
    const isPhases = write.plugin === 'task-status' && write.key === 'pane' && phaseStates(write.previous) !== phaseStates(write.value)
    if (isTask || isPhases) void refresh($)
    return set
  })
}

function pick(value: unknown, ...path: string[]): string {
  let at = value as Record<string, unknown> | undefined
  for (const key of path) at = at?.[key] as Record<string, unknown> | undefined
  return String(at ?? '')
}

function phaseStates(pane: unknown): string {
  const phases = (pane as { task?: string; phases?: { key: string; state: string }[] } | undefined) ?? {}
  return `${phases.task ?? ''}:${(phases.phases ?? []).map(phase => `${phase.key}=${phase.state}`).join(',')}`
}

export function euros(value: number): string {
  return value > 0 && value < 0.01 ? '<0.01 €' : `${value.toFixed(2)} €`
}

function percent(value: number): string {
  if (value > 0 && value < 0.1) return '<0.1 %'
  return `${value < 10 ? value.toFixed(1) : value.toFixed(0)} %`
}

// The parts wanted among "% of the weekly quota · € of subscription · € API" (the first two once calibrated);
// € API when no other part is shown.
function amount(value: { eur: number; pct?: number; subEur?: number }, options: Display): string {
  const isCalibrated = value.pct !== undefined
  const parts = [
    isCalibrated && options.showWeeklyPct && percent(value.pct!),
    isCalibrated && options.showSeatCost && euros(value.subEur ?? 0),
  ].filter((one): one is string => Boolean(one))
  if (options.showApiCost || !parts.length) parts.push(`${euros(value.eur)} API`)
  return parts.join(' · ')
}
