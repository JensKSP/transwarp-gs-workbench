# Editing the board model

Run `make build` from the repository root to regenerate the app without starting
the server. Use `make run` to inspect the result. HTML and Python edits need a
server restart. Changes to the schematic, board model, images or packages need a
rebuild. If you have prepared the files for [old browsers](#old-browsers), `make build`
also updates those after a change to the page.

## Schematic

Edit [TWGS_schematic.ssot.svg](../third-party/reactivemicro/schematic/TWGS_schematic.ssot.svg).
The original [Release 1 PDF](https://downloads.reactivemicro.com/Apple%20II%20Items/Hardware/TransWarp_GS/2016-01-17%20-%20ReActiveMicro%20-%20Transwarp%20GS%20-%20Geoff%20Body%20-%20Schematic%20Release%201.pdf) is a reference.
The SVG includes corrections to the drawing. Only the optional position
extraction tool needs the original PDF. Pass its path with
`tools/dry_run_extract_schematic_positions.py --pdf /path/to/schematic.pdf`.

- Preserve the viewBox, object coordinates and stroke colors. The extractor uses
  green and blue for connectivity, red for symbols and gray or black for the
  frame and lettering.
- Visible labels are glyph paths. When changing a label, also edit its text node
  in `twgs-extracted-text-layer` so search and connectivity agree with the
  drawing.
- Keep connector pairs, explicit jumper connections, pin labels and bounding-box
  overrides in [extraction_config.json](../tools/extraction_config.json).
- Check `.tmp/schematic-verify-promote/review.md` for findings and
  `.tmp/schematic-net-dry-run/net_candidates.json` for the extracted connections.
  The build stops on errors or unresolved review items.

### Profiling the schematic

After updating an existing checkout, run `make build` to generate the four SVG
images for the frame, wires, symbols and text. The viewer can still open older
single-file builds, which put the entire drawing in the page.

Run `make browser` once to install the browser test dependency and check the UI.
Then run the following command from the project root with Chromium installed.

```sh
TWGS_SCHEMATIC_PROFILE=4 .venv/bin/python tools/run_browser_e2e.py
```

The number is Chromium's CPU slowdown factor. Use `1` for normal speed. The
runner warms the server cache and opens a temporary browser profile. It times
startup, opening Schematic, selecting DS1, four filter edits, 16 pointer moves,
12 wheel events, 12 pan updates and switching to all nets.

The JSON reports milliseconds per sequence. Compare `main_thread` for time spent
doing browser work and `elapsed` for total time including network and frame waits.
The browser also reports script, layout and style time, and the longest task
lasting at least 50 ms (zero if there was none). Use the same browser and
slowdown factor across several runs. Throttling approximates a slower CPU and
leaves the machine's graphics and memory capabilities unchanged.

## Catalog

The [catalog](../webapp/data/catalog/) contains one UTF-8 CSV per populated
source table. Headers follow
[the schema](../webapp/data/schema/001_workbench.sql) in column order. Use `\N`
for SQL NULL. Empty strings are meaningful. Preserve row IDs when changing
values because coordinates, pins and annotations reference them. Keep part
numbers and pin names as text when using a spreadsheet.

The build accepts only the tables listed in `CATALOG_TABLES` in
[`build_workbench.py`](../tools/build_workbench.py). When adding a shared table,
update the schema, source list, CSV header and tests together. Keep the catalog
limited to reusable board information. The builder rejects session records and
measurement evidence, but it cannot recognize personal information in free text.

Shop links are ReActiveMicro rows in `component_supplier_parts.csv`. The part
number is the link text and the notes say how the part fits. Set `is_preferred`
to 1 only for a like-for-like replacement.
Review notes, URLs and photo metadata before committing. Run `make check` to test
the generated database and HTTP API.

`net_ids.csv` preserves IDs for links and annotations. Named nets match by
label. Unnamed nets match by the space-separated set of component pin IDs. A
named net can also list physically routed pins marked NC in a component
datasheet. For example, `~CLR_CACHE` includes pin 1 on DATA, TAG1 and TAG2. The
schematic extractor computes the final connections. Review the affected IDs and
annotations when changing a net's identity.

## Photos and footprints

Each of the five board views pairs an original JPEG with an AI-generated PNG. Edit the
main-board photos in [third-party](../third-party/reactivemicro/photos/) and the
cache-board photos in [webapp/assets](../webapp/assets/photos/). Calibrate markers
on the **Original photograph**. The build copies the JPEGs unchanged and uses them
for widget previews.

The build draws the main board's reference designators into the restored PNGs in
`webapp/assets/photos/`. It reads `components.refdes` from SQLite. For the SMD
resistors it also uses `components.value_text` to print `750` for 75 Ω or `470`
for 47 Ω. Some resistors face the other way, as in the original photographs.

The [label and resistor boxes](../tools/build_photo_labels.py) are keyed by
`component_id` and locate the lettering in each source PNG. Only the old ink
is cleared. The replacement letters have transparent backgrounds so visible
traces can pass between them. To move a label,
measure its left, top, right and bottom edges in pixels from the top left.
Right and bottom are exclusive. Tall boxes rotate the text 90° counterclockwise.
Run `make build` and inspect both front views after changing a shared box.

The [IC markings](../tools/build_ic_markings.py) use the catalog part numbers,
package abbreviations and manufacturer marks sampled from the original JPEGs.
The images follow the fitted parts where the photographs differ from the
catalog, including U18 (`74F373D`), U31 (`AC157`) and U61 (`74F30D`).

U28 and U29 retain paper labels using the Workbench GAL references
`TWGS1A.I` and `TWGS2B.I`. The main scans lack legible AE engravings.
For the other six GALs the build uses the lower-right markings in
[ReActiveMicro’s board close-up](https://wiki.reactivemicro.com/images/0/01/TWGS-Board-1.jpg).
It also uses the close-up for U44’s Lattice part and lot code, which are
missing in both main scans. GAL3, GAL4 and GAL8 have different revisions in
the photo and the Set 2 downloads. Changing the restoration leaves the
download references intact.

The installed board has IDT RAM and a handwritten ROM label. The separate
cache board has Motorola RAM and a faint Atmel mark. The build selects
`AT27C256R` from the catalog for that ROM. The separate board's source
`cache_board.png` stays intact and the viewer loads `cache_board_labeled.png`.

The [trace mask](../tools/build_photo_traces.py) colors visible routing on the
main board gold to match the cache board. The two component views share
[trace paths and via centers](../tools/front_traces.py) measured from
the exposed board photograph. The renderer draws these at 4× scale, adjusts
the alignment near the oscillator and clips them around the hardware before
adding labels. For shadowed stretches, `detail_areas` gives the replacement
bounds, bends and vias. Inspect both ends of each run at the edge of those
bounds. Check the lead spacing on each side of a capacitor and keep its body
and silver leads clear. The installed cache hides the paths to J3.

On the rear, the 16 staggered traces between U58 and U57
follow the half-pin spacing visible in `back.jpg`. The two rows of leads
determine where the traces enter and leave the gap. The
[paths around U61 and U62](../tools/back_traces.py) include the vertical
run beside U61 and the bend to the via below U62.
The paths approximate visible copper. Check the original
photograph and schematic before tracing a net, especially under components.
When changing a crop, update the hardware exclusions and the IC boxes as well
as the silkscreen. A rebuild publishes each image only after encoding finishes.

Keep only display metadata in published images and screenshots.
Remove camera, lens, location and author tags, embedded
thumbnails, comments and provenance records. The public build tests check
JPEG segments and PNG chunks for unexpected data. If you change the crop, rotation or perspective, update `board_photos.csv`
and the affected marker rows together.

If a marker lines up on the original but shifts in the **AI-generated picture**, check
the per-view centers and framing in [restored-photos.js](../webapp/assets/js/restored-photos.js).
Store the PNGs in landscape without an orientation tag. Some viewers ignore it.
After an alignment change, run `node --test webapp/tests/restored-photos.test.mjs`
and [compare the two views](manual.md#find-the-pad-on-the-board).

Coordinates run from 0 to 1 from the top left. Use `components.csv` and
`component_pins.csv` to look up IDs. The [marker code](../webapp/assets/js/photo-markers.js)
uses body rectangles, pin 1 arrows and individual pin centers from separate
`component_photo_*.csv` files.

Start the local Python server with `make run` and choose a calibration page.
The read-only Docker Compose setup disables these pages. The links open the
first photo. For the exposed board in the walkthrough, use `photo_id=2`.

- [Component boxes](http://127.0.0.1:8080/photo-clicker?photo_id=1)
- [Reference pins](http://127.0.0.1:8080/pin-clicker?photo_id=1)
- [PLCC anchors](http://127.0.0.1:8080/plcc-clicker?photo_id=1)

The pages save scratch clicks in `.tmp/`. The `tools/derive_*photo_pin*.py`
helpers turn the corresponding pin clicks into candidate coordinates. Review
the output and transfer the intended values into the catalog before rebuilding.

Edit the [KiCad modules](../third-party/kicad-footprints/) to adjust footprint geometry. When
adding a package, update the candidate paths in `webapp/app.py` and the source
list in `tools/fetch_kicad_footprints.py`. The fetch helper is optional. Its
`--force` option overwrites local edits, so use a separate `--dest` to compare
upstream versions.

## Links between the views

The tabs show the selected component, pin or net in each view, so the views need no buttons
of their own for that. In [index.html](../webapp/index.html), `selection` holds the item,
`openTab()` takes it to another view, and `wayToItem()` finds it there. Call
`syncSelection()` after a view changes what it shows as selected.

Where a page or table needs a link to something else in another view, create it with
`viewLink()`, which adds the icon of the tab. Buttons that stay in the view have no such icon.

## Old browsers

The Workbench must work in Chrome 49 and Firefox 52, the last versions for Windows XP.
Every change to the web interface has to keep that.

Write [index.html](../webapp/index.html) for current browsers. `make old-browsers` makes a
second script and stylesheet from it for browsers down to Chrome 49 and Firefox 52, and
only those browsers load them. The [converter](../webapp/build_old_browsers.mjs) rewrites
newer JavaScript syntax and replaces CSS grids, gaps and functions such as `min()`.
[old-browsers.js](../webapp/assets/js/old-browsers.js) supplies missing browser functions.

- If you use a browser function that Chrome 49 or Firefox 52 lacks, add it to
  `old-browsers.js`. Write that file and the short scripts in `index.html` that choose
  the version in ES5, because nothing converts them.
- Set `display` in the same CSS rule as `gap` or `grid-template-columns`, or in an
  earlier rule for the same selector. The conversion stops if it is missing.
- Firefox 52 ignores `calc()` in the stroke width of an SVG, so calculate it in the script.
- The conversion also stops at syntax that it cannot replace, such as lookbehind in a
  regular expression.

To try the result, run the browser scenarios in a simulation of each old browser.

```sh
make browser TWGS_OLD_BROWSER=chrome49
make browser TWGS_OLD_BROWSER=firefox52
```

The [simulation](../webapp/tests/old_browser.py) removes what the old browser does not
know from a current one. It cannot show errors in the old browser engines, so check
larger changes to the layout or the viewers in the real browsers too.

## Large screens

From 2300 × 1100 pixels, `--enlarge` in [index.html](../webapp/index.html) magnifies the
bars, sidebars and text pages, but not the photo, schematic and graph areas, which use the
larger space anyway. In those styles, divide `100vh` by `--enlarge` for a magnified
element. Firefox 52 does not know the `zoom` property and keeps the normal size.

## Generated files

The build writes `webapp/data/TWGS_Workbench.sqlite`, generated files under
`webapp/assets/{schematic,footprints,widget}/`, the served notices and temporary
reports. `make old-browsers` writes `webapp/assets/old-browsers/`. Git ignores
those outputs. To refresh the README screenshot, run
`TWGS_PREVIEW=docs/workbench.jpg make browser`.

## Credits and dependency updates

Keep the original documentation PDFs unchanged. Edit the separate SVG for
schematic corrections. The web server reads the ReActiveMicro URLs from each
`webapp/assets/reference/**/Index.md` table. Keep the filenames, original
URLs and SHA-256 checksums together. The catalog supplies datasheet URLs.

After a lockfile change, run `npm --prefix webapp ci --ignore-scripts` followed
by `.venv/bin/python tools/build_notices.py --update-npm`. Review the changes
to [the inventory](../third-party/licenses/npm.txt) and run `make check`. To refresh the
served notices alone, run `.venv/bin/python tools/build_notices.py`.

When updating Python dependencies, check the installed license files against
[the notices](../THIRD_PARTY_NOTICES.md) and [native library credits](../third-party/licenses/native.txt).
For resvg-py, use the new source release's Cargo.lock and verify each crate
against its checksum before recording its Cargo.toml license in the versioned
inventory. The container build also includes the base image's package notices.

Keep the reference indexes in Git. Link directly to the original documents,
ROMs and GAL files. The app and container do not serve local copies.
