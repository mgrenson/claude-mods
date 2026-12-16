import type { EngineInterface, PluginOptions, Register } from 'claude-code'

import type { PanelBlock, PanelItem, PanelSection, PanelText, PanelTone, PhaseState, TaskPane, TaskUsage } from '../types'

// Read by any plugin with $.state.get({ plugin: 'task-status', key: 'pane' }), followed by a state.set hook.
const PANE = { plugin: 'task-status', key: 'pane' } as const
// Cost of the task, published by collect-usage; read without a dependency: absent, no cost on the phases.
const COST = { plugin: 'collect-usage', key: 'usage' } as const
// PR of the session, published by github-link, read without a dependency: its state goes to the phases of the github mapping.
const GH = { plugin: 'github-link', key: 'pr' } as const
// Title of the session, published by session-labels, read without a dependency: the task title is shown only without it.
const NOW = { plugin: 'session-labels', key: 'now' } as const
// Sections held by side-panel, read without a dependency: one lost there (swapped conversation) is pushed again.
const SECTIONS = { plugin: 'side-panel', key: 'sections' } as const
// After a swapped conversation, read once more: its labels are noted, and a section lost meanwhile comes back.
const LOAD_RETRY_MS = 3_000
// A Bash command that may change the task of the session or its state.
const STATUS_COMMAND = /\btask-status\b/
// Contributions to the zones of side-panel, all removed when the session has no task.
const IDS = ['task-head', 'task-links', 'task-status', 'task-pills', 'task-next', 'task-details'] as const

const ICONS: Record<PhaseState, string> = { done: '✓', active: '◆', todo: '○', ko: '✗', skipped: '–' }
const TONES: Record<PhaseState, PanelTone> = { done: 'success', active: 'active', todo: 'inactive', ko: 'error', skipped: 'inactive' }
const STATES = ['ok', 'done', 'ko', 'skip', 'skipped', 'active', 'start', 'todo', 'reset']
const USAGE = 'Usage: /task [use <file|key>|none] [<phase> ok|ko|skip|active|todo]'
const NO_TASK = 'No task for this session: /task use <file|key>.'

/** Display options (userConfig of plugin.json, defaults filled in by the engine). */
export type Display = {
  barScale: 'same' | 'amount'
  showAgentSplit: boolean
  showPills: boolean
  showNext: boolean
  showLinks: boolean
  showDescription: boolean
}
const DISPLAY: Display = { barScale: 'same', showAgentSplit: true, showPills: true, showNext: true, showLinks: true, showDescription: true }

// Module state: starts over on a reload.
let display: Display = DISPLAY
let isReading = false
let isAgain = false
let pushed = new Set<string>()
let pushedJson = '' // sections pushed last ('': none since the load)
let watched: string | undefined // JSON of the {ref, repo} given to github-link last (undefined: none since the load)

// side-panel adds $.panel (validate refuses to read it as a value): one soft call tells, once per module load.
let isPanel: Promise<boolean> | undefined
async function hasPanel($: EngineInterface): Promise<boolean> {
  isPanel ??= (async () => {
    try {
      await $.panel.remove({ id: 'task-status-probe' })
      return true
    } catch {
      return false
    }
  })()
  return isPanel
}

// CLI of session-labels for the Python side: the one of the installed plugin, given by its API ('' when it is
// missing: no lookup on the Python side). Awaited: a call on another plugin's noun may answer a promise.
async function sessionLabelsCli($: EngineInterface): Promise<string> {
  try {
    const cli: unknown = await $.sessionLabels.cli()
    return typeof cli === 'string' ? cli : ''
  } catch {
    return ''
  }
}

async function runCli($: EngineInterface, args: string[]): Promise<{ isOk: boolean; out: string }> {
  const session = await $.session.id()
  const argv = ['python3', `${$.plugin.root}/task_status.py`, ...args, '--session', session]
  const env = { SESSION_LABELS_CLI: await sessionLabelsCli($) }
  const run = await $.process.run(argv, { timeoutMs: 30_000, cwd: await $.session.cwd(), env })
  return { isOk: run.exitCode === 0, out: (run.exitCode === 0 ? run.stdout : run.stderr || run.stdout).trim() }
}

async function readPane($: EngineInterface): Promise<TaskPane> {
  const run = await runCli($, ['pane', '--json'])
  if (!run.isOk) return { error: run.out.slice(0, 300) }
  try {
    return JSON.parse(run.out || '{}') as TaskPane
  } catch {
    return { error: `task-status pane: ${run.out.slice(0, 300)}` }
  }
}

// Reads the pane, publishes it when it changed, gives its PR to github-link and pushes its sections to side-panel; each
// consumer missing is skipped, never the publishing. Calls made while it runs are grouped into one more read.
export async function refresh($: EngineInterface): Promise<TaskPane | undefined> {
  if (isReading) {
    isAgain = true
    return undefined
  }
  isReading = true
  let pane: TaskPane = {}
  try {
    do {
      isAgain = false
      pane = await readPane($)
      const previous = (await $.state.get(PANE)).value
      if (JSON.stringify(previous) !== JSON.stringify(pane)) await $.state.set(PANE, pane)
      if (await hasPanel($)) await push($, sectionsOf(pane, await readUsage($), await hasGithubPr($), display, await sessionTitle($)))
      await watch($, pane.task ? pane.pr ?? '' : '', pane.task ? pane.repo ?? '' : '')
    } while (isAgain)
  } finally {
    isReading = false
  }
  return pane
}

/**
 * A swapped conversation (`session.load`: /clear, /resume, /branch, /rewind): another session id with its own labels
 * -> the pane is read again, its sections pushed and its PR given again (the caches of this load were for the session left).
 */
async function reload($: EngineInterface): Promise<void> {
  pushedJson = ''
  watched = undefined
  await refresh($)
  await applyGithub($, await readGithubPr($))
}

// The PR and the repo of the task: github-link follows them (soft call: no github-link, no GitHub state).
async function watch($: EngineInterface, ref: string, repo: string): Promise<void> {
  const key = JSON.stringify([ref, repo])
  if (key === watched) return
  try {
    await $.githubLink.watch({ source: 'task-status', ...(ref ? { ref } : {}), ...(repo ? { repo } : {}) })
  } catch {
    // no github-link
  }
  watched = key
}

type GithubPr = { ref: string; via: string } | null | undefined

async function readGithubPr($: EngineInterface): Promise<GithubPr> {
  return ((await $.state.get(GH as never)) as { value?: GithubPr }).value
}

// github-link shows the PR itself: the link of the task is drawn only without it.
async function sessionTitle($: EngineInterface): Promise<string> {
  const now = ((await $.state.get(NOW as never)) as { value?: { title?: unknown } }).value
  return typeof now?.title === 'string' ? now.title : ''
}

async function hasGithubPr($: EngineInterface): Promise<boolean> {
  return Boolean(await readGithubPr($))
}

// The state of the PR, applied to the task when it was found for it (a ref, or the folder given by a plugin; not the cwd).
async function applyGithub($: EngineInterface, pr: GithubPr): Promise<void> {
  if (!pr || pr.via === 'cwd') return
  const ran = await runCli($, ['github', '--json', JSON.stringify(pr)])
  if (ran.isOk && ran.out.startsWith('changed')) void refresh($)
  else void repush($)
}

async function readUsage($: EngineInterface): Promise<TaskUsage | undefined> {
  return ((await $.state.get(COST as never)) as { value?: TaskUsage }).value
}

// The cost changed: the phases are drawn again from the pane published (not read again).
async function repush($: EngineInterface): Promise<void> {
  if (!(await hasPanel($))) return
  const pane = (await $.state.get(PANE)).value
  if (pane) await push($, sectionsOf(pane, await readUsage($), await hasGithubPr($), display, await sessionTitle($)))
}

// Whether side-panel still holds these sections: the same content is skipped only then.
async function isHeld($: EngineInterface, sections: PanelSection[]): Promise<boolean> {
  const held = (await $.state.get(SECTIONS as never)) as { value?: { value?: PanelSection[] } }
  const ids = new Set((held.value?.value ?? []).map(one => one.id))
  return sections.every(one => ids.has(one.id))
}

// Pushes the sections when they changed or side-panel lost one (all of them after a reload: nothing pushed yet), removes the ones gone.
async function push($: EngineInterface, sections: PanelSection[]): Promise<void> {
  const json = JSON.stringify(sections)
  if (json === pushedJson && (await isHeld($, sections))) return
  const ids = new Set(sections.map(one => one.id))
  try {
    for (const one of sections) await $.panel.section(one)
    for (const id of pushed) if (!ids.has(id)) await $.panel.remove({ id })
    pushed = ids
    pushedJson = json
  } catch {
    // side-panel gone: nothing to show
  }
}

// KO in red, your turn in orange, waiting for someone else in pink.
function badgeTone(badge: string): PanelTone {
  if (badge.startsWith('KO')) return 'error'
  if (badge.startsWith('Your turn')) return 'warning'
  if (badge === 'Done') return 'success'
  if (badge === 'Not started') return 'inactive'
  return 'pink'
}

/**
 * The contributions of a task to the zones of side-panel (head, links, status, next, details); none without a task.
 * With the cost of the task (`usage`, same task): amount and bar (orchestrator / agents) on each phase, legend above.
 * `hasGithubPr`: github-link shows the PR, no link of the task. `options`: what is shown (plugin options). `title`: title of the
 * session; the pane shows one title only, the task title when the session has none.
 */
export function sectionsOf(pane: TaskPane, usage?: TaskUsage, hasGithubPr = false, options: Display = DISPLAY, title = ''): PanelSection[] {
  if (pane.error) return [{ id: 'task-head', zone: 'head', order: 0, blocks: [{ type: 'text', text: pane.error, tone: 'error' }] }]
  if (!pane.task) return []
  const phases = pane.phases ?? []
  const done = pane.done ?? 0
  const total = pane.total ?? phases.length
  const badges = options.showPills ? (pane.badges ?? []) : []
  const count = `${done}/${total}`
  const cost = usage?.task?.key === pane.task ? usage.task : undefined
  const costs = new Map((cost?.phases ?? []).map(one => [one.key, one]))
  const items = phases.map(phase => {
    const notes: PanelText[] = []
    if (phase.passes > 1) notes.push({ text: `×${phase.passes}`, tone: 'warning' })
    if (phase.waiting) notes.push({ text: phase.waiting, tone: badgeTone(phase.waiting) })
    const isStrong = phase.state === 'active' || phase.state === 'ko'
    const item: PanelItem = { icon: ICONS[phase.state], text: phase.label, tone: TONES[phase.state], isBold: isStrong || undefined, notes }
    const spent = costs.get(phase.key)
    if (spent) {
      item.value = spent.text
      item.bar = options.showAgentSplit
        ? [{ value: spent.orchestrator, tone: 'accent' }, { value: spent.agents, tone: 'lavender' }]
        : [{ value: spent.orchestrator + spent.agents, tone: 'accent' }]
    }
    return item
  })
  // Waits and active phases are shown on the phases: docked, the pills keep KO and the rest (waiting without an active phase...).
  const activeLabels = phases.filter(phase => phase.state === 'active').map(phase => phase.label).join(' + ')
  const onPhases = new Set([activeLabels, 'Done', 'Not started', ...phases.map(phase => phase.waiting ?? '')].filter(Boolean))
  const pills = badges.filter(badge => !onPhases.has(badge)).map(text => ({ text, tone: badgeTone(text) }))
  const active = phases.filter(phase => phase.state === 'active').length

  const head: PanelBlock[] = title ? [] : [{ type: 'heading', text: pane.title || pane.task }]
  if (pane.closed) head.push({ type: 'meta', items: [`closed ${pane.closed.slice(0, 10)}`] })
  if (pane.warning) head.push({ type: 'text', text: pane.warning, tone: 'warning' })
  const sections: PanelSection[] = [
    ...(head.length ? [{ id: 'task-head', zone: 'head', order: 0, blocks: head }] : []),
    {
      id: 'task-status',
      zone: 'status',
      order: 0,
      blocks: [
        { type: 'pills', pills, right: count, empty: done >= total ? { text: 'Done', tone: 'success' } : { text: ' ' } },
        { type: 'progress', segments: [{ value: done, tone: 'success' }, { value: active, tone: 'active' }], total: Math.max(1, total) },
        ...(costs.size ? [legend(cost!.total.text, options.showAgentSplit)] : []),
        { type: 'items', items, leaders: true, ...(options.barScale === 'amount' ? { barScale: 'amount' as const } : {}) },
      ],
      inline: { zone: 'top', blocks: [{ type: 'items', items: items.map(({ notes: _notes, value: _value, bar: _bar, ...item }) => item) }] },
    },
  ]
  if (options.showPills) {
    sections.push({
      id: 'task-pills',
      zone: 'status',
      order: 1,
      blocks: [],
      inline: { zone: 'line', blocks: [{ type: 'pills', pills: badges.map(text => ({ text, tone: badgeTone(text) })), right: count }] },
    })
  }
  if (pane.prUrl && !hasGithubPr && options.showLinks) {
    const text = (pane.pr ?? '').replace(/^[^/]*\/(.*)#/, '$1 #') || 'PR'
    sections.push({
      id: 'task-links',
      zone: 'links',
      order: 10,
      blocks: [{ type: 'rows', rows: [{ text: 'PR', tone: 'dim', value: text.replace(/^.* #/, '#'), href: pane.prUrl }] }],
      inline: { zone: 'line', blocks: [{ type: 'links', links: [{ label: 'PR', href: pane.prUrl, text }] }] },
    })
  }
  if (pane.next && options.showNext) {
    const next: PanelBlock = { type: 'callout', title: 'Next action', text: pane.next, tone: 'accent' }
    sections.push({ id: 'task-next', zone: 'next', order: 0, blocks: [next], inline: { zone: 'bottom', blocks: [{ ...next, title: 'Next' }] } })
  }
  if (pane.description && options.showDescription) {
    sections.push({ id: 'task-details', zone: 'details', order: 0, title: 'Description', blocks: [{ type: 'text', text: pane.description, tone: 'dim' }] })
  }
  return sections
}

function legend(total: string, isSplit: boolean): PanelBlock {
  const keys: PanelText[] = isSplit ? [{ text: 'orchestrator', tone: 'accent' }, { text: 'agents', tone: 'lavender' }] : []
  return { type: 'legend', text: `≈ ${total}`, keys }
}

/** Display options from the plugin options (a missing or wrong value keeps its default). */
export function fromOptions(options: PluginOptions | undefined): Display {
  const values = (options ?? {}) as Record<string, unknown>
  const flag = (key: Exclude<keyof Display, 'barScale'>) => (typeof values[key] === 'boolean' ? (values[key] as boolean) : DISPLAY[key])
  return {
    barScale: values.barScale === 'amount' ? 'amount' : 'same',
    showAgentSplit: flag('showAgentSplit'),
    showPills: flag('showPills'),
    showNext: flag('showNext'),
    showLinks: flag('showLinks'),
    showDescription: flag('showDescription'),
  }
}

/** /task: summary, `use <file|key>|none`, or `<phase> <state>` (the phase may be two words). */
export async function taskCommand($: EngineInterface, input: string): Promise<{ text: string }> {
  const args = input.trim().split(/\s+/).filter(Boolean)
  let ran: { isOk: boolean; out: string } | undefined
  let phase = ''
  if (args[0] === 'use') {
    if (args.length !== 2) return { text: USAGE }
    ran = await runCli($, ['use', args[1]!])
  } else if (args.length === 1 || args.length > 3) {
    return { text: USAGE }
  } else if (args.length > 1) {
    const state = args.at(-1)!.toLowerCase()
    if (!STATES.includes(state)) return { text: USAGE }
    phase = args.slice(0, -1).join(' ')
    ran = await runCli($, ['set', `${phase}=${state}`, '--origin', 'me'])
  }
  if (ran && !ran.isOk) return { text: ran.out.replace(/^task-status: /, '') || USAGE }
  const pane = (await refresh($)) ?? (await readPane($))
  if (pane.error) return { text: pane.error }
  const warning = pane.warning ? ` (warning: ${pane.warning})` : ''
  if (!pane.task) return { text: args[0] === 'use' ? 'No task for this session any more.' : NO_TASK }
  const open = (await hasPanel($)) ? ' (/panel to open it)' : ''
  if (!phase) {
    const where = pane.file || pane.task
    const next = pane.next ? `; next: ${pane.next}` : ''
    return { text: `${pane.title} (${where}): ${pane.done}/${pane.total}, ${(pane.badges ?? []).join(', ')}${next}${warning}${open}` }
  }
  const words = phase.toLowerCase().replace(/[\s_]+/g, '-')
  const set = (pane.phases ?? []).find(one => one.key.startsWith(words) || one.label.toLowerCase().replace(/\s+/g, '-').startsWith(words))
  return { text: (set ? `${set.label}: ${set.state} (task-status)` : `${phase}: set (task-status)`) + warning + open }
}

export const register: Register = (on, options) => {
  display = fromOptions(options)
  // API for the plugins that extend task-status (types/index.d.ts): a folder of profiles, kept in the base.
  on('engine.create', async ($, e, next) => {
    const beneath = await next(e)
    const given = new Map<string, string>() // source -> dir already written by this load
    const profiles = async (args: { source: string; dir: string }) => {
      if (given.get(args.source) === args.dir) return
      const argv = ['python3', `${beneath.plugin.root}/task_status.py`, 'profiles', '--source', args.source, '--dir', args.dir]
      const run = await beneath.process.run(argv, { timeoutMs: 30_000 })
      if (run.exitCode !== 0) throw new Error(`task-status profiles: ${(run.stderr || run.stdout).trim().slice(0, 300)}`)
      given.set(args.source, args.dir)
    }
    return { ...beneath, taskStatus: { profiles, cli: () => `${beneath.plugin.root}/bin/task-status` } }
  })

  on('session.start', async ($, e, next) => {
    const started = await next(e)
    // The resolver of task-status, given to session-labels (kept in its base; priority 10: before the others). Its
    // labels (task, file, phase, pass) are written by session-labels with the origin task-status, the name of the
    // command file (bin/task-status). Not awaited: the call runs the session-labels CLI (a base write).
    void (async () => {
      try {
        await $.sessionLabels.resolvers({ source: 'task-status', path: `${$.plugin.root}/bin/task-status`, priority: 10 })
      } catch {
        // session-labels missing or failing: its own errors show there
      }
    })()
    await $.command.register({
      name: 'task',
      description: 'Summary of the task of the session, give it a task (file or key), or set a phase state',
      argumentHint: '[use <file|key>|none] [<phase> ok|ko|skip|active|todo]',
    })
    void refresh($).then(async () => applyGithub($, await readGithubPr($)))
    // Backup by plugin-backup (types/index.d.ts): not awaited, errors swallowed; without plugin-backup nothing happens.
    void (async () => {
      try {
        await $.pluginBackup.register({ name: 'task-status', cli: `${$.plugin.root}/bin/task-status` })
      } catch {
        // plugin-backup missing or failing: not backed up
      }
    })()
    return started
  })

  on('session.load', async ($, e, next) => {
    const loaded = await next(e)
    if (!loaded.skip) {
      void reload($)
      void $.clock.sleep(LOAD_RETRY_MS).then(() => refresh($))
    }
    return loaded
  })

  on('turn.complete', async ($, e, next) => {
    const done = await next(e)
    void refresh($)
    return done
  })

  on('tool.call', async ($, e, next) => {
    const ran = await next(e)
    if (e.tool === 'Bash' && 'command' in e && STATUS_COMMAND.test(String(e.command))) void refresh($)
    return ran
  })

  // A skill launched may turn a phase active (`skills` of the profile): read once the command hook, run by next, is done.
  on('classic.PostToolUse', { tool_name: 'Skill' }, async ($, e, next) => {
    const ran = await next(e)
    void refresh($)
    return ran
  })
  on('classic.UserPromptExpansion', async ($, e, next) => {
    const ran = await next(e)
    void refresh($)
    return ran
  })

  // The task of the session follows its labels task / file (session-labels); the costs follow collect-usage.
  on('state.set', async ($, e, next) => {
    const set = await next(e)
    const write = e as { plugin?: string; key?: string; value?: unknown; previous?: unknown }
    if (write.plugin === 'session-labels' && write.key === 'now') {
      if (changedTask(write.previous, write.value)) void refresh($)
      else if (hasTitle(write.previous) !== hasTitle(write.value)) void repush($)
    }
    if (write.plugin === 'collect-usage' && write.key === 'usage') void repush($)
    if (write.plugin === 'github-link' && write.key === 'pr' && JSON.stringify(write.previous ?? null) !== JSON.stringify(write.value ?? null)) {
      void applyGithub($, write.value as GithubPr)
    }
    return set
  })

  on('command.run', { command: 'task' }, async ($, e) => taskCommand($, e.args))
}

function hasTitle(now: unknown): boolean {
  return Boolean((now as { title?: unknown } | undefined)?.title)
}

function changedTask(before: unknown, after: unknown): boolean {
  const pick = (now: unknown) => {
    const labels = (now as { labels?: Record<string, string> } | undefined)?.labels ?? {}
    return `${labels.task ?? ''}\n${labels.file ?? ''}`
  }
  return pick(before) !== pick(after)
}
