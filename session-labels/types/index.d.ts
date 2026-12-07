/** What session-labels publishes for the session: its current title and the labels valid now. */
export type SessionLabelsNow = {
  /** Last title seen (session name), '' before the first. */
  title: string
  /** Labels valid now (project, task, file, phase...), as `session-labels get` prints them. */
  labels: Record<string, string>
  error?: string
}

/**
 * API of session-labels for the plugins that give a resolver: `$.sessionLabels.resolvers({ source, path, priority? })`
 * registers the command `<path> resolve` (`.py` run by python3) for the source, kept in the base of session-labels (the
 * CLI and the hooks run it out of a session too), refreshed at each call; an empty `path` removes it. Priority: lower
 * first (default 100; the built-in session-name: 1000); `resolvers.conf` may place it by naming the source.
 */
export type SessionLabelsApi = {
  resolvers: (args: { source: string; path: string; priority?: number }) => Promise<void>
  /** Path of the session-labels CLI of the installed plugin; consumers pass it as env SESSION_LABELS_CLI to their Python. */
  cli: () => string
}

declare module 'claude-code' {
  interface EngineInterface {
    sessionLabels: SessionLabelsApi
    /** Contract of plugin-backup, declared here without a dependency (same shape as its own declaration). */
    pluginBackup: { register: (args: { name: string; cli: string; after?: string[] }) => Promise<void> }
  }
  interface PluginState {
    'session-labels': { now: SessionLabelsNow }
  }
}
