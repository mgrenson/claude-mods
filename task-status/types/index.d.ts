export type PhaseState = 'todo' | 'active' | 'done' | 'ko' | 'skipped'

export type TaskPanePhase = {
  key: string
  label: string
  state: PhaseState
  /** 1, then one more each time the phase turns active again. */
  passes: number
  /** Who the active phase waits for (`Your turn`, `Waiting BA / client`...). */
  waiting?: string
}

/**
 * What task-status publishes for the task of the session (`task_status.py pane --json`): data, not layout.
 * `{}` when the session has no task. Published with or without side-panel.
 */
export type TaskPane = {
  task?: string
  title?: string
  file?: string
  profile?: string
  /** Closing date, '' while open. */
  closed?: string
  /** In the order of the flow of the task. */
  phases?: TaskPanePhase[]
  done?: number
  total?: number
  /** KO phases, then who the task waits for, else the active phases, else Done / Not started. */
  badges?: string[]
  next?: string
  waiting?: string
  due?: string
  /** Flow of the profile the phases follow (`branch`, `staging`...). */
  flow?: string
  /** `<org>/<repo>#<n>` and its URL. */
  pr?: string
  prUrl?: string
  /** `<org>/<repo>` of the task (field `repo`), given to github-link when no folder of the session has a GitHub remote. */
  repo?: string
  /** Registered title, when the title shown is another one (H1 of the file). */
  description?: string
  /** Something wrong but shown anyway, e.g. the profile of the task not found (stand-in from its stored phases). */
  warning?: string
  error?: string
}

/**
 * Cost of the task published by collect-usage, read without a dependency ($.state, state.set hook): the
 * part used here. Absent: the phases have no cost.
 */
export type TaskUsage = {
  task?: {
    key: string
    total: { text: string }
    phases: { key: string; text: string; orchestrator: number; agents: number }[]
  }
}

// Contract of side-panel, declared here without a dependency: called softly (`try { await $.panel.section(...) } catch {}`).
export type PanelTone = 'default' | 'dim' | 'inactive' | 'success' | 'warning' | 'error' | 'active' | 'accent' | 'pink' | 'lavender'
export type PanelText = { text: string; tone?: PanelTone; isBold?: boolean }
export type PanelLink = { label: string; href: string; text: string }
export type PanelSegment = { value: number; tone: PanelTone }
export type PanelItem = PanelText & { icon?: string; notes?: PanelText[]; value?: string; bar?: PanelSegment[] }
export type PanelRow = PanelText & { value: string; valueTone?: PanelTone; href?: string; notes?: PanelText[] }
export type PanelBlock =
  | { type: 'rows'; rows: PanelRow[] }
  | { type: 'heading'; text: string }
  | { type: 'meta'; items: string[] }
  | { type: 'links'; links: PanelLink[] }
  | { type: 'pills'; pills: PanelText[]; right?: string; empty?: PanelText }
  | { type: 'progress'; segments: PanelSegment[]; total: number }
  | { type: 'items'; items: PanelItem[]; leaders?: boolean; barScale?: 'same' | 'amount' }
  | { type: 'legend'; text?: string; keys: PanelText[] }
  | { type: 'callout'; title: string; text: string; tone?: PanelTone }
  | ({ type: 'text' } & PanelText)
export type PanelSection = {
  id: string
  zone: string
  order: number
  title?: string
  blocks: PanelBlock[]
  inline?: { zone: 'top' | 'line' | 'bottom'; blocks: PanelBlock[] }
}

/**
 * API of task-status for the plugins that extend it: `$.taskStatus.profiles({ source, dir })` gives a folder of
 * profiles (`<name>.yaml`), kept in the base of task-status (the CLI reads it out of Claude Code too); one folder per
 * source, replaced at each call, removed with an empty `dir`. The user's profiles come first, the plugin's last.
 */
export type TaskStatusApi = {
  profiles: (args: { source: string; dir: string }) => Promise<void>
  /** path of the task-status CLI of the installed plugin; consumers pass it as env TASK_STATUS_CLI to their Python */
  cli: () => string
}

declare module 'claude-code' {
  interface EngineInterface {
    taskStatus: TaskStatusApi
    panel: {
      section: (section: PanelSection) => Promise<void>
      remove: (args: { id: string }) => Promise<void>
    }
    // Contract of session-labels (dependency): registers a resolver, called softly.
    sessionLabels: {
      resolvers: (args: { source: string; path: string; priority?: number }) => Promise<void>
      cli: () => string
    }
    // Contract of github-link, declared here without a dependency: called softly.
    githubLink: {
      watch: (args: { source: string; dir?: string; ref?: string; repo?: string }) => Promise<void>
    }
    /** Contract of plugin-backup, declared here without a dependency (same shape as its own declaration). */
    pluginBackup: { register: (args: { name: string; cli: string; after?: string[] }) => Promise<void> }
  }
  interface PluginState {
    'task-status': { pane: TaskPane }
  }
}
