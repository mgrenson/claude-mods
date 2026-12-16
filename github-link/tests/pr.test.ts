import { expect, test } from 'claude-code/testing'
import type { TestBody } from 'claude-code/testing'

import { commandOf, namedRepo, prOf, readRepo, register, repoOf, sectionsOf, targetOf, withWatch } from '../hooks/register'

const VIEW = { number: 12, url: 'https://github.com/odoo-ps/acme/pull/12', state: 'OPEN', reviewDecision: 'APPROVED' }
const LISTED = { ...VIEW, headRefOid: 'abc', isCrossRepository: false }
const REPO = { repo: 'odoo-ps/acme', branch: '18.0-fix', isPushed: true, url: 'https://github.com/odoo-ps/acme', branchUrl: 'https://github.com/odoo-ps/acme/tree/18.0-fix', via: 'cwd' } as const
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
  expect(commandOf({ via: 'ref', ref: 'o/r#3' }, REPO)?.argv).toEqual(['gh', 'pr', 'view', '3', '-R', 'o/r', '--json', 'number,url,state,reviewDecision'])
  expect(commandOf({ via: 'dir', dir: '/wt' }, REPO)?.argv).toEqual(['gh', 'pr', 'list', '-R', 'odoo-ps/acme', '--head', '18.0-fix', '--state', 'all', '--limit', '10', '--json', 'number,url,state,reviewDecision,headRefOid,isCrossRepository'])
  expect(commandOf({ via: 'dir', dir: '/wt' }, { ...REPO, branch: '' })).toBeNull()
  expect(commandOf({ via: 'cwd', dir: '/c' }, null)).toBeNull()
})

test('repo of a GitHub remote, ssh or https', () => {
  expect(repoOf('git@github.com:odoo-ps/psbe-bozar.git\n')).toBe('odoo-ps/psbe-bozar')
  expect(repoOf('https://github.com/mgrenson/claude-mods')).toBe('mgrenson/claude-mods')
  expect(repoOf('https://x-access-token:t@github.com/o/r.git')).toBe('o/r')
  expect(repoOf('ssh://git@github.com/o/r.git')).toBe('o/r')
  expect(repoOf('git@gitlab.com:o/r.git')).toBe('')
})

test('repo and branch of a folder from git; branch link only once pushed', async () => {
  const git = (answers: Record<string, { exitCode: number; stdout: string }>) =>
    async (argv: string[]) => answers[argv.slice(3, 5).join(' ')] ?? { exitCode: 1, stdout: '' }
  const ok = (stdout: string) => ({ exitCode: 0, stdout })
  expect(await readRepo(git({ 'remote get-url': ok('git@github.com:odoo-ps/acme.git\n'), 'branch --show-current': ok('18.0-fix\n'), 'rev-parse --verify': ok('abc\n') }), { via: 'cwd', dir: '/c' })).toEqual(REPO)
  expect(await readRepo(git({ 'remote get-url': ok('git@github.com:odoo-ps/acme.git'), 'branch --show-current': ok('18.0-fix') }), { via: 'dir', dir: '/wt' }))
    .toEqual({ ...REPO, isPushed: false, branchUrl: '', via: 'dir' })
  expect(await readRepo(git({ 'remote get-url': ok('git@github.com:odoo-ps/acme.git'), 'branch --show-current': ok('') }), { via: 'cwd', dir: '/c' }))
    .toEqual({ ...REPO, branch: '', isPushed: false, branchUrl: '' })
  expect(await readRepo(git({}), { via: 'cwd', dir: '/c' })).toBeNull()
})

test('one entry per source, dropped without dir nor ref', () => {
  const list = withWatch(withWatch([], { source: 'a', dir: '/wt' }), { source: 'b', ref: 'o/r#3' })
  expect(list).toEqual([{ source: 'a', dir: '/wt' }, { source: 'b', ref: 'o/r#3' }])
  expect(withWatch(list, { source: 'a', dir: '/wt2' })).toEqual([{ source: 'b', ref: 'o/r#3' }, { source: 'a', dir: '/wt2' }])
  expect(withWatch(list, { source: 'b' })).toEqual([{ source: 'a', dir: '/wt' }])
  expect(withWatch([], { source: 'c', repo: 'o/r' })).toEqual([{ source: 'c', repo: 'o/r' }])
})

test('repo given by a plugin: shown without a branch, no PR asked', () => {
  const named = namedRepo([{ source: 'a', dir: '/wt' }, { source: 'b', repo: 'bad' }, { source: 'c', repo: 'odoo-ps/acme' }])
  expect(named).toEqual({ repo: 'odoo-ps/acme', branch: '', isPushed: false, url: 'https://github.com/odoo-ps/acme', branchUrl: '', via: 'repo' })
  expect(namedRepo([{ source: 'a', dir: '/wt' }])).toBeNull()
  expect(commandOf({ via: 'cwd', dir: '/c' }, named)).toBeNull()
  expect(sectionsOf(null, named)[0]?.blocks).toEqual([{ type: 'rows', rows: [{ text: 'Repo', tone: 'dim', value: 'odoo-ps/acme', href: 'https://github.com/odoo-ps/acme' }] }])
})

test('gh answers: open PR of a branch first, else the newest one to confirm by its head; failure on a known PR keeps the state', () => {
  const dir = { via: 'dir', dir: '/wt' } as const
  const list = (...prs: object[]) => ({ exitCode: 0, stdout: JSON.stringify(prs) })
  expect(prOf(dir, list(LISTED))).toEqual({ pr: PR })
  expect(prOf(dir, list({ ...LISTED, number: 13, state: 'MERGED' }, LISTED))).toEqual({ pr: PR })
  expect(prOf(dir, list({ ...LISTED, state: 'MERGED' }))).toEqual({ pr: { ...PR, state: 'MERGED' }, headRefOid: 'abc' })
  expect(prOf(dir, list({ ...LISTED, isCrossRepository: true }))).toEqual({ pr: null })
  expect(prOf(dir, list())).toEqual({ pr: null })
  expect(prOf({ via: 'ref', ref: 'odoo-ps/acme#12' }, { exitCode: 0, stdout: JSON.stringify({ ...VIEW, state: 'MERGED' }) }).pr?.state).toBe('MERGED')
  expect(prOf(dir, { exitCode: 1, stdout: '' })).toEqual({ pr: null })
  expect(prOf({ via: 'ref', ref: 'odoo-ps/acme#12' }, { exitCode: 1, stdout: '' }).pr).toBeUndefined()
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

test('section: rows Repo (link to the repo), Branch (link once pushed), then PR', () => {
  const repoRow = { text: 'Repo', tone: 'dim', value: 'odoo-ps/acme', href: REPO.url }
  const [one] = sectionsOf(null, REPO)
  expect(one?.blocks).toEqual([{ type: 'rows', rows: [repoRow, { text: 'Branch', tone: 'dim', value: '18.0-fix', href: REPO.branchUrl }] }])
  expect(one?.inline?.blocks).toEqual([{ type: 'links', links: [{ label: 'acme', href: REPO.url, text: 'acme' }] }])
  const local = sectionsOf(null, { ...REPO, isPushed: false, branchUrl: '' })[0]?.blocks[0]
  expect(local).toEqual({ type: 'rows', rows: [repoRow, { text: 'Branch', tone: 'dim', value: '18.0-fix', valueTone: 'default' }] })
  const [withPr] = sectionsOf(PR, REPO)
  const prRow = { text: 'PR', tone: 'dim', value: '#12', href: PR.url, notes: [{ text: 'Approved', tone: 'success' }] }
  expect(withPr?.blocks[0]).toEqual({ type: 'rows', rows: [repoRow, { text: 'Branch', tone: 'dim', value: '18.0-fix', href: REPO.branchUrl }, prRow] })
  expect(withPr?.inline).toEqual(sectionsOf(PR)[0]?.inline)
})

type Answers = { prs: object[]; isAncestor: boolean; branch: string; hasOrigin?: boolean }

function engine(on: Parameters<TestBody>[1], argvs: string[][], state: Map<string, unknown>, now: { at: number }, answers: Answers) {
  on('state.get', (_$, e) => ({ value: { value: state.get(`${e.plugin}/${e.key}`), version: 1 } as never }))
  on('state.set', (_$, e) => (state.set(`${e.plugin}/${e.key}`, e.value), { value: { isSet: true, version: 1 } as const }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('turn.complete', () => ({ text: '' }))
  on('session.cwd', () => ({ value: '/repo' }))
  on('clock.now', () => ({ value: now.at }))
  on('clock.every', () => ({ value: undefined as never }))
  on('process.run', (_$, e) => {
    argvs.push([...e.argv])
    const [tool, , , command] = e.argv
    const answer = (exitCode: number, stdout = '') => ({ value: { exitCode, stdout, stderr: '', isStdoutTruncated: false, isStderrTruncated: false } })
    if (tool === 'gh') return answer(0, JSON.stringify(answers.prs))
    if (command === 'remote') return answers.hasOrigin === false ? answer(2) : answer(0, 'git@github.com:odoo-ps/acme.git\n')
    if (command === 'branch') return answer(0, `${answers.branch}\n`)
    if (command === 'merge-base') return answer(answers.isAncestor ? 0 : 1)
    return answer(0, 'abc\n')
  })
}

const TURN = { answer: '', durationMs: 1, isAborted: false, turnId: 't1', reason: 'answer' } as const

test('the repo and the PR of the cwd are published; gh asked again after a minute or on a new branch', async ($, on) => {
  const argvs: string[][] = []
  const state = new Map<string, unknown>()
  const now = { at: 1_000_000 }
  const answers: Answers = { prs: [LISTED], isAncestor: true, branch: '18.0-fix' }
  engine(on, argvs, state, now, answers)
  const gh = () => argvs.filter(argv => argv[0] === 'gh').length
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await settled()
  expect(state.get('github-link/pr')).toEqual({ ...PR, via: 'cwd' })
  expect(state.get('github-link/repo')).toEqual(REPO)
  await $.turn.complete(TURN)
  await settled()
  expect(gh()).toBe(1)
  now.at += 61_000
  await $.turn.complete(TURN)
  await settled()
  expect(gh()).toBe(2)
  answers.branch = '18.0-other'
  answers.prs = []
  await $.turn.complete(TURN)
  await settled()
  expect(gh()).toBe(3)
  expect(state.get('github-link/pr')).toBeNull()
  expect((state.get('github-link/repo') as { branch: string }).branch).toBe('18.0-other')
})

test('a merged PR of the branch counts only when its head holds the local HEAD', async ($, on) => {
  const argvs: string[][] = []
  const state = new Map<string, unknown>()
  const answers: Answers = { prs: [{ ...LISTED, state: 'MERGED' }], isAncestor: false, branch: '18.0-fix' }
  engine(on, argvs, state, { at: 1_000_000 }, answers)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await settled()
  expect(argvs.some(argv => argv.join(' ') === 'git -C /repo merge-base --is-ancestor HEAD abc')).toBe(true)
  expect(state.get('github-link/pr') ?? null).toBeNull()
})

test('a merged PR of the branch, its head holding the local HEAD, is published', async ($, on) => {
  const state = new Map<string, unknown>()
  engine(on, [], state, { at: 1_000_000 }, { prs: [{ ...LISTED, state: 'MERGED' }], isAncestor: true, branch: '18.0-fix' })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await settled()
  expect(state.get('github-link/pr')).toEqual({ ...PR, state: 'MERGED', via: 'cwd' })
})

test('$.githubLink.watch after the session start: the section is drawn at once, without a turn', async () => {
  const hooks: Record<string, (...args: never[]) => Promise<unknown>> = {}
  register(((name: string, fn: never) => void (hooks[name] = fn)) as never, {} as never)
  const state = new Map<string, unknown>()
  const drawn: unknown[] = []
  const run = async (argv: string[]) => ({ exitCode: argv.includes('remote') ? 2 : 0, stdout: '' })
  const base = {
    state: {
      get: async (one: { plugin: string; key: string }) => ({ value: state.get(`${one.plugin}/${one.key}`) }),
      set: async (one: { plugin: string; key: string }, value: unknown) => void state.set(`${one.plugin}/${one.key}`, value),
    },
    process: { run },
    session: { cwd: async () => '/' },
    clock: { now: async () => 1_000_000, every: () => {} },
  }
  const built = (await hooks['engine.create']!({} as never, {} as never, (async () => base) as never)) as { githubLink: { watch: (one: object) => Promise<void> } }
  const $ = { ...base, panel: { section: async (one: unknown) => void drawn.push(one), remove: async () => {} } }
  await hooks['session.start']!($ as never, {} as never, (async () => ({})) as never)
  await settled()
  expect(drawn).toEqual([])
  await built.githubLink.watch({ source: 'odoo', repo: 'odoo-ps/acme' })
  expect(drawn).toEqual(sectionsOf(null, { repo: 'odoo-ps/acme', branch: '', isPushed: false, url: 'https://github.com/odoo-ps/acme', branchUrl: '', via: 'repo' }))
})

test('a cwd without a GitHub origin: the repo given by a plugin is published, without a PR nor gh', async ($, on) => {
  const argvs: string[][] = []
  const state = new Map<string, unknown>()
  engine(on, argvs, state, { at: 1_000_000 }, { prs: [LISTED], isAncestor: true, branch: '18.0-fix', hasOrigin: false })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await settled()
  expect(state.get('github-link/repo') ?? null).toBeNull()
  state.set('github-link/watches', [{ source: 'odoo', repo: 'odoo-ps/acme' }])
  await $.turn.complete(TURN)
  await settled()
  expect(state.get('github-link/repo')).toEqual({ repo: 'odoo-ps/acme', branch: '', isPushed: false, url: 'https://github.com/odoo-ps/acme', branchUrl: '', via: 'repo' })
  expect(state.get('github-link/pr') ?? null).toBeNull()
  expect(argvs.some(argv => argv[0] === 'gh')).toBe(false)
})

test('a swapped conversation (session.load): read again (gh too) and drawn again, not on a skipped load', async () => {
  const hooks: Record<string, (...args: never[]) => Promise<unknown>> = {}
  register(((name: string, fn: never) => void (hooks[name] = fn)) as never, {} as never)
  const state = new Map<string, unknown>()
  const drawn: unknown[] = []
  const argvs: string[][] = []
  const run = async (argv: string[]) => {
    argvs.push(argv)
    if (argv[0] === 'gh') return { exitCode: 0, stdout: JSON.stringify([LISTED]) }
    if (argv.includes('remote')) return { exitCode: 0, stdout: 'git@github.com:odoo-ps/acme.git\n' }
    if (argv.includes('branch')) return { exitCode: 0, stdout: '18.0-fix\n' }
    return { exitCode: 0, stdout: 'abc\n' }
  }
  const $ = {
    state: {
      get: async (one: { plugin: string; key: string }) => ({ value: one.key === 'sections' ? { value: drawn } : state.get(`${one.plugin}/${one.key}`) }),
      set: async (one: { plugin: string; key: string }, value: unknown) => void state.set(`${one.plugin}/${one.key}`, value),
    },
    process: { run },
    session: { cwd: async () => '/repo' },
    clock: { now: async () => 1_000_000, every: () => {}, sleep: () => new Promise<void>(() => {}) },
    panel: { section: async (one: unknown) => void drawn.push(one), remove: async () => {} },
  }
  const gh = () => argvs.filter(argv => argv[0] === 'gh').length
  const fire = async (name: string, result: object = {}) => {
    await hooks[name]!($ as never, {} as never, (async () => result) as never)
    await settled()
  }
  await fire('turn.complete')
  await fire('turn.complete')
  expect([drawn.length, gh()]).toEqual([1, 1])
  await fire('session.load', { skip: true })
  expect([drawn.length, gh()]).toEqual([1, 1])
  await fire('session.load')
  expect([drawn.length, gh()]).toEqual([2, 2])
})

test('a section lost by side-panel: pushed again with the same content, at the next turn and after a swapped conversation', async () => {
  const hooks: Record<string, (...args: never[]) => Promise<unknown>> = {}
  register(((name: string, ...rest: never[]) => void (hooks[name] = rest.at(-1)!)) as never, {} as never)
  const state = new Map<string, unknown>()
  const drawn: string[] = []
  const waits: (() => void)[] = []
  const held = () => ((state.get('side-panel/sections') as { value: { id: string }[] } | undefined)?.value ?? [])
  const $ = {
    plugin: { root: '/p' },
    sessionLabels: { cli: () => '/sl', resolvers: async () => {} },
    session: { id: async () => 'abc-1', cwd: async () => '/repo' },
    clock: { now: async () => 1_000_000, every: () => {}, sleep: () => new Promise<void>(resolve => void waits.push(resolve)) },
    state: {
      get: async (one: { plugin: string; key: string }) => ({ value: state.get(`${one.plugin}/${one.key}`) }),
      set: async (one: { plugin: string; key: string }, value: unknown) => void state.set(`${one.plugin}/${one.key}`, value),
    },
    process: { run: async (argv: string[]) => ({ exitCode: 0, stdout: argv[0] === 'gh' ? JSON.stringify([LISTED]) : argv.includes('remote') ? 'git@github.com:odoo-ps/acme.git\n' : argv.includes('branch') ? '18.0-fix\n' : 'abc\n' }) },
    githubLink: { watch: async () => {} },
    panel: {
      section: async (one: { id: string }) => {
        drawn.push(one.id)
        state.set('side-panel/sections', { value: [...held().filter(other => other.id !== one.id), one] })
      },
      remove: async () => {},
    },
  }
  const fire = async (name: string) => {
    await hooks[name]!($ as never, {} as never, (async () => ({})) as never)
    await settled()
  }
  await fire('turn.complete')
  const count = drawn.length
  expect(count).toBeGreaterThan(0)
  await fire('turn.complete')
  expect(drawn.length).toBe(count) // still there: nothing pushed
  state.delete('side-panel/sections')
  await fire('turn.complete')
  expect(drawn.length).toBe(2 * count)
  await fire('session.load')
  expect(drawn.length).toBe(3 * count)
  state.delete('side-panel/sections') // lost after the push of the load
  for (const wake of waits) wake()
  await settled()
  expect(drawn.length).toBe(4 * count)
})
