/** Tone of a text: side-panel alone turns it into a color. */
export type PanelTone = 'default' | 'dim' | 'inactive' | 'success' | 'warning' | 'error' | 'active' | 'accent' | 'pink' | 'lavender'

/** A piece of text with its tone. */
export type PanelText = { text: string; tone?: PanelTone; isBold?: boolean }

export type PanelLink = { label: string; href: string; text: string }

/** A part of a progress bar or of a bar: its size and its tone. */
export type PanelSegment = { value: number; tone: PanelTone }

/**
 * A row of a list (a phase...): icon and text on the left, notes after it, a value on the right.
 * `bar`: drawn docked at the start of the leaders; all bars of a block share one column and one width, the
 * segments split the item (orchestrator / agents...), its amount is in `value`.
 */
export type PanelItem = PanelText & { icon?: string; notes?: PanelText[]; value?: string; bar?: PanelSegment[] }

/**
 * A block of a section: data only, drawn by side-panel. In the inline placement (above the prompt)
 * items, links and pills are drawn on one wrapping row.
 */
export type PanelBlock =
  | { type: 'heading'; text: string }
  | { type: 'meta'; items: string[] }
  | { type: 'links'; links: PanelLink[] }
  /** Pills, `right` on the right of the row (a count); `empty` when there is no pill. */
  | { type: 'pills'; pills: PanelText[]; right?: string; empty?: PanelText }
  /** One bar across the width, segments in order, the rest of `total` dim. */
  | { type: 'progress'; segments: PanelSegment[]; total: number }
  /**
   * `leaders`: docked, dots between the text (and notes) and the value, on every row.
   * `barScale`: `'amount'` -> the length of each bar follows its total (largest = full width), else one width.
   */
  | { type: 'items'; items: PanelItem[]; leaders?: boolean; barScale?: 'same' | 'amount' }
  /** Docked only: text on the left (a total), colored keys on the right (`■ orchestrator ■ agents`). */
  | { type: 'legend'; text?: string; keys: PanelText[] }
  /** Label on the left, value on the right (totals). */
  | { type: 'rows'; rows: (PanelText & { value: string })[] }
  /** Framed text (next action). */
  | { type: 'callout'; title: string; text: string; tone?: PanelTone }
  | ({ type: 'text' } & PanelText)

/**
 * Zones of the docked pane, in this order; side-panel fixes the layout, a plugin only picks its zone.
 * `session`: base section of side-panel; `head`: title, meta; `links`; `status`: pills, progress, phases;
 * `cost`; `next`: next action; `details`. An unknown zone goes at the end.
 */
export type PanelZone = 'session' | 'head' | 'links' | 'status' | 'cost' | 'next' | 'details'

/**
 * Zones above the prompt (inline placement): `top` (rows of their own: phases), `line` (one wrapping row shared by
 * every plugin: pills, count, cost, links, meta), `bottom` (next action, cut to one row).
 */
export type PanelInlineZone = 'top' | 'line' | 'bottom'

/**
 * A contribution to the pane: sorted by the rank of `zone`, then by `order` within the zone. `blocks` are drawn
 * docked beside the chat, `inline.blocks` above the prompt in `inline.zone` (no inline: not shown there).
 * Leaders, bars and legends are drawn docked only.
 */
export type PanelSection = {
  id: string
  zone: PanelZone | (string & {})
  order: number
  title?: string
  blocks: PanelBlock[]
  inline?: { zone: PanelInlineZone; blocks: PanelBlock[] }
}

/**
 * Sections pushed by other plugins. Called softly, without a dependency:
 * `try { await $.panel.section(section) } catch {}` (no side-panel: nothing shown).
 */
export type Panel = {
  /** Adds the section, or replaces the one with the same id. */
  section: (section: PanelSection) => Promise<void>
  remove: (args: { id: string }) => Promise<void>
}

/**
 * What side-panel finds out itself for its base section: `model` is the id, `modelLabel` its name as /model shows it
 * (absent for a model the engine has no name for), `effort` the level of the last main request (absent before it, or
 * on a model without effort).
 */
export type PanelBase = { cwd: string; branch: string; model: string; modelLabel?: string; effort?: string }

/** One quota window: percent used and when it resets (epoch ms). Internal to side-panel. */
export type PanelLimit = { kind: 'five_hour' | 'seven_day'; percent: number; resetsAt?: number }

/** Context fill (tokens in context now, window size, percent) and quota windows. Internal to side-panel. */
export type PanelUsage = { tokens?: number; window?: number; percent?: number; limits: PanelLimit[] }

declare module 'claude-code' {
  interface EngineInterface {
    panel: Panel
  }
  interface PluginState {
    'side-panel': { sections: Shaped<PanelSection[]>; base: PanelBase; usage: PanelUsage }
  }
}
