import { expect, test } from 'claude-code/testing'
import type { TestBody } from 'claude-code/testing'

import { optionsEnv, sectionsOf } from '../hooks/register'

declare function setTimeout(fn: () => void, ms: number): unknown

async function settled() {
  for (let i = 0; i < 20; i++) await new Promise<void>(resolve => setTimeout(resolve, 10))
}

test('the local URL is a row Local (link) in the zone links', () => {
  const link = { label: 'Local', href: 'http://acme-4321.localhost:18101/odoo', text: 'acme-4321.localhost:18101/odoo' }
  expect(sectionsOf({ url: link.href })).toEqual([
    { id: 'odoo-local', zone: 'links', order: 1, blocks: [{ type: 'rows', rows: [{ text: 'Local', tone: 'dim', value: link.text, href: link.href }] }], inline: { zone: 'line', blocks: [{ type: 'links', links: [link] }] } },
  ])
  expect(sectionsOf({})).toEqual([])
})

function engine(on: Parameters<TestBody>[1], odoo: unknown, argvs: string[][], state: Map<string, unknown>) {
  state.set('session-labels-odoo/odoo', odoo)
  on('state.get', (_$, e) => ({ value: { value: state.get(`${e.plugin}/${e.key}`), version: 1 } as never }))
  on('state.set', (_$, e) => (state.set(`${e.plugin}/${e.key}`, e.value), { value: { isSet: true, version: 1 } as const }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('session.cwd', () => ({ value: '/w' }))
  const stdout = JSON.stringify({ url: 'http://acme-4321.localhost:18101/odoo' })
  on('process.run', (_$, e) => (argvs.push([...e.argv]), { value: { exitCode: 0, stdout, stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }))
}

test('read for the client and task of session-labels-odoo', async ($, on) => {
  const argvs: string[][] = []
  const state = new Map<string, unknown>()
  engine(on, { client: 'acme', taskId: '4321' }, argvs, state)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await settled()
  expect(argvs[0]?.slice(2)).toEqual(['acme', '4321', '--cwd', '/w'])
  expect(state.get('session-labels-odoo-mgr/local')).toEqual({ url: 'http://acme-4321.localhost:18101/odoo' })
})

test('outside Odoo: nothing read', async ($, on) => {
  const argvs: string[][] = []
  const state = new Map<string, unknown>()
  engine(on, {}, argvs, state)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await settled()
  expect(argvs).toEqual([])
  expect(state.get('session-labels-odoo-mgr/local')).toEqual({})
})

test('the options go to local_url.py as CLAUDE_PLUGIN_OPTION_<KEY>', () => {
  expect(optionsEnv({ odooTools: '/opt/tools' })).toEqual({ CLAUDE_PLUGIN_OPTION_ODOOTOOLS: '/opt/tools' })
  expect(optionsEnv(undefined)).toEqual({})
})
