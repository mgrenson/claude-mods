/**
 * A PR followed for a plugin: `ref` (`<org>/<repo>#<n>`) first, else the PR of the branch of `dir` (also the folder of
 * `repo`). `repo` (`<org>/<repo>`): the repo shown, without a branch nor a PR, when neither `dir` nor the cwd has a GitHub `origin`.
 */
export type GithubLinkWatch = { source: string; dir?: string; ref?: string; repo?: string }

/**
 * What github-link publishes: the PR of the session, `null` without one.
 * `via`: what found it (`ref` given by a plugin, branch of a `dir` given by a plugin, else branch of the cwd).
 * Found by branch: the open one, else the newest closed / merged one whose head holds the local HEAD.
 */
export type GithubPr = {
  ref: string
  number: number
  url: string
  state: 'OPEN' | 'CLOSED' | 'MERGED'
  reviewDecision: '' | 'APPROVED' | 'CHANGES_REQUESTED' | 'REVIEW_REQUIRED'
  via: 'ref' | 'dir' | 'cwd'
} | null

/**
 * Repo of the folder of the session (`dir` given by a plugin, else the cwd), read from git without network; without a
 * GitHub `origin`: the `repo` given by a plugin (`via: 'repo'`, branch `''`), else `null`. `branch`: `''` when detached;
 * `url`: the repo; `branchUrl`: the branch once pushed (`origin/<branch>` known), else `''`.
 */
export type GithubRepo = { repo: string; branch: string; isPushed: boolean; url: string; branchUrl: string; via: 'dir' | 'cwd' | 'repo' } | null

/**
 * Called softly by any plugin, without a dependency: `try { await $.githubLink.watch({ source: 'me', dir }) } catch {}`.
 * One entry per source, replaced at each call; no `dir`, `ref` nor `repo`: the entry is dropped.
 */
export type GithubLinkApi = { watch: (args: GithubLinkWatch) => Promise<void> }

// Contract of side-panel, declared here without a dependency: called softly.
export type PanelTone = 'default' | 'dim' | 'inactive' | 'success' | 'warning' | 'error' | 'active' | 'accent' | 'pink' | 'lavender'
export type PanelText = { text: string; tone?: PanelTone; isBold?: boolean }
export type PanelLink = { label: string; href: string; text: string }
export type PanelRow = PanelText & { value: string; valueTone?: PanelTone; href?: string; notes?: PanelText[] }
export type PanelBlock = { type: 'links'; links: PanelLink[] } | { type: 'rows'; rows: PanelRow[] }
export type PanelSection = {
  id: string
  zone: string
  order: number
  blocks: PanelBlock[]
  inline?: { zone: 'top' | 'line' | 'bottom'; blocks: PanelBlock[] }
}

declare module 'claude-code' {
  interface EngineInterface {
    githubLink: GithubLinkApi
    panel: {
      section: (section: PanelSection) => Promise<void>
      remove: (args: { id: string }) => Promise<void>
    }
  }
  interface PluginState {
    'github-link': { pr: GithubPr; repo: GithubRepo; watches: GithubLinkWatch[] }
  }
}
