# github-link

**What for**: see the GitHub repo of the session, then the state of its PR (open, approved, changes requested, merged), without leaving the chat. Install it if your tasks end in a PR; with task-status, the review phases follow the PR.

Claude Code plugin (TypeScript module only): GitHub repo and branch of the session (git, no network) and state of its PR (`gh`), for any plugin and in side-panel. It knows no other plugin.

## Install

- `claude plugin install github-link@claude-mods`; needs `git`, and `gh` logged in for the PR (no `gh`: repo only)
- check: `claude plugin validate .`, `claude plugin test .`, `npx -p typescript tsc -p .` (no `tsc` on the PATH: see Prerequisites in the [top README](../README.md#prerequisites))

## What it does

- folder of the session: the `dir` given by a plugin, else the cwd; its `origin` (GitHub, ssh or https) and checked-out branch, read with git (no network); without a GitHub `origin`: the `repo` (`<org>/<repo>`) given by a plugin, without a branch nor a PR
- `$.state` `{github-link, repo}` = `{repo, branch, isPushed, url, branchUrl, via}` or `null` (no GitHub `origin`); `branch` `''` when detached; `url`: the repo; `branchUrl`: the branch once pushed (`origin/<branch>` known locally), else `''`; `via` = `dir`, `cwd` or `repo`
- PR followed: a `ref` (`<org>/<repo>#<n>`) given by a plugin first, else the PR of the branch of the folder (`gh pr list --head <branch> -R <repo> --state all`, same-repo PRs only): the open one, else the newest closed / merged one whose head holds the local HEAD (`git merge-base --is-ancestor`: a reused branch does not bring back an old PR)
- `$.state` `{github-link, pr}` = `{ref, number, url, state, reviewDecision, via}` or `null`; `via` = `ref`, `dir` or `cwd` (a consumer may ignore a PR found from the cwd); a `gh` failure on a known `ref` keeps the state
- git read at `session.start` and at each end of turn, the section drawn again as soon as `repo` or `pr` changes; gh at most once a minute for the same target and branch (at once on a new branch), every minute while the PR is open, at once when the watches change, and after a swapped conversation (`session.load`: /clear, /resume, /branch, rewind: read and drawn again, once more 3 s later); a section side-panel no longer holds is pushed again at the next read
- side-panel (soft call): zone `links`, order 5: row `Repo` (`<org>/<repo>`, link to the repo), row `Branch` (link to the branch once pushed; side-panel then keeps only this `Branch` row), row `PR` (the number as a link then its state in color: `Open`, `Approved`, `Changes requested`, `Merged`, `Closed`; an open PR waiting for review shows `Open`); inline: `PR #n` link in the zone `line`, else the repo name

What you see, docked in the pane (zone `links`, with the rows of the other plugins, values in the column shared by the pane):

```
Repo      odoo-ps/psbe-bozar
Branch    18.0-bozar-6523511-mgr
PR        #12 Approved
```

and above the prompt: `PR #12 ↗` (else `psbe-bozar ↗`). Nothing is shown outside a GitHub repo; without side-panel the state is only in `$.state`.

## API for other plugins: `$.githubLink`

```ts
// Soft call, without a dependency: no github-link, no PR state.
try { await $.githubLink.watch({ source: 'my-plugin', dir: worktree }) } catch {}
try { await $.githubLink.watch({ source: 'my-plugin', ref: 'org/repo#12' }) } catch {}
try { await $.githubLink.watch({ source: 'my-plugin', repo: 'org/repo' }) } catch {} // repo only, no folder
try { await $.githubLink.watch({ source: 'my-plugin' }) } catch {} // drops the entry
```

One entry per `source`, replaced at each call (`$.state` `{github-link, watches}`); a call that changes the watches reads git and gh and draws the section at once. When several entries exist, the first `ref` wins, else the first `dir`, else the cwd, else the first `repo`. Contracts: `types/index.d.ts` (a consumer declares locally the part it uses; see the rule between plugins in the [top README](../README.md#rule-between-plugins)). Follow the PR with a `state.set` hook on `{github-link, pr}` (ex. task-status writes the phases of its profile `github` mapping).

## Files

- `hooks/register.ts`: `engine.create` (adds `$.githubLink`; reads git and gh at once through `beneath`, then draws through the `$` of the last hook: the engine skips the hooks of a plugin on its own writes), folder, repo, target, gh answer, section, timer
- `types/index.d.ts`: `GithubPr`, `GithubRepo`, `GithubLinkWatch`, `GithubLinkApi`
- `tests/pr.test.ts`: target, remote, repo of a folder, watches, gh answers, sections, TTL, merged PR of the branch, section drawn by `watch`
