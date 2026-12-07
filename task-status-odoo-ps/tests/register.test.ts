import { expect, test } from 'claude-code/testing'

import { register } from '../hooks/register'

test('the module loads and starts a session without task-status (soft call)', async ($, on) => {
  expect(typeof register).toBe('function')
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
})
