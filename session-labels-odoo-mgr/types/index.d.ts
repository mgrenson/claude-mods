/** What session-labels-odoo-mgr publishes: the local URL of the Odoo instance of the session, `{}` without one. */
export type OdooLocal = { url?: string; error?: string; server?: OdooServer }

/** State of the local server, as `odoo-local status --json` answers; `pending` (stopping...) is set here while an action runs. */
export type OdooServer = { state: 'stopped' | 'starting' | 'running' | 'failed' | 'external'; port: number; pid: number | null; error?: string; pending?: string }

/** The part of the state of session-labels-odoo (dependency) read here. */
export type OdooSession = { client?: string; taskId?: string }

// Contract of side-panel, declared here without a dependency: called softly (`try { ... } catch {}`).
export type PanelLink = { label: string; href: string; text: string }
export type PanelText = { text: string; tone?: 'dim' | 'success' | 'warning' | 'error' }
export type PanelAction = { id: string; label: string; tone?: 'dim' | 'success' | 'warning' | 'error' }
export type PanelRow = PanelText & { value: string; href?: string; notes?: PanelText[]; actions?: PanelAction[] }
export type PanelBlock = { type: 'links'; links: PanelLink[] } | { type: 'rows'; rows: PanelRow[] } | { type: 'text'; text: string; tone?: 'error' }
export type PanelSection = {
  id: string
  zone: string
  order: number
  blocks: PanelBlock[]
  inline?: { zone: 'top' | 'line' | 'bottom'; blocks: PanelBlock[] }
}

declare module 'claude-code' {
  interface EngineInterface {
    panel: {
      section: (section: PanelSection) => Promise<void>
      remove: (args: { id: string }) => Promise<void>
    }
  }
  interface PluginState {
    'session-labels-odoo-mgr': { local: OdooLocal; logs: { key: string; text: string } }
  }
}
