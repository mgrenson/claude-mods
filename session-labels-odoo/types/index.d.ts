/**
 * What session-labels-odoo publishes for the session (`odoo_labels.py state`): `{}` outside an Odoo session.
 * Read by any plugin with $.state.get({ plugin: 'session-labels-odoo', key: 'odoo' }), followed by a state.set hook.
 */
export type OdooSession = {
  client?: string
  /** Digits of the odoo.com task, when the session has a task. */
  taskId?: string
  /** From the client file (`client_var`): `18.0`, `staging`... */
  version?: string
  flow?: string
  /** `<org>/<repo>` of the client (`client_var repo ADDONS_PATH`), given to github-link while the task has no worktree. */
  repo?: string
  /** Worktree of the task and its branch, while it exists. */
  worktree?: string
  branch?: string
  links?: PanelLink[]
  error?: string
}

// Contract of side-panel and github-link, declared here without a dependency: called softly (`try { ... } catch {}`).
export type PanelTone = 'default' | 'dim' | 'inactive' | 'success' | 'warning' | 'error' | 'active' | 'accent' | 'pink' | 'lavender'
export type PanelText = { text: string; tone?: PanelTone; isBold?: boolean }
export type PanelLink = { label: string; href: string; text: string }
export type PanelRow = PanelText & { value: string; valueTone?: PanelTone; href?: string; notes?: PanelText[] }
export type PanelBlock =
  | { type: 'heading'; text: string }
  | { type: 'rows'; rows: PanelRow[] }
  | { type: 'links'; links: PanelLink[] }
  | ({ type: 'text' } & PanelText)
export type PanelSection = {
  id: string
  zone: string
  order: number
  title?: string
  blocks: PanelBlock[]
  inline?: { zone: 'top' | 'line' | 'bottom'; blocks: PanelBlock[] }
}
// Contract of session-labels (dependency): registers a resolver, called softly.
export type SessionLabelsResolvers = (args: { source: string; path: string; priority?: number }) => Promise<void>
export type GithubLinkWatch = { source: string; dir?: string; ref?: string; repo?: string }

declare module 'claude-code' {
  interface EngineInterface {
    panel: {
      section: (section: PanelSection) => Promise<void>
      remove: (args: { id: string }) => Promise<void>
    }
    sessionLabels: { resolvers: SessionLabelsResolvers }
    githubLink: {
      watch: (args: GithubLinkWatch) => Promise<void>
    }
  }
  interface PluginState {
    'session-labels-odoo': { odoo: OdooSession }
  }
}
