import type { EngineInterface, Register } from 'claude-code'

import type { SessionLabelsNow } from '../types'

// Read by any plugin with $.state.get({ plugin: 'session-labels', key: 'now' }), followed by a state.set hook.
const NOW = { plugin: 'session-labels', key: 'now' } as const
// A Bash command that may change the labels of the session.
const LABEL_COMMAND = /\b(session-labels|task-status)\b/
// The SessionStart command hook (also run after /clear, /resume) notes the session asynchronously: read again once it had time to.
const START_RETRY_MS = 3_000

// Module state: starts over on a reload.
let isReading = false
let isAgain = false

// Reads `session_labels.py now` and publishes it when it changed; calls made while it runs are grouped into one more read.
async function refresh($: EngineInterface): Promise<void> {
  if (isReading) {
    isAgain = true
    return
  }
  isReading = true
  try {
    do {
      isAgain = false
      const now = await readNow($)
      const previous = (await $.state.get(NOW)).value
      if (JSON.stringify(previous) !== JSON.stringify(now)) await $.state.set(NOW, now)
    } while (isAgain)
  } finally {
    isReading = false
  }
}

async function readNow($: EngineInterface): Promise<SessionLabelsNow> {
  const session = await $.session.id()
  const argv = ['python3', `${$.plugin.root}/session_labels.py`, 'now', '--json', '--session', session]
  const run = await $.process.run(argv, { timeoutMs: 15_000 })
  try {
    const data = JSON.parse(run.stdout) as SessionLabelsNow
    return { title: data.title ?? '', labels: data.labels ?? {} }
  } catch {
    return { title: '', labels: {}, error: `session-labels now: ${(run.stderr || run.stdout).slice(0, 300)}` }
  }
}

export const register: Register = on => {
  // API for the plugins that give a resolver (types/index.d.ts): kept in the base, so the CLI, the observe hook and
  // `resolve --all` run it out of a session too; refreshed at each registration (once per source and load here).
  on('engine.create', async ($, e, next) => {
    const beneath = await next(e)
    const given = new Map<string, string>() // source -> path / priority already written by this load
    const resolvers = async (args: { source: string; path: string; priority?: number }) => {
      const key = `${args.path}\n${args.priority ?? ''}`
      if (given.get(args.source) === key) return
      const argv = ['python3', `${beneath.plugin.root}/session_labels.py`, 'resolvers', '--source', args.source, '--path', args.path]
      if (args.priority !== undefined) argv.push('--priority', String(args.priority))
      const run = await beneath.process.run(argv, { timeoutMs: 30_000 })
      if (run.exitCode !== 0) throw new Error(`session-labels resolvers: ${(run.stderr || run.stdout).trim().slice(0, 300)}`)
      given.set(args.source, key)
    }
    const cli = () => `${beneath.plugin.root}/bin/session-labels`
    return { ...beneath, sessionLabels: { resolvers, cli } }
  })

  on('session.start', async ($, e, next) => {
    const started = await next(e)
    void refresh($)
    void $.clock.sleep(START_RETRY_MS).then(() => refresh($))
    // Backup by plugin-backup (types/index.d.ts): not awaited, errors swallowed; without plugin-backup nothing happens.
    void (async () => {
      try {
        await $.pluginBackup.register({ name: 'session-labels', cli: `${$.plugin.root}/bin/session-labels` })
      } catch {
        // plugin-backup missing or failing: not backed up
      }
    })()
    return started
  })

  // /clear, /resume, /branch, a rewind: another session id is bound, its labels replace the ones published.
  on('session.load', async ($, e, next) => {
    const loaded = await next(e)
    if (!loaded.skip) {
      void refresh($)
      void $.clock.sleep(START_RETRY_MS).then(() => refresh($))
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
    if (e.tool === 'Bash' && 'command' in e && LABEL_COMMAND.test(String(e.command))) void refresh($)
    return ran
  })
}
