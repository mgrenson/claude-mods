import type { EngineInterface, Register } from 'claude-code'

import type { OdooSession, PanelRow, PanelSection } from '../types'

// Read by any plugin with $.state.get({ plugin: 'session-labels-odoo', key: 'odoo' }), followed by a state.set hook.
const ODOO = { plugin: 'session-labels-odoo', key: 'odoo' } as const
// Labels of the session, published by session-labels (dependency).
const NOW = { plugin: 'session-labels', key: 'now' } as const
// Flow of the task, published by task-status, read without a dependency: it wins over the flow of the client.
const TASK = { plugin: 'task-status', key: 'pane' } as const
// Branch shown by side-panel (Branch row), read without a dependency: the branch of the task is shown only when it differs.
const BASE = { plugin: 'side-panel', key: 'base' } as const
// Sections held by side-panel, read without a dependency: one lost there (swapped conversation) is pushed again.
const SECTIONS = { plugin: 'side-panel', key: 'sections' } as const
// After a swapped conversation, read once more: its labels are noted, and a section lost meanwhile comes back.
const LOAD_RETRY_MS = 3_000
// odoo-links: pushed by older versions, removed
const IDS = ['odoo-head', 'odoo-links'] as const

// Module state: starts over on a reload.
let isReading = false
let isAgain = false
let pushedJson = '' // sections pushed last ('': none since the load)
let watched: string | undefined // what was given to github-link last, as JSON (undefined: nothing since the load)

type Labels = Record<string, string>

async function readOdoo($: EngineInterface, labels: Labels): Promise<OdooSession> {
  if (!labels.project) return {}
  const argv = ['python3', `${$.plugin.root}/odoo_labels.py`, 'state', '--labels', JSON.stringify(labels)]
  const run = await $.process.run(argv, { timeoutMs: 15_000 })
  try {
    return JSON.parse(run.stdout || '{}') as OdooSession
  } catch {
    return { error: `odoo_labels state: ${(run.stderr || run.stdout).slice(0, 300)}` }
  }
}

async function readLabels($: EngineInterface): Promise<Labels> {
  return (((await $.state.get(NOW as never)) as { value?: { labels?: Labels } }).value?.labels ?? {}) as Labels
}

async function readTaskFlow($: EngineInterface): Promise<string> {
  return (((await $.state.get(TASK as never)) as { value?: { flow?: string } }).value?.flow ?? '') as string
}

async function readShownBranch($: EngineInterface): Promise<string> {
  try {
    return (((await $.state.get(BASE as never)) as { value?: { branch?: string } }).value?.branch ?? '') as string
  } catch {
    return ''
  }
}

async function sectionsNow($: EngineInterface, odoo: OdooSession): Promise<PanelSection[]> {
  return sectionsOf(odoo, await readTaskFlow($), await readShownBranch($))
}

// Reads the state from the labels, publishes it when it changed, pushes the sections; calls made while it runs are grouped into one more read.
export async function refresh($: EngineInterface): Promise<void> {
  if (isReading) {
    isAgain = true
    return
  }
  isReading = true
  try {
    do {
      isAgain = false
      const odoo = await readOdoo($, await readLabels($))
      const previous = (await $.state.get(ODOO)).value
      if (JSON.stringify(previous) !== JSON.stringify(odoo)) await $.state.set(ODOO, odoo)
      await push($, await sectionsNow($, odoo))
      await watch($, odoo)
    } while (isAgain)
  } finally {
    isReading = false
  }
}

// The flow of the task or the branch shown by side-panel changed: drawn again from the state published (not read again).
async function repush($: EngineInterface): Promise<void> {
  const odoo = (await $.state.get(ODOO)).value
  if (odoo) await push($, await sectionsNow($, odoo))
}

// Whether side-panel still holds these sections: the same content is skipped only then.
async function isHeld($: EngineInterface, sections: PanelSection[]): Promise<boolean> {
  const held = (await $.state.get(SECTIONS as never)) as { value?: { value?: PanelSection[] } }
  const ids = new Set((held.value?.value ?? []).map(one => one.id))
  return sections.every(one => ids.has(one.id))
}

async function push($: EngineInterface, sections: PanelSection[]): Promise<void> {
  const json = JSON.stringify(sections)
  if (json === pushedJson && (await isHeld($, sections))) return
  const ids = new Set(sections.map(one => one.id))
  try {
    for (const one of sections) await $.panel.section(one)
    for (const id of IDS) if (!ids.has(id)) await $.panel.remove({ id })
    pushedJson = json
  } catch {
    // no side-panel: nothing to show
  }
}

// The worktree of the task (github-link follows the PR of its branch), else the repo of the client (shown before the worktree).
async function watch($: EngineInterface, odoo: OdooSession): Promise<void> {
  const args = odoo.worktree ? { dir: odoo.worktree } : odoo.repo ? { repo: odoo.repo } : {}
  const json = JSON.stringify(args)
  if (json === watched) return
  try {
    await $.githubLink.watch({ source: 'session-labels-odoo', ...args })
  } catch {
    // no github-link
  }
  watched = json
}

/**
 * Contribution to side-panel, zone `head` (after the title of the task): one row each for the links (Task), the
 * version, the flow when staging, the branch of the worktree when side-panel shows none or another one (`shownBranch`).
 */
export function sectionsOf(odoo: OdooSession, taskFlow = '', shownBranch = ''): PanelSection[] {
  if (odoo.error) return [{ id: 'odoo-head', zone: 'head', order: 1, blocks: [{ type: 'text', text: odoo.error, tone: 'error' }] }]
  if (!odoo.client) return []
  const flow = taskFlow || odoo.flow
  const links = odoo.links ?? []
  const rows: PanelRow[] = links.map(link => ({ text: link.label, tone: 'dim', value: link.text, href: link.href }))
  const row = (text: string, value: string): PanelRow => ({ text, tone: 'dim', value, valueTone: 'default' })
  if (odoo.version) rows.push(row('Version', odoo.version))
  if (flow === 'staging') rows.push(row('Flow', flow))
  if (odoo.branch && odoo.branch !== shownBranch) rows.push(row('Branch', odoo.branch))
  if (!rows.length) return []
  const section: PanelSection = { id: 'odoo-head', zone: 'head', order: 1, blocks: [{ type: 'rows', rows }] }
  if (links.length) section.inline = { zone: 'line', blocks: [{ type: 'links', links: links.map(link => ({ ...link, label: link.text })) }] }
  return [section]
}

function changedLabels(before: unknown, after: unknown): boolean {
  const pick = (now: unknown) => {
    const labels = (now as { labels?: Labels } | undefined)?.labels ?? {}
    return `${labels.project ?? ''}\n${labels.task ?? ''}`
  }
  return pick(before) !== pick(after)
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    const started = await next(e)
    // Its resolver (cwd in a task worktree -> task), given to session-labels (kept in its base; priority 20: after task-status, before session-name).
    // Not awaited: the call runs the session-labels CLI (a base write), the session start never waits for it.
    void (async () => {
      try {
        await $.sessionLabels.resolvers({ source: 'session-labels-odoo', path: `${$.plugin.root}/odoo_labels.py`, priority: 20 })
      } catch {
        // session-labels missing or failing: its own errors show there
      }
    })()
    void refresh($)
    return started
  })

  // /clear, /resume, /branch, a rewind: another session id, its own panel sections and github-link watches -> the
  // caches of this load were for the session left: sections and watch given again.
  on('session.load', async ($, e, next) => {
    const loaded = await next(e)
    if (!loaded.skip) {
      pushedJson = ''
      watched = undefined
      void refresh($)
      void $.clock.sleep(LOAD_RETRY_MS).then(() => refresh($))
    }
    return loaded
  })

  // The branch of the worktree may change during a turn.
  on('turn.complete', async ($, e, next) => {
    const done = await next(e)
    void refresh($)
    return done
  })

  on('state.set', async ($, e, next) => {
    const set = await next(e)
    const write = e as { plugin?: string; key?: string; value?: unknown; previous?: unknown }
    if (write.plugin === 'session-labels' && write.key === 'now' && changedLabels(write.previous, write.value)) void refresh($)
    if (write.plugin === 'task-status' && write.key === 'pane') {
      const flow = (one: unknown) => (one as { flow?: string } | undefined)?.flow ?? ''
      if (flow(write.previous) !== flow(write.value)) void repush($)
    }
    if (write.plugin === 'side-panel' && write.key === 'base') {
      const branch = (one: unknown) => (one as { branch?: string } | undefined)?.branch ?? ''
      if (branch(write.previous) !== branch(write.value)) void repush($)
    }
    return set
  })
}
