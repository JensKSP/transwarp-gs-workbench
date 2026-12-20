# Third-party material

Files in this folder come from other people and projects, or are based on their
work. Each keeps its own terms. The [MIT license](../LICENSE) does not cover them.

| Folder | Contents | Terms |
| --- | --- | --- |
| [reactivemicro](reactivemicro/) | Board photos and schematic | [ReActiveMicro wiki terms, noncommercial](reactivemicro/LICENSE.md) |
| [kicad-footprints](kicad-footprints/) | Package geometry | [CC-BY-SA 4.0 with the KiCad exception](kicad-footprints/LICENSE.md) |
| [licenses](licenses/) | Notices for the software the Workbench uses | See each file |

The build copies the original JPEGs, renders the schematic and footprints
and prepares the restored PNGs in `webapp/assets/`. The PNGs include gold
traces, component labels and resistor codes from the catalog, and IC markings
based on the catalog and the original photographs.
The same terms apply to those copies and to the screenshots in `docs/` that show them.

The repository links to the original manuals, ROMs, GAL files and datasheets
instead of including them. The [third-party notices](../THIRD_PARTY_NOTICES.md)
cover these and the software the Workbench uses.

## Sources

The checksums identify the original downloads, not the edited files here.

### ReActiveMicro photos

| File | Original | Changes |
| --- | --- | --- |
| `front.jpg` | [TWGS - Front - v1.0 - 600DPI - 1.png](https://downloads.reactivemicro.com/Apple%20II%20Items/Hardware/TransWarp_GS/Pics/TWGS%20-%20Front%20-%20v1.0%20-%20600DPI%20-%201.png)<br>SHA-256 `eb9415a85b00cf52086beb8b3f55bc082b99e679d32d151b7d64a52c00dc09be` | Straightened by about 0.5° and saved as JPEG |
| `back.jpg` | [TWGS - Back - v1.0 - 600DPI.png](https://downloads.reactivemicro.com/Apple%20II%20Items/Hardware/TransWarp_GS/Pics/TWGS%20-%20Back%20-%20v1.0%20-%20600DPI.png)<br>SHA-256 `e02029ef1e850bfc5f5523de06a820b8b4ce9777e7add0cb3fe106729ed3d6a7` | Straightened by about 0.4° and saved as JPEG |
| `front_exposed.jpg` | [AE_Transwarp_GS_No_Cache.jpg](https://wiki.reactivemicro.com/images/1/19/AE_Transwarp_GS_No_Cache.jpg)<br>SHA-256 `193bff75e4ef961deb54e0fcc2edbdb53be41bcde6035b598ccceb6643fa43d2` | Metadata removed, same pixels |
| `front.png`, `back.png`, `front_exposed.png` | The JPEG with the same name | AI-generated picture. Labels, part markings, color bands and traces can be wrong or invented |

The cache-board photos in [webapp/assets/photos](../webapp/assets/photos/) are by
Jens Koehler, who runs this project. Their PNG versions are AI-generated in the same way.
All AI-generated pictures were made with Codex and Claude in December 2026.

### TransWarp GS schematic

| File | Original | Changes |
| --- | --- | --- |
| `TWGS_schematic.ssot.svg` | Geoff Body, [TransWarp GS Schematic Release 1](https://downloads.reactivemicro.com/Apple%20II%20Items/Hardware/TransWarp_GS/2016-01-17%20-%20ReActiveMicro%20-%20Transwarp%20GS%20-%20Geoff%20Body%20-%20Schematic%20Release%201.pdf)<br>SHA-256 `ca649f882a2609d606be08f860e72d7dc7189cf5d7c9d334d936ab362855a538` | Converted to SVG, connections and labels corrected, searchable text added |

### KiCad footprints

The 24 modules are unmodified copies from the [KiCad footprint libraries, tag 8.0.8](https://gitlab.com/kicad/libraries/kicad-footprints/-/tree/8.0.8).
[fetch_kicad_footprints.py](../tools/fetch_kicad_footprints.py) lists them and can
download them again.
