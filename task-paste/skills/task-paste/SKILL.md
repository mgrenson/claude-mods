---
name: task-paste
description: >-
  Reads an odoo.com task copied in the browser (description with its images, Excalidraw boards) into the session.
  Use when the user says they copied a task or its description (/task-paste), or exported an Excalidraw board of the
  task (/task-paste excalidraw).
argument-hint: "[excalidraw [<file.svg>] [<n>]] [--task <id>] [--dir <folder>]"
---

# Task copied from odoo.com (task-paste)

Pasting into the prompt keeps only the plain text. The CLI `task-paste` (Bash tool, on the PATH) reads the HTML of the
clipboard, downloads the images and renders the Excalidraw exports in the task folder. Its messages are in French.

## /task-paste: the description

1. Run `task-paste [--task <id>] [--dir <folder>]` from the folder that holds the `tasks/` of the project (the folder of
   the task file of the session, else the current one): output in `tasks/resources/<id>/` (`--dir` to choose). Task id
   from the url of the copied page, else `--task <id>`
2. Error -> give the user its hint (copy the description in the browser, not from a terminal) and stop
3. Read `description.md`, then every image it links (`img-<n>.<ext>`, Read tool)
4. Diagrams listed "excalidraw à exporter": give the user the export gesture printed by the CLI, one board at a time,
   then `/task-paste excalidraw` for each

## /task-paste excalidraw: a board

The user exported the board (`Ctrl+Shift+E`, "Embed scene" on, "Dark mode" off, button "SVG").

1. Run `task-paste --excalidraw [<file.svg>] [--n <n>]` from the same folder: without a file, the CLI finds the export
   (path picked in Chrome, else the newest in the downloads) and moves it into the task folder (`--dir` on a folder
   without `description.md`: board rendered alone)
2. Read `excalidraw-<n>.txt` first: texts and shapes per image with their position, arrows with their ends
3. Then `excalidraw-<n>.png` (overview), then only the views (`excalidraw-<n>-zone-<k>[-<t>].png`) the analysis needs:
   a large board gives dozens of views
4. `attention : ...` lines (dark background, scene not embedded) -> tell the user; "reste à exporter" -> next board

## Then

- summarize what the task asks in a few lines and the open points, unless the user asked something else
- the files are client data: keep them in the task folder, never in a backed up or shared place
