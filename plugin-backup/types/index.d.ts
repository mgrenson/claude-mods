/**
 * API of plugin-backup for the plugins that want a backup: `$.pluginBackup.register({ name, cli, after? })` writes the
 * registration into the base of plugin-backup (the CLI runs it out of a session too), refreshed at each call; an empty
 * `cli` removes it. A plugin without plugin-backup installed is simply not backed up.
 *
 * The `cli` must offer `<cli> export DIR` and `<cli> import DIR [--apply]` (without --apply: report only).
 */
export type PluginBackupApi = {
  register: (args: { name: string; cli: string; after?: string[] }) => Promise<void>
  /** Path of the plugin-backup CLI of the installed plugin. */
  cli: () => string
}

declare module 'claude-code' {
  interface EngineInterface {
    pluginBackup: PluginBackupApi
  }
}
