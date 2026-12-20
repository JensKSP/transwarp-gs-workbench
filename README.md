# TransWarp GS Workbench

**Find and fix faults on a TransWarp GS with an AI agent at your side.**
Connect Claude, Codex or another MCP client to the Workbench, and it helps you
repair the Applied Engineering TransWarp GS accelerator for the Apple IIgs, down
to the ROM code, the GAL logic and the pins to probe with a scope or logic
analyzer. In your browser, five board photographs, a searchable schematic and a
connection graph link **169 components** across **516 nets**.

[Connect your AI agent](#connect-your-ai-agent) · [Quick start](#quick-start) ·
[User manual](docs/manual.md) · [Editing the board model](docs/editing.md) ·
[REST API and MCP](docs/manual.md#rest-api-and-mcp)

![The Photos viewer highlights the W65C816 processor U15 and pin 1 on the board photo](docs/workbench.jpg)

The viewer shows the original photographs. The sidebar also offers an **AI-generated
picture** of each, which is cleaner but can show wrong labels and traces.
[Try it with U20 pin 13](docs/manual.md#find-the-pad-on-the-board).

## Connect your AI agent

The Workbench has a read-only Model Context Protocol (MCP) server. To connect an
agent to the hosted Workbench, run the command for it.

Claude Code:

```sh
claude mcp add --transport http twgs-workbench https://twgs-workbench.koehler-speyer.de/mcp
```

Codex:

```sh
codex mcp add twgs-workbench --url https://twgs-workbench.koehler-speyer.de/mcp
```

For your own copy, start it with `make dev` and use `http://127.0.0.1:8080/mcp`
instead. The **AI** tab in the Workbench shows the setup for ChatGPT and Claude Desktop.

Then describe what you see, for example: *U20 pin 13 shows no signal. What drives
it, and where can I measure it?* The agent looks up parts, pins, nets, supply rails,
explanations of the circuits and probe points on the board photos. For the ROM and
each GAL it gets the folder at ReActiveMicro with the ROM image, or with the GAL's
ABLE source and JEDEC file, so it can read the ROM code and the GAL equations as
well. The agent can be wrong: check its advice against the schematic and the board
before you change anything.

## Quick start

From the repository root, with Python 3.13, `venv` and Make installed, run

```sh
make dev
```

For other setups, see [Python without Make](docs/manual.md#python-without-make)
(includes Windows) or [Docker Compose](docs/manual.md#docker-compose).

The first run installs dependencies, extracts the netlist from the schematic,
builds the SQLite database and renders previews. Open
[the Workbench](http://127.0.0.1:8080/) when the server starts. With Make,
press **Ctrl+C** to stop and use `make run` to return without rebuilding.

After setup, the viewers, search and footprints work offline. The checkout includes
the editable board model and all build inputs. No KiCad installation or existing
database is required. The [reference links](docs/manual.md#check-the-sources) open
manuals, the original schematic, ROMs and GAL files at ReActiveMicro and
datasheets at their publishers or archives.

The viewer also works on an old computer beside the Apple IIgs, down to Chrome 49 or
Firefox 52 on Windows XP. See [Old browsers](docs/manual.md#old-browsers).

## Try a signal trace

Which pins share **DS1** with pin 13 of U20?

1. Type `U20.13` in the top search box, choose **Auto** and click **Go**.
2. **Connected Pins** lists all **11** pins on DS1, including U57.13 and U58.13.
3. Open the **Graph** tab to see the connections. To locate the
   original pin on the drawing, search for `U20.13` again with **Schematic** selected.

[Follow the full walkthrough](docs/manual.md#trace-a-signal) to find the same
pin on the exposed board, explore nearby nets and export the connections.

## API and integrations

The running server provides an OpenAPI description at
[GET /api/v1/help](http://127.0.0.1:8080/api/v1/help) and
[GET /api/v1/openapi](http://127.0.0.1:8080/api/v1/openapi).
The [integration guide](docs/manual.md#rest-api-and-mcp) shows how to query
U20.13 and export the board netlist. To connect an agent, see
[Connect your AI agent](#connect-your-ai-agent).

## How the Workbench is built

The [Python builder](tools/build_workbench.py) combines the editable schematic
with the board catalog. It checks extracted nets, generates schematic layers and
a search index, and renders footprint views and previews.
The [local server](webapp/app.py) uses the resulting SQLite database for the
browser, REST API and MCP tools.

| To change | Edit |
| --- | --- |
| Schematic linework, symbols and labels | [Editable SVG](third-party/reactivemicro/schematic/TWGS_schematic.ssot.svg) and [extraction hints](tools/extraction_config.json) |
| Components, pins, signal names and annotations | [Catalog CSV files](webapp/data/catalog/) and [SQLite schema](webapp/data/schema/) |
| Board views and highlights | [Main-board](third-party/reactivemicro/photos/) and [cache-board](webapp/assets/photos/) photos, [marker coordinates](docs/editing.md#photos-and-footprints) and [restored image alignment](webapp/assets/js/restored-photos.js) |
| Package geometry | [KiCad footprint sources](third-party/kicad-footprints/) and the renderer in [app.py](webapp/app.py) |
| Interface and guide | [HTML, CSS and JavaScript](webapp/index.html), [shared assets](webapp/assets/) and [guide JSON](webapp/data/repair_guide.json) |
| Support for old browsers | [Converter](webapp/build_old_browsers.mjs) for the page and the [browser functions](webapp/assets/js/old-browsers.js) it adds |
| API and assistant tools | [HTTP server](webapp/app.py) and [MCP server](tools/twgs_mcp_server.py) |

Stop the server and run `make dev` after editing the sources. A rebuild replaces
the database and previews. See [Editing the board model](docs/editing.md) for
marker calibration, net IDs and verification. Keep individual repair logs,
captures and measurements outside this repository.

## Checks

| Command | What it checks |
| --- | --- |
| `make check` | Rebuild, Python tests and a local HTTP smoke test |
| `make lint` | Clean npm install and JavaScript, CSS and HTML checks |
| `make lint-python` | Ruff checks for Python errors and likely bugs |
| `make browser` | UI scenarios in a temporary browser profile |
| `make old-browsers` | Converts the page for old browsers and stops at code they cannot run |
| `node --test webapp/tests/*.test.mjs` | Photo alignment and the conversion, after `make old-browsers` |

The HTTP smoke test needs Node.js 20.9 or later. The web linters need npm with
Node.js 22.22.2 or later in the 22 series, or 24.15 or later. The npm packages are
development tools. After changing the [lockfile](webapp/package-lock.json), run
`make lint` and `npm --prefix webapp audit` from the repository root.

The browser tests need a Chromium-family browser. Set `TWGS_BROWSER_EXE` to
its executable path to choose a specific browser. Add `TWGS_OLD_BROWSER=chrome49`
or `firefox52` to [simulate an old one](docs/editing.md#old-browsers). To measure schematic performance
with a simulated slower CPU, see [Profiling the schematic](docs/editing.md#profiling-the-schematic).

To report a wrong connection or send a change, see [Contributing](CONTRIBUTING.md).
Report security problems [privately](SECURITY.md).

## Credits and licensing

Thank you to **Henry S. Courbis** and [ReActiveMicro](https://www.reactivemicro.com/)
for the photographs and [TransWarp GS resources](https://wiki.reactivemicro.com/TransWarp_GS),
and to **Geoff Body** for the schematic. The Workbench keeps the original PDFs
unchanged and makes corrections in a separate SVG. ReActiveMicro materials are
used for this noncommercial project under the [ReActiveMicro wiki terms](https://wiki.reactivemicro.com/The_ReActiveMicro_Apple_II_Wiki:Copyrights).
Commercial use requires prior written consent.

The [MIT license](LICENSE) covers the original Workbench code. It does not cover the photos,
schematic and KiCad footprints in [third-party](third-party/README.md), which keep their own terms,
or pictures made from them. See **About / Imprint** in the app or the
[third-party notices](THIRD_PARTY_NOTICES.md) for the full wiki notice, software
licenses and separate terms for reference materials. **About / Imprint** also contains the
imprint with the provider and contact information.

This is an independent hobby project. It is not affiliated with or endorsed by Apple, Applied
Engineering or ReActiveMicro. Product names and trademarks belong to their owners and only
identify the hardware.
