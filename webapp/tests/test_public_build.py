"""Checks for files and metadata shipped by a standalone build."""

from contextlib import closing
import json
from pathlib import Path
import re
import tempfile
from urllib.parse import unquote
import unittest
from unittest.mock import patch

from lxml import etree as ET
from PIL import Image, ImageChops
import resvg_py

from tools import build_ic_markings, build_photo_labels, build_photo_traces, build_workbench, twgs_mcp_server
from webapp import app, db


class PublicBuildTest(unittest.TestCase):
    def test_compact_text_layer_preserves_visible_glyphs(self):
        assets = db.ASSETS_DIR / "schematic"
        original = ET.parse(str(assets / "TWGS_schematic.runtime.svg")).getroot()
        for layer in original.findall('./*[@data-layer]'):
            if layer.get("data-layer") != "text":
                original.remove(layer)
        compact = assets / "TWGS_schematic.runtime.text.svg"
        self.assertLess(len(ET.parse(str(compact)).xpath("//*")), len(original.xpath("//*")))
        self.assertEqual(
            resvg_py.svg_to_bytes(svg_path=str(compact), width=1600),
            resvg_py.svg_to_bytes(svg_string=ET.tostring(original, encoding="unicode"), width=1600),
        )

    def test_catalog_rejects_unexpected_exports(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            for table in build_workbench.CATALOG_TABLES:
                (directory / f"{table}.csv").touch()
            files = build_workbench.catalog_files(directory)
            self.assertEqual({f.stem for f in files}, build_workbench.CATALOG_TABLES)
            (directory / "human_action_log.csv").touch()
            with self.assertRaisesRegex(ValueError, "human_action_log"):
                build_workbench.catalog_files(directory)

    def test_catalog_rejects_symlinks(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            for table in build_workbench.CATALOG_TABLES - {"components"}:
                (directory / f"{table}.csv").touch()
            try:
                (directory / "components.csv").symlink_to(db.DEFAULT_DB)
            except OSError as error:
                self.skipTest(f"Creating symlinks is unavailable: {error}")
            with self.assertRaisesRegex(ValueError, "regular files"):
                build_workbench.catalog_files(directory)

    def test_reference_model_excludes_repair_sessions(self):
        with closing(db.connect_db(db.DEFAULT_DB)) as conn:
            build_workbench.check_reference_data(conn)
            self.assertEqual([r[0] for r in conn.execute("SELECT board_key FROM board_instances")], ["twgs"])

    def test_catalog_rejects_individual_diagnostic_data(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "model.sqlite"
            build_workbench.load_catalog(path)
            with closing(db.connect_db(path)) as conn:
                for table, assignment in (
                    ("board_understanding_details", "current_diagnostic_summary = 'case'"),
                    ("board_understanding_details", "known_good_baseline = 'baseline'"),
                    ("understanding_evidence", "evidence_kind = 'measurement'"),
                    ("understanding_evidence", "entity_kind = 'diagnostic_note'"),
                    ("understanding_items", "source_kind = 'measurement_derived'"),
                    ("source_artifacts", "artifact_type = 'measurement_protocol'"),
                ):
                    with self.subTest(field=assignment):
                        conn.execute(f"UPDATE {table} SET {assignment}")
                        with self.assertRaisesRegex(ValueError, table):
                            build_workbench.check_reference_data(conn)
                        conn.rollback()

    def test_build_paths_are_local_to_the_project(self):
        index = db.ASSETS_DIR / "schematic" / "TWGS_schematic.search.json"
        self.assertEqual(json.loads(index.read_bytes())["source"], "TWGS_schematic.layered.svg")
        with tempfile.TemporaryDirectory() as root:
            custom = Path(root) / "copy.sqlite"
            self.assertEqual(db.display_path(custom), "copy.sqlite")
            self.assertEqual(app.display_path(custom), "copy.sqlite")
        for path in (db.DEFAULT_DB, *db.ASSETS_DIR.rglob("*")):
            if path.is_file():
                with self.subTest(path=path.name):
                    self.assertFalse(str(app.PROJECT_ROOT).encode() in path.read_bytes())

    def test_only_board_photos_have_local_downloads(self):
        for row in app.source_artifact_rows(db.DEFAULT_DB):
            with self.subTest(source=row["title"]):
                if row["artifact_type"] == "photo":
                    url = row["local_download_url"]
                    self.assertTrue(url.startswith("/assets/photos/"))
                    self.assertIsNotNone(app.safe_asset_path(unquote(url.removeprefix("/assets/"))))
                else:
                    self.assertIsNone(row["local_path"])
                    self.assertIsNone(row["local_download_url"])
                    self.assertTrue(row["source_url"].startswith("https://"))
                    if row["artifact_type"] == "schematic_pdf":
                        self.assertIn(row["source_url"], app.INDEX_HTML)

    def test_local_evidence_references_resolve(self):
        rows = db.query_rows(db.DEFAULT_DB, "SELECT source_ref FROM understanding_evidence")
        for row in rows:
            for ref in row["source_ref"].split("; "):
                file = ref.partition("#")[0]
                if file.startswith("webapp/"):
                    self.assertTrue((app.PROJECT_ROOT / file).is_file(), file)

    def test_reference_indexes_contain_checksums_without_mirrors(self):
        root = db.ASSETS_DIR / "reference"
        entry = re.compile(r"^\| `([^`]+)` [^\n]*?SHA-256 `([0-9a-f]{64})`", re.MULTILINE)
        indexed = set()
        for index in root.rglob("Index.md"):
            for name, _ in entry.findall(index.read_text(encoding="utf-8")):
                indexed.add((index.parent / name).relative_to(db.ASSETS_DIR).as_posix())
        self.assertEqual(indexed, set(app.REFERENCE_SOURCES))
        self.assertEqual(len(indexed), 20)
        self.assertFalse(any(p.is_file() and p.name != "Index.md" for p in root.rglob("*")))
        self.assertFalse(any((db.DATA_DIR / "Datasheets").rglob("*.pdf")))
        self.assertFalse((db.ASSETS_DIR / "schematic/source.pdf").exists())

    def test_widget_photos_match_marker_geometry(self):
        for meta in twgs_mcp_server._PHOTO_META.values():
            with self.subTest(photo=meta["filename"]):
                with Image.open(db.ASSETS_DIR / "widget" / meta["filename"]) as image:
                    self.assertEqual(image.size, (meta["width"], meta["height"]))

    def test_restored_photos_are_stored_in_landscape(self):
        # Not every browser and image viewer applies an orientation tag in a PNG.
        for path in (db.ASSETS_DIR / "photos").glob("*.png"):
            with self.subTest(photo=path.name), Image.open(path) as image:
                self.assertGreater(image.width, image.height)

    def test_interrupted_photo_build_leaves_live_images_intact(self):
        def partial_save(image, output):
            output.write_bytes(b"partial PNG")
            raise OSError("interrupted")

        with tempfile.TemporaryDirectory() as root:
            photos = Path(root) / "photos"
            photos.mkdir()
            cache = db.ASSETS_DIR / "photos" / "cache_board.jpg"
            (photos / cache.name).write_bytes(cache.read_bytes())
            for name in ("front.png", "front_exposed.png", "back.png"):
                (photos / name).write_bytes(b"last complete image")
            before = {path.name: path.read_bytes() for path in photos.iterdir()}
            with patch.object(db, "ASSETS_DIR", Path(root)), patch.object(Image.Image, "save", partial_save):
                with self.assertRaisesRegex(OSError, "interrupted"):
                    build_workbench.build_board_photos(db.DEFAULT_DB)
            self.assertEqual({path.name: path.read_bytes() for path in photos.iterdir()}, before)

    def test_silkscreen_matches_the_photographed_components(self):
        # Sample the original misprints independently of the rendering boxes.
        front = {
            "U1": (125, 262), "U2": (204, 272), "U3": (301, 173),
            "U4": (396, 173), "U5": (478, 173), "U8": (397, 280),
            "U9": (168, 398), "U19": (671, 414), "U28": (1659, 105),
            "U33": (1990, 256), "U40": (1590, 518),
            "C35": (66, 255), "CR1": (600, 162),
            "R24": (435, 624), "R26": (594, 532), "R27": (633, 539),
            "R29": (755, 541), "R30": (736, 562),
        }
        with closing(db.connect_db()) as conn:
            ids = dict(conn.execute("SELECT refdes, component_id FROM components"))
        for view, boxes in build_photo_labels.LABEL_BOXES.items():
            samples = front if view != "back" else {"U48": (1790, 275), "R35": (1683, 495)}
            for label, (x, y) in samples.items():
                with self.subTest(view=view, label=label):
                    left, top, right, bottom = boxes[ids[label]]
                    self.assertTrue(left <= x < right and top <= y < bottom)

    def test_built_photos_only_change_lettering_and_trace_ink(self):
        photos = db.ASSETS_DIR / "photos"
        with closing(db.connect_db()) as conn:
            labels = dict(conn.execute("SELECT component_id, refdes FROM components"))
        for original in build_workbench.BOARD_PHOTOS.glob("*.png"):
            view = original.stem
            with Image.open(original) as source, Image.open(photos / original.name) as built:
                self.assertEqual(source.size, built.size)
                background = source.copy()
                build_photo_labels.clear_silkscreen(background, view)
                build_photo_traces.paint_traces(background, view)
                diff = ImageChops.difference(background, built)
                for cid, box in build_photo_labels.LABEL_BOXES[view].items():
                    with self.subTest(view=view, label=labels[cid]):
                        actual = built.crop(box)
                        patch = build_photo_labels.label_patch(
                            labels[cid], *actual.size, back=view == "back"
                        )
                        self.assertEqual(patch.getchannel("A").getextrema(), (0, 255))
                        expected = background.crop(box)
                        expected.paste(patch, (0, 0), patch)
                        self.assertEqual(actual, expected)
                        self.assertIsNotNone(diff.crop(box).getbbox())
                        diff.paste(0, box)
                for box in (*build_photo_labels.RESISTOR_BOXES[view].values(),
                            *build_ic_markings.IC_BOXES[view].values()):
                    self.assertIsNotNone(diff.crop(box).getbbox())
                    diff.paste(0, box)
                self.assertIsNone(diff.getbbox(), view)
        with Image.open(photos / "cache_board.png") as source, \
                Image.open(photos / "cache_board_labeled.png") as built:
            diff = ImageChops.difference(source, built)
            for box in build_ic_markings.IC_BOXES["cache_board"].values():
                self.assertIsNotNone(diff.crop(box).getbbox())
                diff.paste(0, box)
            self.assertIsNone(diff.getbbox())
            self.assertIn("/assets/photos/cache_board_labeled.png", app.INDEX_HTML)

    def test_gold_runs_remain_visible_inside_label_bounds(self):
        # Sample visible traces beside U1/U2/U6 and U57/U58, dim runs above
        # the ICs, and unaffected connector contacts, capacitors and solder.
        front = [(116, 269), (215, 274), (172, 279), (408, 284)]
        for view in ("front", "front_exposed", "back"):
            runs, hardware = front, [(612, 111), (1542, 635), (1630, 144), (701, 115)]
            if view == "back":
                runs = [(1502, 419), (1381, 405), (503, 344), (698, 390)]
                hardware = [(130, 642), (1479, 235), (1529, 259), (1508, 279)]
            with Image.open(build_workbench.BOARD_PHOTOS / f"{view}.png") as source, \
                    Image.open(db.ASSETS_DIR / "photos" / f"{view}.png") as built:
                for point in runs:
                    self.assertEqual(built.getpixel(point), (255, 210, 26), (view, point))
                for point in hardware:
                    self.assertEqual(built.getpixel(point), source.getpixel(point), (view, point))

    def test_rear_traces_between_u58_and_u57(self):
        with Image.open(db.ASSETS_DIR / "photos" / "back.png") as built:
            # Every column through the bends must still show 16 separate
            # traces. Eight continue between the leads on each side.
            gold = (255, 210, 26)
            for x in range(1461, 1479):
                column = [built.getpixel((x, y)) for y in range(442, 529)]
                starts = sum(a[0] < 128 <= b[0] for a, b in zip(column, column[1:]))
                self.assertEqual(starts, 16, x)
                self.assertGreaterEqual(column.count(gold), 16, x)
            for x, rows in ((1454, [445, 455, 465, 475, 485, 495, 506, 516]),
                            (1487, [455, 465, 475, 485, 495, 505, 516, 526])):
                self.assertEqual([y for y in range(442, 529) if built.getpixel((x, y)) == gold], rows)
            with Image.open(build_workbench.BOARD_PHOTOS / "back.png") as source:
                for y in range(440, 531, 10):
                    for x in (1455, 1483):
                        self.assertEqual(built.getpixel((x, y)), source.getpixel((x, y)))

    def test_rear_traces_around_u61_and_u62(self):
        with Image.open(db.ASSETS_DIR / "photos" / "back.png") as built, \
                Image.open(build_workbench.BOARD_PHOTOS / "back.png") as source:
            for box in (
                (105, 128, 147, 129), (218, 128, 219, 220),  # U61 to U63
                (250, 169, 295, 170), (295, 259, 316, 260),  # above and below U62
                (330, 107, 331, 131), (320, 233, 345, 234),
                (320, 238, 345, 239), (320, 243, 345, 244),
            ):
                line = built.crop(box)
                self.assertEqual(line.getcolors(), [(line.width * line.height, (255, 210, 26))], box)
            for x in (154, 209, 239, 291):
                for y in range(94, 250):
                    pixel = source.getpixel((x, y))
                    if pixel[2] >= 66:
                        self.assertEqual(built.getpixel((x, y)), pixel, (x, y))

    def test_parallel_runs_at_top_of_both_component_views(self):
        # Inspect the spaces between tracks as well as their centers, avoiding
        # any overprinted legends. The old PNG drops and merges tracks here.
        for view in ("front", "front_exposed"):
            with Image.open(db.ASSETS_DIR / "photos" / f"{view}.png") as built:
                for left, right, rows in (
                    (436, 480, range(118, 134, 5)),  # above C7
                    (690, 765, range(153, 179, 5)),  # below J1
                    (1196, 1236, range(87, 118, 5)),  # between R4 and C15
                    (1104, 1774, range(87, 93, 5)),  # over R4 through U28
                ):
                    for y in rows:
                        with self.subTest(view=view, y=y):
                            line = built.crop((left, y, right, y + 1))
                            self.assertEqual(line.getcolors(), [(right - left, (255, 210, 26))])
                            if y != rows[-1]:
                                gap = built.crop((left, y + 2, right, y + 3))
                                self.assertLess(gap.getchannel("R").getextrema()[1], 100)

    def test_component_side_traces_continue_through_shadows(self):
        for view in ("front", "front_exposed"):
            with Image.open(db.ASSETS_DIR / "photos" / f"{view}.png") as built:
                # Count distinct runs through every column of each bend. This
                # catches both dropped traces and copper bridging two lanes.
                banks = [
                    (209, 222, 297, 381, 16),  # U6/U7
                    (209, 222, 414, 500, 16),  # U9/U10
                    (209, 222, 534, 620, 16),  # U12/U13
                    (316, 321, 298, 379, 8),   # C5
                    (316, 321, 416, 499, 16),  # C6, left
                    (346, 351, 418, 499, 16),  # C6, right
                    (317, 326, 538, 619, 16),  # U13/U14
                    (715, 729, 436, 525, 17),  # U19/U20
                ]
                if view == "front_exposed":
                    banks.append((841, 853, 186, 284, 15))  # U16/U17
                for left, right, top, bottom, count in banks:
                    for x in range(left, right):
                        column = [built.getpixel((x, y)) for y in range(top, bottom)]
                        trace = [r > 160 and g > 110 and b < 88 for r, g, b in column]
                        starts = sum(b and not a for a, b in zip([False, *trace], trace))
                        self.assertEqual(starts, count, (view, x, top))

                runs = [
                    (153, 518, 158, 519),  # via to the left of U12
                    (461, 306, 476, 307), (456, 311, 468, 312), (447, 316, 467, 317),  # C8
                    (1353, 154, 1363, 155), (1877, 175, 1890, 176),  # U24 and U31
                ]
                if view == "front_exposed":
                    runs.extend([(1244, 307, 1285, 308), (1236, 281, 1339, 282)])  # J3
                for box in runs:
                    line = built.crop(box)
                    self.assertEqual(line.getcolors(), [(line.width, (255, 210, 26))], (view, box))
                for x in range(490, 511, 5):
                    line = built.crop((x, 350, x + 1, 367))
                    self.assertEqual(line.getcolors(), [(line.height, (255, 210, 26))], (view, x))

    def test_fitted_ic_variants_and_gal_programs(self):
        rows = db.query_rows(db.DEFAULT_DB, "SELECT * FROM components")
        by_ref = {row["refdes"]: row for row in rows}
        markings = build_ic_markings.package_text
        for ref, part in {
            "U1": "74F04D", "U8": "74HCTLS573S", "U15": "W65C816PL-",
            "U18": "74F373D", "U28": "TWGS1A.I", "U29": "TWGS2B.I",
            "U31": "AC157", "U38": "GAL20V8-25LP", "U39": "GAL16V8-25LP",
            "U44": "GAL16V8A-15LP", "U61": "74F30D", "U64": "XC2064-50",
        }.items():
            view = "back" if ref == "U61" else "front_exposed"
            self.assertEqual(markings(by_ref[ref], view), part, ref)
        for ref, part in (("DATA", "7164"), ("TAG1", "7164"), ("TAG2", "7165")):
            self.assertEqual(markings(by_ref[ref], "front"), part)
            self.assertEqual(markings(by_ref[ref], "cache_board"), "MCM6264WP45")
        self.assertEqual(markings(by_ref["ROM"], "cache_board"), "AT27C256R")
        all_ids = set().union(*build_ic_markings.IC_BOXES.values())
        self.assertEqual({row["refdes"] for row in rows if row["component_id"] in all_ids},
                         {f"U{n}" for n in range(1, 65) if n != 34} | {"DATA", "TAG1", "TAG2", "ROM"})

    def test_gal_paper_labels_and_ae_engravings(self):
        rows = db.query_rows(db.DEFAULT_DB, "SELECT * FROM components WHERE family_or_type LIKE 'GAL%'")
        # Board positions run down each column. The pictured revisions of
        # GAL3, GAL4 and GAL8 differ from those in the downloadable set.
        programs = {
            "U28": "TWGS1A.I", "U29": "TWGS2B.I",
            "U38": "TWGS3B-I", "U41": "TWGS4A-I", "U43": "TWGS5A-I",
            "U39": "TWGS6A-I", "U42": "TWGS7A-I", "U44": "TWGS8A-I",
        }
        self.assertEqual({row["refdes"]: build_ic_markings.gal_program(row) for row in rows}, programs)
        for view in ("front", "front_exposed"):
            with Image.open(db.ASSETS_DIR / "photos" / f"{view}.png") as built:
                for row in rows:
                    with self.subTest(view=view, ref=row["refdes"]):
                        box = build_ic_markings.IC_BOXES[view][row["component_id"]]
                        face = built.crop(box).convert("L")
                        if row["refdes"] in ("U28", "U29"):
                            self.assertGreater(face.getpixel((10, 10)), 240)
                            continue
                        # The pale AE code sits on plastic below a dark gap
                        # and to the right of the Lattice package printing.
                        right = face.width
                        self.assertLess(face.crop((right - 55, 5, right - 5, 20)).getextrema()[1], 125)
                        self.assertGreater(face.crop((right - 55, 25, right - 5, 39)).getextrema()[1], 200)
                        self.assertGreater(face.crop((32, 16, 105, 27)).getextrema()[1], 200)

    def test_smd_resistor_codes_and_mounting_directions(self):
        # Read from the photographs, including parts mounted upside down.
        inverted = {20, 24, 26, 27, 28, 29, 30, 31, 32, 34, 35, 38}
        with closing(db.connect_db()) as conn:
            ids = dict(conn.execute("SELECT refdes, component_id FROM components"))
        for view, boxes in build_photo_labels.RESISTOR_BOXES.items():
            numbers = range(31, 41) if view == "back" else range(17, 31)
            self.assertEqual(set(boxes), {ids[f"R{n}"] for n in numbers})
            with Image.open(db.ASSETS_DIR / "photos" / f"{view}.png") as built:
                for number in numbers:
                    with self.subTest(view=view, resistor=number):
                        actual = built.crop(boxes[ids[f"R{number}"]])
                        if number in inverted:
                            actual = actual.transpose(Image.Transpose.ROTATE_180)
                        code = "470" if 31 <= number <= 38 else "750"
                        self.assertEqual(actual, build_photo_labels.resistor_patch(code, *actual.size))

    def test_published_images_only_carry_display_metadata(self):
        for root in (app.PROJECT_ROOT / "docs", db.ASSETS_DIR):
            for path in root.rglob("*"):
                if path.suffix.lower() not in {".jpg", ".jpeg", ".png"}:
                    continue
                with self.subTest(image=path.name), Image.open(path) as image:
                    if image.format == "JPEG":
                        for marker, data in image.applist:
                            self.assertEqual(marker, "APP0")
                            self.assertTrue(data.startswith(b"JFIF\0"))
                            self.assertEqual(len(data), 14)  # No embedded thumbnail.
                        self.assertTrue(path.read_bytes().endswith(b"\xff\xd9"))
                    else:
                        # Pillow skips unknown PNG chunks, including provenance records.
                        data = path.read_bytes()
                        offset = 8
                        while offset < len(data):
                            size = int.from_bytes(data[offset:offset + 4], "big")
                            kind = data[offset + 4:offset + 8]
                            self.assertIn(kind, {
                                b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"pHYs",
                                b"sRGB", b"gAMA", b"cHRM",
                            })
                            offset += 12 + size
                            if kind == b"IEND":
                                break
                        self.assertEqual(offset, len(data))
