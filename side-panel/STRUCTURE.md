# Pane structure (side-panel and its providers)

side-panel draws a pane next to the chat in any session. Other plugins push their sections into it with `$.panel`,
without a declared dependency: soft call `try { await $.panel.section(...) } catch {}`. Without side-panel they push
nothing. Without them, side-panel shows only the session section.

| plugin | role in the pane | publishes (`$.state`) | zones filled |
|---|---|---|---|
| **side-panel** | layout (zones, one label column for every row), block drawing, usage and session sections, `/panel` | `sections` (what was pushed), `base` (cwd, branch, model id, name and effort), `usage` (context, quotas 5h / 7d), `action` (last press of a row button: `{section, row, action, nonce}`) | `usage` (order 0), `session` |
| **session-labels** | session title and labels valid now | `now` = `{title, labels}` | none (read by side-panel) |
| **task-status** | task of the session: title, phases (with cost and orchestrator / agents bar when collect-usage is there), pills, next, PR; `/task` | `pane` (`task_status.py pane --json`) | `head`, `links` (order 10: PR row, only without github-link), `status`, `next`, `details` |
| **task-status-odoo-ps** | gives its `profiles/` folder to task-status (`$.taskStatus.profiles`, at each session start); no section | none | none |
| **collect-usage** | cost of the session and of its task, quota | `usage` (`collect_usage.py pane --json` + texts) | `usage` (order 1: `Session` row), `cost`; cost per phase read by task-status |
| **session-labels-odoo** | Odoo session: rows `Task` (odoo.com link), `Version`, `Flow` (staging only), `Branch` (only when side-panel shows none or another); gives the worktree, else the repo of the client, to github-link | `odoo` (`odoo_labels.py state`) | `head` (order 1) |
| **session-labels-odoo-mgr** | block `Local server`: state, link, start / stop / restart / `-u` / logs buttons (personal) | `local`, `logs` | `server`; `links` (order 1) for the plain link, without a state |
| **github-link** | repo + branch of the session (git), its PR (`gh`): rows `Repo`, `Branch` (link once pushed), `PR` (number as a link, state in color); `$.githubLink.watch` | `pr`, `repo`, `watches` | `links` (order 5) |

The only link between plugins is the side-panel contract (`types/index.d.ts`: blocks, tones, zone names). Providers
send JSON data, not UI. task-status and collect-usage keep a local copy of it (the part they use) in their
`types/index.d.ts`; task-status also declares there the part of collect-usage's `usage` that it reads.

## Flow

```mermaid
flowchart LR
    subgraph CC["Claude Code"]
        EV["events<br/>session start, end of turn,<br/>Bash command task-status / collect-usage"]
        CMD["/task, /panel"]
    end

    subgraph SC["session-labels"]
        SCM["hooks/register.ts"]
        SCPY["session_labels.py now"]
    end

    subgraph TS["task-status"]
        TSM["hooks/register.ts"]
        TSPY["task_status.py pane"]
    end

    subgraph CU["collect-usage"]
        CUM["hooks/register.ts"]
        CUPY["collect_usage.py pane"]
    end

    subgraph SP["side-panel"]
        API["$.panel<br/>section, remove"]
        ST[("$.state<br/>sections, base")]
        PANE["Pane<br/>dock / inline"]
    end

    NOW[("$.state<br/>session-labels/now")]
    TPANE[("$.state<br/>task-status/pane")]
    USAGE[("$.state<br/>collect-usage/usage")]

    EV -- "1" --> SCM
    EV -- "1" --> TSM
    CMD --> TSM
    SCM -- "2" --> SCPY
    SCM -- "3" --> NOW
    NOW -. "4 state.set: task / file changed" .-> TSM
    TSM -- "5 python3" --> TSPY
    TSM -- "6" --> TPANE
    TSM -- "7 sections" --> API --> ST
    ST -- "8 redraw" --> PANE
    NOW -. "8 labels" .-> PANE
    EV -- "1" --> CUM
    NOW -. "4 task changed" .-> CUM
    TPANE -. "4 phases changed" .-> CUM
    CUM -- "5 python3" --> CUPY
    CUM -- "6" --> USAGE
    CUM -- "7 zone cost" --> API
    USAGE -. "9 state.set: cost per phase" .-> TSM
```

1. **Triggers**: each provider reads again what concerns it on its own events (no timer, except github-link: every 60 s
   while the PR is open). Reads requested during a read in progress are grouped into one.
2. **Labels**: session-labels runs `session_labels.py now` at session start, 3 s later (the `observe` hook is async),
   at each end of turn and after a Bash command `session-labels` / `task-status`.
3. It publishes `now` only when the value changed.
4. task-status listens to the writes of `now` (`state.set` hook) and reads again when `task` or `file` changes, e.g.
   after `/task use` or `task-status use`. collect-usage reads again when `task` changes or when the phase state
   changes (`pane` of task-status: the split of `_unknown` depends on it).
5. **Task**: task-status runs `task_status.py pane --json --session <id>`. The script returns the task data (`{}`
   without a task) and aligns the `phase` / `pass` labels of the session on the way. **Cost**: collect-usage runs
   `collect_usage.py pane` (quota point, collection, cost of the session and of the task per phase, orchestrator /
   agents; details in the `STRUCTURE.md` of collect-usage), with or without side-panel.
6. They publish `pane` and `usage`, readable by other plugins (status line, session-labels-odoo for `flow`...).
7. **Sections**: `sectionsOf(pane)` builds one contribution per zone, under the ids `task-head`, `task-status`,
   `task-pills`, `task-links`, `task-next` and `task-details`. Those no longer needed are removed. Done only when
   side-panel is loaded: a soft call checks it. collect-usage pushes its `collect-usage-session` section (zone `usage`) and its `usage` section (zone `cost`). Each one pushes
   again only when its sections changed.
8. **Drawing**: side-panel sorts the sections by zone then by `order`, keeps one docked row per label and value (the linked one, else the last: `Branch` of github-link over those of side-panel and session-labels-odoo) and draws them. The `session` section reads
   `now` at render time, so the drawing follows on its own.
9. **Cost per phase**: task-status hears the write of `usage` and pushes its sections again without reading the task:
   amount and orchestrator (orange) / agents (lavender) bar on each phase, legend above (total of the task).

## Zones

Full screen, next to the chat (order fixed by side-panel, unknown zone last):

| zone | content | who |
|---|---|---|
| `usage` | Model row (name and effort, option `showModel`), Context / 5h / 7d rows (option `showUsage`) (order 0); `Session` row: cost of the session (order 1) | side-panel, collect-usage |
| `session` | labels (per the `showLabel<Key>` options, by default without `subject`; without `task` / `file` when a section fills `head` or `status`, without `phase` / `pass` when one fills `status`, without `subject` when the session title holds it), `Path`, `Branch`; no session title | side-panel |
| `head` | task title (only when the session has no title), `closed` (order 0); rows `Task`, `Version`, `Flow`, `Branch` (order 1) | task-status, session-labels-odoo |
| `links` | row `Local` (1, only without a server state), rows `Repo`, `Branch`, `PR` and its state (5); `PR` row of task-status (10, only without github-link) | session-labels-odoo-mgr, github-link, task-status |
| `server` | `Local server`: state, link, buttons | session-labels-odoo-mgr |
| `status` | pills (KO, waits outside phases) and `done/total`, progress bar, cost legend, phases with dotted leaders, `×N`, wait, orchestrator / agents bar and amount | task-status |
| `cost` | phases outside the task (dotted leaders), models without a price, error | collect-usage |
| `next` | Next action (box) | task-status |
| `details` | description (`Description` title; shown with the option `showDescription`) | task-status |

Above the prompt (classic mode):

| zone | content |
|---|---|
| (usage line) | drawn by side-panel before any zone, never cut: folder, model, context and `/clear or /compact` advice, 5h and 7d quotas with reset (option `showUsage`) |
| `top` | phases on one line that wraps |
| `line` | one line shared by all: pills and count (task-status), `≈ total` of the task (collect-usage), links (`#id`, Local, `PR #n`) |
| `bottom` | `Next: ...` truncated |

Dotted leaders, bars, legends and buttons are drawn full screen only. Apart from the usage line, the `session` section has nothing
above the prompt: a session without a task shows only that line.

Every `rows` block of the pane shares one label column (the widest label, a third of the width at most): one fact
per row, all values start at the same column. Sections of the same zone follow each other without a blank line;
`head` and `links` are drawn as one block (the rows of the task). A dim rule across the width separates the zones, or
an empty row: between `session` and the `head` / `links` block, before a zone that opens on a progress bar or a
frame, after one that ends on a frame.

## Odoo and GitHub

- session-labels-odoo reads the `project` / `task` labels (`now` of session-labels), publishes `odoo` and pushes its
  rows (`Branch` compared with `{side-panel, base}`); it gives the worktree of the task to github-link (`$.githubLink.watch({source, dir})`), else the repo of the client (`{source, repo}`). session-labels-odoo-mgr reads
  `odoo` and adds the `Local server` block.
- task-status gives the `pr` field of the task to github-link (`ref`, takes priority). github-link publishes `pr`; task-status
  hears its write and runs `task_status.py github` (phases of the `github` mapping of the profile, field `pr`, origin
  `github`), then reads the task again.
- Buttons (`actions` block): the owner of the section hears the press with `ui.press` (`<section id>/<action id>`) and acts (side-panel runs nothing).
- No component writes into the data of another: each one publishes, the reader decides.
