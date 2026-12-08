# github-link

**What for**: see the state of the GitHub PR of the session (open, approved, changes requested, merged) without leaving the chat. Install it if your tasks end in a PR; with task-status, the review phases follow the PR.

Claude Code plugin (TypeScript module only): state of the GitHub PR of the session, from `gh pr view`, for any plugin and in side-panel. It knows no other plugin.

## Install

- `claude plugin install github-link@claude-mods`; needs `gh` logged in (no `gh`: no PR)
- check: `claude plugin validate .`, `claude plugin test .`, `npx -p typescript tsc -p .` (no `tsc` on the PATH: see Prerequisites in the [top README](../README.md#prerequisites))

## What it does

- PR followed: a `ref` (`<org>/<repo>#<n>`) given by a plugin first, else the open PR of the branch of a `dir` given by a plugin, else the open PR of the branch of the cwd
- `$.state` `{github-link, pr}` = `{ref, number, url, state, reviewDecision, via}` or `null`; `via` = `ref`, `dir` or `cwd` (a consumer may ignore a PR found from the cwd); a PR found by branch counts only while open; a `gh` failure on a known `ref` keeps the state
- read at `session.start`, at each end of turn (at most once a minute for the same target), every minute while the PR is open, and at once when the watches change
- side-panel (soft call): zone `links`, order 5: row `PR`, the number as a link then its state in color (`Open`, `Approved`, `Changes requested`, `Merged`, `Closed`; an open PR waiting for review shows `Open`); inline: `PR #n` link in the zone `line`. `Merged` / `Closed` appear only for a PR followed by `ref` (a PR found by branch is dropped when not open)

What you see, docked in the pane (zone `links`, with the rows of the other plugins, values in the column shared by the pane):

```
PR        #12 Approved
```

and above the prompt: `PR #12 ↗`. Nothing is shown without a PR; without side-panel the state is only in `$.state`.

## API for other plugins: `$.githubLink`

```ts
// Soft call, without a dependency: no github-link, no PR state.
try { await $.githubLink.watch({ source: 'my-plugin', dir: worktree }) } catch {}
try { await $.githubLink.watch({ source: 'my-plugin', ref: 'org/repo#12' }) } catch {}
try { await $.githubLink.watch({ source: 'my-plugin' }) } catch {} // drops the entry
```

One entry per `source`, replaced at each call (`$.state` `{github-link, watches}`); a call that changes the watches reads gh at once. When several entries exist, the first `ref` wins, else the first `dir`. Contracts: `types/index.d.ts` (a consumer declares locally the part it uses; see the rule between plugins in the [top README](../README.md#rule-between-plugins)). Follow the PR with a `state.set` hook on `{github-link, pr}` (ex. task-status writes the phases of its profile `github` mapping).

## Files

- `hooks/register.ts`: `engine.create` (adds `$.githubLink`; reads gh at once through `beneath`), target, gh answer, section, timer
- `types/index.d.ts`: `GithubPr`, `GithubLinkWatch`, `GithubLinkApi`
- `tests/pr.test.ts`: target, watches, gh answers, section, TTL
