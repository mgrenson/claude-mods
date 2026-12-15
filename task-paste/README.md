# task-paste

**What for**: give an odoo.com task to a Claude session (text, tables, images, Excalidraw boards) without any automated login to odoo.com. Pasting into the prompt keeps only the plain text; the browser copy also holds the HTML with the images and the links.

Claude Code plugin: CLI `task-paste` (python stdlib) and skill `/task-paste`. It knows no other plugin.

## Install

- `claude plugin install task-paste@claude-mods`
- needs `wl-paste` (Wayland) or `xclip` (X11) for the clipboard, `google-chrome` (or `chromium`) to render the Excalidraw boards
- check: `python3 -m unittest discover -s tests` from `task-paste/` (the Chrome render test is skipped without Chrome)

## Use

1. on odoo.com, select the description of the task, `Ctrl+C`; in the session: `/task-paste`
   -> `/tmp/task-paste-<uid>/<id>/description.md` + `img-<n>.<ext>`, Claude reads them
2. each Excalidraw board the description links (marker `[excalidraw-<n> : à exporter]`): open it (logged in), `Ctrl+Shift+E`,
   "Embed scene" on, "Dark mode" off, button "SVG", save anywhere; in the session: `/task-paste excalidraw`
   -> `excalidraw-<n>.svg` (the export, moved: reopens in Excalidraw), `.png` (overview), `-zone-<k>.png` (one view per image
   with its annotations, cut in tiles when too tall to read), `-img-<k>.<ext>` (the images of the board), `.txt` (texts, shapes,
   arrows per image, with positions)

## CLI

`task-paste [--task ID] [--dir D] [--html F] [--source-url URL]`, `task-paste --excalidraw [F.svg] [--n N] [--dir D]`:

- description: `text/html` of the clipboard (`--html` to read a file), url of the page (`chromium/x-source-url`, `text/x-moz-url-priv`) -> task id; folder `<root>/<id>/`, `--dir` to choose; `<root>` = `$TASK_PASTE_DIR`, else `/tmp/task-paste-<uid>` (mode 700)
- HTML -> Markdown (headings shifted one level, nested lists, tables with the first row as header, checklists, `<pre>`); images `http(s)` downloaded (the `access_token` of odoo.com is in their url), `data:` decoded; same `src` -> same file; failure -> remote url kept and listed
- Excalidraw links grouped per board (`/s/` and `/l/` of one scene = one board, `?element=` listed), placed under "Diagrammes" at the end of the `.md`
- `--excalidraw`: export found from the path picked on app.excalidraw.com (Chrome Preferences), else the newest Excalidraw SVG of the download folders; scene read from the `<metadata>` of the SVG (base64, zlib); board chosen by `--n`, else the url, else the only one, else the first left; views = the SVG of Excalidraw cut with `viewBox` and rendered by headless Chrome (temporary profile); the `.md` points to the files
- `--excalidraw --dir D` on a folder without `description.md`: board rendered alone
- messages in French; exit 1 with a hint on a wrong clipboard (no HTML, an Excalidraw copy instead of an export...)

Files: `task_paste.py` (clipboard, HTML -> Markdown, export lookup), `excalidraw_view.py` (scene, figures and their annotations, views, `.txt`).

The output is client data, a scratch copy for the analysis: private, in `/tmp` (gone at reboot), never in a backed up folder; the export is moved out of the download folder. What the analysis needs goes into the task notes; the folder can be deleted after.
