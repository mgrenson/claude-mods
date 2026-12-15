"""Excalidraw board exported as SVG with the scene embedded -> files Claude can read.

Export in Excalidraw: Ctrl+Shift+E, « Embed scene » checked, « Dark mode » unchecked, « SVG » button.
The file holds Excalidraw's own render and, in `<metadata>`, the scene (`elements`, `files`). From it:
- `excalidraw-<n>.svg`: the export itself, reopenable in Excalidraw (scene embedded)
- `excalidraw-<n>.png`: overview, reduced; `excalidraw-<n>-zone-<k>.png`: each image with its annotations
  (crop of the render: `viewBox` of the SVG set to the box of the figure)
- `excalidraw-<n>-img-<k>.<ext>`: the embedded images (screenshots)
- `excalidraw-<n>.txt`: texts, shapes and arrows read in the scene, placed on the image they cover (position in %)

Rendering: headless Chrome screenshot of the SVG (exact render, fonts embedded in the file).
"""

from __future__ import annotations

import base64
import json
import math
import re
import shutil
import subprocess
import tempfile
import zlib
from pathlib import Path

MAX_SIDE = 1500  # px: larger images are reduced before Claude reads them -> annotations unreadable
MAX_ZOOM = 2.0
# Margins: generous on purpose, a view with more blank space beats an annotation cut off or missing
PAD = 40  # scene units around a view
ZONE_MARGIN = 0.15  # elements this close to an image (share of its size) are drawn in its view
JOIN_MARGIN = 0.05  # images this close to an image are drawn with it (one figure, several screenshots)
NEAR_MARGIN = 0.6  # a text or shape this close to an image is told with it in the .txt (annotation beside it)
TEXT_SLACK = 0.1  # room kept around texts in a view
MIN_FONT_PX = 11  # texts rendered smaller (median of the view) -> view cut into tiles along its long side
TILE_OVERLAP = 0.1  # share of a tile repeated in the next one, so that no annotation is only cut in two
RENDER_TIMEOUT = 60
EXPORT_PADDING = 10  # scene units Excalidraw adds around the board in an SVG export
CHROMES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")

EXT_OF_MIME = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp",
               "image/svg+xml": ".svg"}

COLOR_NAMES = {  # Excalidraw palette
    "#1e1e1e": "noir", "#000000": "noir", "#e03131": "rouge", "#c92a2a": "rouge", "#ff8787": "rouge clair",
    "#2f9e44": "vert", "#099268": "vert", "#b2f2bb": "vert clair", "#1971c2": "bleu", "#a5d8ff": "bleu clair",
    "#f08c00": "orange", "#e8590c": "orange", "#ffec99": "jaune clair", "#fab005": "jaune", "#6741d9": "violet",
    "#9c36b5": "violet", "#868e96": "gris", "#ffffff": "blanc", "#ffc9c9": "rouge clair", "#ffd8a8": "orange clair",
}


SHAPES = {"rectangle": "rectangle", "ellipse": "ellipse", "diamond": "losange"}


class SceneError(ValueError):
    pass


# --- scene -------------------------------------------------------------------------------------


PAYLOAD = re.compile(r"<!--\s*payload-start\s*-->\s*(.*?)\s*<!--\s*payload-end\s*-->", re.S)


def is_excalidraw_svg(text: str) -> bool:
    return "svg-source:excalidraw" in text[:5000]


def load_svg_scene(text: str) -> dict | None:
    """Scene embedded in an Excalidraw SVG export ({elements, files}), None without « Embed scene »."""
    if not is_excalidraw_svg(text):
        raise SceneError("ce fichier n'est pas un export SVG d'Excalidraw")
    match = PAYLOAD.search(text)
    if not match:
        return None
    try:
        payload = json.loads(base64.b64decode(match.group(1)).decode("latin-1"))
        data = payload.get("encoded", "")
        if payload.get("compressed"):
            data = zlib.decompress(data.encode("latin-1")).decode("utf-8")
        scene = json.loads(data)
    except (ValueError, zlib.error, AttributeError) as error:
        raise SceneError(f"scène intégrée illisible ({error})") from None
    elements = [e for e in scene.get("elements", []) if not e.get("isDeleted")]
    if not elements:
        raise SceneError("tableau vide")
    return {"elements": elements, "files": scene.get("files") or {}}


def bbox(element: dict) -> tuple[float, float, float, float]:
    """x0, y0, x1, y1 of an element (points for lines / arrows / freedraw), rotation ignored."""
    x, y = element.get("x", 0), element.get("y", 0)
    points = element.get("points")
    if points:
        xs = [x + p[0] for p in points]
        ys = [y + p[1] for p in points]
        return min(xs), min(ys), max(xs), max(ys)
    w, h = element.get("width", 0), element.get("height", 0)
    return min(x, x + w), min(y, y + h), max(x, x + w), max(y, y + h)


def drawn_bbox(element: dict) -> tuple[float, float, float, float]:
    """Box of an element as rendered: texts get wider with the render font."""
    x0, y0, x1, y1 = bbox(element)
    if element.get("type") != "text":
        return x0, y0, x1, y1
    extra = (x1 - x0) * TEXT_SLACK
    align = element.get("textAlign", "left")
    if align == "center":
        return x0 - extra / 2, y0, x1 + extra / 2, y1
    if align == "right":
        return x0 - extra, y0, x1, y1
    return x0, y0, x1 + extra, y1


def union(boxes) -> tuple[float, float, float, float]:
    boxes = list(boxes)
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def intersects(a, b) -> bool:
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


def grow(box, margin_x, margin_y):
    return box[0] - margin_x, box[1] - margin_y, box[2] + margin_x, box[3] + margin_y


def center(box) -> tuple[float, float]:
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def inside(point, box) -> bool:
    return box[0] <= point[0] <= box[2] and box[1] <= point[1] <= box[3]


def image_under(point, images: list[dict]) -> dict | None:
    for image in reversed(images):  # topmost first
        if inside(point, bbox(image)):
            return image
    return None


def nearest_image(element: dict, images: list[dict]) -> dict | None:
    """Image under the element, else the closest one it is near (annotation beside a screenshot)."""
    box = bbox(element)
    if image := image_under(center(box), images):
        return image
    near = []
    for image in images:
        ibox = bbox(image)
        grown = grow(ibox, (ibox[2] - ibox[0]) * NEAR_MARGIN, (ibox[3] - ibox[1]) * NEAR_MARGIN)
        if intersects(box, grown):
            (cx, cy), (ix, iy) = center(box), center(ibox)
            near.append((math.hypot(cx - ix, cy - iy), image))
    return min(near, key=lambda pair: pair[0])[1] if near else None


ARROW_END_REACH = 60  # scene units: a free arrow end this close to a text or shape points to it
TARGET_KINDS = ("text", "rectangle", "ellipse", "diamond")


def arrow_points(arrow: dict) -> list[tuple[float, float]]:
    return [(arrow.get("x", 0) + p[0], arrow.get("y", 0) + p[1]) for p in arrow.get("points", [])]


def near_target(point, elements: list[dict], by_id: dict, exclude: set) -> dict | None:
    """Text or shape a free arrow end points to: under it, else the closest within ARROW_END_REACH."""
    best = None
    for element in elements:
        if element.get("type") not in TARGET_KINDS or element["id"] in exclude:
            continue
        container = by_id.get(element.get("containerId"), {})
        if container.get("type") == "arrow":
            continue
        x0, y0, x1, y1 = drawn_bbox(element)
        distance = math.hypot(max(x0 - point[0], 0, point[0] - x1), max(y0 - point[1], 0, point[1] - y1))
        if distance <= ARROW_END_REACH and (best is None or distance < best[0]
                                             or (distance == best[0] == 0 and element.get("type") == "text")):
            best = (distance, element)
    if best and best[1].get("containerId"):  # text inside a shape: the shape
        return by_id.get(best[1]["containerId"], best[1])
    return best[1] if best else None


def arrow_ends(arrow: dict, elements: list[dict], by_id: dict) -> list[tuple[tuple[float, float], dict | None]]:
    """(point, element) of both ends: the bound element, else the text or shape near the end, else None."""
    points = arrow_points(arrow)
    if len(points) < 2:
        return []
    exclude = {arrow["id"]} | {ref.get("id") for ref in arrow.get("boundElements") or []}
    ends = []
    for key, point in (("startBinding", points[0]), ("endBinding", points[-1])):
        target = by_id.get((arrow.get(key) or {}).get("elementId"))
        ends.append((point, target or near_target(point, elements, by_id, exclude)))
    return ends


def owners(elements: list[dict]) -> dict[str, dict | None]:
    """Image each text / shape is told with: the one an arrow links it to, else the one under / near it."""
    by_id = {e["id"]: e for e in elements if "id" in e}
    images = [e for e in elements if e.get("type") == "image"]
    result = {e["id"]: nearest_image(e, images) for e in elements
              if e.get("type") in TARGET_KINDS and not e.get("containerId")}

    def image_of(point, element):
        if element and element.get("type") == "image":
            return element
        if element and image_under(center(bbox(element)), images):
            return image_under(center(bbox(element)), images)
        return image_under(point, images) if not element else None

    for arrow in (e for e in elements if e.get("type") == "arrow"):
        ends = arrow_ends(arrow, elements, by_id)
        if len(ends) != 2:
            continue
        (p0, e0), (p1, e1) = ends
        for (point, element), (other_point, other) in (((p0, e0), (p1, e1)), ((p1, e1), (p0, e0))):
            # an annotation outside the images, linked by the arrow to a point or element on an image
            if element and element["id"] in result and not image_under(center(bbox(element)), images):
                if source := image_of(other_point, other):
                    result[element["id"]] = source
    return result


# --- files -------------------------------------------------------------------------------------


def save_images(scene: dict, folder: Path, prefix: str) -> dict[str, str]:
    """Write the images used by the scene as <prefix>-img-<k>.<ext>: {fileId: file name}."""
    names: dict[str, str] = {}
    for element in scene["elements"]:
        file_id = element.get("fileId")
        if element.get("type") != "image" or not file_id or file_id in names:
            continue
        data_url = (scene["files"].get(file_id) or {}).get("dataURL", "")
        header, _, payload = data_url.partition(",")
        if not header.startswith("data:") or ";base64" not in header:
            continue
        mime = header[5:].split(";")[0]
        name = f"{prefix}-img-{len(names) + 1}{EXT_OF_MIME.get(mime, '.bin')}"
        (folder / name).write_bytes(base64.b64decode(payload))
        names[file_id] = name
    return names


# --- rendering ---------------------------------------------------------------------------------

SVG_TAG = re.compile(r"<svg\b[^>]*>")
VIEWBOX = re.compile(r'viewBox="([-\d.e ]+)"')
IMAGE_USE = re.compile(r'<g transform="translate\(([-\d.e]+)[ ,]([-\d.e]+)\)[^"]*">\s*<use href="#image-([^"]+)"')
BACKGROUND = re.compile(r'<rect x="0" y="0" width="[\d.e]+" height="[\d.e]+" fill="([^"]+)"')


def svg_size(svg: str) -> tuple[float, float]:
    tag = SVG_TAG.search(svg)
    match = tag and VIEWBOX.search(tag.group(0))
    if not match:
        raise SceneError("SVG sans viewBox")
    values = [float(v) for v in match.group(1).split()]
    return values[2], values[3]


def scene_offset(svg: str, elements: list[dict]) -> tuple[float, float]:
    """Scene point - SVG point: read on the placed images, else the export rule (board box minus padding)."""
    images: dict[str, list[dict]] = {}
    for element in elements:
        if element.get("type") == "image":
            images.setdefault(element.get("fileId"), []).append(element)
    for x, y, file_id in IMAGE_USE.findall(svg):
        if images.get(file_id):
            image = images[file_id][0]
            return image.get("x", 0) - float(x), image.get("y", 0) - float(y)
    x0, y0, _, _ = union(bbox(e) for e in elements)
    return x0 - EXPORT_PADDING, y0 - EXPORT_PADDING


def background(svg: str) -> str:
    match = BACKGROUND.search(svg)
    return match.group(1).lower() if match else "#ffffff"


def is_dark(color: str) -> bool:
    if not re.fullmatch(r"#[0-9a-f]{6}", color):
        return False
    return sum(int(color[i:i + 2], 16) for i in (1, 3, 5)) < 3 * 96


def tiles(view, font_size: float) -> list[tuple[float, float, float, float]]:
    """The view, or overlapping tiles along its long side when its texts (median `font_size`, scene units)
    would be rendered under MIN_FONT_PX at MAX_SIDE (a tall screenshot: whole pages in one image)."""
    x0, y0, x1, y1 = view
    width, height = x1 - x0, y1 - y0
    long_side, short_side = max(width, height), min(width, height)
    needed = MIN_FONT_PX / max(font_size, 1)  # scale giving readable texts
    if min(MAX_SIDE / max(long_side, 1), MAX_ZOOM) >= needed:
        return [view]
    size = max(MAX_SIDE / needed, short_side)  # tile long side: readable texts, or as good as the short side allows
    if size >= long_side:
        return [view]
    count = math.ceil((long_side - size) / (size * (1 - TILE_OVERLAP))) + 1
    step = (long_side - size) / (count - 1)  # tiles spread evenly, the last one ends at the edge
    starts = [i * step for i in range(count)]
    if height >= width:
        return [(x0, y0 + s, x1, y0 + s + size) for s in starts]
    return [(x0 + s, y0, x0 + s + size, y1) for s in starts]


def median_font(elements: list[dict]) -> float:
    sizes = sorted(e.get("fontSize", 20) for e in elements if e.get("type") == "text")
    return sizes[len(sizes) // 2] if sizes else 20


def find_chrome() -> str:
    for name in CHROMES:
        if path := shutil.which(name):
            return path
    raise SceneError("Chrome / Chromium introuvable : rendu PNG impossible")


def render(svg: str, view, out: Path):
    """PNG `out` of the SVG part `view` (x0, y0, x1, y1 in SVG units), longest side <= MAX_SIDE."""
    width, height = svg_size(svg)
    x0, y0, x1, y1 = max(view[0], 0), max(view[1], 0), min(view[2], width), min(view[3], height)
    scale = min(MAX_SIDE / max(x1 - x0, y1 - y0, 1), MAX_ZOOM)
    pw, ph = max(1, round((x1 - x0) * scale)), max(1, round((y1 - y0) * scale))
    tag = f'<svg version="1.1" xmlns="http://www.w3.org/2000/svg" viewBox="{x0} {y0} {x1 - x0} {y1 - y0}" ' \
          f'width="{pw}" height="{ph}">'
    with tempfile.TemporaryDirectory(prefix="task-paste-") as tmp:
        page = Path(tmp) / "view.svg"
        page.write_text(SVG_TAG.sub(tag, svg, count=1), encoding="utf-8")
        command = [find_chrome(), "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
                   "--no-default-browser-check", f"--user-data-dir={tmp}/profile", "--force-device-scale-factor=1",
                   f"--window-size={pw},{ph}", f"--screenshot={out.resolve()}", page.as_uri()]
        try:
            subprocess.run(command, check=True, capture_output=True, timeout=RENDER_TIMEOUT)
        except subprocess.CalledProcessError as error:
            raise SceneError(f"rendu Chrome en échec : {error.stderr.decode(errors='replace').strip()[-300:]}") from None
        except subprocess.TimeoutExpired:
            raise SceneError(f"rendu Chrome sans réponse après {RENDER_TIMEOUT} s") from None
    if not out.exists():
        raise SceneError("rendu Chrome sans fichier PNG")


def figures(images: list[dict]) -> list[list[dict]]:
    """Images grouped when they touch (JOIN_MARGIN): one figure made of several screenshots."""
    groups: list[list[dict]] = []
    for image in images:
        ibox = bbox(image)
        joined = grow(ibox, (ibox[2] - ibox[0]) * JOIN_MARGIN, (ibox[3] - ibox[1]) * JOIN_MARGIN)
        touching = [g for g in groups if any(intersects(joined, bbox(other)) for other in g)]
        merged = [image] + [other for g in touching for other in g]
        groups = [g for g in groups if g not in touching] + [merged]
    order = {id(image): i for i, image in enumerate(images)}
    groups = [sorted(g, key=lambda image: order[id(image)]) for g in groups]
    return sorted(groups, key=lambda g: order[id(g[0])])


def zones(elements: list[dict]) -> list[tuple[list[dict], list[dict], tuple]]:
    """Per figure: (its images, elements of its view in scene order, box of the view).

    View: the images of the figure, the elements on them or near them, those told with them in the .txt,
    the arrows bound to all these and what the arrows point to, the texts inside the containers kept.
    """
    by_id = {e["id"]: e for e in elements if "id" in e}
    images = [e for e in elements if e.get("type") == "image"]
    owner = owners(elements)
    result = []
    for figure in figures(images):
        keep = {image["id"] for image in figure}
        for image in figure:
            ibox = bbox(image)
            near = grow(ibox, (ibox[2] - ibox[0]) * ZONE_MARGIN, (ibox[3] - ibox[1]) * ZONE_MARGIN)
            # near the image, unless told with another image (annotation of a neighbour)
            keep |= {e["id"] for e in elements if e.get("type") != "image" and intersects(bbox(e), near)
                     and owner.get(e["id"]) in (None, *figure)}
            keep |= {element_id for element_id, other in owner.items() if other is image}
        for e in elements:  # arrows bound to a kept element, and their other end
            if e.get("type") != "arrow":
                continue
            ends = {(e.get(k) or {}).get("elementId") for k in ("startBinding", "endBinding")} - {None}
            if e["id"] in keep or ends & keep:
                keep.add(e["id"])
                keep |= {end for end in ends if end in by_id and by_id[end].get("type") != "image"}
        keep |= {e["id"] for e in elements if e.get("containerId") in keep}
        kept = [e for e in elements if e["id"] in keep]
        result.append((figure, kept, union(drawn_bbox(e) for e in kept)))
    return result


# --- text --------------------------------------------------------------------------------------


def shape_name(element: dict) -> str:
    """« rectangle rouge », or « rectangle plein blanc » for a filled shape without stroke (often a mask)."""
    shape = SHAPES.get(element.get("type"), element.get("type"))
    stroke = color_name(element.get("strokeColor"))
    fill = color_name(element.get("backgroundColor"))
    if not stroke and fill and element.get("fillStyle") == "solid":
        return f"{shape} plein {fill}"
    return f"{shape} {stroke}".strip()


def color_name(color: str | None) -> str:
    if not color or color == "transparent":
        return ""
    return COLOR_NAMES.get(color.lower(), color)


def describe(elements: list[dict], image_names: dict[str, str], zone_names: dict[str, str]) -> str:
    """Texts, shapes and arrows of the scene, grouped by the image they cover, positions in % of it.

    One section per image placed on the board (the same screenshot may be placed twice, e.g. before / after).
    """
    by_id = {e["id"]: e for e in elements if "id" in e}
    images = [e for e in elements if e.get("type") == "image"]
    number = {image["id"]: k for k, image in enumerate(images, 1)}
    first_of_file: dict[str, int] = {}
    for image in images:
        first_of_file.setdefault(image.get("fileId"), number[image["id"]])

    def bound_text(element) -> str:
        for ref in element.get("boundElements") or []:
            text = by_id.get(ref.get("id"), {})
            if text.get("type") == "text":
                return one_line(text.get("text", ""))
        return ""

    def percent(point, image) -> str:
        x0, y0, x1, y1 = bbox(image)
        return f"{(point[0] - x0) / max(x1 - x0, 1) * 100:.0f}%, {(point[1] - y0) / max(y1 - y0, 1) * 100:.0f}%"

    def image_label(image, point=None) -> str:
        where = f" {percent(point, image)}" if point else ""
        return f"image {number[image['id']]}{where}"

    def label(element) -> str:
        kind = element.get("type")
        if kind == "text":
            return f"« {one_line(element.get('text', ''))} »"
        if kind == "image":
            return image_label(element)
        shape = shape_name(element)
        if text := bound_text(element):
            return f"{shape} « {text} »"
        point = center(bbox(element))
        where = image_under(point, images)
        return f"{shape} ({image_label(where, point)})" if where else shape

    def end_label(point, target) -> str:
        if target and target.get("type") != "image":
            return label(target)
        where = target or image_under(point, images)
        return f"point ({image_label(where, point)})" if where else "point libre"

    owner = owners(elements)

    groups: dict[str | None, list[tuple[float, float, str]]] = {}
    arrows = []
    for element in elements:
        kind = element.get("type")
        if element.get("containerId"):  # text inside a shape or on an arrow: told with its container
            continue
        if kind in ("text", "rectangle", "ellipse", "diamond"):
            point = center(bbox(element))
            image = owner.get(element["id"])
            color = color_name(element.get("strokeColor"))
            if kind == "text":
                line = f"« {one_line(element.get('text', ''))} »"
                if color and color != "noir":
                    line += f" ({color})"
            else:
                line = shape_name(element)
                if text := bound_text(element):
                    line += f" « {text} »"
                if image:
                    x0, y0, x1, y1 = bbox(element)
                    line += f" de ({percent((x0, y0), image)}) à ({percent((x1, y1), image)})"
            if image:
                line = f"[{percent(point, image)}] {line}"
            groups.setdefault(image["id"] if image else None, []).append((point[1], point[0], line))
        elif kind in ("arrow", "line") and (element.get("startBinding") or element.get("endBinding") or kind == "arrow"):
            ends = arrow_ends(element, elements, by_id)
            if len(ends) != 2:
                continue
            text = bound_text(element)
            arrows.append(f"{end_label(*ends[0])} -> {end_label(*ends[1])}" + (f" : « {text} »" if text else ""))

    out = [f"{len(elements)} éléments, {len(images)} images posées. Positions en % de l'image (gauche, haut), "
           "hors de 0-100 % : à côté de l'image ; tri de haut en bas."]
    for image in images:
        k = number[image["id"]]
        name = image_names.get(image.get("fileId"), "image absente de l'export")
        same = first_of_file.get(image.get("fileId"))
        notes = [f"même capture que l'image {same}"] if same and same != k else []
        if zone := zone_names.get(image["id"]):
            notes.append(f"vue : {zone}")
        out += ["", f"## Image {k} : {name}" + (f" ({', '.join(notes)})" if notes else "")]
        out += [f"- {line}" for _, _, line in sorted(groups.get(image["id"], []))] or ["- (rien dessus)"]
    if groups.get(None):
        out += ["", "## Hors des images"]
        out += [f"- {line}" for _, _, line in sorted(groups[None])]
    if arrows:
        out += ["", "## Flèches"] + [f"- {a}" for a in arrows]
    return "\n".join(out) + "\n"


def one_line(text: str) -> str:
    return " / ".join(line.strip() for line in text.splitlines() if line.strip())


# --- entry point -------------------------------------------------------------------------------


def export(svg: str, folder: Path, n: int) -> dict:
    """Write all the files of diagram <n> in `folder` from the SVG export: {kind: file names, warnings}."""
    scene = load_svg_scene(svg)
    width, height = svg_size(svg)
    prefix = f"excalidraw-{n}"
    for old in folder.glob(f"{prefix}[.-]*"):  # a new export of the same board replaces the old files
        if old.name.startswith((f"{prefix}.", f"{prefix}-img-", f"{prefix}-zone-")):
            old.unlink()
    (folder / f"{prefix}.svg").write_text(svg, encoding="utf-8")
    render(svg, (0, 0, width, height), folder / f"{prefix}.png")
    result = {"document": f"{prefix}.svg", "overview": f"{prefix}.png", "text": None, "zones": [], "images": [],
              "elements": 0, "warnings": []}
    if is_dark(background(svg)):
        result["warnings"].append("export en thème sombre -> réexporter avec « Dark mode » décoché pour des vues lisibles")
    if scene is None:
        result["warnings"].append("pas de scène intégrée -> réexporter avec « Embed scene » coché "
                                  "(textes, flèches et vues par image)")
        return result

    elements = scene["elements"]
    image_names = save_images(scene, folder, prefix)
    dx, dy = scene_offset(svg, elements)
    zone_names: dict[str, str] = {}
    all_zones = []
    for k, (figure, kept, box) in enumerate(zones(elements), 1):
        x0, y0, x1, y1 = grow(box, PAD, PAD)
        view = (max(x0 - dx, 0), max(y0 - dy, 0), min(x1 - dx, width), min(y1 - dy, height))
        parts = tiles(view, median_font(kept))
        names = [f"{prefix}-zone-{k}.png"] if len(parts) == 1 else \
            [f"{prefix}-zone-{k}-{t}.png" for t in range(1, len(parts) + 1)]
        for name, part in zip(names, parts):
            render(svg, part, folder / name)
        all_zones += names
        label = names[0] if len(names) == 1 else f"{', '.join(names)} (de haut en bas)" \
            if view[3] - view[1] >= view[2] - view[0] else f"{', '.join(names)} (de gauche à droite)"
        zone_names.update({image["id"]: label for image in figure})
    (folder / f"{prefix}.txt").write_text(describe(elements, image_names, zone_names), encoding="utf-8")
    result.update(text=f"{prefix}.txt", zones=all_zones,
                  images=list(image_names.values()), elements=len(elements))
    return result

