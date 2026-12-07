/**
 * An amount: € at API prices; once the quota ratio is calibrated, % of the weekly quota and € of subscription.
 * `text`: how to show it (`0.5 % · 0.03 €` once calibrated, else `1.20 €`).
 */
export type Amount = { eur: number; pct?: number; subEur?: number; text: string }

/** Cost of a phase; `orchestrator` / `agents`: € at API prices of the main session (hidden calls included) and of the subagents. */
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
export type PanelBlock =
  | { type: 'rows'; rows: (PanelText & { value: string })[] }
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
