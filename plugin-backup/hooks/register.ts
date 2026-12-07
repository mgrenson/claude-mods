import type { EngineInterface, PluginOptions, Register } from 'claude-code'

// Module state: starts over on a reload.
let optionEnv: Record<string, string> = {} // options for the CLI, as CLAUDE_PLUGIN_OPTION_<KEY> (options.py)

/** The environment of the CLI from the plugin options (`backupDir` -> CLAUDE_PLUGIN_OPTION_BACKUPDIR, read by options.py). */
export function fromOptions(options: PluginOptions | undefined): Record<string, string> {
  return Object.fromEntries(Object.entries(options ?? {}).map(([key, value]) => [`CLAUDE_PLUGIN_OPTION_${key.toUpperCase()}`, String(value)]))
}

// Daily backup (`run --due`: once a day): not awaited, errors ignored. Up to 10 minutes: each plugin export may take a while.
function runDue($: EngineInterface): void {
  void $.process
    .run(['python3', `${$.plugin.root}/plugin_backup.py`, 'run', '--due'], { timeoutMs: 600_000, env: optionEnv })
    .catch(() => undefined)
}

export const register: Register = (on, options) => {
  optionEnv = fromOptions(options)
  // API for the plugins that want a backup (types/index.d.ts): kept in the base, so the CLI runs it out of a session too;
  // refreshed at each registration (once per name and arguments and load here).
  on('engine.create', async ($, e, next) => {
    const beneath = await next(e)
    const given = new Map<string, string>() // name -> cli / after already written by this load
    const register = async (args: { name: string; cli: string; after?: string[] }) => {
      const after = (args.after ?? []).join(',')
      const key = `${args.cli}\n${after}`
      if (given.get(args.name) === key) return
      const argv = ['python3', `${beneath.plugin.root}/plugin_backup.py`, 'register', '--name', args.name, '--cli', args.cli]
      if (after) argv.push('--after', after)
      const run = await beneath.process.run(argv, { timeoutMs: 30_000 })
      if (run.exitCode !== 0) throw new Error(`plugin-backup register: ${(run.stderr || run.stdout).trim().slice(0, 300)}`)
      given.set(args.name, key)
    }
    const cli = () => `${beneath.plugin.root}/bin/plugin-backup`
    return { ...beneath, pluginBackup: { register, cli } }
  })

  on('session.start', async ($, e, next) => {
    const started = await next(e)
    runDue($)
    return started
  })
}
