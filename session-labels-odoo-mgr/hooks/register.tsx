import type { EngineInterface, PluginOptions, Register } from 'claude-code'

import type { OdooLocal, OdooServer, OdooSession, PanelAction, PanelSection, PanelText } from '../types'

const LOCAL = { plugin: 'session-labels-odoo-mgr', key: 'local' } as const
// State of the Odoo session, published by session-labels-odoo (dependency).
const ODOO = { plugin: 'session-labels-odoo', key: 'odoo' } as const
const LOGS = { plugin: 'session-labels-odoo-mgr', key: 'logs' } as const
const ID = 'odoo-local'
const PANE = 'odoo-local-logs'
// Pending text shown while stop / restart block (they wait for the old server to exit).
const PENDING = { start: 'starting', restart: 'restarting', stop: 'stopping' } as const
const POLL_MS = 1_000
const POLL_MAX = 120 // about 2 minutes
const SLOW_MS = 60_000 // stop / restart wait up to 30 s for the old server
// Sections held by side-panel, read without a dependency: one lost there (swapped conversation) is pushed again.
const SECTIONS = { plugin: 'side-panel', key: 'sections' } as const
// After a swapped conversation, read once more: its labels are noted, and a section lost meanwhile comes back.
const LOAD_RETRY_MS = 3_000

// Module state: starts over on a reload.
let optionEnv: Record<string, string> = {} // options for local_url.py, as CLAUDE_PLUGIN_OPTION_<KEY> (options.py)
let isReading = false
let isAgain = false
let pushedJson = ''
let isActing = false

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

const STATES = ['stopped', 'starting', 'running', 'failed', 'external']
const taskKey = (odoo: OdooSession) => (odoo.client && odoo.taskId ? `${odoo.client}-${odoo.taskId}` : '')

async function odooSession($: EngineInterface): Promise<OdooSession> {
  return (((await $.state.get(ODOO as never)) as { value?: OdooSession }).value ?? {}) as OdooSession
}

/** Runs `odoo-local <verb> <key> ...`: the state it answers, or the error (a missing command gives neither a state nor a text). */
async function runServer($: EngineInterface, verb: string, key: string, timeoutMs = 15_000): Promise<{ server?: OdooServer; error?: string }> {
  try {
    const run = await $.process.run(['odoo-local', verb, key, '--json'], { timeoutMs })
    const out = JSON.parse(run.stdout || '{}') as Partial<OdooServer> & { error?: string }
    if (run.exitCode !== 0) return { error: out.error ?? (run.stderr || 'odoo-local failed').slice(0, 300) }
    return STATES.includes(out.state as string) ? { server: out as OdooServer } : {}
  } catch {
    return {}
  }
}

async function publish($: EngineInterface, local: OdooLocal): Promise<void> {
  const previous = (await $.state.get(LOCAL)).value
  if (JSON.stringify(previous) !== JSON.stringify(local)) await $.state.set(LOCAL, local)
  await push($, sectionsOf(local))
}

// Shows a server state (or a pending text) in the row.
async function applyServer($: EngineInterface, server: OdooServer | undefined, pending?: string): Promise<void> {
  const local = ((await $.state.get(LOCAL)).value ?? {}) as OdooLocal
  if (!local.url) return
  const { server: _old, ...rest } = local
  await publish($, { ...rest, ...(server ? { server: { ...server, ...(pending ? { pending } : {}) } } : {}) })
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
      const odoo = await odooSession($)
      const local = await readLocal($, odoo)
      const key = taskKey(odoo)
      if (local.url && key) {
        const { server } = await runServer($, 'status', key)
        if (server) local.server = server
      }
      await publish($, local)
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
  const row = { text: 'Local', tone: 'dim' as const, value: text, href: local.url, ...serverParts(local.server) }
  return [{ id: ID, zone: 'links', order: 1, blocks: [{ type: 'rows', rows: [row] }], inline: { zone: 'line', blocks: [{ type: 'links', links: [link] }] } }]
}

const DOTS = { running: ['●', 'success'], stopped: ['○', 'dim'], starting: ['●', 'warning'], failed: ['✗', 'error'], external: ['●', 'success'] } as const
const BUTTONS: Record<OdooServer['state'], PanelAction[]> = {
  stopped: [{ id: 'start', label: '▶', tone: 'success' }],
  failed: [{ id: 'start', label: '▶', tone: 'success' }, { id: 'logs', label: 'logs' }],
  starting: [{ id: 'stop', label: '■', tone: 'error' }, { id: 'logs', label: 'logs' }],
  running: [{ id: 'stop', label: '■', tone: 'error' }, { id: 'restart', label: '↻', tone: 'warning' }, { id: 'logs', label: 'logs' }],
  external: [],
}

/** State dot, state text and buttons of the row Local; nothing without a state (plain link). */
function serverParts(server: OdooServer | undefined): { notes?: PanelText[]; actions?: PanelAction[] } {
  if (!server) return {}
  const [dot, tone] = DOTS[server.state]
  const word = server.pending ?? (server.state === 'starting' || server.state === 'external' ? server.state : '')
  const notes: PanelText[] = [{ text: dot, tone }, ...(word ? [{ text: word, tone: server.pending ? ('warning' as const) : tone }] : [])]
  // no buttons while an action runs: a second press is not wanted
  return { notes, actions: server.pending ? [] : BUTTONS[server.state] }
}

// Reads status every second after an action while Odoo starts, at most about 2 minutes.
async function follow($: EngineInterface, key: string, server: OdooServer): Promise<void> {
  for (let i = 0; i < POLL_MAX; i++) {
    if (server.state !== 'starting') return
    await $.clock.sleep(POLL_MS)
    if (taskKey(await odooSession($)) !== key) return
    const read = await runServer($, 'status', key)
    if (!read.server) return
    server = read.server
    await applyServer($, server)
  }
}

async function act($: EngineInterface, verb: 'start' | 'stop' | 'restart'): Promise<void> {
  if (isActing) return
  isActing = true // before any await: two presses never run in parallel
  try {
    const key = taskKey(await odooSession($))
    if (!key) return
    const local = ((await $.state.get(LOCAL)).value ?? {}) as OdooLocal
    await applyServer($, local.server ?? { state: 'stopped', port: 0, pid: null }, PENDING[verb])
    const done = await runServer($, verb, key, verb === 'start' ? 15_000 : SLOW_MS)
    if (done.error) $.ui.toast(done.error)
    // the command rechecks the real state: on an error, show what is there now
    const shown = done.server ?? (await runServer($, 'status', key)).server
    if (taskKey(await odooSession($)) !== key) return
    await applyServer($, shown)
    if (shown && !done.error) await follow($, key, shown)
  } finally {
    isActing = false
  }
}

async function readLogs($: EngineInterface, key: string): Promise<void> {
  try {
    const run = await $.process.run(['odoo-local', 'logs', key, '-n', '200'], { timeoutMs: 15_000 })
    await $.state.set(LOGS, { key, text: run.exitCode === 0 ? run.stdout.trim() || 'no logs' : (run.stderr || 'logs failed').slice(0, 300) })
  } catch {
    await $.state.set(LOGS, { key, text: 'odoo-local not available' })
  }
}

async function showLogs($: EngineInterface): Promise<void> {
  const key = taskKey(await odooSession($))
  if (!key) return
  await readLogs($, key)
  await $.ui.open({ id: PANE, title: `Logs ${key}` })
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
    const press = write.value as { section?: string; action?: string } | undefined
    if (write.plugin === 'side-panel' && write.key === 'action' && press?.section === ID) {
      if (press.action === 'logs') void showLogs($)
      else if (press.action === 'start' || press.action === 'stop' || press.action === 'restart') void act($, press.action)
    }
    return set
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Button, Text } = $.ui.resolve(e)
    const logs = ((await $.state.get(LOGS)) as { value?: { key: string; text: string } }).value
    const room = Math.max(1, (e.props.scroll?.bodyRows ?? 24) - 2)
    const lines = (logs?.text ?? 'no logs').split('\n').slice(-room)
    return (
      <Box flexDirection="column">
        <Box>
          <Button key="refresh" onPress={() => void (logs && readLogs($, logs.key))}>refresh</Button>
          <Text> </Text>
          <Button key="close" onPress={() => $.ui.close({ id: PANE })}>close</Button>
        </Box>
        {lines.map(line => (
          <Text wrap="truncate-end">{line}</Text>
        ))}
      </Box>
    )
  })
}
