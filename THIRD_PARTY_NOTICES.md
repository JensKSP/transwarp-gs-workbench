# TransWarp GS Workbench credits and licenses

The [MIT license](LICENSE) covers the original Workbench code. Each library,
drawing, photograph, document and firmware file retains its own terms.

The Workbench is an independent hobby project. It is not affiliated with or endorsed by
Apple, Applied Engineering or ReActiveMicro. Product names and trademarks belong to their
owners and only identify the hardware.

**About** provides the installed license texts and a separate list of build
and development dependencies. The build writes both files under `webapp/assets/`.
Files in the repository that come from others, or are based on their work, are in
[third-party](third-party/README.md) with their sources, changes and terms.

## TransWarp GS board materials

Thanks to **Henry S. Courbis and [ReActiveMicro](https://www.reactivemicro.com/)**
for the board photographs, technical information and
[TransWarp GS archive](https://wiki.reactivemicro.com/TransWarp_GS), and to
**Geoff Body** for the [TransWarp GS schematic, Release 1](https://downloads.reactivemicro.com/Apple%20II%20Items/Hardware/TransWarp_GS/2016-01-17%20-%20ReActiveMicro%20-%20Transwarp%20GS%20-%20Geoff%20Body%20-%20Schematic%20Release%201.pdf).

ReActiveMicro materials © 1991–present ReActiveMicro, unless individually
credited. All rights reserved. Used for this noncommercial project under the
[ReActiveMicro wiki copyright terms](https://wiki.reactivemicro.com/The_ReActiveMicro_Apple_II_Wiki:Copyrights).
Commercial use requires prior written consent. Retain the credits and notices.
The [ReActiveMicro project license](third-party/reactivemicro/PROJECT-LICENSE.md) has the
terms on sharing changes and notifying ReActiveMicro.

### ReActiveMicro wiki copyright notice

The [ReActiveMicro wiki](https://wiki.reactivemicro.com/Main_Page) asks

> If you reuse any material from this site, please credit accordingly.
> We also ask that you do not alter any of the documentation PDF files.
> Any link-backs are appreciated.

Reproduced from [The ReActiveMicro Apple II Wiki, Copyrights](https://wiki.reactivemicro.com/index.php?title=The_ReActiveMicro_Apple_II_Wiki:Copyrights&oldid=544).

> All right reserved.  "RM" and all logos used by ReActiveMicro and parent/partner
> companies, past and future are trademarked and reserved.
>
> No permission is needed to reuse anything for personal use.  If you reuse anything
> from this site, please credit accordingly.  Any link-backs are appreciated.
>
> Any commercial use is requested to notify us of intent.  No part of this site or
> the contents therein should use sold or used for commercial gain without prior
> written consent.

### Changes and sources

The Workbench keeps the original PDFs unchanged. A separate SVG corrects
connectivity and labels and adds search, layers and signal tracing.
The three main-board views use ReActiveMicro
photos. The two cache-board views are crops of photos by Jens Koehler, who runs this
project. The viewer adds markers, resized previews and AI-generated versions of the
photographs, made with Codex and Claude in December 2026. These can show wrong or
invented labels, part markings, color bands and traces.
The corrected drawing is this project's own version. Crediting Geoff Body and
ReActiveMicro does not mean that they reviewed or approved it.
The same ReActiveMicro terms apply to changes to its materials.

The [source catalog](webapp/data/catalog/source_artifacts.csv) records photo,
schematic and datasheet sources. The [repair guide](webapp/data/repair_guide.json)
identifies its sources. The reference indexes give credits, source URLs and
checksums for the [manuals](webapp/assets/reference/manuals/Index.md),
[ROMs](webapp/assets/reference/rom/Index.md), [GAL sources](webapp/assets/reference/gal/set2/able/Index.md)
and [JEDEC files](webapp/assets/reference/gal/set2/jed/Index.md).
The Workbench links to the originals, and to the folder in the ReActiveMicro archive for ROM
and GAL files. These are only meant for restoring original TransWarp GS cards.
Their respective owners retain all rights. Source links and checksums
identify files and confer no redistribution rights. Check the original terms
before distributing copies, including those in a repository or container.

Component datasheets belong to their respective publishers. For example,
[Texas Instruments](https://www.ti.com/lit/ds/symlink/sn74f04.pdf) restricts
reproduction and display in its final-page notice. The Western Design Center
reserves reproduction rights in its W65C816S document.

## Footprints

The 24 modules in [kicad-footprints](third-party/kicad-footprints/) are an unmodified subset of the
[KiCad footprint libraries, tag 8.0.8](https://gitlab.com/kicad/libraries/kicad-footprints/-/tree/8.0.8).
© KiCad Libraries Contributors. The collection is licensed under
[CC-BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) with the
[KiCad library exception](third-party/kicad-footprints/LICENSE.md). Keep the attribution and
license document with any redistributed collection. The Workbench renders
interactive views from the original modules.

The names and types of some pins in the [catalog](webapp/data/catalog/component_type_pins.csv)
were compared with the [KiCad symbol libraries](https://gitlab.com/kicad/libraries/kicad-symbols),
© KiCad Libraries Contributors, under the same license and exception. The `source` column names each symbol.

## Software used by the server

- [Python](https://docs.python.org/3.13/license.html) and its standard library
  use the Python Software Foundation License Version 2 and the accompanying
  notices. [SQLite](https://www.sqlite.org/copyright.html) is in the public domain.
- [lxml 6.2.1](https://github.com/lxml/lxml/blob/lxml-6.2.1/LICENSES.txt)
  uses BSD-3-Clause with exceptions detailed in its license files, including
  ElementTree, code from Python (PSF License Version 2) and Schematron resources.
  Its binary wheels include libxml2, libxslt and libexslt under MIT-style licenses
  with file-specific notices, zlib (zlib license) and GNU libiconv (LGPL-2.1).
- [Pillow 13.0.0](https://github.com/python-pillow/Pillow/blob/13.0.0/LICENSE)
  uses MIT-CMU. Its wheels carry separate licenses for image codecs, fonts,
  compression and platform libraries. The build includes the wheel's license
  file and [supplemental notices](third-party/licenses/native.txt) in `software-licenses.txt`.

This software is based in part on the work of the Independent JPEG Group.
Portions of this software are copyright © 2026 The FreeType Project
(https://freetype.org/). All rights reserved.

### Pillow components

The libraries present vary by platform. The following guide covers the
component notices supplied by Pillow and the Linux wheel used by the Workbench.
The full copyright, license and disclaimer texts are in `software-licenses.txt`.

| Component | License or notice |
| --- | --- |
| libwebp (including SharpYUV), libyuv, zstd | BSD-3-Clause |
| AOM, dav1d, libavif, OpenJPEG | BSD-2-Clause |
| Brotli, Little CMS 2, Raqm, XCB | MIT |
| FreeType | FreeType License |
| HarfBuzz | Old MIT |
| libjpeg-turbo | Independent JPEG Group, BSD-3-Clause and zlib notices |
| libpng, libtiff | PNG Reference Library License, libtiff license |
| bzip2, zlib, zlib-ng | bzip2 license, zlib license |
| [liblzma 5.8.4](https://github.com/tukaani-project/xz/blob/v5.8.4/COPYING) | 0BSD |
| Tcl/Tk, Xau, Xdmcp | Tcl/Tk and X11 notices |

Image labels use DejaVu Sans Mono (Bitstream Vera and public-domain changes),
Liberation Mono (SIL OFL 1.1) or GNU FreeMono (GPL-3.0-or-later with the font
exception) when installed. Pillow provides a fallback based on Sora Sagano’s
Aileron Regular (CC0).

### Container

The Workbench only needs lxml's XML parser. The image omits the optional
`lxml.isoschematron` module because lxml lists two of its XSL transformations
as unlicensed in `LICENSES.txt`.

The optional container uses the official Python 3.13 slim image, including
pip (MIT) and Debian packages. See the image's `software-licenses.txt`,
`/usr/share/doc/<package>/copyright` and `/usr/share/common-licenses/`.
The build also uses the official Node.js 22 slim image, which is not part of the result.
When redistributing an image, preserve these notices and meet the corresponding
source obligations for its exact package versions.

## Build and development tools

- [resvg-py 0.5.0](https://pypi.org/project/resvg-py/0.5.0/) (MIT) renders
  previews using resvg (Apache-2.0 OR MIT). Its [Rust dependency list](third-party/licenses/resvg-py-0.5.0.txt)
  records each locked version and license.
- Browser tests use [websocket-client 1.8.0](https://pypi.org/project/websocket-client/1.8.0/)
  (Apache-2.0) and a separately installed Chromium-family browser.
- [ruff 0.17.8](https://pypi.org/project/ruff/0.17.8/) (MIT) checks the Python code.
  GitHub runs use [gitleaks](https://github.com/gitleaks/gitleaks) (MIT) to look for secrets.
- [esbuild](https://github.com/evanw/esbuild) (esbuild-wasm, MIT, © 2020 Evan Wallace) and
  [PostCSS](https://github.com/postcss/postcss) (MIT) convert the page for old browsers.
  The converted script contains a few of esbuild's helper functions, so
  `software-licenses.txt` includes [its license](third-party/licenses/esbuild.txt).
- Node.js (MIT with third-party notices) and npm (Artistic-2.0) run this conversion and developer
  checks. The [npm inventory](third-party/licenses/npm.txt) lists the direct and transitive
  development packages. The browser UI uses local JavaScript and CSS.
- Optional local tools include GNU Make (GPL-3.0-or-later), Git (GPL-2.0),
  Docker Engine's Moby project and Docker Compose (Apache-2.0).
