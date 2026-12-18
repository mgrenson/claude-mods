/** What session-labels-odoo-mgr publishes: the local URL of the Odoo instance of the session, `{}` without one. */
export type OdooLocal = { url?: string; error?: string; server?: OdooServer }

/**
 * State of the local server, as `odoo-local status --json [--plan]` answers; `modules`: what an update (running or failed) is about; `debug`: port of debugpy; `debug_wait`: debugpy waits for the debugger; `log`: path of its log file;
 * `plan` (`--plan`): modules of the update button (lagging first), how many lag (updated by any start), the text file of the list; `plan_error` when the DB could not be read;
 * `pending` (stopping...) is set here while an action runs.
 */
export type OdooServer = { state: 'stopped' | 'updating' | 'starting' | 'running' | 'failed' | 'external'; port: number; pid: number | null; error?: string; modules?: string[]; debug?: number; debug_wait?: boolean; log?: string; plan?: { modules: string[]; behind: number; file?: string }; plan_error?: string; pending?: string }

/** The part of the state of session-labels-odoo (dependency) read here. */
export type OdooSession = { client?: string; taskId?: string }

// Contract of side-panel, declared here without a dependency: called softly (`try { ... } catch {}`).
export type PanelLink = { label: string; href: string; text: string }
export type PanelText = { text: string; tone?: 'dim' | 'success' | 'warning' | 'error' }
export type PanelHoverLine = string | { text: string; href: string }
export type PanelAction = { id: string; label: string; href?: string; tone?: 'dim' | 'success' | 'warning' | 'error' | 'active'; isOn?: boolean; hover?: PanelHoverLine[] }
export type PanelRow = PanelText & { value: string; href?: string; notes?: PanelText[] }
export type PanelBlock =
  | { type: 'state'; icon: string; text: string; tone?: PanelText['tone']; value?: string; href?: string; hover?: PanelHoverLine[] }
  | { type: 'actions'; actions: PanelAction[] }
  | { type: 'links'; links: PanelLink[] } | { type: 'rows'; rows: PanelRow[] } | { type: 'text'; text: string; tone?: 'error' }
export type PanelSection = {
  id: string
  zone: string
  order: number
  title?: string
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
    'session-labels-odoo-mgr': { local: OdooLocal }
  }
}
