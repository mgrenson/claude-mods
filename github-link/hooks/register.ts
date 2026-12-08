import type { EngineInterface, Register } from 'claude-code'

import type { GithubPr, GithubLinkWatch, PanelSection, PanelTone } from '../types'

// Read by any plugin with $.state.get({ plugin: 'github-link', key: 'pr' }), followed by a state.set hook.
const PR = { plugin: 'github-link', key: 'pr' } as const
const WATCHES = { plugin: 'github-link', key: 'watches' } as const
const FIELDS = 'number,url,state,reviewDecision'
const REF_RE = /^([\w.-]+\/[\w.-]+)#(\d+)$/
// gh is asked at most once a minute for the same target (a turn, the timer).
const TTL_MS = 60_000
const ID = 'github-link'

// Module state: starts over on a reload.
let isReading = false
let isAgain = false
let isForcedAgain = false
let lastRead = { target: '', at: 0 }
let pushedJson = ''
let isTicking = false

type Target = { via: 'ref' | 'dir' | 'cwd'; ref?: string; dir?: string }

/** `ref` of a plugin first, else the `dir` of a plugin, else the cwd. */
export function targetOf(watches: GithubLinkWatch[], cwd: string): Target {
  const ref = watches.find(one => one.ref && REF_RE.test(one.ref))?.ref
  if (ref) return { via: 'ref', ref }
  const dir = watches.find(one => one.dir)?.dir
  return dir ? { via: 'dir', dir } : { via: 'cwd', dir: cwd }
}

/** The PR of a gh answer; one found by branch counts only while open. `undefined`: gh failed on a known PR (keep the state). */
export function prOf(target: Target, run: { exitCode: number; stdout: string }): GithubPr | undefined {
  if (run.exitCode !== 0) return target.via === 'ref' ? undefined : null
  try {
    const data = JSON.parse(run.stdout) as { number: number; url: string; state: 'OPEN' | 'CLOSED' | 'MERGED'; reviewDecision?: string }
    const repo = /^https:\/\/github\.com\/([^/]+\/[^/]+)\/pull\//.exec(data.url)?.[1]
    if (target.via !== 'ref' && data.state !== 'OPEN') return null
    const reviewDecision = (data.reviewDecision ?? '') as NonNullable<GithubPr>['reviewDecision']
    return { ref: repo ? `${repo}#${data.number}` : '', number: data.number, url: data.url, state: data.state, reviewDecision, via: target.via }
  } catch {
    return target.via === 'ref' ? undefined : null
  }
}

/** The gh command of a target: the known PR, else the PR of the branch checked out in its folder. */
export function commandOf(target: Target): { argv: string[]; options: { timeoutMs: number; cwd?: string } } {
  const m = target.ref ? REF_RE.exec(target.ref) : null
  if (m) return { argv: ['gh', 'pr', 'view', m[2]!, '-R', m[1]!, '--json', FIELDS], options: { timeoutMs: 20_000 } }
  return { argv: ['gh', 'pr', 'view', '--json', FIELDS], options: { timeoutMs: 20_000, cwd: target.dir } }
}

// No gh: like a failure.
const NO_RUN = { exitCode: 127, stdout: '' }

async function readPr($: EngineInterface, target: Target): Promise<GithubPr | undefined> {
  const command = commandOf(target)
  const run = await $.process.run(command.argv, command.options).catch(() => NO_RUN)
  return prOf(target, run)
}

async function readWatches($: EngineInterface): Promise<GithubLinkWatch[]> {
  return ((await $.state.get(WATCHES)).value ?? []) as GithubLinkWatch[]
}

/** Asks gh (at most once per TTL for the same target, unless forced), publishes the PR when it changed, pushes its section. */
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
      const target = targetOf(await readWatches($), await $.session.cwd())
      const key = JSON.stringify(target)
      const at = await $.clock.now()
      if (isForcedNow || key !== lastRead.target || at - lastRead.at >= TTL_MS) {
        lastRead = { target: key, at }
        const pr = await readPr($, target)
        const previous = (await $.state.get(PR)).value
        if (pr !== undefined && JSON.stringify(previous ?? null) !== JSON.stringify(pr)) await $.state.set(PR, pr)
      }
      isForcedNow = isForcedAgain
      isForcedAgain = false
    } while (isAgain)
    // pushed even when not read again: a PR read by $.githubLink.watch (it cannot reach side-panel itself)
    await push($, sectionsOf(((await $.state.get(PR)).value ?? null) as GithubPr))
  } finally {
    isReading = false
  }
}

async function push($: EngineInterface, sections: PanelSection[]): Promise<void> {
  const json = JSON.stringify(sections)
  if (json === pushedJson) return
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

/** Row PR in the zone `links`: number (link) then its state in its color; inline: `PR #n`. */
export function sectionsOf(pr: GithubPr): PanelSection[] {
  if (!pr) return []
  const state = (pr.state === 'OPEN' && STATES[pr.reviewDecision]) || STATES[pr.state] || { text: pr.state, tone: 'default' as const }
  const text = pr.ref.replace(/^[^/]*\/(.*)#/, '$1 #') || `#${pr.number}`
  return [{
    id: ID,
    zone: 'links',
    order: 5,
    blocks: [{ type: 'rows', rows: [{ text: 'PR', tone: 'dim', value: `#${pr.number}`, href: pr.url, notes: [state] }] }],
    inline: { zone: 'line', blocks: [{ type: 'links', links: [{ label: `PR #${pr.number}`, href: pr.url, text }] }] },
  }]
}

/** Replaces the entry of a source (dropped without dir nor ref); whether the watches changed. */
export function withWatch(list: GithubLinkWatch[], watch: GithubLinkWatch): GithubLinkWatch[] {
  const entry: GithubLinkWatch = { source: watch.source, ...(watch.dir ? { dir: watch.dir } : {}), ...(watch.ref ? { ref: watch.ref } : {}) }
  const rest = list.filter(one => one.source !== watch.source)
  return entry.dir || entry.ref ? [...rest, entry] : rest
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
    // The watches changed: gh is asked now (the section follows at the next refresh of the module).
    const watch = async (args: GithubLinkWatch) => {
      const list = ((await beneath.state.get(WATCHES)).value ?? []) as GithubLinkWatch[]
      const changed = withWatch(list, args)
      if (JSON.stringify(changed) === JSON.stringify(list)) return
      await beneath.state.set(WATCHES, changed)
      const target = targetOf(changed, await beneath.session.cwd())
      const command = commandOf(target)
      lastRead = { target: JSON.stringify(target), at: await beneath.clock.now() }
      const pr = prOf(target, await beneath.process.run(command.argv, command.options).catch(() => NO_RUN))
      if (pr === undefined) return
      const previous = (await beneath.state.get(PR)).value
      if (JSON.stringify(previous ?? null) !== JSON.stringify(pr)) await beneath.state.set(PR, pr)
    }
    return { ...beneath, githubLink: { watch } }
  })

  on('session.start', async ($, e, next) => {
    const started = await next(e)
    void refresh($)
    tick($)
    return started
  })

  on('turn.complete', async ($, e, next) => {
    const done = await next(e)
    void refresh($)
    return done
  })
}
