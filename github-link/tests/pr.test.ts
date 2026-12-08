import { expect, test } from 'claude-code/testing'
import type { TestBody } from 'claude-code/testing'

import { commandOf, prOf, sectionsOf, targetOf, withWatch } from '../hooks/register'

const VIEW = { number: 12, url: 'https://github.com/odoo-ps/acme/pull/12', state: 'OPEN', reviewDecision: 'APPROVED' }
const PR = { ref: 'odoo-ps/acme#12', number: 12, url: VIEW.url, state: 'OPEN', reviewDecision: 'APPROVED', via: 'dir' } as const

declare function setTimeout(fn: () => void, ms: number): unknown

async function settled() {
  for (let i = 0; i < 20; i++) await new Promise<void>(resolve => setTimeout(resolve, 10))
}

test('target: a ref first, else a dir, else the cwd', () => {
  expect(targetOf([], '/c')).toEqual({ via: 'cwd', dir: '/c' })
  expect(targetOf([{ source: 'a', dir: '/wt' }], '/c')).toEqual({ via: 'dir', dir: '/wt' })
  expect(targetOf([{ source: 'a', dir: '/wt' }, { source: 'b', ref: 'o/r#3' }], '/c')).toEqual({ via: 'ref', ref: 'o/r#3' })
  expect(targetOf([{ source: 'b', ref: 'not a ref' }], '/c').via).toBe('cwd')
  expect(commandOf({ via: 'ref', ref: 'o/r#3' }).argv).toEqual(['gh', 'pr', 'view', '3', '-R', 'o/r', '--json', 'number,url,state,reviewDecision'])
  expect(commandOf({ via: 'dir', dir: '/wt' }).options.cwd).toBe('/wt')
})

test('one entry per source, dropped without dir nor ref', () => {
  const list = withWatch(withWatch([], { source: 'a', dir: '/wt' }), { source: 'b', ref: 'o/r#3' })
  expect(list).toEqual([{ source: 'a', dir: '/wt' }, { source: 'b', ref: 'o/r#3' }])
  expect(withWatch(list, { source: 'a', dir: '/wt2' })).toEqual([{ source: 'b', ref: 'o/r#3' }, { source: 'a', dir: '/wt2' }])
  expect(withWatch(list, { source: 'b' })).toEqual([{ source: 'a', dir: '/wt' }])
})

test('gh answers: open PR of a branch, closed one forgotten, failure on a known PR keeps the state', () => {
  expect(prOf({ via: 'dir', dir: '/wt' }, { exitCode: 0, stdout: JSON.stringify(VIEW) })).toEqual(PR)
  expect(prOf({ via: 'dir', dir: '/wt' }, { exitCode: 0, stdout: JSON.stringify({ ...VIEW, state: 'MERGED' }) })).toBeNull()
  expect(prOf({ via: 'ref', ref: 'odoo-ps/acme#12' }, { exitCode: 0, stdout: JSON.stringify({ ...VIEW, state: 'MERGED' }) })?.state).toBe('MERGED')
  expect(prOf({ via: 'dir', dir: '/wt' }, { exitCode: 1, stdout: '' })).toBeNull()
  expect(prOf({ via: 'ref', ref: 'odoo-ps/acme#12' }, { exitCode: 1, stdout: '' })).toBeUndefined()
})

test('section: row PR (link, state in its color) docked, PR #n inline', () => {
  const [one] = sectionsOf(PR)
  expect(one?.blocks).toEqual([
    { type: 'rows', rows: [{ text: 'PR', tone: 'dim', value: '#12', href: PR.url, notes: [{ text: 'Approved', tone: 'success' }] }] },
  ])
  expect(one?.inline?.blocks).toEqual([{ type: 'links', links: [{ label: 'PR #12', href: PR.url, text: 'acme #12' }] }])
  expect(sectionsOf({ ...PR, state: 'MERGED' })[0]?.blocks[0]).toEqual({ type: 'rows', rows: [{ text: 'PR', tone: 'dim', value: '#12', href: PR.url, notes: [{ text: 'Merged', tone: 'lavender' }] }] })
  expect(sectionsOf(null)).toEqual([])
})

function engine(on: Parameters<TestBody>[1], argvs: string[][], state: Map<string, unknown>, now: { at: number }) {
  on('state.get', (_$, e) => ({ value: { value: state.get(`${e.plugin}/${e.key}`), version: 1 } as never }))
  on('state.set', (_$, e) => (state.set(`${e.plugin}/${e.key}`, e.value), { value: { isSet: true, version: 1 } as const }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('turn.complete', () => ({ text: '' }))
  on('session.cwd', () => ({ value: '/repo' }))
  on('clock.now', () => ({ value: now.at }))
  on('clock.every', () => ({ value: undefined as never }))
  on('process.run', (_$, e) => (argvs.push([...e.argv]), { value: { exitCode: 0, stdout: JSON.stringify(VIEW), stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }))
}

const TURN = { answer: '', durationMs: 1, isAborted: false, turnId: 't1', reason: 'answer' } as const

test('the PR of the cwd is published; gh asked again only after a minute', async ($, on) => {
  const argvs: string[][] = []
  const state = new Map<string, unknown>()
  const now = { at: 1_000_000 }
  engine(on, argvs, state, now)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await settled()
  expect(state.get('github-link/pr')).toEqual({ ...PR, via: 'cwd' })
  await $.turn.complete(TURN)
  await settled()
  expect(argvs.length).toBe(1)
  now.at += 61_000
  await $.turn.complete(TURN)
  await settled()
  expect(argvs.length).toBe(2)
})
