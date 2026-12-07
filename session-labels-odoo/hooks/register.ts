import type { EngineInterface, Register } from 'claude-code'

import type { OdooSession, PanelSection } from '../types'

// Read by any plugin with $.state.get({ plugin: 'session-labels-odoo', key: 'odoo' }), followed by a state.set hook.
const ODOO = { plugin: 'session-labels-odoo', key: 'odoo' } as const
// Labels of the session, published by session-labels (dependency).
const NOW = { plugin: 'session-labels', key: 'now' } as const
// Flow of the task, published by task-status, read without a dependency: it wins over the flow of the client.
const TASK = { plugin: 'task-status', key: 'pane' } as const
const IDS = ['odoo-head', 'odoo-links'] as const

// Module state: starts over on a reload.
let isReading = false
let isAgain = false
let pushedJson = '' // sections pushed last ('': none since the load)
let watched: string | undefined // worktree given to gh-pr last (undefined: none since the load)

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
      await push($, sectionsOf(odoo, await readTaskFlow($)))
      await watch($, odoo.worktree ?? '')
    } while (isAgain)
  } finally {
    isReading = false
  }
}

// The flow of the task changed: the head is drawn again from the state published (not read again).
async function repush($: EngineInterface): Promise<void> {
  const odoo = (await $.state.get(ODOO)).value
  if (odoo) await push($, sectionsOf(odoo, await readTaskFlow($)))
}

async function push($: EngineInterface, sections: PanelSection[]): Promise<void> {
  const json = JSON.stringify(sections)
  if (json === pushedJson) return
  const ids = new Set(sections.map(one => one.id))
  try {
    for (const one of sections) await $.panel.section(one)
    for (const id of IDS) if (!ids.has(id)) await $.panel.remove({ id })
    pushedJson = json
  } catch {
    // no side-panel: nothing to show
  }
}

// The worktree of the task: gh-pr follows the open PR of its branch.
async function watch($: EngineInterface, dir: string): Promise<void> {
  if (dir === watched) return
  try {
    await $.ghPr.watch({ source: 'session-labels-odoo', ...(dir ? { dir } : {}) })
  } catch {
    // no gh-pr
  }
  watched = dir
}

/** Contributions to side-panel: meta of the session in `head` (after the title of the task), link of the task in `links`. */
export function sectionsOf(odoo: OdooSession, taskFlow = ''): PanelSection[] {
  if (odoo.error) return [{ id: 'odoo-head', zone: 'head', order: 1, blocks: [{ type: 'text', text: odoo.error, tone: 'error' }] }]
  if (!odoo.client) return []
  const flow = taskFlow || odoo.flow
  const meta = [odoo.taskId && `#${odoo.taskId}`, odoo.client, odoo.version, odoo.branch, flow === 'staging' && 'staging flow']
  const sections: PanelSection[] = [
    { id: 'odoo-head', zone: 'head', order: 1, blocks: [{ type: 'meta', items: meta.filter((one): one is string => Boolean(one)) }] },
  ]
  const links = odoo.links ?? []
  if (links.length) {
    const inline = links.map(link => ({ ...link, label: link.text }))
    sections.push({ id: 'odoo-links', zone: 'links', order: 0, blocks: [{ type: 'links', links }], inline: { zone: 'line', blocks: [{ type: 'links', links: inline }] } })
  }
  return sections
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
    // Its resolver, given to session-labels (kept in its base; priority 20: after task-status, before session-name).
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
    return set
  })
}
