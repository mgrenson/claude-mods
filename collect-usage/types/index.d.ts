/**
 * An amount in the currency of the options (`UsagePane.currency`): API prices; once the quota ratio is calibrated,
 * % of the weekly quota and subscription. `text`: how to show it after the option `costAs` (`0.03 €`, `0.5 %`, else
 * `1.20 € API`).
 */
export type Amount = { api: number; pct?: number; sub?: number; text: string }

/** Cost of a phase; `orchestrator` / `agents`: API prices (in the currency) of the main session (hidden calls included) and of the subagents. */
export type PhaseCost = Amount & {
  key: string
  label: string
  /** Out of the phases of the task (`_none`, `_unknown`, phase removed from the profile). */
  extra?: boolean
  orchestrator: number
  agents: number
}

/** Cost of the task of the session, phases in the order of its profile, then the others. */
export type TaskCost = { key: string; total: Amount; orchestrator: number; agents: number; phases: PhaseCost[] }

/** $ at API prices per % of the weekly quota, measured over `pct` % of quota. */
export type QuotaRatio = { usdPerPct: number; pct: number }

/**
 * What the module publishes (`collect_usage.py pane --json`, amounts with their `text`): cost of the session and of its
 * task. Read by any plugin with $.state.get({ plugin: 'collect-usage', key: 'usage' }), followed by a state.set hook.
 */
export type UsagePane = {
  /** Symbol of the amounts (`$`, `€`...). */
  currency?: string
  /** Currency for 1 $ (1 for `$`). */
  rate?: number
  session?: Amount
  task?: TaskCost
  ratio?: QuotaRatio
  /** Models without a price (prices.yaml), not counted. */
  unknown?: string[]
  error?: string
}

// Contract of side-panel, declared here without a dependency: called softly (`try { await $.panel.section(...) } catch {}`).
export type PanelTone = 'default' | 'dim' | 'inactive' | 'success' | 'warning' | 'error' | 'active' | 'accent' | 'pink' | 'lavender'
export type PanelText = { text: string; tone?: PanelTone; isBold?: boolean }
export type PanelRow = PanelText & { value: string; valueTone?: PanelTone }
export type PanelItem = PanelText & { icon?: string; value?: string }
export type PanelBlock =
  | { type: 'rows'; rows: PanelRow[] }
  | { type: 'items'; items: PanelItem[]; leaders?: boolean }
  | ({ type: 'text' } & PanelText)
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
    // Contracts of session-labels and task-status, declared here without a dependency: called softly.
    sessionLabels: { cli: () => string }
    taskStatus: { cli: () => string }
    /** Contract of plugin-backup, declared here without a dependency (same shape as its own declaration). */
    pluginBackup: { register: (args: { name: string; cli: string; after?: string[] }) => Promise<void> }
  }
  interface PluginState {
    'collect-usage': { usage: UsagePane }
  }
}
