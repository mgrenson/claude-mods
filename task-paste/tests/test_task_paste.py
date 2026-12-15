"""task-paste: HTML of an odoo.com task -> description.md + images, in a temporary folder, downloads mocked.

Run: python3 -m unittest discover -s tests (from the plugin folder).
"""
import contextlib
import datetime
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

HERE = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, HERE)

import task_paste as tp  # noqa: E402

FIXTURE = Path(HERE) / "tests" / "fixtures" / "description.html"
EXCALIDRAW = Path(HERE) / "tests" / "fixtures" / "excalidraw.json"  # scene embedded in the SVG export of the tests
URL = "https://www.odoo.com/odoo/project/16118/tasks/6722177"
NOW = datetime.datetime(2026, 12, 14, 10, 30)


class Convert(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name) / "out"
        self.fetched = []

    def tearDown(self):
        self.tmp.cleanup()

    def fetcher(self, url):
        self.fetched.append(url)
        return b"PNGDATA", "image/png"

    def run_fixture(self):
        result = tp.convert(FIXTURE.read_text(), self.folder, URL, "6722177", NOW, self.fetcher)
        return result, result["md"].read_text()

    def test_header(self):
        _, md = self.run_fixture()
        self.assertTrue(md.startswith(f"# Tâche 6722177\n\n- URL : {URL}\n- Copiée le : 2026-12-14 10:30\n"))

    def test_inline(self):
        _, md = self.run_fixture()
        self.assertIn("### Contexte", md)
        self.assertIn("Le client veut un **export XML** des *fiches* 281.50, avec `res.partner.vat` et "
                      "[la doc](https://www.odoo.com/documentation).", md)

    def test_lists(self):
        _, md = self.run_fixture()
        self.assertIn("- Premier point\n    - Sous-point **a**\n    - Sous-point b\n- Deuxième point\n  sur deux lignes", md)
        self.assertIn("1. Étape un\n2. Étape deux", md)
        self.assertIn("- [x] Fait\n- [ ] À faire", md)

    def test_table(self):
        _, md = self.run_fixture()
        self.assertIn("| Champ fiche | Champ Odoo |\n|---|---|\n| Nom \\| prénom | res.partner - name |", md)

    def test_images(self):
        result, md = self.run_fixture()
        self.assertEqual(self.fetched, ["https://www.odoo.com/web/image/123-abcd/image.png?access_token=tok"])
        self.assertEqual(result["images"], 2)
        self.assertEqual((self.folder / "img-1.png").read_bytes(), b"PNGDATA")
        self.assertTrue((self.folder / "img-2.png").read_bytes().startswith(b"\x89PNG"))
        self.assertIn("![fiche 281.50](img-1.png)", md)
        self.assertIn("![](img-2.png)", md)
        self.assertEqual(md.count("(img-1.png)"), 2)

    def test_image_failure_keeps_remote_url(self):
        def failing(url):
            raise OSError("HTTP 403")
        result = tp.convert(FIXTURE.read_text(), self.folder, URL, "1", NOW, failing)
        md = result["md"].read_text()
        self.assertEqual(len(result["failures"]), 1)
        self.assertIn("(https://www.odoo.com/web/image/123-abcd/image.png?access_token=tok)", md)
        self.assertIn("![](img-1.png)", md)  # the data: image still decoded

    def test_excalidraw(self):
        result, md = self.run_fixture()
        self.assertEqual(result["diagrams"], [
            {"n": 1, "url": "https://app.excalidraw.com/s/abc/xyz", "elements": ["e1", "e2"]},
            {"n": 2, "url": "https://excalidraw.com/#json=111,key", "elements": []},
        ])
        self.assertIn("Mapping : [excalidraw-1 : à exporter]\n", md)
        self.assertIn("Même tableau, autre zone : ici [excalidraw-1 : à exporter]\n", md)
        self.assertIn("Autre schéma [excalidraw-2 : à exporter]", md)
        self.assertIn("## Diagrammes\n\n- [excalidraw-1 : à exporter] https://app.excalidraw.com/s/abc/xyz (éléments : e1, e2)\n"
                      "- [excalidraw-2 : à exporter] https://excalidraw.com/#json=111,key\n", md)

    def test_scene_of(self):
        self.assertEqual(tp.scene_of("https://app.excalidraw.com/l/abc/xyz"),
                         ("abc/xyz", "https://app.excalidraw.com/s/abc/xyz", None))
        self.assertEqual(tp.scene_of("https://app.excalidraw.com/s/abc/xyz?element=e1")[0], "abc/xyz")

    def test_pre(self):
        _, md = self.run_fixture()
        self.assertIn("```\nSELECT 1;\nSELECT 2;\nSELECT 3;\n```", md)


def excalidraw_svg(embed=True, background="#ffffff") -> str:
    """SVG export of the fixture scene as Excalidraw writes it: render + scene in <metadata>."""
    import base64
    import zlib
    scene = json.loads(EXCALIDRAW.read_text())
    scene["type"] = "excalidraw"
    encoded = zlib.compress(json.dumps(scene).encode()).decode("latin-1")
    payload = base64.b64encode(json.dumps({"version": "1", "encoding": "bstring", "compressed": True,
                                           "encoded": encoded}).encode("latin-1")).decode()
    metadata = ("<metadata><!-- payload-type:application/vnd.excalidraw+json --><!-- payload-version:2 -->"
                f"<!-- payload-start -->{payload}<!-- payload-end --></metadata>") if embed else "<metadata></metadata>"
    # board box: x 0..1150, y 0..200 -> SVG = scene + 10 (export padding)
    return ('<?xml version="1.0" standalone="no"?>\n<svg version="1.1" xmlns="http://www.w3.org/2000/svg" '
            'viewBox="0 0 1170 220" width="1170" height="220"><!-- svg-source:excalidraw -->' + metadata +
            '<defs><symbol id="image-f1"><rect width="400" height="200" fill="#a5d8ff"/></symbol></defs>'
            f'<rect x="0" y="0" width="1170" height="220" fill="{background}"></rect>'
            '<g transform="translate(10 10) rotate(0 200 100)"><use href="#image-f1" width="400" height="200"></use></g>'
            '<text x="40" y="115" font-size="20" fill="#e03131">vat</text></svg>')


def fake_render(svg, view, out):
    out.write_bytes(b"PNG")
    fake_render.views.append(view)


class Excalidraw(unittest.TestCase):
    """--excalidraw: SVG export of a board -> files of the diagram, description.md updated."""

    def setUp(self):
        import excalidraw_view as ev
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name) / "out"
        self.downloads = Path(self.tmp.name) / "downloads"
        self.downloads.mkdir()
        tp.convert(FIXTURE.read_text(), self.folder, URL, "6722177", NOW, lambda url: (b"PNG", "image/png"))
        self.md = self.folder / "description.md"
        fake_render.views = []
        patches = [unittest.mock.patch.object(ev, "render", fake_render),
                   unittest.mock.patch.object(tp, "download_dirs", lambda: [self.downloads]),
                   unittest.mock.patch.object(tp, "chrome_prefs", lambda: [])]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def export_file(self, name="Board.excalidraw.svg", **kwargs) -> Path:
        path = self.downloads / name
        path.write_text(excalidraw_svg(**kwargs))
        return path

    def paste(self, *extra, folder=None):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            code = tp.main(["--dir", str(folder or self.folder), "--excalidraw", *extra])
        return code, out.getvalue() + err.getvalue()

    def test_files(self):
        source = self.export_file()
        code, out = self.paste()
        self.assertEqual(code, 0, out)
        names = sorted(f.name for f in self.folder.iterdir())
        for name in ("excalidraw-1.svg", "excalidraw-1.png", "excalidraw-1.txt", "excalidraw-1-img-1.png",
                     "excalidraw-1-zone-1.png"):
            self.assertIn(name, names)
        self.assertFalse(source.exists())  # moved out of the downloads
        self.assertEqual((self.folder / "excalidraw-1.svg").read_text(), excalidraw_svg())
        self.assertIn("reste à exporter : excalidraw-2", out)
        # zone view in SVG units: scene box (image + annotations) + PAD, shifted by the export padding, within the board
        overview, zone = fake_render.views
        self.assertEqual(overview, (0, 0, 1170.0, 220.0))
        self.assertEqual(zone, (0, 0, 1170.0, 220.0))

    def test_description(self):
        self.export_file()
        self.paste()
        md = self.md.read_text()
        self.assertNotIn("[excalidraw-1 : à exporter]", md)
        self.assertIn("Mapping : [excalidraw-1 : voir « Diagrammes »]", md)
        self.assertIn("- excalidraw-1 : https://app.excalidraw.com/s/abc/xyz (éléments : e1, e2)\n"
                      "  - textes, formes et flèches, par image : excalidraw-1.txt\n", md)
        self.assertIn("  - vue de chaque image (ou images accolées) avec ses annotations : excalidraw-1-zone-1.png\n", md)
        self.assertIn("  - export SVG (réouvrable dans Excalidraw) : excalidraw-1.svg\n", md)
        self.assertIn("- [excalidraw-2 : à exporter] https://excalidraw.com/#json=111,key\n", md)
        self.paste(str(self.folder / "excalidraw-1.svg"), "--n", "1")  # the stored export again: same layout
        self.assertEqual(self.md.read_text(), md)
        self.assertTrue((self.folder / "excalidraw-1.svg").exists())

    def test_text(self):
        self.export_file()
        self.paste()
        text = (self.folder / "excalidraw-1.txt").read_text()
        self.assertIn("## Image 1 : excalidraw-1-img-1.png (vue : excalidraw-1-zone-1.png)", text)
        self.assertIn("- [72%, 21%] « res.partner - vat / (beneficiary) » (bleu)", text)
        self.assertIn("- [20%, 50%] rectangle rouge « vat » de (5%, 40%) à (35%, 60%)", text)
        self.assertIn("- [115%, 50%] « fiscal_tag » (orange)", text)  # beside the image: told with it
        self.assertIn("- [269%, 55%] « Note libre 100% »", text)  # far, but linked by an arrow to the image
        self.assertIn("## Flèches\n- rectangle rouge « vat » -> « Note libre 100% »", text)
        self.assertNotIn("supprimé", text)

    def test_choice(self):
        self.export_file()
        self.assertEqual(self.paste()[0], 0)  # first left
        self.assertTrue((self.folder / "excalidraw-1.svg").exists())
        self.export_file()
        self.assertEqual(self.paste()[0], 0)  # next one left
        self.assertTrue((self.folder / "excalidraw-2.svg").exists())
        self.export_file()
        self.assertEqual(self.paste("--n", "9")[0], 1)

    def test_most_recent_export(self):
        old = self.export_file("old.svg")
        os.utime(old, (1, 1))
        (self.downloads / "other.svg").write_text("<svg></svg>")
        os.utime(self.downloads / "other.svg", (2 ** 31, 2 ** 31))  # newer, but not from Excalidraw
        new = self.export_file("new.svg")
        self.paste()
        self.assertFalse(new.exists())
        self.assertTrue(old.exists())

    def test_picked_on_excalidraw(self):
        elsewhere = Path(self.tmp.name) / "elsewhere"
        elsewhere.mkdir()
        picked = elsewhere / "[Dev] board.excalidraw.svg"
        picked.write_text(excalidraw_svg())
        prefs = [{"profile": {"content_settings": {"exceptions": {
            "file_system_access_chooser_data": {"https://app.excalidraw.com:443,*": {"setting": {"chosen-objects": [
                {"path": str(picked), "is-directory": False}]}}},
            "file_system_last_picked_directory": {"https://app.excalidraw.com:443,*": {"setting": {
                "default-id": {"path": str(elsewhere)}}}},
            "file_system_access_chooser_data_other": {}}}}}]
        self.assertEqual(tp.picked_by_excalidraw(prefs), ([picked], [elsewhere]))
        with unittest.mock.patch.object(tp, "chrome_prefs", lambda: prefs):
            self.assertEqual(self.paste()[0], 0)
        self.assertFalse(picked.exists())

    def test_without_scene(self):
        self.export_file(embed=False, background="#121212")
        code, out = self.paste()
        self.assertEqual(code, 0, out)
        self.assertIn("« Embed scene »", out)
        self.assertIn("thème sombre", out)
        self.assertFalse((self.folder / "excalidraw-1.txt").exists())
        self.assertIn("  - pas de scène intégrée", self.md.read_text())

    def test_standalone(self):
        self.export_file()
        folder = Path(self.tmp.name) / "board"
        self.assertEqual(self.paste(folder=folder)[0], 0)
        self.assertTrue((folder / "excalidraw-1.txt").exists())
        self.assertFalse((folder / "description.md").exists())

    def test_no_export(self):
        code, out = self.paste()
        self.assertEqual(code, 1)
        self.assertIn("Ctrl+Shift+E", out)
        (self.downloads / "x.svg").write_text("<svg></svg>")
        self.assertEqual(self.paste(str(self.downloads / "x.svg"))[0], 1)


@unittest.skipUnless(any(shutil.which(c) for c in ("google-chrome", "chromium")), "Chrome absent")
class Render(unittest.TestCase):
    def test_png(self):
        import excalidraw_view as ev
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "view.png"
            ev.render(excalidraw_svg(), (0, 0, 600, 220), out)
            self.assertEqual(out.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
            self.assertEqual(int.from_bytes(out.read_bytes()[16:24][:4], "big"), 1200)  # zoom 2, <= MAX_ZOOM


class Figures(unittest.TestCase):
    def test_touching_images_one_figure(self):
        import excalidraw_view as ev
        top = {"id": "a", "type": "image", "x": 0, "y": 0, "width": 100, "height": 50}
        below = {"id": "b", "type": "image", "x": 0, "y": 52, "width": 100, "height": 200}
        apart = {"id": "c", "type": "image", "x": 500, "y": 0, "width": 100, "height": 100}
        note = {"id": "n", "type": "text", "x": 110, "y": 200, "width": 50, "height": 20, "text": "note"}
        result = ev.zones([top, below, apart, note])
        self.assertEqual([[i["id"] for i in figure] for figure, _, _ in result], [["a", "b"], ["c"]])
        self.assertIn("n", [e["id"] for e in result[0][1]])  # annotation of the lower image, in the shared view


class Tiles(unittest.TestCase):
    def test_tall_view_cut(self):
        import excalidraw_view as ev
        self.assertEqual(len(ev.tiles((0, 0, 1000, 3000), 20)), 2)  # 20 * 0.5 = 10 px: just under
        self.assertEqual(ev.tiles((0, 0, 1000, 1500), 20), [(0, 0, 1000, 1500)])  # 20 px: readable
        parts = ev.tiles((0, 0, 1000, 4500), 16)  # 16 * 1/3 = 5 px -> tiles of 1500 / (11/16) ≈ 2182
        self.assertEqual(len(parts), 3)
        self.assertEqual(parts[0][:3], (0, 0, 1000))
        self.assertAlmostEqual(parts[-1][3], 4500)
        self.assertTrue(all(b[1] < a[3] for a, b in zip(parts, parts[1:])))  # overlap
        self.assertEqual(len(ev.tiles((0, 0, 4500, 1000), 16)), 3)  # wide: cut from left to right
        self.assertEqual(ev.tiles((0, 0, 3000, 3000), 4), [(0, 0, 3000, 3000)])  # square: tiles would not help


class Describe(unittest.TestCase):
    def test_same_screenshot_twice_and_free_arrow(self):
        import excalidraw_view as ev
        before = {"id": "a", "type": "image", "fileId": "f", "x": 0, "y": 0, "width": 100, "height": 100}
        after = {"id": "b", "type": "image", "fileId": "f", "x": 1000, "y": 0, "width": 100, "height": 100}
        note_a = {"id": "na", "type": "text", "x": 10, "y": 10, "width": 30, "height": 10, "text": "avant"}
        note_b = {"id": "nb", "type": "text", "x": 1010, "y": 10, "width": 30, "height": 10, "text": "après"}
        target = {"id": "t", "type": "text", "x": 1300, "y": 50, "width": 100, "height": 20, "text": "Not visible"}
        arrow = {"id": "r", "type": "arrow", "x": 1050, "y": 50, "points": [[0, 0], [240, 5]],
                 "startBinding": {"elementId": "b"}}
        text = ev.describe([before, after, note_a, note_b, target, arrow], {"f": "img-1.png"}, {})
        self.assertIn("## Image 1 : img-1.png\n- [25%, 15%] « avant »\n\n", text)
        self.assertIn("## Image 2 : img-1.png (même capture que l'image 1)\n- [25%, 15%] « après »", text)
        self.assertIn("- point (image 2 50%, 50%) -> « Not visible »", text)


class Shapes(unittest.TestCase):
    def test_mask_name(self):
        import excalidraw_view as ev
        mask = {"type": "rectangle", "strokeColor": "transparent", "backgroundColor": "#ffffff", "fillStyle": "solid"}
        self.assertEqual(ev.shape_name(mask), "rectangle plein blanc")


class TaskId(unittest.TestCase):
    def test_urls(self):
        self.assertEqual(tp.task_id_of_url(URL), "6722177")
        self.assertEqual(tp.task_id_of_url("https://www.odoo.com/odoo/my-tasks/345"), "345")
        self.assertEqual(tp.task_id_of_url("https://www.odoo.com/my/tasks/345?access_token=x"), "345")
        self.assertEqual(tp.task_id_of_url("https://www.odoo.com/web#id=9&model=project.task"), "9")
        self.assertIsNone(tp.task_id_of_url("https://www.odoo.com/odoo/project/16118"))
        self.assertIsNone(tp.task_id_of_url(None))

    def test_source_url_encodings(self):
        self.assertEqual(tp.decode_source_url(URL.encode()), URL)
        self.assertEqual(tp.decode_source_url((URL + "\ntitle").encode("utf-16-le")), URL)
        self.assertIsNone(tp.decode_source_url(b"not a url"))


class Main(unittest.TestCase):
    def test_default_folder(self):
        """No --dir: <TASK_PASTE_DIR or /tmp/task-paste-<uid>>/<id>/, created private."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "root"
            with unittest.mock.patch.dict(os.environ, {"TASK_PASTE_DIR": str(root)}):
                self.assertEqual(tp.work_root(), root)
                self.assertEqual(root.stat().st_mode & 0o777, 0o700)
        with unittest.mock.patch.dict(os.environ, {"TASK_PASTE_DIR": ""}):
            self.assertEqual(tp.work_root(), Path(f"/tmp/task-paste-{os.getuid()}"))

    def test_no_task_id(self):
        self.assertEqual(tp.main(["--html", str(FIXTURE)]), 1)

    def test_empty_html(self):
        with tempfile.NamedTemporaryFile("w", suffix=".html") as f:
            self.assertEqual(tp.main(["--html", f.name, "--task", "1"]), 1)


if __name__ == "__main__":
    unittest.main()
