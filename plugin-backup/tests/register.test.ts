import { expect, test } from 'claude-code/testing'

import { fromOptions, register } from '../hooks/register'

declare function setTimeout(fn: () => void, ms: number): unknown

// engine.create and session.start are the engine's own: their hooks are called directly, with a fake engine beneath.
function hooks(options: object = {}) {
  const found: Record<string, Function> = {}
  register(((name: string, fn: Function) => void (found[name] = fn)) as never, options as never)
  return found
}

test('$.pluginBackup.register writes through the CLI, once per name and arguments', async () => {
  const found = hooks()
  const argvs: string[][] = []
  let exitCode = 0
  const beneath = {
    plugin: { root: '/p' },
    process: { run: async (argv: string[]) => (argvs.push(argv), { exitCode, stdout: '', stderr: 'boom' }) },
  }
  const engine = await found['engine.create']!({}, {}, async () => beneath)
  await engine.pluginBackup.register({ name: 'tl', cli: '/t/bin/tl', after: ['a', 'b'] })
  await engine.pluginBackup.register({ name: 'tl', cli: '/t/bin/tl', after: ['a', 'b'] }) // same: no call
  expect(argvs).toEqual([['python3', '/p/plugin_backup.py', 'register', '--name', 'tl', '--cli', '/t/bin/tl', '--after', 'a,b']])
  await engine.pluginBackup.register({ name: 'x', cli: '/x' })
  expect(argvs.at(-1)).toEqual(['python3', '/p/plugin_backup.py', 'register', '--name', 'x', '--cli', '/x'])
  exitCode = 2
  let error = ''
  await engine.pluginBackup.register({ name: 'tl', cli: '' }).catch((e: Error) => (error = e.message))
  expect(error).toBe('plugin-backup register: boom')
  expect(engine.pluginBackup.cli()).toBe('/p/bin/plugin-backup')
})

test('session.start runs `run --due` with the options, without waiting for it', async () => {
  const found = hooks({ backupDir: '~/b', afterCommand: '' })
  const calls: { argv: string[]; env?: Record<string, string> }[] = []
  let isDone = false
  const $ = {
    plugin: { root: '/p' },
    process: {
      run: async (argv: string[], opts: { env?: Record<string, string> }) => {
        calls.push({ argv, env: opts.env })
        await new Promise<void>(resolve => setTimeout(resolve, 30))
        isDone = true
        throw new Error('boom') // ignored
      },
    },
  }
  await found['session.start']!($, { cwd: '/' }, async () => ({ cwd: '/' }))
  expect(isDone).toBe(false)
  await new Promise<void>(resolve => setTimeout(resolve, 80))
  expect(calls[0]?.argv).toEqual(['python3', '/p/plugin_backup.py', 'run', '--due'])
  expect(calls[0]?.env).toEqual({ CLAUDE_PLUGIN_OPTION_BACKUPDIR: '~/b', CLAUDE_PLUGIN_OPTION_AFTERCOMMAND: '' })
})

test('fromOptions passes every option to the CLI', () => {
  expect(fromOptions({ backupDir: '/x' })).toEqual({ CLAUDE_PLUGIN_OPTION_BACKUPDIR: '/x' })
  expect(fromOptions(undefined)).toEqual({})
})
