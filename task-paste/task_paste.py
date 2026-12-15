"""task-paste: description of an odoo.com task copied in the browser -> Markdown + local images.

The browser copy keeps the HTML (text, tables, images with their access token, Excalidraw links)
and the url of the page; pasting into a prompt keeps only the plain text. This reads the HTML
flavour of the clipboard and writes `description.md` and the images in the task folder.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import datetime
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

# --- clipboard ---------------------------------------------------------------------------------

SOURCE_URL_TYPES = ("text/x-moz-url-priv", "chromium/x-source-url")
CLIPBOARD_TIMEOUT = 5


def read_flavour(mimetype: str) -> bytes:
    """Content of one clipboard flavour, b"" when absent or no clipboard tool."""
    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-paste"):
        command = ["wl-paste", "--no-newline", "--type", mimetype]
    elif os.environ.get("DISPLAY") and shutil.which("xclip"):
        command = ["xclip", "-selection", "clipboard", "-o", "-t", mimetype]
    else:
        return b""
    try:
        result = subprocess.run(command, capture_output=True, timeout=CLIPBOARD_TIMEOUT, check=True)
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return b""
    return result.stdout


def decode_source_url(raw: bytes) -> str | None:
    """Url of a source-url flavour: UTF-16 (Firefox) or UTF-8 (Chromium)."""
    if not raw:
        return None
    if b"\x00" in raw:
        text = raw.decode("utf-16-le" if raw[1:2] == b"\x00" else "utf-16-be", errors="replace").lstrip("﻿")
    else:
        text = raw.decode("utf-8", errors="replace")
    text = text.replace("\x00", "").strip()
    url = text.splitlines()[0].strip() if text else ""
    return url if url.startswith(("http://", "https://")) else None


def read_source_url() -> str | None:
    for mimetype in SOURCE_URL_TYPES:
        if url := decode_source_url(read_flavour(mimetype)):
            return url
    return None


# --- task id -----------------------------------------------------------------------------------

TASK_URL = re.compile(r"^https?://(?:www\.)?odoo\.com/\S*?task\S*?/(\d+)/?(?:[?#]\S*)?$")
WEB_TASK_URL = re.compile(r"^https?://(?:www\.)?odoo\.com/web#\S*")


def task_id_of_url(url: str | None) -> str | None:
    if not url:
        return None
    url = url.strip()
    if match := TASK_URL.match(url):
        return match.group(1)
    if WEB_TASK_URL.match(url):
        fragment = urllib.parse.parse_qs(urllib.parse.urlsplit(url).fragment)
        if fragment.get("model") == ["project.task"] and (ids := fragment.get("id")) and ids[0].isdigit():
            return ids[0]
    return None


# --- HTML tree ---------------------------------------------------------------------------------

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
SKIP = {"script", "style", "head", "title", "meta", "link", "noscript", "template"}


class Node:
    def __init__(self, tag: str, attrs: dict[str, str] | None = None, parent: Node | None = None):
        self.tag = tag
        self.attrs = attrs or {}
        self.parent = parent
        self.children: list[Node | str] = []

    @property
    def classes(self) -> set[str]:
        return set(self.attrs.get("class", "").split())

    def iter(self):
        yield self
        for child in self.children:
            if isinstance(child, Node):
                yield from child.iter()

    def text(self) -> str:
        """Raw text, <br> as a line break (odoo editor <pre> blocks break their lines with <br>)."""
        return "".join(c if isinstance(c, str) else "\n" if c.tag == "br" else c.text() for c in self.children)


class TreeBuilder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("root")
        self.current = self.root

    def handle_starttag(self, tag, attrs):
        node = Node(tag, {k: v or "" for k, v in attrs}, self.current)
        self.current.children.append(node)
        if tag not in VOID:
            self.current = node

    def handle_startendtag(self, tag, attrs):
        self.current.children.append(Node(tag, {k: v or "" for k, v in attrs}, self.current))

    def handle_endtag(self, tag):
        node = self.current
        while node is not self.root and node.tag != tag:
            node = node.parent
        if node is not self.root:
            self.current = node.parent

    def handle_data(self, data):
        self.current.children.append(data)


def parse_html(html: str) -> Node:
    # Chromium wraps the copy: keep only the fragment when the markers are there
    start, end = html.find("<!--StartFragment-->"), html.find("<!--EndFragment-->")
    if start != -1 and end > start:
        html = html[start + len("<!--StartFragment-->"):end]
    builder = TreeBuilder()
    builder.feed(html)
    builder.close()
    return builder.root


# --- Excalidraw links --------------------------------------------------------------------------

EXCALIDRAW_URL = re.compile(
    r"https://(?:app\.|link\.|plus\.)?excalidraw\.com/[A-Za-z0-9/_\-#=?&]+(?:,[A-Za-z0-9_\-]+)?"
)


SCENE_PATH = re.compile(r"^/(?:s|l)/([A-Za-z0-9_\-]+)/([A-Za-z0-9_\-]+)")


def excalidraw_marker(n: int) -> str:
    return f"[excalidraw-{n} : à exporter]"


def scene_of(url: str) -> tuple[str, str, str | None]:
    """(scene key, scene url, element) of an Excalidraw url.

    `/s/<space>/<scene>` (shared link) and `/l/<space>/<scene>` (url of the open board) name the same
    scene; `?element=` only points to a zone of it. A `#json=` / `#room=` link is its own scene.
    """
    parts = urllib.parse.urlsplit(url)
    if match := SCENE_PATH.match(parts.path):
        element = urllib.parse.parse_qs(parts.query).get("element", [None])[0]
        space, scene = match.groups()
        return f"{space}/{scene}", f"{parts.scheme}://{parts.netloc}/s/{space}/{scene}", element
    return url, url, None


# --- Markdown rendering ------------------------------------------------------------------------

BLOCK = {
    "address", "article", "aside", "blockquote", "dd", "details", "div", "dl", "dt", "fieldset", "figcaption",
    "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr", "li", "main", "nav", "ol",
    "p", "pre", "section", "summary", "table", "ul", "body", "html",
}
WS = re.compile(r"[ \t\r\n\f ]+")


class Renderer:
    def __init__(self, image_paths: dict[int, str], excalidraw: dict[str, int]):
        self.image_paths = image_paths  # id(img node) -> local path or remote url
        self.excalidraw = excalidraw  # url -> number

    # inline ---------------------------------------------------------------------------------

    def text(self, data: str) -> str:
        text = WS.sub(" ", data)
        return EXCALIDRAW_URL.sub(lambda m: excalidraw_marker(self.excalidraw[m.group(0)]), text)

    def inline(self, node: Node) -> str:
        return "".join(self.inline_one(c) for c in node.children)

    def inline_one(self, child: Node | str) -> str:
        if isinstance(child, str):
            return self.text(child)
        tag = child.tag
        if tag in SKIP:
            return ""
        if tag == "br":
            return "\n"
        if tag == "img":
            return self.image(child)
        if tag == "a":
            return self.link(child)
        if tag == "code":
            code = child.text()
            return f"`{code}`" if code.strip() else code
        inner = self.inline(child)
        if tag in ("strong", "b"):
            return wrap(inner, "**")
        if tag in ("em", "i"):
            return wrap(inner, "*")
        if tag in ("s", "del", "strike"):
            return wrap(inner, "~~")
        if tag in BLOCK:  # block inside inline context (table cell, list item text): keep a break
            return f"\n{inner}\n"
        return inner

    def image(self, node: Node) -> str:
        src = self.image_paths.get(id(node), node.attrs.get("src", ""))
        if not src:
            return ""
        alt = WS.sub(" ", node.attrs.get("alt", "")).strip()
        return f"![{alt}]({src})"

    def link(self, node: Node) -> str:
        href = node.attrs.get("href", "").strip()
        inner = self.inline(node)
        if href in self.excalidraw:
            marker = excalidraw_marker(self.excalidraw[href])
            label = inner.strip()
            return marker if not label or label == marker or EXCALIDRAW_URL.fullmatch(label) else f"{label} {marker}"
        if not href or href.startswith(("javascript:", "#")):
            return inner
        label = inner.strip()
        if not label:
            return f"<{href}>"
        if label == href:
            return f"<{href}>"
        return wrap(inner, "[", f"]({href})")

    # blocks ---------------------------------------------------------------------------------

    def blocks(self, node: Node) -> list[str]:
        """Markdown blocks of the children of `node` (blank line between blocks)."""
        out: list[str] = []
        run: list[str] = []

        def flush():
            text = clean_inline("".join(run))
            if text:
                out.append(text)
            run.clear()

        for child in node.children:
            if isinstance(child, Node) and child.tag in SKIP:
                continue
            if isinstance(child, Node) and child.tag in BLOCK:
                flush()
                out.extend(b for b in self.block(child) if b.strip())
            else:
                run.append(self.inline_one(child))
        flush()
        return out

    def block(self, node: Node) -> list[str]:
        tag = node.tag
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            text = clean_inline(self.inline(node)).replace("\n", " ")
            # the task title is the H1 of the file: shift the description headings one level
            return [f"{'#' * min(int(tag[1]) + 1, 6)} {text}"] if text else []
        if tag in ("ul", "ol"):
            return [self.list(node)]
        if tag == "table":
            return [self.table(node)]
        if tag == "pre":
            code = node.text().strip("\n")
            return [f"```\n{code}\n```"] if code.strip() else []
        if tag == "blockquote":
            inner = "\n\n".join(self.blocks(node))
            return ["\n".join(f"> {line}" if line else ">" for line in inner.splitlines())]
        if tag == "hr":
            return ["---"]
        return self.blocks(node)

    def list(self, node: Node) -> str:
        ordered = node.tag == "ol"
        checklist = "o_checklist" in node.classes
        start = int(node.attrs.get("start", "1") or 1) if ordered else 1
        lines: list[str] = []
        n = start
        for child in node.children:
            if not isinstance(child, Node):
                continue
            if child.tag in ("ul", "ol"):  # nested list directly under the list (odoo editor)
                lines.append(indent(self.list(child), "    "))
                continue
            if child.tag != "li":
                continue
            # odoo editor: li.oe-nested holds only a sub-list, attached to the previous item
            if "oe-nested" in child.classes:
                lines.append(indent("\n\n".join(self.blocks(child)), "    "))
                continue
            bullet = f"{n}." if ordered else "-"
            if checklist:
                bullet += " [x]" if "o_checked" in child.classes else " [ ]"
            n += 1
            body = "\n\n".join(self.blocks(child)) or ""
            pad = " " * (len(bullet) + 1)
            first, _, rest = body.partition("\n")
            item = f"{bullet} {first}".rstrip()
            if rest:
                item += "\n" + indent(rest, pad)
            lines.append(item)
        return "\n".join(lines)

    def table(self, node: Node) -> str:
        # first row as header: odoo editor tables have no <th>, their first row names the columns
        rows: list[list[str]] = []
        for tr in (n for n in node.iter() if n.tag == "tr"):
            cells = [c for c in tr.children if isinstance(c, Node) and c.tag in ("td", "th")]
            if not cells:
                continue
            row = []
            for cell in cells:
                text = "\n\n".join(self.blocks(cell))
                text = re.sub(r"\n+", "<br>", text.strip()).replace("|", "\\|")
                row.append(text)
                row.extend([""] * (int(cell.attrs.get("colspan", "1") or 1) - 1))
            rows.append(row)
        if not rows:
            return ""
        width = max(len(r) for r in rows)
        rows = [r + [""] * (width - len(r)) for r in rows]
        lines = ["| " + " | ".join(rows[0]) + " |", "|" + "---|" * width]
        lines += ["| " + " | ".join(r) + " |" for r in rows[1:]]
        return "\n".join(lines)


def wrap(inner: str, left: str, right: str | None = None) -> str:
    """Put markers around the text, outside its leading / trailing spaces ("** a **" is not bold)."""
    right = left if right is None else right
    stripped = inner.strip()
    if not stripped:
        return inner
    lead = inner[: len(inner) - len(inner.lstrip())]
    trail = inner[len(inner.rstrip()):]
    return f"{lead}{left}{stripped}{right}{trail}"


def clean_inline(text: str) -> str:
    lines = [WS.sub(" ", line).strip() for line in text.split("\n")]
    out: list[str] = []
    for line in lines:  # at most one blank line in a row
        if line or (out and out[-1]):
            out.append(line)
    return "\n".join(out).strip()


def indent(text: str, pad: str) -> str:
    return "\n".join(pad + line if line else line for line in text.split("\n"))


# --- images ------------------------------------------------------------------------------------

USER_AGENT = "task-paste"
DOWNLOAD_TIMEOUT = 30
EXT_OF_TYPE = {"image/jpeg": ".jpg", "image/png": ".png", "image/gif": ".gif", "image/webp": ".webp", "image/svg+xml": ".svg"}


def guess_ext(content_type: str, url: str = "") -> str:
    content_type = content_type.split(";")[0].strip().lower()
    if content_type in EXT_OF_TYPE:
        return EXT_OF_TYPE[content_type]
    path_ext = os.path.splitext(urllib.parse.urlsplit(url).path)[1].lower()
    if path_ext in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"):
        return ".jpg" if path_ext == ".jpeg" else path_ext
    return mimetypes.guess_extension(content_type) or ".bin"


def fetch(url: str) -> tuple[bytes, str]:
    """Bytes and content type of an http(s) url."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT) as response:
        return response.read(), response.headers.get("Content-Type", "")


def decode_data_uri(uri: str) -> tuple[bytes, str]:
    header, _, data = uri.partition(",")
    content_type = header[5:].split(";")[0]
    if ";base64" in header:
        return base64.b64decode(data), content_type
    return urllib.parse.unquote_to_bytes(data), content_type


def save_images(root: Node, folder: Path, base_url: str | None, fetcher=fetch) -> tuple[dict[int, str], list[str]]:
    """Save the images of the tree as img-<n>.<ext>: {id(node): file name}, [failures]."""
    paths: dict[int, str] = {}
    failures: list[str] = []
    done: dict[str, str] = {}  # same src -> same file
    failed: set[str] = set()
    n = 0
    for node in root.iter():
        if node.tag != "img":
            continue
        src = node.attrs.get("src", "").strip()
        if not src:
            continue
        if src in done:
            paths[id(node)] = done[src]
            continue
        if src in failed:
            continue
        try:
            if src.startswith("data:"):
                data, content_type = decode_data_uri(src)
                url = ""
            else:
                url = urllib.parse.urljoin(base_url or "", src)
                if not url.startswith(("http://", "https://")):
                    raise ValueError("relative url without source page")
                data, content_type = fetcher(url)
            n += 1
            name = f"img-{n}{guess_ext(content_type, url)}"
            (folder / name).write_bytes(data)
            paths[id(node)] = done[src] = name
        except (OSError, ValueError, binascii.Error) as error:
            failed.add(src)
            failures.append(f"{src[:120]} ({error})")
    return paths, failures


# --- main --------------------------------------------------------------------------------------


def number_excalidraw(root: Node) -> tuple[dict[str, int], list[dict]]:
    """Excalidraw urls of the description (links and plain text), one number per scene in order of appearance:
    {url: number}, [{n, url, elements}]."""
    numbers: dict[str, int] = {}
    scenes: dict[str, dict] = {}

    def add(url: str):
        key, scene_url, element = scene_of(url)
        scene = scenes.setdefault(key, {"n": len(scenes) + 1, "url": scene_url, "elements": []})
        if element and element not in scene["elements"]:
            scene["elements"].append(element)
        numbers[url] = scene["n"]

    def walk(node: Node):
        if node.tag == "a" and EXCALIDRAW_URL.fullmatch(node.attrs.get("href", "").strip()):
            add(node.attrs["href"].strip())
        for child in node.children:
            if isinstance(child, str):
                for match in EXCALIDRAW_URL.finditer(child):
                    add(match.group(0))
            else:
                walk(child)

    walk(root)
    return numbers, list(scenes.values())


def diagram_line(diagram: dict) -> str:
    """Line of a diagram to copy in the « Diagrammes » part of description.md."""
    elements = f" (éléments : {', '.join(diagram['elements'])})" if diagram["elements"] else ""
    return f"- {excalidraw_marker(diagram['n'])} {diagram['url']}{elements}"


def convert(html: str, folder: Path, source_url: str | None, task_id: str, now: datetime.datetime | None = None,
            fetcher=fetch) -> dict:
    folder.mkdir(parents=True, exist_ok=True)
    root = parse_html(html)
    images, failures = save_images(root, folder, source_url, fetcher)
    excalidraw, diagrams = number_excalidraw(root)
    body = "\n\n".join(Renderer(images, excalidraw).blocks(root))

    now = now or datetime.datetime.now()
    head = [f"# Tâche {task_id}", ""]
    if source_url:
        head.append(f"- URL : {source_url}")
    head.append(f"- Copiée le : {now:%Y-%m-%d %H:%M}")
    parts = ["\n".join(head), body]
    if diagrams:
        parts.append("\n".join(["## Diagrammes", ""] + [diagram_line(d) for d in diagrams]))
    md = folder / "description.md"
    md.write_text("\n\n".join(p for p in parts if p.strip()) + "\n", encoding="utf-8")
    return {"md": md, "images": len(set(images.values())), "failures": failures, "diagrams": diagrams}


# --- Excalidraw copies ---------------------------------------------------------------------------

DIAGRAMS_TITLE = "## Diagrammes"
DIAGRAM_LINE = re.compile(r"^- (?:\[excalidraw-(\d+) : à exporter\]|excalidraw-(\d+) :) (\S+)(.*)$")


def read_diagrams(md: str) -> list[dict]:
    """Diagrams listed at the end of description.md: [{n, url, rest}]."""
    _, found, section = md.partition(f"\n{DIAGRAMS_TITLE}\n")
    if not found:
        return []
    diagrams = []
    for line in section.splitlines():
        if match := DIAGRAM_LINE.match(line):
            diagrams.append({"n": int(match.group(1) or match.group(2)), "url": match.group(3),
                             "rest": match.group(4)})
    return diagrams


def diagram_block(folder: Path, diagram: dict) -> str:
    """Lines of a diagram in « Diagrammes »: to copy, or the files of its export."""
    n, prefix = diagram["n"], f"excalidraw-{diagram['n']}"
    if not (folder / f"{prefix}.svg").exists():
        return f"- {excalidraw_marker(n)} {diagram['url']}{diagram['rest']}"

    def names(pattern):
        return ", ".join(sorted((f.name for f in folder.glob(pattern)), key=natural))

    lines = [f"- {prefix} : {diagram['url']}{diagram['rest']}"]
    if (folder / f"{prefix}.txt").exists():
        lines.append(f"  - textes, formes et flèches, par image : {prefix}.txt")
    else:
        lines.append("  - pas de scène intégrée : ni textes ni vues par image (réexporter avec « Embed scene »)")
    lines.append(f"  - vue d'ensemble : {prefix}.png")
    if zones := names(f"{prefix}-zone-*.png"):
        lines.append(f"  - vue de chaque image (ou images accolées) avec ses annotations : {zones}")
    if images := names(f"{prefix}-img-*"):
        lines.append(f"  - images d'origine : {images}")
    lines.append(f"  - export SVG (réouvrable dans Excalidraw) : {prefix}.svg")
    return "\n".join(lines)


def natural(name: str):
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", name)]


def update_description(md_path: Path, diagrams: list[dict]):
    """Markers of the copied diagrams -> pointer to « Diagrammes », section rewritten from the files present."""
    folder = md_path.parent
    body, _, _ = md_path.read_text(encoding="utf-8").partition(f"\n{DIAGRAMS_TITLE}\n")
    for diagram in diagrams:
        if (folder / f"excalidraw-{diagram['n']}.svg").exists():
            body = body.replace(excalidraw_marker(diagram["n"]), f"[excalidraw-{diagram['n']} : voir « Diagrammes »]")
    section = "\n".join(diagram_block(folder, d) for d in diagrams)
    md_path.write_text(f"{body.rstrip()}\n\n{DIAGRAMS_TITLE}\n\n{section}\n", encoding="utf-8")


def work_root() -> Path:
    """Folder of the pasted tasks: $TASK_PASTE_DIR, else /tmp/task-paste-<uid> (private: client data, gone at reboot)."""
    root = Path(os.environ.get("TASK_PASTE_DIR") or f"/tmp/task-paste-{os.getuid()}")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    return root


def find_description(args) -> Path | None:
    """description.md of --dir / --task, else the most recent one of work_root() with a diagram to export."""
    if args.dir or args.task:
        return (args.dir or work_root() / args.task) / "description.md"
    candidates = [md for md in work_root().glob("*/description.md")
                  if "à exporter]" in md.read_text(encoding="utf-8", errors="replace")]
    return max(candidates, key=lambda md: md.stat().st_mtime, default=None)


def choose_diagram(diagrams: list[dict], folder: Path, wanted: int | None, source_url: str | None) -> dict | None:
    """--n, else the diagram of the board url given, else the only one, else the first left to export."""
    if wanted:
        return next((d for d in diagrams if d["n"] == wanted), None)
    if source_url:
        key = scene_of(source_url)[0]
        if match := next((d for d in diagrams if scene_of(d["url"])[0] == key), None):
            return match
    if len(diagrams) == 1:
        return diagrams[0]
    return next((d for d in diagrams if not (folder / f"excalidraw-{d['n']}.svg").exists()), None)


EXPORT_GESTURE = ("dans le tableau : Ctrl+Shift+E, « Embed scene » coché, « Dark mode » décoché, bouton « SVG », "
                  "puis task-paste --excalidraw [<fichier.svg>]")


def chrome_prefs() -> list[dict]:
    prefs = []
    for profile in ("google-chrome", "chromium"):
        try:
            prefs.append(json.loads((Path.home() / ".config" / profile / "Default" / "Preferences").read_text("utf-8")))
        except (OSError, ValueError):
            continue
    return prefs


def picked_by_excalidraw(prefs: list[dict]) -> tuple[list[Path], list[Path]]:
    """Files and last folder chosen in Chrome's file picker by an excalidraw.com site (export « SVG » saves this way)."""
    files, dirs = [], []
    for data in prefs:
        exceptions = ((data.get("profile") or {}).get("content_settings") or {}).get("exceptions") or {}
        for origin, value in (exceptions.get("file_system_access_chooser_data") or {}).items():
            if "excalidraw.com" in origin:
                files += [Path(o["path"]) for o in (value.get("setting") or {}).get("chosen-objects", [])
                          if o.get("path") and not o.get("is-directory")]
        for origin, value in (exceptions.get("file_system_last_picked_directory") or {}).items():
            if "excalidraw.com" in origin:
                dirs += [Path(d["path"]) for d in (value.get("setting") or {}).values()
                         if isinstance(d, dict) and d.get("path")]
    return files, dirs


def download_dirs() -> list[Path]:
    """Folders where Chrome may have saved the export: last folder picked on excalidraw.com, its settings,
    XDG download folder, ~/Downloads."""
    prefs = chrome_prefs()
    dirs = picked_by_excalidraw(prefs)[1]
    for data in prefs:
        for section, key in (("savefile", "default_directory"), ("download", "default_directory")):
            if value := (data.get(section) or {}).get(key):
                dirs.append(Path(value))
    try:
        xdg = subprocess.run(["xdg-user-dir", "DOWNLOAD"], capture_output=True, text=True, timeout=5).stdout.strip()
        if xdg:
            dirs.append(Path(xdg))
    except (OSError, subprocess.SubprocessError):
        pass
    dirs += [Path.home() / "Downloads", Path.home() / "Téléchargements"]
    return [d for d in dict.fromkeys(dirs) if d.is_dir()]


def find_export() -> Path | None:
    """Most recent Excalidraw SVG export: files picked on excalidraw.com, then the SVGs of the download folders."""
    import excalidraw_view as ev

    candidates = [f for f in picked_by_excalidraw(chrome_prefs())[0] if f.suffix == ".svg"]
    candidates += [path for folder in download_dirs() for path in folder.glob("*.svg")]
    found = []
    for path in dict.fromkeys(candidates):
        try:
            with path.open(encoding="utf-8", errors="replace") as f:
                if ev.is_excalidraw_svg(f.read(5000)):
                    found.append(path)
        except OSError:
            continue
    return max(found, key=lambda path: path.stat().st_mtime, default=None)


def paste_excalidraw(args) -> int:
    import excalidraw_view as ev

    md_path = find_description(args)
    standalone = bool(args.dir) and not md_path.exists()  # board alone, without its task: rendered in --dir
    if not standalone and (not md_path or not md_path.exists()):
        print("task-paste : pas de description.md avec un diagramme à exporter -> d'abord task-paste sur la tâche, "
              "ou --task <id> / --dir (avec --dir sans description.md : tableau rendu seul)", file=sys.stderr)
        return 1
    source = Path(args.excalidraw) if args.excalidraw else find_export()
    if not source or not source.is_file():
        where = f"{source} introuvable" if source else \
            f"pas d'export SVG d'Excalidraw dans {', '.join(map(str, download_dirs())) or 'les téléchargements'}"
        print(f"task-paste : {where} -> {EXPORT_GESTURE}", file=sys.stderr)
        return 1
    svg = source.read_text(encoding="utf-8", errors="replace")
    if not ev.is_excalidraw_svg(svg):
        print(f"task-paste : {source} n'est pas un export SVG d'Excalidraw -> {EXPORT_GESTURE}", file=sys.stderr)
        return 1

    folder = md_path.parent
    if standalone:
        folder.mkdir(parents=True, exist_ok=True)
        url = scene_of(args.source_url)[1] if args.source_url else "-"
        diagrams = [{"n": args.n or 1, "url": url, "rest": ""}]
    else:
        diagrams = read_diagrams(md_path.read_text(encoding="utf-8"))
    diagram = choose_diagram(diagrams, folder, args.n, args.source_url)
    if not diagram:
        listed = ", ".join(f"excalidraw-{d['n']}" for d in diagrams) or "aucun"
        print(f"task-paste : diagramme à remplir introuvable dans {md_path} (listés : {listed}) -> --n <n>",
              file=sys.stderr)
        return 1

    try:
        result = ev.export(svg, folder, diagram["n"])
    except ev.SceneError as error:
        print(f"task-paste : {error}", file=sys.stderr)
        return 1
    if source.resolve() != (folder / result["document"]).resolve():
        source.unlink()  # client data: not left in the downloads
    if standalone:
        print(f"{folder} (tableau seul, sans description.md)")
    else:
        update_description(md_path, diagrams)
        print(md_path)
    print(f"excalidraw-{diagram['n']} ({source.name}) : {result['elements']} éléments, {len(result['images'])} images, "
          f"{len(result['zones'])} vues (image et ses annotations)")
    for name in [result["text"], result["overview"], *result["zones"]]:
        if name:
            print(f"  {folder / name}")
    for warning in result["warnings"]:
        print(f"attention : {warning}")
    for d in diagrams:
        if not (folder / f"excalidraw-{d['n']}.svg").exists():
            print(f"reste à exporter : excalidraw-{d['n']} {d['url']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="task-paste",
        description="Description d'une tâche odoo.com copiée dans le navigateur -> description.md + images",
    )
    parser.add_argument("--task", help="id de la tâche (sinon tiré de l'URL de la page copiée)")
    parser.add_argument("--dir", type=Path, help="dossier de sortie (défaut : /tmp/task-paste-<uid>/<id>/, $TASK_PASTE_DIR)")
    parser.add_argument("--html", type=Path, help="lire ce fichier HTML au lieu du presse-papier")
    parser.add_argument("--source-url", help="URL de la page copiée (défaut : celle du presse-papier)")
    parser.add_argument("--excalidraw", nargs="?", const="", metavar="FICHIER.svg",
                        help="lire un export SVG d'Excalidraw avec scène intégrée (défaut : le plus récent des "
                             "téléchargements), déplacé dans le dossier de la tâche")
    parser.add_argument("--n", type=int, help="avec --excalidraw : numéro du diagramme (défaut : le seul, sinon le 1er "
                                              "restant)")
    args = parser.parse_args(argv)
    if args.excalidraw is not None:
        return paste_excalidraw(args)

    if args.html:
        html = args.html.read_text(encoding="utf-8", errors="replace")
    else:
        html = read_flavour("text/html").decode("utf-8", errors="replace")
    if not html.strip():
        hint = "copier la description de la tâche dans le navigateur (sélection + Ctrl+C), pas depuis un terminal"
        if not args.html and '"excalidraw/clipboard"' in read_flavour("text/plain")[:200].decode("utf-8", "replace"):
            hint = f"le presse-papier contient un tableau Excalidraw : {EXPORT_GESTURE}"
        print(f"task-paste : pas de HTML dans le presse-papier -> {hint}", file=sys.stderr)
        return 1

    source_url = args.source_url or (None if args.html else read_source_url())
    task_id = args.task or task_id_of_url(source_url)
    if not task_id:
        print(f"task-paste : id de tâche introuvable (URL source : {source_url or 'aucune'}) -> --task <id>",
              file=sys.stderr)
        return 1

    folder = args.dir or work_root() / task_id
    result = convert(html, folder, source_url, task_id)

    print(result["md"])
    print(f"images : {result['images']}" + (f" ({len(result['failures'])} en échec)" if result["failures"] else ""))
    for failure in result["failures"]:
        print(f"  échec : {failure}")
    if result["diagrams"]:
        print(f"excalidraw à exporter : {len(result['diagrams'])} ({EXPORT_GESTURE})")
        for diagram in result["diagrams"]:
            print(f"  excalidraw-{diagram['n']} : {diagram['url']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
