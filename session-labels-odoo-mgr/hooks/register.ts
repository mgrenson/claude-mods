import type { EngineInterface, PluginOptions, Register } from 'claude-code'

import type { OdooLocal, OdooSession, PanelSection } from '../types'

const LOCAL = { plugin: 'session-labels-odoo-mgr', key: 'local' } as const
// State of the Odoo session, published by session-labels-odoo (dependency).
const ODOO = { plugin: 'session-labels-odoo', key: 'odoo' } as const
const ID = 'odoo-local'
// Sections held by side-panel, read without a dependency: one lost there (swapped conversation) is pushed again.
const SECTIONS = { plugin: 'side-panel', key: 'sections' } as const
// After a swapped conversation, read once more: its labels are noted, and a section lost meanwhile comes back.
const LOAD_RETRY_MS = 3_000

// Module state: starts over on a reload.
let optionEnv: Record<string, string> = {} // options for local_url.py, as CLAUDE_PLUGIN_OPTION_<KEY> (options.py)
let isReading = false
let isAgain = false
let pushedJson = ''

async function readLocal($: EngineInterface, odoo: OdooSession): Promise<OdooLocal> {
  if (!odoo.client) return {}
  const argv = ['python3', `${$.plugin.root}/local_url.py`, odoo.client, ...(odoo.taskId ? [odoo.taskId] : []), '--cwd', await $.session.cwd()]
  const run = await $.process.run(argv, { timeoutMs: 15_000, env: optionEnv })
  try {
    return JSON.parse(run.stdout || '{}') as OdooLocal
  } catch {
    return { error: `local_url: ${(run.stderr || run.stdout).slice(0, 300)}` }
  }
}

async function refresh($: EngineInterface): Promise<void> {
  if (isReading) {
    isAgain = true
    return
  }
  isReading = true
  try {
    do {
      isAgain = false
      const odoo = (((await $.state.get(ODOO as never)) as { value?: OdooSession }).value ?? {}) as OdooSession
      const local = await readLocal($, odoo)
      const previous = (await $.state.get(LOCAL)).value
      if (JSON.stringify(previous) !== JSON.stringify(local)) await $.state.set(LOCAL, local)
      await push($, sectionsOf(local))
    } while (isAgain)
  } finally {
    isReading = false
  }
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
  try {
    if (sections.length) for (const one of sections) await $.panel.section(one)
    else await $.panel.remove({ id: ID })
    pushedJson = json
  } catch {
    // no side-panel
  }
}

/** Row Local (link to the local instance) in the zone `links`, after the rows of the task. */
export function sectionsOf(local: OdooLocal): PanelSection[] {
  if (local.error) return [{ id: ID, zone: 'links', order: 1, blocks: [{ type: 'text', text: local.error, tone: 'error' }] }]
  if (!local.url) return []
  const text = local.url.replace(/^https?:\/\//, '')
  const link = { label: 'Local', href: local.url, text }
  return [{ id: ID, zone: 'links', order: 1, blocks: [{ type: 'rows', rows: [{ text: 'Local', tone: 'dim', value: text, href: local.url }] }], inline: { zone: 'line', blocks: [{ type: 'links', links: [link] }] } }]
}

/** Environment of local_url.py from the plugin options. */
export function optionsEnv(options: PluginOptions | undefined): Record<string, string> {
  return Object.fromEntries(Object.entries(options ?? {}).map(([key, value]) => [`CLAUDE_PLUGIN_OPTION_${key.toUpperCase()}`, String(value)]))
}

export const register: Register = (on, options) => {
  optionEnv = optionsEnv(options)
  on('session.start', async ($, e, next) => {
    const started = await next(e)
    void refresh($)
    return started
  })

  // /clear, /resume, /branch, a rewind: another session id -> read again and its section given again.
  on('session.load', async ($, e, next) => {
    const loaded = await next(e)
    if (!loaded.skip) {
      pushedJson = ''
      void refresh($)
      void $.clock.sleep(LOAD_RETRY_MS).then(() => refresh($))
    }
    return loaded
  })

  // The task DB (and its port) may be created during a turn.
  on('turn.complete', async ($, e, next) => {
    const done = await next(e)
    void refresh($)
    return done
  })

  on('state.set', async ($, e, next) => {
    const set = await next(e)
    const write = e as { plugin?: string; key?: string; value?: unknown; previous?: unknown }
    if (write.plugin === 'session-labels-odoo' && write.key === 'odoo') {
      const pick = (one: unknown) => JSON.stringify([(one as OdooSession | undefined)?.client, (one as OdooSession | undefined)?.taskId])
      if (pick(write.previous) !== pick(write.value)) void refresh($)
    }
    return set
  })
}
