# TransWarp GS Workbench user manual

[Start the server](../README.md#quick-start) and open [the Workbench](http://127.0.0.1:8080/).
Links to local views in this manual assume port 8080. Substitute your own host and
port if you changed them.

[Trace a signal](#trace-a-signal) · [Search](#search-by-name-or-number) ·
[Viewer controls](#viewer-controls) · [References](#check-the-sources) ·
[REST API and MCP](#rest-api-and-mcp) ·
[Installation](#alternative-installation-methods) ·
[Old browsers](#old-browsers) ·
[Troubleshooting](#troubleshooting)

## Trace a signal

A **component** is a physical part, a **pin** is one of its terminals and a
**net** is a set of electrically connected points in the board model.

For a short example, choose **Show U63 pin 4** on **Overview**. Open the
**Schematic** tab to follow the wire to U61 pin 6, then **Components & Nets** to
read about both ends. Try selecting U63 pin 5 in the pin table to see how the
Workbench identifies an unconnected pin.

The following walkthrough follows a larger net from the board to the graph.

### Find the pad on the board

1. In the top search box, enter `U20`. Select **Component** and press **Go**.
   The [component page](http://127.0.0.1:8080/#component=U20) identifies a 74HCT573D.
2. Choose **Pins and Nets** under **On This Page**. Find row **13**. The pin
   label is **7Q** and the net name is **DS1**.
3. Click **Photo** in that row. View **2/5** shows the main board with the cache
   board removed, with a close-up of pin 13.
4. Look for the circle marked **13** between U20 and the yellow capacitor.

![Original photograph with pin 13 marked on the right side of U20](u20-pin13.jpg)

### Follow the wire on the schematic

1. Open the **Schematic** tab. The pin stays selected, so the drawing centers on
   U20 with the DS1 connection highlighted. The number beside DS1 is the pin
   number, and **7Q** appears inside the symbol.
2. To zoom out to the whole connection, choose **Focus net** in the sidebar.

![The schematic highlights DS1 at pin 13 of U20, between DS2 and DS0](u20-ds1.png)

### Find the other ten pins

Search for `U20.13` with **Auto** selected. The Workbench follows the connection
to the DS1 net. **Connected Pins** lists 11 pins, including the starting pin.
U57.13 and U58.13 share this net, as do R37.2 and U21.8.

Open the **Graph** tab. With **Components as nodes** off, each line
joins one pin to DS1. Turn it on to explore adjacent components and their other
nets. Start with **Depth 1** and increase the depth to see more connections.
The link limit controls how many branches appear at each node. Click a
component to continue from there, and use **Back to DS1** to return.

## Search by name or number

Enter a query in the top bar, pick a destination and press **Go**. Switch
back to **Auto** if you want the Workbench to choose the next view.

| Query | Destination | What opens |
| --- | --- | --- |
| `U15` | Photos | The W65C816 processor and its pin 1 marker |
| `U20` | Component | Package, footprint and pin table |
| `U20.13` | Schematic | The pin and its connection on the drawing |
| `U20.13` | Auto | The connected net, DS1 |
| `DS1` | Graph | The pins on DS1, or nearby components in the expanded view |
| `+5V` or `GND` | Photos | Every mapped pad of the supply rail, as a place to measure |

**Auto** opens a component for a part reference, a net for a signal name and the
associated net for a connected pin. The pin stays selected for the other tabs. `VCC` and `VDD`
also find the +5V rail. A rail lists the supply pins of all parts. For an exact pad on a photograph, use the
**Photo** link in the pin row or enter a pin such as `U20.13` with **Photos**
selected. A part reference such as `U20` locates the component as a whole.

## Viewer controls

Drag to pan and use the mouse wheel or zoom buttons to change scale in **Photos**,
**Schematic** and **Graph**. Choose **Fit to view** to see the whole image again.

In **Photos**, switch between **AI-generated picture** and **Original photograph**
to compare the same area at the same zoom. The viewer uses nearby components
and pins to align the views. Their positions can differ slightly near the
edges because each source has a different crop.

A thin teal bar at the top of the window shows when the Workbench is loading data
or drawing a large overlay. You can keep using the controls while the bar is visible.
If you enable reduced motion on your system, the bar stays still.

Click a component in **Photos** or **Schematic** to select it. To select a pin, click its
pad on a photo: the pads it connects to light up, and the list on the left stays as it is.
To select a net, click a wire in the schematic.

What you select stays selected when you open another tab:

- **Photos** marks the component, the pin or the pins of the net. If the current photo does
  not show the item, the Workbench switches to one that does. For a net, the header tells how
  many of its pins are on this photo.
- **Schematic** shows the component with all its parts or highlights the net.
- **Components & Nets** lists the pins of the component or net.
- **Graph** shows what the item connects to.

The name next to the zoom buttons shows what is selected, and whether the view has it.
Choose **Clear selection** (×) in front of the name to remove all markings. A click on an
empty place in a photo does the same. The **Back** button of the browser returns to what was
selected before.

A button or link with the icon of a tab leads to that tab. Buttons without such an icon
stay in the current view.

- **Photos** — **Previous** and **Next** cycle through the main board with and
  without the cache board, the solder side and both sides of the cache board.
  The sidebar also offers an **AI-generated picture** of each photo. It is cleaner, but
  its labels, part markings, color bands and traces can be wrong or invented. The same spot
  stays in view when you switch, so you can compare both.
  **Also on** lists the other photos that show the selected item.
  Use **All markers** to identify nearby components. In **Nets**, choose a net
  to find its mapped pins on the current photo.
- **Schematic** — Open **Layers and selection settings**. Enable **Net overlay**
  and **Selected net only** to isolate a
  highlight. Keeping **Selected net only** on also reduces drawing work on slower
  computers. Some components are drawn in several parts, such as the six gates of U24.
  Selecting one marks all its parts. Choose a part under **Symbols** to look at it alone.
  Clear **Move to selection** to keep the drawing where it is when you click something, and
  use **Focus component** or **Focus net** when you want to see all of it.
  The **Search schematic** box searches the printed labels. Use
  **Enter** and **Shift+Enter** to step forward and back through matches.
  The top bar searches the board model, so use it for pin references like `U20.13`.
- **Graph** — Click a component or net to continue from there.
  Clear **Named nets** to include generated or unnamed connections.
  For a crowded graph, reduce the depth or the number of links per node.
- **Repair Guide** — Choose a symptom to see its first checks and related
  subsystems. Select a different subsystem to read its checks and sources.

Bookmark the browser URL to revisit a selection, including the pin. The URL can preserve a
[photo and pin](http://127.0.0.1:8080/#tab=photos&photo=2&component=U20&pin=13)
or a [net in Graph](http://127.0.0.1:8080/#tab=graph&net=117). Opening the photo
bookmark in a new tab starts with the **Original photograph**, even if you copied the link
while viewing the AI-generated picture. Zoom level and filters are temporary. A loopback
link opens on the reader's own machine.

## Check the sources

Use **Overview** → **Resources** for manuals, ROM and GAL files. Choose **ROM** or a GAL to
see the names of its files. The links open the folder with these files in the
[ReActiveMicro](https://wiki.reactivemicro.com/TransWarp_GS) archive. ROM and GAL files are
only meant for restoring original TransWarp GS cards. The component
table links to datasheets at their publishers or archives. **Parts from
ReActiveMicro** on **Overview** links GALs, the CPU cable and other parts to the
[ReActiveMicro shop](https://www.reactivemicro.com/product-category/apple2/iigs/transwarp-gs/).
The same links appear on the component pages. A small arrow marks every link to
another website. The Workbench contacts those sites only when you open a link.

The [downloads API](http://127.0.0.1:8080/api/v1/downloads) lists the same
source links. The original schematic PDF is linked in **About / Imprint**. You need
internet access to open these external files.

Choose **About / Imprint** for credits, the imprint with the provider and contact address,
the wiki copyright notice, software licenses and privacy information.

The **Repair Guide**
organizes troubleshooting notes by **Symptom** and **Subsystem**. Read the
validation labels and source links before applying a suggestion to a particular
board. **Needs board validation** identifies a lead that still needs checking.

Use the **Original photograph** to read markings and the schematic to check connections.
Details in the AI-generated pictures can be invented. Even on the original, some pin positions are estimated from package geometry
and reference points. Treat draft **AI Understanding** notes as
interpretations and compare them with the drawing and component documentation.
The [third-party notices](../THIRD_PARTY_NOTICES.md) link to the original sources.

## REST API and MCP

With the server running, inspect the [OpenAPI description](http://127.0.0.1:8080/api/v1/openapi)
or [API help](http://127.0.0.1:8080/api/v1/help). To reproduce the walkthrough
and save the complete netlist, run these commands in another terminal.

```sh
curl -fsS http://127.0.0.1:8080/api/v1/components/U20/pins/13
curl -fsS http://127.0.0.1:8080/api/v1/nets/DS1
curl -fsS http://127.0.0.1:8080/api/v1/netlist -o netlist.json
```

The pin response reports `DS1` in `pin.net_display_name` and lists the ten
other pins in `connections`. The net response includes all eleven pins in
`net.participant_rows`. The last command writes or replaces `netlist.json`
in the current directory.

The optional **AI** tab provides setup instructions for the read-only Model
Context Protocol (MCP) endpoint at `/mcp`. The default setup uses loopback.
If you host a separate instance, set `TWGS_PUBLIC_BASE_URL` to its external URL
and use `TWGS_PUBLIC_MCP_URL` to override the connector address when needed.
The server has no built-in authentication. Keep access local unless you provide
separate access controls.

## Alternative installation methods

Run these commands from the repository root. Choose one method.

### Python without Make

With Python 3.13 and `venv` available, create an isolated environment, build the
board model, verify the database and start the server.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-build.txt
.venv/bin/python tools/build_workbench.py
.venv/bin/python webapp/app.py --check-db
.venv/bin/python webapp/app.py
```

On Windows use `py -3.13` for the first command and `.venv\Scripts\python.exe`
for the remaining commands. After a successful build, repeat only the last
command to restart the server. Press **Ctrl+C** to stop.

### Docker Compose

```sh
docker compose up --build
```

Compose builds the database and assets inside the image. It publishes the
Workbench on [localhost:8080](http://127.0.0.1:8080/) and opens the database
read-only. The image includes the source indexes and license notices.
No host database is required. To change the port, set
`TWGS_WEB_PORT=127.0.0.1:8081` in the shell environment before starting Compose.
Run `docker compose down` to remove the container.

On startup the server prepares the initial page data and schematic net overlay
before it opens the port. Wait for `http server listening` in the logs or a
healthy container. The browser downloads the board data first, then the photos and
the schematic when you open a view that needs them. The health check at
`/api/status` always queries the database. Restart after replacing the database
or schematic to prepare fresh responses. For development, set `TWGS_PREWARM_CACHES=0` to build responses on demand.

## Old browsers

The Workbench also works in old browsers, down to **Chrome 49** and **Firefox 52**.
These are the last versions for Windows XP. Use a screen of at least 1024 × 600.
At 800 × 600 everything is still reachable, but you scroll more.

Run the server on a current computer, because Python 3.13 does not support Windows XP.
The Docker image already includes the files for old browsers. Without Docker, prepare
them once with Node.js 18 or later installed, then start the server so that other
computers in your network can open it.

```sh
make old-browsers
.venv/bin/python webapp/app.py --host 0.0.0.0
```

Without Make, replace the first command with `npm --prefix webapp ci --ignore-scripts`
followed by `npm --prefix webapp run build:old-browsers`. For Compose, set
`TWGS_WEB_PORT=0.0.0.0:8080`. On the old computer, open port 8080 at the address of the
server, such as `http://192.168.1.20:8080/`. The server has no password, so use this
only in a network you trust.

Old browsers no longer receive security updates. Use them for the Workbench in your own
network and not for other websites.

## Troubleshooting

- **The browser cannot connect.** Keep the server running in its terminal.
  Check [server status](http://127.0.0.1:8080/api/status) on the same host and
  port.
- **The page says that this browser is too old.** Chrome before 49, Firefox before 52
  and Internet Explorer cannot run the Workbench. In a newer browser, the files for old
  browsers are missing. [Prepare them](#old-browsers) and reload the page.
- **Port 8080 is busy.** Add `--port 8081` to the last
  [Python command](#python-without-make) or set the
  [Compose port](#docker-compose), then open [port 8081](http://127.0.0.1:8081/).
- **The database is missing or changes are absent.** Stop the server, run
  `make dev` from the repository root and reload the page. Without Make, repeat
  the build and verification steps above. For Compose, rebuild with
  `docker compose up --build`.
- **A search reports no available view.** Switch to **Auto**. A supply
  rail, for example, is not a single wire in the schematic. Use the pin table to see available photo links.
- **A label search misses a known pin.** Use the top search box for the full pin
  reference. In **Search schematic**, try just the component name and check
  **Aa** and **Whole word**.

To correct a position, label or connection, follow
[Editing the board model](editing.md).
