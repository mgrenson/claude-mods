import type { EngineInterface, Register } from 'claude-code'

import type { GithubPr, GithubLinkWatch, GithubRepo, PanelLink, PanelRow, PanelSection, PanelTone } from '../types'

// Read by any plugin with $.state.get({ plugin: 'github-link', key: 'pr' | 'repo' }), followed by a state.set hook.
const PR = { plugin: 'github-link', key: 'pr' } as const
const REPO = { plugin: 'github-link', key: 'repo' } as const
const WATCHES = { plugin: 'github-link', key: 'watches' } as const
const FIELDS = 'number,url,state,reviewDecision'
const LIST_FIELDS = `${FIELDS},headRefOid,isCrossRepository`
const REF_RE = /^([\w.-]+\/[\w.-]+)#(\d+)$/
const REPO_RE = /^[\w.-]+\/[\w.-]+$/
const REMOTE_RE = /^(?:git@github\.com:|ssh:\/\/git@github\.com\/|https:\/\/(?:[^@/]+@)?github\.com\/)([\w.-]+\/[\w.-]+?)(?:\.git)?\/?$/
// gh is asked at most once a minute for the same target (a turn, the timer).
const TTL_MS = 60_000
const ID = 'github-link'
// Sections held by side-panel, read without a dependency: one lost there (swapped conversation) is pushed again.
const SECTIONS = { plugin: 'side-panel', key: 'sections' } as const
// After a swapped conversation, read once more: its labels are noted, and a section lost meanwhile comes back.
const LOAD_RETRY_MS = 3_000

// Module state: starts over on a reload.
let isReading = false
let isAgain = false
let isForcedAgain = false
let lastRead = { target: '', at: 0 }
let pushedJson = ''
let isTicking = false
// Draws from the state through the $ of the last hook: watch uses it ($.panel is out of reach of the engine of engine.create).
let redraw: (() => Promise<void>) | undefined

type Via = 'ref' | 'dir' | 'cwd'
type Target = { via: Via; ref?: string; dir?: string }
type Run = { exitCode: number; stdout: string }
type Runner = (argv: string[], options: { timeoutMs: number; cwd?: string }) => Promise<Run>
type Listed = { number: number; url: string; state: 'OPEN' | 'CLOSED' | 'MERGED'; reviewDecision?: string; headRefOid?: string; isCrossRepository?: boolean }

/** `ref` of a plugin first, else the `dir` of a plugin, else the cwd. */
export function targetOf(watches: GithubLinkWatch[], cwd: string): Target {
  const ref = watches.find(one => one.ref && REF_RE.test(one.ref))?.ref
  if (ref) return { via: 'ref', ref }
  return folderOf(watches, cwd)
}

/** The folder of the session: the `dir` of a plugin, else the cwd. */
export function folderOf(watches: GithubLinkWatch[], cwd: string): Target {
  const dir = watches.find(one => one.dir)?.dir
  return dir ? { via: 'dir', dir } : { via: 'cwd', dir: cwd }
}

/** `<org>/<repo>` of a GitHub remote (ssh or https), else `''`. */
export function repoOf(remote: string): string {
  return REMOTE_RE.exec(remote.trim())?.[1] ?? ''
}

/** Repo and branch of a folder, from git only (no network); `null` without a GitHub `origin`. */
export async function readRepo(run: Runner, folder: Target): Promise<GithubRepo> {
  const git = (...args: string[]) => run(['git', '-C', folder.dir!, ...args], { timeoutMs: 5_000 }).catch(() => NO_RUN)
  const remote = await git('remote', 'get-url', 'origin')
  const repo = remote.exitCode === 0 ? repoOf(remote.stdout) : ''
  if (!repo) return null
  const branch = (await git('branch', '--show-current')).stdout.trim()
  const isPushed = Boolean(branch) && (await git('rev-parse', '--verify', '-q', `refs/remotes/origin/${branch}`)).exitCode === 0
  const url = `https://github.com/${repo}`
  return { repo, branch, isPushed, url, branchUrl: isPushed ? `${url}/tree/${branch}` : '', via: folder.via as 'dir' | 'cwd' }
}

/** The `repo` (`<org>/<repo>`) given by a plugin, without a branch: used when the folder has no GitHub `origin`. */
export function namedRepo(watches: GithubLinkWatch[]): GithubRepo {
  const repo = watches.find(one => one.repo && REPO_RE.test(one.repo))?.repo
  return repo ? { repo, branch: '', isPushed: false, url: `https://github.com/${repo}`, branchUrl: '', via: 'repo' } : null
}

/** The gh command: the known PR, else the PRs (any state) of the branch of the repo; `null`: nothing to ask. */
export function commandOf(target: Target, repo: GithubRepo): { argv: string[]; options: { timeoutMs: number } } | null {
  const m = target.ref ? REF_RE.exec(target.ref) : null
  if (m) return { argv: ['gh', 'pr', 'view', m[2]!, '-R', m[1]!, '--json', FIELDS], options: { timeoutMs: 20_000 } }
  if (!repo?.branch) return null
  return { argv: ['gh', 'pr', 'list', '-R', repo.repo, '--head', repo.branch, '--state', 'all', '--limit', '10', '--json', LIST_FIELDS], options: { timeoutMs: 20_000 } }
}

function toPr(data: Listed, via: Via): NonNullable<GithubPr> {
  const repo = /^https:\/\/github\.com\/([^/]+\/[^/]+)\/pull\//.exec(data.url)?.[1]
  const reviewDecision = (data.reviewDecision ?? '') as NonNullable<GithubPr>['reviewDecision']
  return { ref: repo ? `${repo}#${data.number}` : '', number: data.number, url: data.url, state: data.state, reviewDecision, via }
}

/**
 * The PR of a gh answer. By ref: the PR as is; `undefined` when gh failed (keep the state).
 * By branch (newest first): the open one, else the newest closed / merged one, to be confirmed by `isCurrent`
 * (its head holds the local HEAD: a reused branch does not bring back an old PR).
 */
export function prOf(target: Target, run: Run): { pr: GithubPr | undefined; headRefOid?: string } {
  const failed = target.via === 'ref' ? undefined : null
  if (run.exitCode !== 0) return { pr: failed }
  try {
    if (target.via === 'ref') return { pr: toPr(JSON.parse(run.stdout) as Listed, 'ref') }
    const list = (JSON.parse(run.stdout) as Listed[]).filter(one => !one.isCrossRepository)
    const found = list.find(one => one.state === 'OPEN') ?? list[0]
    if (!found) return { pr: null }
    return { pr: toPr(found, target.via), ...(found.state === 'OPEN' ? {} : { headRefOid: found.headRefOid ?? '' }) }
  } catch {
    return { pr: failed }
  }
}

// No gh / git: like a failure.
const NO_RUN: Run = { exitCode: 127, stdout: '' }

// What read needs of the engine: closures, since the engine of engine.create (beneath) cannot be passed as is.
type Ops = {
  run: Runner
  cwd: () => Promise<string>
  now: () => Promise<number>
  watches: () => Promise<unknown>
  pr: { get: () => Promise<unknown>; set: (value: GithubPr) => Promise<unknown> }
  repo: { get: () => Promise<unknown>; set: (value: GithubRepo) => Promise<unknown> }
}

function opsOf($: EngineInterface): Ops {
  return {
    run: (argv, options) => $.process.run(argv, options),
    cwd: () => $.session.cwd(),
    now: () => $.clock.now(),
    watches: async () => (await $.state.get(WATCHES)).value,
    pr: { get: async () => (await $.state.get(PR)).value, set: value => $.state.set(PR, value) },
    repo: { get: async () => (await $.state.get(REPO)).value, set: value => $.state.set(REPO, value) },
  }
}

/** Repo of the folder (always, local) and PR (gh, at most once per TTL for the same target and branch, unless forced). */
async function read(ops: Ops, isForced: boolean): Promise<void> {
  const watches = ((await ops.watches()) ?? []) as GithubLinkWatch[]
  const cwd = await ops.cwd()
  const folder = folderOf(watches, cwd)
  const repo = (await readRepo(ops.run, folder)) ?? namedRepo(watches)
  await setIfChanged(ops.repo, repo)
  const target = targetOf(watches, cwd)
  const key = JSON.stringify([target, repo?.repo, repo?.branch])
  const at = await ops.now()
  if (!isForced && key === lastRead.target && at - lastRead.at < TTL_MS) return
  lastRead = { target: key, at }
  const command = commandOf(target, repo)
  if (!command) return setIfChanged(ops.pr, null)
  const answer = prOf(target, await ops.run(command.argv, command.options).catch(() => NO_RUN))
  let pr = answer.pr
  if (pr && answer.headRefOid !== undefined) {
    const oid = answer.headRefOid
    const isCurrent = Boolean(oid) && (await ops.run(['git', '-C', folder.dir!, 'merge-base', '--is-ancestor', 'HEAD', oid], { timeoutMs: 5_000 }).catch(() => NO_RUN)).exitCode === 0
    if (!isCurrent) pr = null
  }
  if (pr !== undefined) await setIfChanged(ops.pr, pr)
}

async function setIfChanged<T>(one: { get: () => Promise<unknown>; set: (value: T) => Promise<unknown> }, value: T): Promise<void> {
  if (JSON.stringify((await one.get()) ?? null) !== JSON.stringify(value)) await one.set(value)
}

/** Reads the repo and the PR, then pushes the section. */
export async function refresh($: EngineInterface, isForced = false): Promise<void> {
  if (isReading) {
    isAgain = true
    isForcedAgain ||= isForced
    return
  }
  isReading = true
  try {
    let isForcedNow = isForced
    do {
      isAgain = false
      await read(opsOf($), isForcedNow)
      isForcedNow = isForcedAgain
      isForcedAgain = false
    } while (isAgain)
    await repush($)
  } finally {
    isReading = false
  }
}

/** Pushes the section from the state published (not read again). */
async function repush($: EngineInterface): Promise<void> {
  await push($, sectionsOf(((await $.state.get(PR)).value ?? null) as GithubPr, ((await $.state.get(REPO)).value ?? null) as GithubRepo))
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

const STATES: Record<string, { text: string; tone: PanelTone }> = {
  APPROVED: { text: 'Approved', tone: 'success' },
  CHANGES_REQUESTED: { text: 'Changes requested', tone: 'error' },
  OPEN: { text: 'Open', tone: 'active' },
  MERGED: { text: 'Merged', tone: 'lavender' },
  CLOSED: { text: 'Closed', tone: 'inactive' },
}

/**
 * Zone `links`: row Repo (link to the repo), row Branch (link to the branch once pushed), row PR (number as a link,
 * state in its color). Inline: `PR #n`, else the repo name.
 */
export function sectionsOf(pr: GithubPr, repo: GithubRepo = null): PanelSection[] {
  const rows: PanelRow[] = []
  if (repo) rows.push({ text: 'Repo', tone: 'dim', value: repo.repo, href: repo.url })
  if (repo?.branch) rows.push({ text: 'Branch', tone: 'dim', value: repo.branch, ...(repo.branchUrl ? { href: repo.branchUrl } : { valueTone: 'default' as const }) })
  let link: PanelLink | undefined
  if (pr) {
    const state = (pr.state === 'OPEN' && STATES[pr.reviewDecision]) || STATES[pr.state] || { text: pr.state, tone: 'default' as const }
    rows.push({ text: 'PR', tone: 'dim', value: `#${pr.number}`, href: pr.url, notes: [state] })
    link = { label: `PR #${pr.number}`, href: pr.url, text: pr.ref.replace(/^[^/]*\/(.*)#/, '$1 #') || `#${pr.number}` }
  } else if (repo) {
    const name = repo.repo.replace(/^[^/]*\//, '')
    link = { label: name, href: repo.url, text: name }
  }
  if (!rows.length) return []
  return [{
    id: ID,
    zone: 'links',
    order: 5,
    blocks: [{ type: 'rows', rows }],
    ...(link ? { inline: { zone: 'line', blocks: [{ type: 'links', links: [link] }] } } : {}),
  }]
}

/** Replaces the entry of a source (dropped without dir, ref nor repo). */
export function withWatch(list: GithubLinkWatch[], watch: GithubLinkWatch): GithubLinkWatch[] {
  const entry: GithubLinkWatch = {
    source: watch.source,
    ...(watch.dir ? { dir: watch.dir } : {}),
    ...(watch.ref ? { ref: watch.ref } : {}),
    ...(watch.repo ? { repo: watch.repo } : {}),
  }
  const rest = list.filter(one => one.source !== watch.source)
  return entry.dir || entry.ref || entry.repo ? [...rest, entry] : rest
}

// While a PR is open, its state is asked again every minute.
function tick($: EngineInterface): void {
  if (isTicking) return
  isTicking = true
  try {
    $.clock.every(TTL_MS, async () => {
      const pr = (await $.state.get(PR)).value
      if (pr && pr.state === 'OPEN') await refresh($)
    })
  } catch {
    isTicking = false
  }
}

export const register: Register = on => {
  on('engine.create', async ($, e, next) => {
    const beneath = await next(e)
    // The watches changed: git and gh are asked now, the section drawn at once (no state.set hook: the engine skips
    // the hooks of a plugin on its own writes).
    const watch = async (args: GithubLinkWatch) => {
      const list = ((await beneath.state.get(WATCHES)).value ?? []) as GithubLinkWatch[]
      const changed = withWatch(list, args)
      if (JSON.stringify(changed) === JSON.stringify(list)) return
      await beneath.state.set(WATCHES, changed)
      await read({
        run: (argv, options) => beneath.process.run(argv, options),
        cwd: () => beneath.session.cwd(),
        now: () => beneath.clock.now(),
        watches: async () => (await beneath.state.get(WATCHES)).value,
        pr: { get: async () => (await beneath.state.get(PR)).value, set: value => beneath.state.set(PR, value) },
        repo: { get: async () => (await beneath.state.get(REPO)).value, set: value => beneath.state.set(REPO, value) },
      }, true)
      if (redraw) await redraw()
    }
    return { ...beneath, githubLink: { watch } }
  })

  on('session.start', async ($, e, next) => {
    const started = await next(e)
    redraw = () => repush($)
    void refresh($)
    tick($)
    return started
  })

  // /clear, /resume, /branch, a rewind: another session id, its own panel sections and state -> the caches of this
  // load were for the session left: read again (gh too) and drawn again.
  on('session.load', async ($, e, next) => {
    const loaded = await next(e)
    if (!loaded.skip) {
      pushedJson = ''
      lastRead = { target: '', at: 0 }
      redraw = () => repush($)
      void refresh($, true)
      void $.clock.sleep(LOAD_RETRY_MS).then(() => refresh($))
    }
    return loaded
  })

  on('turn.complete', async ($, e, next) => {
    const done = await next(e)
    redraw = () => repush($)
    void refresh($)
    return done
  })
}
