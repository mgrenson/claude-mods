import type { EngineInterface, PluginOptions, Register } from 'claude-code'

import type { OdooLocal, OdooServer, OdooSession, PanelAction, PanelBlock, PanelHoverLine, PanelSection, PanelText } from '../types'

const LOCAL = { plugin: 'session-labels-odoo-mgr', key: 'local' } as const
// State of the Odoo session, published by session-labels-odoo (dependency).
const ODOO = { plugin: 'session-labels-odoo', key: 'odoo' } as const
const ID = 'odoo-local'
// Pending text shown while stop / restart block (they wait for the old server to exit).
const PENDING = { start: 'starting', restart: 'restarting', stop: 'stopping', update: 'updating', debug: 'starting debug', wait: 'starting debug', nodebug: 'restarting' } as const
type Action = keyof typeof PENDING
// `update` forces the module update and `debug` runs Odoo under debugpy, whether the server runs or not; `wait` also
// waits for the debugger before the update if any, else before the server; `nodebug`: the debug toggle pressed when on.
const COMMANDS: Record<Action, string[]> = {
  start: ['start'], stop: ['stop'], restart: ['restart'], update: ['restart', '--update'], debug: ['restart', '--debug'], wait: ['restart', '--debug', '--wait'], nodebug: ['restart'],
}
// A server in debug stays in debug when restarted; stop then start leaves it.
const KEEP_DEBUG: readonly Action[] = ['restart', 'update']
const POLL_MS = 1_000
const POLL_UPDATE_MS = 3_000
const FOLLOW_MAX_MS = 30 * 60_000 // an update of many modules takes minutes
const FOLLOW_MISSES = 5 // failed reads in a row that end the follow
const HOVER_MAX = 12 // modules listed in the card
const DEBUG_OFFSET = 200 // debugpy listens on the server port + 200 (odoo-local)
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
let followed = 0 // the follow now valid: a new action ends the one before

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

const STATES = ['stopped', 'updating', 'starting', 'running', 'failed', 'external']
const taskKey = (odoo: OdooSession) => (odoo.client && odoo.taskId ? `${odoo.client}-${odoo.taskId}` : '')

async function odooSession($: EngineInterface): Promise<OdooSession> {
  return (((await $.state.get(ODOO as never)) as { value?: OdooSession }).value ?? {}) as OdooSession
}

/** Runs `odoo-local <verb> [<option>] <key> --json`: the state it answers, or the error (a missing command gives neither a state nor a text). */
async function runServer($: EngineInterface, command: string[], key: string, timeoutMs = 15_000): Promise<{ server?: OdooServer; error?: string }> {
  try {
    const run = await $.process.run(['odoo-local', ...command, key, '--json'], { timeoutMs })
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

// Shows a server state (or a pending text).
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
        const { server } = await runServer($, ['status', '--plan'], key) // the next update, for the buttons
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

/** Block `Local server` (state, URL, buttons) in the zone `server`; without a state, a row Local (link) in the zone `links`. */
export function sectionsOf(local: OdooLocal): PanelSection[] {
  if (local.error) return [{ id: ID, zone: 'links', order: 1, blocks: [{ type: 'text', text: local.error, tone: 'error' }] }]
  if (!local.url) return []
  const text = local.url.replace(/^https?:\/\//, '')
  const inline: PanelSection['inline'] = { zone: 'line', blocks: [{ type: 'links', links: [{ label: 'Local', href: local.url, text }] }] }
  if (!local.server) return [{ id: ID, zone: 'links', order: 1, blocks: [{ type: 'rows', rows: [{ text: 'Local', tone: 'dim', value: text, href: local.url }] }], inline }]
  const host = text.replace(/\/odoo$/, '') // the block is narrow: /odoo would wrap
  return [{ id: ID, zone: 'server', order: 0, title: 'Local server', blocks: serverBlocks(local.server, host, local.url), inline }]
}

const ICONS: Record<OdooServer['state'], [string, PanelText['tone']]> = {
  running: ['●', 'success'],
  stopped: ['○', 'dim'],
  updating: ['●', 'warning'],
  starting: ['●', 'warning'],
  failed: ['✗', 'error'],
  external: ['●', 'success'],
}
const START: PanelAction = { id: 'start', label: '▶ start', tone: 'success' }
const STOP: PanelAction = { id: 'stop', label: '■ stop', tone: 'error' }
const RESTART: PanelAction = { id: 'restart', label: '↻ restart', tone: 'warning' }
const UPDATE: PanelAction = { id: 'update', label: '-u' }
const DEBUG: PanelAction = { id: 'debug', label: 'debug' } // a toggle: on (filled) while the server runs under debugpy
const WAIT: PanelAction = { id: 'wait', label: 'debug wait' } // debug, waiting for the debugger
const LOGS_BUTTON: PanelAction = { id: 'logs', label: 'logs ↗' } // a link to the log file, dropped without one
const BUTTONS: Record<OdooServer['state'], PanelAction[]> = {
  stopped: [START, UPDATE, DEBUG, WAIT],
  failed: [START, UPDATE, DEBUG, WAIT, LOGS_BUTTON],
  updating: [STOP, DEBUG, LOGS_BUTTON], // DEBUG only when on
  starting: [STOP, DEBUG, LOGS_BUTTON],
  running: [STOP, RESTART, UPDATE, DEBUG, WAIT, LOGS_BUTTON],
  external: [],
}

function serverBlocks(server: OdooServer, url: string, href: string): PanelBlock[] {
  if (server.pending) return [{ type: 'state', icon: '●', text: server.pending, tone: 'warning' }] // no buttons while an action runs
  const [icon, tone] = ICONS[server.state]
  const modules = server.modules ?? []
  const count = server.state === 'updating' && modules.length ? ` (${modules.length} module${modules.length > 1 ? 's' : ''})` : ''
  const hover = cut(modules)
  const value = server.state === 'failed' ? { value: server.error ?? '' } : server.state === 'updating' ? {} : { value: url, href }
  const text = server.debug_wait ? `debug wait :${server.debug}${count}` : `${server.state}${count}${server.debug ? ` (debug :${server.debug})` : ''}`
  const state: PanelBlock = { type: 'state', icon, text, tone, ...value, ...(hover.length ? { hover } : {}) }
  const logHref = server.log && fileHref(server.log)
  const actions = BUTTONS[server.state]
    .filter(one => !(one === WAIT && server.debug) && !(one === DEBUG && !server.debug && isMoving(server)))
    .flatMap(one => (one !== LOGS_BUTTON ? [buttonOf(one, server)] : logHref ? [{ ...one, href: logHref }] : []))
  return actions.length ? [state, { type: 'actions', actions }] : [state]
}

// The start of a long list; its last line links to the full list when there is a file.
const cut = (lines: string[], file?: string): PanelHoverLine[] => {
  if (lines.length <= HOVER_MAX) return lines
  const more = `... ${lines.length - HOVER_MAX + 1} more`
  return [...lines.slice(0, HOVER_MAX - 1), file ? { text: `${more} ↗`, href: fileHref(file) } : more]
}
const fileHref = (file: string) => `file://${file.split('/').map(encodeURIComponent).join('/')}`

/** A button with what it does: the debug toggle, the modules of the next update (`status --plan`). */
function buttonOf(action: PanelAction, server: OdooServer): PanelAction {
  const plan = server.plan
  if (action === DEBUG) {
    return server.debug
      ? { ...action, tone: 'active', isOn: true, hover: [`under debugpy, attach on :${server.debug}`, 'click: restart without debug'] }
      : { ...action, hover: [`click: restart under debugpy (attach on :${server.port + DEBUG_OFFSET})`, 'restart and -u keep it'] }
  }
  if (action === UPDATE) {
    if (server.plan_error) return { ...action, hover: [server.plan_error] }
    if (!plan) return action
    if (!plan.modules.length) return { ...action, hover: ['no custom module installed'] }
    const n = plan.modules.length
    const head = plan.behind ? `${plan.behind} behind the code or new, then the other installed ones` : `all ${n} installed custom module${n > 1 ? 's' : ''}`
    return { ...action, label: plan.behind ? `-u (${plan.behind})` : action.label, hover: [head, ...cut(plan.modules, plan.file)] }
  }
  if (action === WAIT) {
    return plan?.behind
      ? { ...action, hover: [`waits for PyCharm before the -u (${plan.behind} module${plan.behind > 1 ? 's' : ''})`, 'then the server runs: attach again', 'for code run once: migrations, init hooks, XML data'] }
      : { ...action, hover: ['waits for PyCharm before the server starts', 'for code run once at startup'] }
  }
  if ((action === START || action === RESTART) && plan?.behind) return { ...action, hover: ['updates first:', ...cut(plan.modules.slice(0, plan.behind), plan.file)] }
  return action
}

const isMoving = (server: OdooServer) => server.state === 'starting' || server.state === 'updating'

// Reads status after an action while modules are updated or Odoo starts; ended by another action or another task.
// Returns whether the server settled (followed to the end).
async function follow($: EngineInterface, key: string, server: OdooServer): Promise<boolean> {
  const mine = ++followed
  let misses = 0
  for (let spent = 0; isMoving(server) && spent < FOLLOW_MAX_MS; ) {
    const wait = server.state === 'updating' ? POLL_UPDATE_MS : POLL_MS
    await $.clock.sleep(wait)
    spent += wait
    if (mine !== followed || taskKey(await odooSession($)) !== key) return false
    const read = await runServer($, ['status'], key)
    if (mine !== followed) return false
    if (!read.server) {
      if (++misses >= FOLLOW_MISSES) return false
      continue
    }
    misses = 0
    server = read.server
    await applyServer($, server)
  }
  return !isMoving(server)
}

async function act($: EngineInterface, action: Action): Promise<void> {
  if (isActing) return
  isActing = true // before any await: two presses never run in parallel
  followed++
  let moving: { key: string; server: OdooServer } | undefined
  try {
    const key = taskKey(await odooSession($))
    if (!key) return
    const local = ((await $.state.get(LOCAL)).value ?? {}) as OdooLocal
    await applyServer($, local.server ?? { state: 'stopped', port: 0, pid: null }, PENDING[action])
    const command = local.server?.debug && KEEP_DEBUG.includes(action) ? [...COMMANDS[action], '--debug'] : COMMANDS[action]
    const done = await runServer($, command, key, action === 'start' ? 15_000 : SLOW_MS)
    if (done.error) $.ui.toast(done.error)
    // the command rechecks the real state: on an error, show what is there now
    const shown = done.server ?? (await runServer($, ['status'], key)).server
    if (taskKey(await odooSession($)) !== key) return
    await applyServer($, shown)
    if (shown && !done.error) moving = { key, server: shown }
  } finally {
    isActing = false // before the follow: stop works while Odoo starts
  }
  // a start runs the lagging updates: the plan of the buttons is read again once the server settled
  if (moving && (await follow($, moving.key, moving.server)) && action !== 'stop') void refresh($)
}

// The debug button is a toggle: pressed while the server runs under debugpy, it restarts it without.
async function toggleOrAct($: EngineInterface, action: Action): Promise<void> {
  const local = ((await $.state.get(LOCAL)).value ?? {}) as OdooLocal
  await act($, action === 'debug' && local.server?.debug ? 'nodebug' : action)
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

  // Buttons of the block, drawn by side-panel: `<section>/<action>`.
  on('ui.press', { plugin: 'side-panel' }, async ($, e, next) => {
    const [section, action] = e.element.split('/')
    if (section === ID && action && action in COMMANDS && action !== 'nodebug') void toggleOrAct($, action as Action)
    return next(e)
  })
}
