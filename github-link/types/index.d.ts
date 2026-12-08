/** A PR followed for a plugin: `ref` (`<org>/<repo>#<n>`) first, else the open PR of the branch of `dir`. */
export type GithubLinkWatch = { source: string; dir?: string; ref?: string }

/**
 * What github-link publishes: the PR of the session (`gh pr view`), `null` without one.
 * `via`: what found it (`ref` given by a plugin, branch of a `dir` given by a plugin, else branch of the cwd).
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
 * Called softly by any plugin, without a dependency: `try { await $.githubLink.watch({ source: 'me', dir }) } catch {}`.
 * One entry per source, replaced at each call; neither `dir` nor `ref`: the entry is dropped.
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
    'github-link': { pr: GithubPr; watches: GithubLinkWatch[] }
  }
}
