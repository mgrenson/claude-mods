import type { Register } from 'claude-code'

// Its profiles/ folder, given to task-status (kept in its base: the CLI finds the profile out of Claude Code too).
// The folder of a plugin changes at each update: given again at each session start (no write when unchanged).
// Not awaited: the call runs the task-status CLI (a base write), the session start never waits for it.
export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    const started = await next(e)
    void (async () => {
      try {
        await $.taskStatus.profiles({ source: 'task-status-odoo-ps', dir: `${$.plugin.root}/profiles` })
      } catch {
        // task-status missing or failing: its own errors show there
      }
    })()
    return started
  })
}
