#!/usr/bin/env node

const baseUrl = process.env.TWGS_WORKBENCH_URL;

if (!baseUrl) {
  throw new Error(
    "TWGS_WORKBENCH_URL is required. Run `python3 tools/run_http_smoke.py` from the repo root " +
      "so the HTTP E2E smoke test gets a disposable private port."
  );
}

function assert(condition, message) {
  if (!condition) {
    throw new Error(message);
  }
}

function assertNear(actual, expected, message, tolerance = 1e-9) {
  if (Math.abs(Number(actual) - Number(expected)) > tolerance) {
    throw new Error(`${message}: ${actual} != ${expected}`);
  }
}

function hasDerivationStep(value, step) {
  return String(value || "")
    .split("+")
    .includes(step);
}

async function getJson(path) {
  const response = await fetch(`${baseUrl}${path}`, {
    headers: { "Cache-Control": "no-cache" },
  });
  assert(response.ok, `${path} returned HTTP ${response.status}`);
  return response.json();
}

async function getText(path) {
  const response = await fetch(`${baseUrl}${path}`, {
    headers: { "Cache-Control": "no-cache" },
  });
  assert(response.ok, `${path} returned HTTP ${response.status}`);
  return response.text();
}

async function getStatus(path) {
  const response = await fetch(`${baseUrl}${path}`, {
    headers: { "Cache-Control": "no-cache" },
  });
  return response.status;
}

async function getResponse(path, options = {}) {
  const response = await fetch(`${baseUrl}${path}`, {
    headers: { "Cache-Control": "no-cache", ...(options.headers || {}) },
    method: options.method || "GET",
  });
  assert(response.ok, `${options.method || "GET"} ${path} returned HTTP ${response.status}`);
  return response;
}

async function responseStatus(path, options = {}) {
  const response = await fetch(`${baseUrl}${path}`, {
    body: options.body,
    headers: { "Cache-Control": "no-cache", ...(options.headers || {}) },
    method: options.method || "GET",
  });
  return response.status;
}

async function headOk(path, expectedLength = null, headers = {}) {
  const response = await fetch(`${baseUrl}${path}`, {
    headers: { "Cache-Control": "no-cache", ...headers },
    method: "HEAD",
  });
  assert(response.ok, `HEAD ${path} returned HTTP ${response.status}`);
  if (expectedLength !== null) {
    assert(
      Number(response.headers.get("content-length")) === expectedLength,
      `HEAD ${path} returned wrong content length`
    );
  }
  return response;
}

async function postStatus(path, body = {}) {
  const response = await fetch(`${baseUrl}${path}`, {
    method: "POST",
    headers: {
      "Cache-Control": "no-cache",
      "Content-Type": "application/json",
    },
    body: JSON.stringify(body),
  });
  return response.status;
}

async function postJson(path, body = {}) {
  const response = await fetch(`${baseUrl}${path}`, {
    method: "POST",
    headers: {
      "Cache-Control": "no-cache",
      "Content-Type": "application/json",
    },
    body: JSON.stringify(body),
  });
  assert(response.ok, `${path} returned HTTP ${response.status}`);
  return response.json();
}

const html = await getText("/");
const photoMarkerCss = await getText("/assets/css/photo-markers.css");
const photoMarkerJs = await getText("/assets/js/photo-markers.js");
assert(html.includes("TWGS Workbench"), "Workbench HTML did not load");
assert(
  html.includes("/assets/schematic/TWGS_schematic.runtime.svg"),
  "Workbench HTML does not reference the schematic SVG asset"
);
assert(html.includes("Trace Nets"), "Workbench HTML is missing the schematic net tracing surface");
assert(
  html.includes("/api/components?include_understanding=0"),
  "Workbench must avoid duplicate component understanding during boot"
);
assert(
  html.includes("/api/nets?include_understanding=0"),
  "Workbench must avoid duplicate net understanding during boot"
);
assert(
  html.includes("/api/v1/understanding?include_drafts=1"),
  "Workbench must load draft understanding for component and net details"
);
assert(
  html.includes("attachUnderstandingToLoadedRows"),
  "Workbench must attach global understanding rows to components and nets"
);
assert(
  html.includes("global-find"),
  "Workbench header must expose the global component/pin/net finder"
);
assert(html.includes('id="globalFindInput"'), "Global finder must include the search input");
assert(html.includes('id="globalFindTarget"'), "Global finder must expose direct target choices");
assert(html.includes("performGlobalFind"), "Global finder must be wired to navigation logic");
assert(
  html.includes('<h2 id="aboutTitle">TWGS-Workbench</h2>'),
  "About dialog must use the versionable workbench title"
);
assert(
  /document\.getElementById\("aboutTitle"\)\.textContent\s*=\s*\[\s*"TWGS-Workbench",\s*status\.webapp_version,\s*\]/.test(
    html
  ),
  "About dialog title must include the webapp version from status"
);
assert(
  html.includes("table-selection-pane"),
  "Components & Nets must use the vertical selection pane"
);
assert(
  html.includes('data-table-controls="componentsTable"'),
  "Components & Nets component controls must be tab-scoped"
);
assert(
  html.includes('data-table-controls="netsTable" hidden'),
  "Components & Nets net controls must be hidden until the Nets tab is active"
);
assert(
  html.includes('data-scroll-target="componentFootprintSection"'),
  "Components left pane must link to the footprint section"
);
assert(
  html.includes('data-scroll-target="componentPinsSection"'),
  "Components left pane must link to the pins section"
);
assert(
  html.includes('data-scroll-target="componentUnderstandingSection"'),
  "Components left pane must link to AI understanding"
);
assert(
  !html.includes('data-scroll-target="netScopeSection"'),
  "Nets left pane must not link to generated scope examples"
);
assert(
  html.includes('data-scroll-target="netPinsSection"'),
  "Nets left pane must link to connected pins"
);
assert(
  html.includes('data-scroll-target="netUnderstandingSection"'),
  "Nets left pane must link to AI understanding"
);
assert(
  !html.includes("scope-screen"),
  "Net view must not render generated scope-style SVG examples"
);
assert(
  !html.includes("netScopeExamples"),
  "Net view must not choose generated scope examples from net metadata"
);
assert(
  html.includes('"componentPinsSection"'),
  "Component pins section must expose a generated scroll anchor"
);
assert(
  html.indexOf("componentFootprintSection") < html.indexOf("componentPinsSection"),
  "Component footprint section must render before the pins section"
);
assert(
  html.includes("/api/v1/components/${encodeURIComponent(refdes)}/footprint"),
  "Component view must lazy-load footprint SVGs"
);
assert(
  html.includes("data-component-pin-row"),
  "Component pin rows must be selectable for footprint highlighting"
);
assert(
  html.includes("selectComponentPin"),
  "Component pin table and footprint SVG must share pin selection logic"
);
assert(html.includes("is-pin-selected"), "Component pin view must include selected-pin styling");
assert(
  html.includes('link: "schematic-pin"'),
  "Component pin table must include an exact schematic pin link"
);
assert(
  html.includes("data-nav-schematic-pin-net"),
  "Component pin schematic links must carry the pin net for exact focus"
);
assert(
  html.includes("[data-nav-component], [data-nav-net], [data-nav-schematic-pin-net]"),
  "Component pin schematic links must be included in shared click navigation"
);
assert(
  html.includes('kind: "schematic-pin"') &&
    /pin:\s*\{\s*refdes:\s*payload\.refdes,\s*pin_number:\s*payload\.pinNumber,\s*net_id:\s*payload\.id\s*\}/.test(
      html
    ),
  "Component pin schematic links must navigate through exact pin focus"
);
assert(html.includes('link: "photo-pin"'), "Pin rows must include an exact photo pin link");
assert(
  html.includes("data-nav-photo-pin"),
  "Pin photo links must carry the exact photo pin target"
);
assert(
  html.includes('kind: "photo-pin"'),
  "Pin photo links must navigate through exact pin photo focus"
);
assert(
  html.includes("/api/component-photo-pin-positions"),
  "Workbench UI must preload derived pin photo positions"
);
assert(
  html.includes('"netUnderstandingSection"'),
  "Net AI understanding section must expose a generated scroll anchor"
);
assert(
  html.includes("[data-scroll-target]"),
  "Components & Nets TOC buttons must be wired to scroll behavior"
);
assert(
  html.indexOf('id="netSelect"') > html.indexOf('data-table-controls="netsTable"'),
  "Components & Nets controls must include a net selection dropdown"
);
assert(
  html.includes("section.hidden = section.dataset.tableControls !== target"),
  "Components & Nets tab activation must switch the left-side control surface"
);
const pinClickerHtml = await getText("/pin-clicker?photo_id=1");
assert(pinClickerHtml.includes("Photo Pin Clicker"), "Temporary photo pin clicker page must load");
assert(
  pinClickerHtml.includes("/api/dev/photo-pin-clicker/queue") &&
    pinClickerHtml.includes("/api/dev/photo-pin-clicker/click"),
  "Photo pin clicker must load target queues and scratch-save clicks"
);
const photoClickerHtml = await getText("/photo-clicker?photo_id=5");
assert(
  photoClickerHtml.includes("Photo Component Clicker"),
  "Temporary photo component clicker page must load"
);
assert(
  photoClickerHtml.includes("/api/dev/photo-component-clicker/queue") &&
    photoClickerHtml.includes("/api/dev/photo-component-clicker/click"),
  "Photo component clicker must load target queues and scratch-save clicks"
);
assert(
  photoClickerHtml.includes('data-mode="box"'),
  "Photo component clicker must expose box edit mode"
);
assert(
  photoClickerHtml.includes("data-box-handle"),
  "Photo component clicker must render draggable box handles"
);
assert(
  photoClickerHtml.includes('querySelectorAll(".marker, .box, .edit-box")'),
  "Photo component clicker must replace the active edit box instead of accumulating resize ghosts"
);
assert(
  photoClickerHtml.includes("currentRefdes") &&
    photoClickerHtml.includes("nextIndex >= 0 ? nextIndex : 0"),
  "Photo component clicker mode switches must keep the current component selected"
);
assert(
  photoClickerHtml.includes("shouldAutoAdvanceAfterClick") &&
    photoClickerHtml.includes('mode === "reference_pin"') &&
    photoClickerHtml.includes('clickForMode(item, "pin1")'),
  "Photo component clicker must only auto-advance after a completed reference-pin click"
);
assert(html.includes("photo-layout"), "Photos view must use the left-pane layout");
assert(
  html.includes("photo-panel"),
  "Photos view must expose photo/component controls in a left pane"
);
assert(
  html.indexOf('id="photoComponentSelect"') > html.indexOf('class="photo-panel"'),
  "Photo component selector must live in the photo side panel"
);
assert(
  html.includes('id="photoMarkerToggle"'),
  "Photos must expose a read-only marker visibility toggle"
);
assert(
  html.includes('id="photoAllMarkersToggle"'),
  "Photos must expose an all-marker context toggle"
);
assert(html.includes('id="photoMarkerInfo"'), "Photos must explain marker context");
assert(html.includes('id="photoPin1Info"'), "Photos must expose read-only Pin 1 information");
assert(
  html.includes("setPhotoMarkersVisible(true, false)"),
  "Clicking a photo component must enable markers"
);
assert(
  html.includes("/assets/css/photo-markers.css"),
  "Photos must load the shared marker stylesheet"
);
assert(html.includes("/assets/js/photo-markers.js"), "Photos must load the shared marker script");
assert(
  photoMarkerCss.includes(".photo-marker.selected"),
  "Photos must visually distinguish the selected marker"
);
assert(
  photoMarkerCss.includes(".photo-marker.other"),
  "Photos must visually distinguish non-selected context markers"
);
assert(
  photoMarkerCss.includes(".photo-pin1-marker"),
  "Photos must render Pin 1 marker annotations"
);
assert(
  photoMarkerJs.includes("photoHitboxForPosition") &&
    html.includes("photoMarkerTools.photoHitboxForPosition"),
  "Photo body box logic must come from the shared marker module"
);
assert(
  html.includes("photoAllMarkersVisible"),
  "Photo marker overlay must support showing all markers for the current photo"
);
assert(
  html.includes("currentPhotoPin1Positions()") &&
    html.includes('marker.className = "photo-pin1-marker selected";'),
  "Photo marker overlay must render the selected Pin 1 marker"
);
assert(!html.includes('id="setPhotoCenterButton"'), "Photos must not expose marker edit controls");
assert(
  !html.includes('id="removePhotoMarkerButton"'),
  "Photos must not expose marker removal controls"
);
assert(!html.includes('id="savePin1Button"'), "Photos must not expose Pin 1 edit controls");
assert(
  !html.includes('postJson("/api/component-photo-position'),
  "Photos must not keep client-side marker write calls"
);
assert(
  !html.includes('postJson("/api/component-pin1-orientation'),
  "Photos must not keep client-side Pin 1 write calls"
);
assert(
  html.indexOf('id="schematicLayerControls"') > html.indexOf('id="schematicNetPanel"'),
  "Schematic layer controls must live in the schematic side panel"
);
assert(html.includes('id="schematicTextSearch"'), "Schematic toolbar must expose text search");
assert(
  html.indexOf('id="schematicNetDetail"') < html.indexOf('id="schematicNetSummary"'),
  "Schematic stats summary must live at the bottom of the side panel"
);
assert(
  html.includes('id="schematicSearchCaseSensitive"'),
  "Schematic toolbar must expose case-sensitive search"
);
assert(
  html.includes('id="schematicSearchWholeWord"'),
  "Schematic toolbar must expose whole-word search"
);
assert(
  html.includes("runSchematicTextSearch"),
  "Schematic text search must be wired to SVG search logic"
);
assert(
  html.includes("schematicSearchCandidateMatches"),
  "Schematic text search must use option-aware matching"
);
assert(
  html.includes("schematicSearchHasWholeWord"),
  "Schematic text search must support whole-word matching"
);
assert(
  html.includes("schematicSearchElementVisible(node)"),
  "Schematic text search must only index visible SVG text"
);
assert(
  html.includes("schematicSearchIndexCandidates"),
  "Schematic text search must use the extracted JSON search index"
);
assert(
  html.includes("schematicComponentLabelAtPoint"),
  "Schematic component text labels must be click targets"
);
assert(
  html.includes("unitMatch = normalized.match"),
  "Schematic subcomponent labels must resolve to their base component"
);
assert(
  html.includes("nearestSchematicPosition(point) || schematicComponentLabelAtPoint(point)"),
  "Schematic component body geometry must be tested before label fallback"
);
assert(
  html.includes(".twgs-net-pin-candidate"),
  "Schematic text search must ignore generated pin overlay labels"
);
assert(
  !html.includes("schematicNetState.payload?.components || []).forEach((component)"),
  "Schematic text search must not add model component records as phantom text matches"
);
assert(
  html.includes("refreshSchematicTextSearch(false)"),
  "Schematic text search must refresh when visibility controls change"
);
assert(
  html.includes("schematic-search-marker"),
  "Schematic text search must highlight the active match"
);
assert(
  html.includes("/assets/schematic/TWGS_schematic.runtime.svg"),
  "Schematic view must load the pruned runtime SVG"
);
assert(
  html.includes("/assets/schematic/TWGS_schematic.search.json"),
  "Schematic view must load the extracted search index"
);
assert(
  html.includes("<h3>Downloads</h3>"),
  "Component page must render component-specific downloads"
);
assert(
  html.includes('<span class="label-long">Overview</span>'),
  "Overview must replace the old Dashboard label"
);
assert(
  html.includes('<span class="label-long">Repair Guide</span>'),
  "Top navigation must expose the Repair Guide tab"
);
assert(
  html.includes('<span class="label-short">Repair</span>'),
  "Top navigation must expose compact Repair wording"
);
assert(
  /<span class="label-long">Components &amp; Nets<\/span\s*>/.test(html),
  "Top navigation must use task wording for component/net lookup"
);
assert(
  /<span class="label-short">Parts<\/span\s*>/.test(html),
  "Top navigation must expose compact component/net wording"
);
assert(html.includes('id="repairSymptomSelect"'), "Repair Guide must expose a symptom selector");
assert(
  html.includes('id="repairSubsystemSelect"'),
  "Repair Guide must expose a subsystem selector"
);
assert(html.includes('id="repairValidationLegend"'), "Repair Guide must expose validation labels");
assert(html.includes("renderRepairGuide"), "Repair Guide must be wired to client rendering");
assert(html.includes('api("/api/repair-guide")'), "Repair Guide data must load from the local API");
assert(
  html.includes("data-repair-subsystem"),
  "Repair Guide subsystem summaries must be clickable"
);
assert(
  html.includes("selectRepairSubsystem"),
  "Repair Guide subsystem clicks must update the selected subsystem"
);
assert(
  html.includes('id="repairSubsystemChoices"'),
  "Repair Guide subsystem choices must have a scroll target"
);
assert(
  /document\s*\.\s*getElementById\("repairSubsystemChoices"\)\s*\?\.\s*scrollIntoView/.test(html),
  "Repair Guide subsystem clicks must keep the subsystem cards at the top of the visible area"
);
assert(
  html.includes('id="repairSubsystemDetail"'),
  "Repair Guide subsystem details must have a scroll target"
);
assert(html.includes('href="#icon-photo"'), "Top navigation must show a photo icon");
assert(html.includes('href="#icon-schematic"'), "Top navigation must show a schematic icon");
assert(html.includes('href="#icon-table"'), "Top navigation must show a table icon");
assert(html.includes('href="#icon-graph"'), "Top navigation must show a graph icon");
assert(html.includes("flex-wrap: nowrap"), "Top navigation must stay on one row at laptop widths");
assert(
  html.includes("@media (max-width: 620px)"),
  "Top navigation must only stack at very small widths"
);
assert(html.includes('data-tab="ai"'), "Top navigation must expose the prominent AI Connector tab");
assert(html.includes("<span>AI</span>"), "Top navigation must use compact AI Connector wording");
assert(
  /data-dashboard-action="ai"[^>]*>\s*<svg[^>]*><use[^>]*><\/use><\/svg>\s*AI Connector\s*<\/button\s*>/.test(html),
  "Overview must expose the AI Connector entry point"
);
assert(html.includes('id="aiConnector"'), "AI Connector tab must expose its setup/status surface");
assert(html.includes("renderAiConnector"), "AI Connector tab must be wired to client rendering");
assert(
  html.includes("/api/v1/visual-targets"),
  "AI Connector must probe the visual target REST endpoint"
);
assert(html.includes("AI Connector"), "AI Connector tab must use user-facing setup wording");
assert(
  html.includes('data-ai-provider-mode="chatgpt"'),
  "AI Connector must let the user choose ChatGPT setup"
);
assert(
  html.includes('data-ai-provider-mode="claude"'),
  "AI Connector must let the user choose Claude setup"
);
assert(
  html.includes("Settings</strong>, then <strong>Apps &amp; Connectors"),
  "AI Connector must explain where to enable ChatGPT developer mode"
);
assert(
  html.includes("Claude Code Setup"),
  "AI Connector must include Claude Code setup instructions"
);
assert(
  html.includes("claude mcp add --transport http"),
  "AI Connector must expose the Claude Code MCP add command"
);
assert(
  html.includes("Connector URL"),
  "AI Connector must show the field a ChatGPT user has to paste"
);
assert(html.includes("Open ChatGPT"), "AI Connector must provide a convenient jump into ChatGPT");
assert(
  html.includes("open_workbench_widget"),
  "AI Connector must know about the ChatGPT-hosted workbench widget"
);
assert(
  html.includes("assistants do not report connector install state"),
  "AI Connector must not pretend it can detect assistant-side installation"
);
assert(
  html.includes("isChatGptAppHost"),
  "Workbench must hide setup affordances when rendered in ChatGPT"
);
assert(
  !html.includes("tunnel-client"),
  "AI Connector UI must not expose local developer tunnel setup"
);
assert(
  !html.includes("Codex MCP config"),
  "AI Connector UI must not expose developer Codex config"
);
assert(
  html.includes("window.TWGS_CONFIG") && html.includes("mcpUrl"),
  "AI Connector must use the configured public MCP URL when available"
);
assert(
  html.includes("TWGS_PUBLIC_BASE_URL") === false,
  "AI Connector UI must not expose server environment variable names"
);
assert(html.includes('href="#icon-zoom-in"'), "Viewer toolbars must use zoom-in icons");
assert(html.includes('href="#icon-zoom-out"'), "Viewer toolbars must use zoom-out icons");
assert(html.includes('href="#icon-fit"'), "Viewer toolbars must use fit icons");
assert(html.includes('href="#icon-actual-size"'), "Viewer toolbars must use actual-size icons");
assert(
  html.indexOf('data-tab="dashboard"') < html.indexOf('data-tab="repair"') &&
    html.indexOf('data-tab="repair"') < html.indexOf('data-tab="photos"') &&
    html.indexOf('data-tab="photos"') < html.indexOf('data-tab="schematic"') &&
    html.indexOf('data-tab="schematic"') < html.indexOf('data-tab="tables"') &&
    html.indexOf('data-tab="tables"') < html.indexOf('data-tab="graph"') &&
    html.indexOf('data-tab="graph"') < html.indexOf('data-tab="ai"'),
  "Workspace navigation must be ordered Overview, Repair Guide, Photos, Schematic, Components & Nets, Graph, AI"
);
assert(
  !html.includes('data-tab="api"'),
  "Top navigation must not spend primary menu space on REST API"
);
assert(
  html.includes('data-dashboard-action="api">REST API</button>'),
  "About dialog must expose the REST API entry point"
);
assert(
  html.includes('dashboardActionButton("Open API", "api")'),
  "Overview Resources must expose the REST API entry point"
);
assert(html.includes('id="restApiHelp"'), "REST API tab must expose a help container");
assert(html.includes('api("/api/v1/help")'), "REST API tab must load the local OpenAPI help");
assert(html.includes("renderRestApiHelp"), "REST API tab must render the help payload");
assert(html.includes("apiOperationRows"), "REST API tab must list documented endpoints");
assert(html.includes("Manuals"), "Overview must group manuals");
assert(html.includes("Downloads"), "Overview must group downloads");
assert(!html.includes("Project Snapshot"), "Overview must not include the old left snapshot panel");
assert(html.includes("Welcome to the TWGS Workbench"), "Overview must welcome first-time viewers");
assert(
  html.includes("accelerator card for the Apple IIgs"),
  "Overview must explain what the TransWarp GS card is"
);
assert(
  html.includes("reference and debugging utility"),
  "Overview must explain the webapp purpose"
);
assert(
  html.includes("Current Board Model"),
  "Overview must keep the model status below the welcome copy"
);
assert(html.includes("Ways to Work"), "Overview must expose general workflow entry points");
const overview = html.slice(html.indexOf('<div id="dashboard"'), html.indexOf('<div id="repair"'));
const overviewSections = Array.from(overview.matchAll(/<h2[^>]*>([^<]+)<\/h2>/g), (match) => match[1]);
assert(overviewSections.at(-1) === "Resources", "Overview must end with Resources");
assert(
  !html.includes("dashboardNextWork") && !html.includes("dashboardUnderstanding"),
  "Overview must omit the guidance and board-level understanding sections"
);
assert(html.includes("Pin States"), "Overview summary must show pin-state coverage");
assert(html.includes("Pins on Nets"), "Overview summary must show net participation");
assert(html.includes("Board Views"), "Overview summary must show board-view coverage");
assert(
  html.includes("Browse Components"),
  "Overview actions must use user-facing component wording"
);
assert(html.includes("Browse Nets"), "Overview actions must use user-facing net wording");
assert(
  html.includes("Trace Nets"),
  "Overview actions must expose net tracing without raw schematic jargon"
);
assert(
  !html.includes("Knowledge Base"),
  "Overview must not use the old generic Knowledge Base heading"
);
assert(
  !html.includes("Connection Rows"),
  "Overview must not expose DB-style connection row wording"
);
assert(!html.includes("Open Mapping"), "Overview must not use the old open mapping tile");
assert(
  !html.includes("<span>Connections</span><span>pin_truth</span>"),
  "Overview must not expose the pin_truth table name"
);
assert(!html.includes("Mapping Status"), "Overview must not show the old Mapping Status section");
assert(
  !html.includes('id="dashboardProgress"'),
  "Overview must not keep the old dashboard progress container"
);
assert(html.includes("TransWarp GS Manual"), "Overview must link the TWGS manual");
assert(
  html.includes("32k Cache ROM TWGS1.8S"),
  "Dashboard/component references must include the 32k ROM"
);
assert(
  html.includes("TWGS1A.I"),
  "GAL component references must include the matching GAL source mapping"
);
assert(
  !html.includes("const files = [...referenceFiles.manuals];"),
  "Component downloads must not include manuals by default"
);
assert(
  !html.includes('class="text-button" href='),
  "Reference assets must be direct links, not separate button-styled actions"
);
assert(!html.includes('data-tab="review"'), "Review must not be a top-level workspace tab");
assert(!html.includes("data-review-tab="), "Review subcategories must not be present");
assert(!html.includes('id="missingPinSelect"'), "Old pin review dropdown must be absent");
assert(
  !html.includes('id="missingPinNetSelect"'),
  "Old missing-pin network selector must be absent"
);
assert(!html.includes("Connect to Net"), "Old pin review connect action must be absent");
assert(!html.includes("Create Net"), "Old pin review create-net action must be absent");
assert(!html.includes("Confirm Empty"), "Old pin review empty confirmation must be absent");
assert(!html.includes('data-table-tab="reviewTable"'), "Review must not be inside Tables");
assert(
  !html.includes('data-table-tab="unconnectedPinsTable"'),
  "Unconnected Pins must not be a top-level Tables tab"
);
assert(
  html.includes('data-schematic-tab="schematicComponentsPanel"'),
  "Schematic view must expose a Components selector tab"
);
assert(
  html.includes('data-schematic-tab="schematicNetsPanel"'),
  "Schematic view must expose a Nets selector tab"
);
assert(
  html.includes("Click a component or wire to see it in every tab"),
  "Schematic view must hint that components and wires are clickable"
);
assert(
  html.includes("Click a component or pad to see it in every tab"),
  "Photo view must hint that components and pads are clickable"
);
assert(
  html.match(/title="Clear selection"/g)?.length === 3,
  "Photos, Schematic and Graph must offer to clear the selection"
);
assert(
  !html.includes('postJson("/api/component-schematic-position/remove"'),
  "Schematic marker hide action must not mutate the database"
);
assert(
  html.includes('id="schematicNamedNetsOnly"'),
  "Schematic net selector must expose the same named-net filter as Components & Nets"
);
assert(
  html.includes('id="schematicAdvancedToggle"'),
  "Schematic view must hide extractor details behind an advanced toggle"
);
assert(
  html.includes('id="schematicComponentPickToggle"'),
  "Schematic view must expose component click selection toggle"
);
assert(
  html.includes('id="schematicNetAutoFitToggle"'),
  "Schematic view must expose selected-net auto-fit"
);
assert(
  html.includes('id="schematicAdvancedOptions"'),
  "Schematic view must group advanced schematic-net overlays"
);
assert(
  html.includes("schematicAdvancedEnabled()"),
  "Schematic advanced mode must gate debug detail rendering"
);
assert(
  !html.includes("Net candidate list"),
  "Schematic view must not expose the raw net candidate list"
);
assert(
  !html.includes("CB symbol review"),
  "Schematic view must not expose the CB symbol review panel"
);
assert(
  !html.includes('id="schematicNetList"'),
  "Schematic view must not keep the raw net candidate list container"
);
assert(
  !html.includes('id="schematicSymbolList"'),
  "Schematic view must not keep the CB symbol review container"
);
assert(
  html.includes("componentSelectLabel(row)"),
  "Component selectors must share one display label helper"
);
assert(
  html.includes("netSelectLabel(net)"),
  "Schematic net selector must use the shared net display label helper"
);
assert(
  html.includes('["schematicNetOverlayToggle", storageKeys.schematicNetOverlay, "1"]'),
  "Net trace overlay must default on"
);
assert(
  html.includes('["schematicComponentPickToggle", storageKeys.schematicComponentPick, "1"]'),
  "Schematic component click selection must default on"
);
assert(
  html.includes('["schematicNetAutoFitToggle", storageKeys.schematicNetAutoFit, "1"]'),
  "Selected-net auto-fit must default on"
);
assert(
  html.includes('["schematicNetPinsToggle", storageKeys.schematicNetPins, "0"]'),
  "Pin candidates overlay must default off"
);
assert(
  html.includes('["schematicNetTapsToggle", storageKeys.schematicNetTaps, "0"]'),
  "Bus taps overlay must default off"
);
assert(
  html.includes('["schematicNetComponentsToggle", storageKeys.schematicNetComponents, "0"]'),
  "Component boxes overlay must default off"
);
assert(
  html.includes("function schematicNetTraceOverlayNeeded()"),
  "Schematic net trace overlay must be built lazily"
);
assert(
  html.includes("function schematicNetTraceOverlaySignature()"),
  "Schematic net trace overlay must rebuild optional sublayers on demand"
);
assert(
  html.includes("function fitSchematicBox"),
  "Schematic selected-net focus must fit a bounded schematic region"
);
assert(
  html.includes("maybeFitSelectedSchematicNet"),
  "Schematic net selection must invoke selected-net auto-fit"
);
assert(
  html.includes("const schematicComponentPick = schematicPoint && schematicComponentPickEnabled()"),
  "Schematic component clicks must honor the component click toggle"
);
assert(
  html.includes("selectSchematicComponent(schematicRefdes"),
  "Schematic component clicks must select the component in the sidebar, like clicks on a net"
);
assert(
  !html.includes("navigateToComponent(schematicRefdes"),
  "Schematic component clicks must not leave the schematic"
);
assert(
  html.includes("function initialTabFromRoute") &&
    html.includes("routedTab || readSetting(storageKeys.activeTab") &&
    html.includes("initialSchematicSelectorFromRoute"),
  "Initial hash route must activate the routed tab before async data load to avoid an overview flash"
);
assert(
  html.includes("function setSchematicNetSelectionRoute") &&
    html.includes("group: schematicNetState.selectedGroupId") &&
    html.includes("setSchematicNetSelectionRoute();"),
  "Clicked schematic nets must update the URL with restorable net/group state"
);
assert(
  html.includes('document.querySelector(".tab-panel.active")?.id === "photos"') &&
    html.includes("const component = selectedPhotoComponentRef();") &&
    html.includes('net: activePhotoSelector === "photoNetsPanel" ? selectedPhotoNetId() : ""') &&
    html.includes("if (updateRoute) setSurfaceRoute();"),
  "Photo view changes must update the URL so browser reload preserves the selected photo/component/net"
);
assert(
  html.includes("function focusSchematicPin") && html.includes("suppressFit: Boolean(options.pin)"),
  "Global pin search must activate the schematic net but focus the pin instead of fitting the whole network"
);
assert(
  html.includes("function refreshSchematicNetOverlayScale") &&
    html.includes("function schematicNetOverlayStroke") &&
    html.includes("segment.stroke_width") &&
    html.includes("schematicWireProperty(stroke)") &&
    html.includes("schematicNetBusHighlightStrokeRatio = 0.125") &&
    html.includes("schematicNetWireHighlightStrokeRatio = 0.25") &&
    html.includes("schematicNetWireHighlightFitBoost = 4") &&
    html.includes('segment.kind === "wire"'),
  "Schematic highlights must use source-stroke-relative widths and boost normal wire highlights when zoomed out"
);
assert(
  html.includes("removeSchematicNetTraceOverlay()"),
  "Schematic net trace overlay must be removable when disabled"
);
assert(
  html.includes("function viewerWheelZoomFactor") &&
    html.includes('const sensitivity = name === "photos" ? 0.0008 : 0.0013') &&
    html.includes("Math.exp(-deltaY * sensitivity)"),
  "Photo viewer wheel and trackpad zoom must use damped delta-scaled zoom"
);
assert(
  html.includes("ensureSchematicNetDryRunLoaded"),
  "Schematic net dry-run data must be loaded lazily"
);
assert(
  !html.includes("loadSchematicNetDryRun().catch"),
  "Schematic net dry-run data must not load unconditionally during startup"
);
assert(html.includes("netOverview(net)"), "Net detail must lead with a human-oriented overview");
assert(
  ["photos", "schematic", "tables", "graph"].every((view) =>
    html.includes(`data-tab="${view}"`)
  ) && html.includes("openTab(button.dataset.tab)"),
  "The tabs must show the selected item in each view"
);
assert(html.includes('id="graphNetSelect"'), "Graph view must expose a net selector");
assert(html.includes('id="graphNetFilter"'), "Graph view must expose the shared-style net filter");
assert(
  html.includes('id="graphNamedNetsOnly"'),
  "Graph view must expose the shared-style named-net filter"
);
assert(
  html.includes('id="graphComponentsAsNodesToggle"'),
  "Graph view must expose the components-as-nodes mode toggle"
);
assert(
  html.includes('id="graphDepthSelect"'),
  "Components-as-nodes graph browser must expose a traversal depth control"
);
assert(
  html.includes('id="graphMaxLinksSelect"'),
  "Components-as-nodes graph browser must expose a max-links control"
);
assert(
  html.includes('id="graphResetFocusButton"'),
  "Components-as-nodes graph browser must expose a selected-net focus reset"
);
assert(
  html.includes("const graphNets = filteredNetRows(filter, namedOnly);"),
  "Graph net selector must use the shared net filter pipeline"
);
assert(
  html.includes("graphNets.map((net) => [net.net_id, netSelectLabel(net)])"),
  "Graph net selector must use the shared net display label"
);
assert(
  /writeRoute\(\s*\{\s*tab:\s*"graph",\s*net:\s*document\.getElementById\("graphNetSelect"\)\?\.value\s*\|\|\s*""\s*\}\s*\)/.test(
    html
  ),
  "Graph view must route by selected net"
);
assert(
  html.includes("function buildComponentBridgeGraph(components, nets, startFocus, options = {})"),
  "Components-as-nodes mode must build a focused component/net graph"
);
assert(
  html.includes(
    "? buildComponentBridgeGraph(components, nets, graphCurrentFocus(components, nets, net)"
  ),
  "Components-as-nodes toggle must use the focused component bridge graph"
);
assert(
  html.includes('mode: "component-network"'),
  "Components-as-nodes mode must render a full component-network graph"
);
assert(
  html.includes("function graphDepthLimit()"),
  "Components-as-nodes graph browser must cap traversal depth"
);
assert(
  html.includes("function graphMaxLinksLimit()"),
  "Components-as-nodes graph browser must cap high-degree nodes"
);
assert(
  html.includes("function graphLimitedEntries(entries, maxLinks)"),
  "Components-as-nodes graph browser must hide overflow links"
);
assert(
  html.includes("function graphPagedEntries(entries, maxLinks, browseState, parent)"),
  "Components-as-nodes graph browser must page high-degree nodes"
);
assert(
  /const label\s*=\s*direction === "previous"\s*\?\s*`← \$\{hiddenCount\} previous`\s*:\s*`\+\$\{hiddenCount\} more`/.test(
    html
  ),
  "Components-as-nodes graph browser must render paged browse nodes"
);
assert(
  html.includes('data-graph-focus-kind="${escapeHtml(node.kind)}"'),
  "Components-as-nodes graph browser nodes must be focusable"
);
assert(
  html.includes("function graphSetBrowse(kind, id, offset)"),
  "Hidden graph nodes must store a page offset"
);
assert(
  html.includes('data-graph-browse-kind="${escapeHtml(node.parentKind)}"'),
  "Hidden graph nodes must be clickable browse targets"
);
assert(
  html.includes('data-graph-browse-offset="${escapeHtml(node.targetOffset)}"'),
  "Hidden graph nodes must browse by page offset"
);
assert(
  html.includes('action: "browse"'),
  "Hidden graph node clicks must use a dedicated browse action"
);
assert(
  !html.includes("function graphBrowseMaxLinksValue(totalLinks)"),
  "Hidden graph node browse must not expand the global link budget"
);
assert(
  html.includes("function graphColumnsForGraph(graph)"),
  "Component-network graph must lay out traversal columns"
);
assert(!html.includes('id="graphTreeSelect"'), "Graph view must not keep the old tree selector");
assert(
  !html.includes('id="graphThroughComponentsToggle"'),
  "Graph view must not expose obsolete component-through traversal"
);
assert(
  !html.includes("buildGraphTreesThroughComponents"),
  "Graph view must not keep obsolete component-through traversal"
);

const schematicSvg = await getText("/assets/schematic/TWGS_schematic.svg");
assert(schematicSvg.includes("<svg"), "Schematic SVG asset did not load as SVG text");
assert(schematicSvg.includes("viewBox="), "Schematic SVG asset is missing a viewBox");

const layeredSchematicSvg = await getText("/assets/schematic/TWGS_schematic.layered.svg");
assert(
  layeredSchematicSvg.includes("twgs-layer-connections"),
  "Layered schematic is missing connection layer"
);
const runtimeSchematicSvg = await getText("/assets/schematic/TWGS_schematic.runtime.svg");
assert(
  runtimeSchematicSvg.includes("twgs-layer-connections"),
  "Runtime schematic is missing connection layer"
);
assert(
  !runtimeSchematicSvg.includes("twgs-current-component-box-layer"),
  "Runtime schematic must remove invisible component-box metadata layer"
);
assert(
  !runtimeSchematicSvg.includes("twgs-extracted-text-layer"),
  "Runtime schematic must remove invisible semantic text layer"
);
assert(
  !/<text\b/i.test(runtimeSchematicSvg),
  "Runtime schematic must not keep invisible text-search DOM nodes"
);
const schematicSearchIndex = await getJson("/assets/schematic/TWGS_schematic.search.json");
for (const key of ["frame", "connections", "components", "text"]) {
  const layer = await getText(`/assets/schematic/${schematicSearchIndex.layers[key]}`);
  assert(layer.includes(`viewBox="${schematicSearchIndex.viewBox}"`), `Wrong viewBox for ${key}`);
  assert(layer.includes(`id="twgs-layer-${key}"`), `Missing ${key} layer content`);
  assert(
    !layer.includes("twgs-current-component-box-layer") && !layer.includes("twgs-extracted-text-layer"),
    `Unexpected metadata in ${key} layer`
  );
}
assert(
  Array.isArray(schematicSearchIndex.entries),
  "Schematic search index must expose an entries array"
);
assert(
  schematicSearchIndex.entries.some((entry) => entry.label === "U59" && entry.bbox),
  "Schematic search index must expose real component labels for click precedence"
);
assert(
  schematicSearchIndex.entries.some((entry) => entry.label === "U24B" && entry.bbox),
  "Schematic search index must expose subcomponent labels for click precedence"
);
const layeredU20TextMatches = schematicSearchIndex.entries
  .map((entry) => entry.label)
  .filter((label) => /^U20(?:\.\d+)?$/.test(label));
assert(
  layeredU20TextMatches.filter((label) => label === "U20").length === 1,
  "Schematic search index must contain exactly one real U20 text label"
);
assert(
  !layeredU20TextMatches.some((label) => /^U20\.\d+$/.test(label)),
  "Schematic search index must not include U20 pin overlay labels"
);

const referenceIndex = await getJson("/api/v1/downloads");
const files = [
  ...referenceIndex.manuals,
  ...referenceIndex.component_downloads.flatMap((component) => component.downloads),
];
assert(files.length === 20, "Expected two manuals, two ROMs and eight pairs of GAL files");
for (const file of files) {
  const local = "/assets/" + file.path.split("/").map(encodeURIComponent).join("/");
  assert(file.source_url.startsWith("https://downloads.reactivemicro.com/"), file.title);
  assert(file.asset_url === file.source_url, file.title);
  assert(file.source_url.endsWith(file.path.startsWith("reference/manuals/") ? ".pdf" : "/"),
    `Link ${file.title} to its folder, not to the file`);
  assert(await getStatus(local) === 404, `Unexpected local download for ${file.title}`);
  assert(await responseStatus(local, { method: "HEAD" }) === 404, file.title);
}
const drawing = referenceIndex.source_artifacts.find((row) => row.artifact_type === "schematic_pdf");
assert(drawing.source_url.startsWith("https://downloads.reactivemicro.com/"), "Missing original schematic");
assert(html.includes(drawing.source_url), "Missing About link to the original schematic");
assert(await getStatus("/assets/schematic/source.pdf") === 404, "Unexpected local schematic PDF");
assert(await responseStatus("/assets/schematic/source.pdf", { method: "HEAD" }) === 404, "Unexpected PDF HEAD");

for (const [name, terms] of [
  ["THIRD_PARTY_NOTICES.md", ["Henry S. Courbis", "Geoff Body", "prior written consent"]],
  ["software-licenses.txt", ["Infrae", "Secret Labs AB", "Independent JPEG Group", "KiCad Libraries License"]],
  ["development-licenses.txt", ["resvg-py", "tiny-skia", "eslint@", "stylelint@"]],
]) {
  const path = "/assets/" + name;
  assert(html.includes(`href="${path}"`), `Missing link to ${name}`);
  const body = await getText(path);
  assert(terms.every((term) => body.includes(term)), `Incomplete notices in ${name}`);
}

const robotsTxt = await getText("/robots.txt");
assert(robotsTxt.includes("User-agent"), "robots.txt must load as text");
await headOk("/");
await headOk("/robots.txt", robotsTxt.length);
await headOk("/assets/schematic/TWGS_schematic.runtime.svg", runtimeSchematicSvg.length);
await headOk("/api/status");
assert((await responseStatus("/does-not-exist")) === 404, "Unknown GET route must return 404");
assert(
  (await responseStatus("/does-not-exist", { method: "HEAD" })) === 404,
  "Unknown HEAD route must return 404"
);
assert((await responseStatus("/mcp")) === 405, "MCP GET route must advertise POST-only behavior");
assert(
  (await responseStatus("/mcp", { method: "OPTIONS" })) === 204,
  "MCP OPTIONS preflight must succeed"
);
assert(
  (await responseStatus("/assets/schematic/TWGS_schematic.runtime.svg", { method: "OPTIONS" })) ===
    204,
  "Asset OPTIONS preflight must succeed"
);
assert(
  (await responseStatus("/api/v1/widget-log", { method: "OPTIONS" })) === 204,
  "Widget log OPTIONS preflight must succeed"
);
assert(
  (await responseStatus("/api/status", { method: "OPTIONS" })) === 204,
  "API OPTIONS preflight must succeed"
);
assert(
  (await responseStatus("/", { method: "OPTIONS" })) === 405,
  "Non-API OPTIONS must be rejected"
);
assert(
  (await responseStatus("/api/dev/photo-pin-clicker/click", {
    body: "[]",
    headers: { "Content-Type": "application/json" },
    method: "POST",
  })) === 400,
  "Photo pin clicker must reject non-object JSON"
);
assert(
  (await responseStatus("/api/dev/photo-component-clicker/click", {
    body: "[]",
    headers: { "Content-Type": "application/json" },
    method: "POST",
  })) === 400,
  "Photo component clicker must reject non-object JSON"
);
assert(
  (await responseStatus("/api/dev/plcc-clicker/click", {
    body: "[]",
    headers: { "Content-Type": "application/json" },
    method: "POST",
  })) === 400,
  "PLCC clicker must reject non-object JSON"
);
assert(
  (await postStatus("/api/v1/widget-log", { event: "http-smoke" })) === 200,
  "Widget log POST must accept diagnostics"
);

const apiRoot = await getJson("/api/v1");
assert(
  apiRoot.endpoints.includes("/api/v1/netlist"),
  "REST API root must advertise the netlist endpoint"
);
assert(
  apiRoot.endpoints.includes("/api/v1/understanding"),
  "REST API root must advertise the understanding endpoint"
);
assert(
  apiRoot.endpoints.includes("/api/v1/components/{refdes}/footprint"),
  "REST API root must advertise the component footprint endpoint"
);
assert(
  apiRoot.endpoints.includes("/api/v1/components/{refdes}/pins/{pin_number}/photo-positions"),
  "REST API root must advertise the component pin photo-position endpoint"
);
assert(
  apiRoot.endpoints.includes("/api/v1/photo-pin-calibrations"),
  "REST API root must advertise photo pin calibrations"
);
assert(
  apiRoot.endpoints.includes("/api/v1/swapability"),
  "REST API root must advertise the swapability endpoint"
);
assert(apiRoot.help === "/api/v1/help", "REST API root must advertise the help endpoint");
assert(apiRoot.openapi === "/api/v1/openapi", "REST API root must advertise the OpenAPI endpoint");

const apiHelp = await getJson("/api/v1/help");
assert(apiHelp.openapi === "3.1.0", "REST API help must return an OpenAPI 3.1 document");
assert(apiHelp.paths["/api/v1/netlist"], "REST API help must document the netlist endpoint");
assert(
  apiHelp.paths["/api/v1/understanding"],
  "REST API help must document the understanding endpoint"
);
assert(
  apiHelp.paths["/api/v1/components/{refdes}/pins/{pin_number}"],
  "REST API help must document pin detail lookup"
);
assert(
  apiHelp.paths["/api/v1/components/{refdes}/footprint"],
  "REST API help must document component footprint lookup"
);
assert(
  apiHelp.paths["/api/v1/components/{refdes}/pins/{pin_number}/photo-positions"],
  "REST API help must document component pin photo-position lookup"
);
assert(
  apiHelp.paths["/api/v1/photo-pin-calibrations"],
  "REST API help must document photo pin calibrations"
);
assert(
  apiHelp.paths["/api/v1/swapability"],
  "REST API help must document the swapability endpoint"
);
assert(
  apiHelp["x-agent-guidance"]?.some((note) => note.includes("/api/v1/netlist")),
  "REST API help must include agent guidance"
);
assert(
  apiHelp["x-agent-guidance"]?.some(
    (note) =>
      note.includes("Do not ask the user to repeat measurements") && note.includes("baseline facts")
  ),
  "REST API help must include no-repeat measurement guidance"
);

const apiUnderstanding = await getJson("/api/v1/understanding");
assert(
  apiUnderstanding.schema === "twgs-understanding-v1",
  "REST API understanding endpoint must expose a schema marker"
);
assert(
  Array.isArray(apiUnderstanding.understanding),
  "REST API understanding endpoint must return an understanding array"
);

const apiSwapability = await getJson("/api/v1/swapability?easy_only=1");
assert(
  apiSwapability.schema === "twgs-workbench-swapability-v1",
  "REST API swapability endpoint must expose a schema marker"
);
assert(
  apiSwapability.components.some((row) => row.refdes === "U29" && row.swapability === "socketed"),
  "REST API swapability endpoint must list U29 as socketed in easy-only mode"
);

const apiU20 = await getJson("/api/v1/components/U20");
assert(apiU20.component.refdes === "U20", "REST API component detail must return U20");
assert(apiU20.specs.family_or_type === "74HCT573D", "REST API component detail must expose specs");
assert(
  apiU20.pins.some((pin) => pin.pin_number === "13" && pin.net_display_name === "DS1"),
  "REST API component detail must expose U20.13 as DS1"
);
assert(
  apiU20.footprint?.schema === "twgs-component-footprint-v1",
  "REST API component detail must include the footprint payload"
);

const apiU15Footprint = await getJson("/api/v1/components/U15/footprint");
assert(
  apiU15Footprint.source?.kicad_footprint === "PLCC-44",
  "U15 component-side footprint must use the PLCC package footprint"
);
assert(
  apiU15Footprint.views?.map((view) => view.view).join(",") === "component_side,solder_side",
  "Through-hole/socketed U15 footprint must expose component and solder side views"
);
assert(
  apiU15Footprint.views?.[0]?.source?.kicad_footprint === "PLCC-44",
  "U15 component-side view must identify the PLCC package footprint"
);
assert(
  apiU15Footprint.views?.[1]?.source?.kicad_footprint === "PLCC-44_THT-Socket",
  "U15 solder-side view must use the through-hole PLCC socket footprint"
);
assert(
  apiU15Footprint.views?.[1]?.mirrored === true,
  "U15 solder-side footprint must be mirrored from the through-hole socket footprint"
);
assert(
  apiU15Footprint.views?.[0]?.svg.includes('data-pin-number="1"'),
  "U15 component-side SVG must render numbered pads"
);
assert(
  apiU15Footprint.views?.[0]?.svg.includes('tabindex="0"'),
  "U15 component-side SVG pads must be keyboard-focusable"
);
assert(
  apiU15Footprint.views?.[0]?.svg.includes(".fp-pad.is-pin-selected"),
  "U15 component-side SVG pads must expose selected-pin styling"
);
const apiU59FootprintCors = await getResponse("/api/v1/components/U59/footprint", {
  headers: {
    Origin: "https://widget-example.web-sandbox.oaiusercontent.com",
  },
});
assert(
  apiU59FootprintCors.headers.get("access-control-allow-origin") === "*",
  "Footprint API must be readable from the ChatGPT widget sandbox"
);
const apiU59FootprintOptions = await fetch(`${baseUrl}/api/v1/components/U59/footprint`, {
  method: "OPTIONS",
  headers: {
    Origin: "https://widget-example.web-sandbox.oaiusercontent.com",
  },
});
assert(apiU59FootprintOptions.status === 204, "Footprint API must allow CORS preflight");
assert(
  apiU59FootprintOptions.headers.get("access-control-allow-methods")?.includes("GET"),
  "Footprint API preflight must allow GET"
);
const pinClickerQueue = await getJson("/api/dev/photo-pin-clicker/queue?photo_id=1");
assert(
  pinClickerQueue.schema === "twgs-photo-pin-clicker-v1",
  "Photo pin clicker queue schema is wrong"
);
assert(
  pinClickerQueue.photo?.view_name === "front",
  "Photo pin clicker queue must select the requested front photo"
);
assert(
  Array.isArray(pinClickerQueue.items) && pinClickerQueue.items.length > 0,
  "Photo pin clicker queue must expose click targets"
);
assert(
  pinClickerQueue.items.some(
    (item) => item.refdes === "U15" && item.pin1?.x && item.target?.pin_number
  ),
  "Photo pin clicker queue must derive U15 opposite-pin target data from footprint geometry"
);
const photoComponentClickerQueue = await getJson(
  "/api/dev/photo-component-clicker/queue?photo_id=5"
);
assert(
  photoComponentClickerQueue.schema === "twgs-photo-component-clicker-v1",
  "Photo component clicker queue schema is wrong"
);
assert(
  photoComponentClickerQueue.photo?.view_name === "cache_board_back",
  "Photo component clicker queue must select the requested cache-board back photo"
);
assert(
  photoComponentClickerQueue.scratch_path === ".tmp/photo-component-clicker-clicks.json",
  "Photo component clicker must advertise its scratch JSON path"
);
assert(
  photoComponentClickerQueue.items.some(
    (item) =>
      item.refdes === "ROM" &&
      item.is_through_hole_like === true &&
      item.center?.source_kind === "human" &&
      item.center?.confidence === "confirmed" &&
      hasDerivationStep(item.pin1?.derivation_method, "human_cache_board_body_pin_review_109") &&
      item.target?.pin_number &&
      Object.hasOwn(item.clicks, "box") &&
      Object.hasOwn(item.clicks, "pin1") &&
      Object.hasOwn(item.clicks, "reference_pin")
  ),
  "Photo component clicker queue must expose reviewed cache-board solder-side component targets"
);
const plccClickerHtml = await getText("/plcc-clicker?photo_id=1");
assert(plccClickerHtml.includes("PLCC Edge Clicker"), "Temporary PLCC edge clicker page must load");
assert(
  plccClickerHtml.includes("/api/dev/plcc-clicker/queue") &&
    plccClickerHtml.includes("/api/dev/plcc-clicker/click"),
  "PLCC edge clicker must load target queues and scratch-save clicks"
);
const plccClickerQueue = await getJson("/api/dev/plcc-clicker/queue?photo_id=1");
assert(
  plccClickerQueue.schema === "twgs-plcc-edge-clicker-v1",
  "PLCC edge clicker queue schema is wrong"
);
assert(
  plccClickerQueue.scratch_path === ".tmp/plcc-edge-clicker-clicks.json",
  "PLCC edge clicker must advertise its scratch JSON path"
);
assert(
  plccClickerQueue.items.some(
    (item) =>
      item.refdes === "U15" &&
      item.footprint_view === "component_side" &&
      item.package_family === "PLCC" &&
      Array.isArray(item.points) &&
      item.points.length === 8 &&
      item.points.some((point) => point.key === "top_start") &&
      item.points.some((point) => point.key === "left_end")
  ),
  "PLCC edge clicker queue must expose eight U15 front-photo edge anchors"
);

const apiU20Pin13 = await getJson("/api/v1/components/U20/pins/13");
assert(apiU20Pin13.pin.net_display_name === "DS1", "REST API pin detail must expose the pin net");
assert(
  Array.isArray(apiU20Pin13.photo_positions),
  "REST API pin detail must include photo positions"
);
assert(
  apiU20Pin13.connections.some((pin) => pin.refdes === "U57" && pin.pin_number === "13"),
  "REST API pin detail must expose same-net connections"
);

const apiJ1Pin40 = await getJson("/api/v1/components/J1/pins/40");
assert(apiJ1Pin40.pin.net_display_name === "GND", "J1.40 must display as connected to GND");
assert(apiJ1Pin40.pin.connected_to_gnd === true, "J1.40 must expose connected_to_gnd");
assert(apiJ1Pin40.pin.connected_to_5v === false, "J1.40 must not expose a +5V connection");
const apiGndRail = await getJson("/api/v1/power-rails/GND");
assert(apiGndRail.power_rail.pins.includes("J1.40"), "GND rail aggregate must include J1.40");
const api5vRail = await getJson("/api/v1/power-rails/%2B5V");
assert(api5vRail.power_rail.pins.includes("J1.3"), "+5V rail aggregate must include J1.3");

const apiU15Pin23PhotoPositions = await getJson("/api/v1/components/U15/pins/23/photo-positions");
assert(
  apiU15Pin23PhotoPositions.schema === "twgs-component-photo-pin-positions-v1",
  "REST API pin photo-position endpoint must expose a schema marker"
);
assert(
  apiU15Pin23PhotoPositions.positions.some(
    (row) =>
      row.view_name === "front" &&
      row.source_kind === "derived" &&
      row.confidence === "high" &&
      row.reference_pin_number === "edge_anchors" &&
      hasDerivationStep(row.derivation_method, "plcc_edge_anchor_projection_120")
  ),
  "U15.23 must have an edge-anchor-derived front-photo pin position"
);
assert(
  apiU15Pin23PhotoPositions.calibrations.some(
    (row) =>
      row.view_name === "front" &&
      row.footprint_view === "component_side" &&
      row.reference_pin?.pin_number === "23" &&
      row.pad_geometry?.photo_pin_shape === "lead_ring"
  ),
  "U15.23 photo positions must include the front PLCC calibration context"
);
const apiU15Pin24PhotoPositions = await getJson("/api/v1/components/U15/pins/24/photo-positions");
assert(
  apiU15Pin24PhotoPositions.positions.some(
    (row) =>
      row.view_name === "back" &&
      row.footprint_view === "solder_side" &&
      row.source_kind === "derived" &&
      row.confidence === "high" &&
      row.reference_pin_number === "socket_edge_anchors" &&
      hasDerivationStep(row.derivation_method, "plcc_socket_footprint_affine_121")
  ),
  "U15.24 must have a socket-footprint-derived solder-side back-photo pin position"
);
const apiPlccCalibrations = await getJson("/api/v1/photo-pin-calibrations?component=U15");
assert(
  apiPlccCalibrations.schema === "twgs-photo-pin-calibrations-v1",
  "Photo pin calibration endpoint must expose a schema marker"
);
assert(
  apiPlccCalibrations.calibrations.some(
    (row) =>
      row.view_name === "back" &&
      row.footprint_view === "solder_side" &&
      row.reference_pin?.pin_number === "24" &&
      row.pad_geometry?.rows_per_side === 2
  ),
  "U15 solder-side PLCC socket calibration must record its reference pin and staggered rows"
);

const apiDs1 = await getJson("/api/v1/nets/DS1");
assert(
  apiDs1.net.participant_rows.some((pin) => pin.refdes === "U20" && pin.pin_number === "13"),
  "REST API net lookup by name must expose DS1 participants"
);

const apiRom = await getJson("/api/v1/components/ROM");
const romSheet = "/files/Datasheets/U-ICs/Microchip_AT27C256R_256Kbit_32Kx8_OTP_EPROM_20006674A.pdf";
assert(apiRom.specs.datasheet.local_download_url === null, "Unexpected local datasheet link");
assert(apiRom.component.datasheet_link_url.startsWith("https://ww1.microchip.com/"), "Missing ROM source");
assert(await getStatus(romSheet) === 404, "Local datasheet should be unavailable");
assert(await responseStatus(romSheet, { method: "HEAD" }) === 404, "Unexpected datasheet HEAD");
assert(
  apiRom.downloads.some((download) => download.title.includes("TWGS1.8S")),
  "REST API component detail must expose ROM downloads"
);

const apiGal = await getJson("/api/v1/components/U28");
assert(
  apiGal.downloads.some((download) => download.path.endsWith(".jed")),
  "REST API component detail must expose GAL JEDEC downloads"
);

const apiNetlist = await getJson("/api/v1/netlist");
assert(
  apiNetlist.schema === "twgs-workbench-netlist-v1",
  "REST API netlist must expose a schema marker"
);
assert(apiNetlist.components.length > 100, "REST API netlist must include components");
assert(apiNetlist.nets.length > 100, "REST API netlist must include nets");
assert(apiNetlist.no_connects.length >= 30, "REST API netlist must include no-connect pins");

const mcpTools = await postJson("/mcp", {
  jsonrpc: "2.0",
  id: 1,
  method: "tools/list",
  params: {},
});
assert(mcpTools.jsonrpc === "2.0", "MCP endpoint must return a JSON-RPC response");
assert(
  mcpTools.result.tools.some((tool) => tool.name === "get_visual_targets"),
  "MCP endpoint must expose visual target tools"
);
assert(
  mcpTools.result.tools.some((tool) => tool.name === "get_understanding"),
  "MCP endpoint must expose understanding tools"
);
assert(
  mcpTools.result.tools.some((tool) => tool.name === "get_power_rail"),
  "MCP endpoint must expose aggregate +5V/GND lookup"
);
assert(
  mcpTools.result.tools.some((tool) => tool.name === "open_workbench_widget"),
  "MCP endpoint must expose the ChatGPT widget render tool"
);
assert(
  mcpTools.result.tools.some((tool) => tool.name === "open_workbench_widget_v26_native"),
  "MCP endpoint must keep the v26 native widget compatibility tool"
);
assert(
  mcpTools.result.tools.some((tool) => tool.name === "open_workbench_widget_v27_shared_markers"),
  "MCP endpoint must expose the current v27 shared-marker widget tool"
);
assert(
  mcpTools.result.tools.find((tool) => tool.name === "open_workbench_widget")?._meta?.[
    "openai/outputTemplate"
  ],
  "ChatGPT widget render tool must advertise an output template"
);
assert(
  mcpTools.result.tools.every((tool) => tool.annotations?.readOnlyHint === true),
  "MCP endpoint tools must be marked read-only"
);
const widgetUri = mcpTools.result.tools.find((tool) => tool.name === "open_workbench_widget")
  ?._meta?.["openai/outputTemplate"];
const mcpResources = await postJson("/mcp", {
  jsonrpc: "2.0",
  id: 2,
  method: "resources/list",
  params: {},
});
assert(
  mcpResources.result.resources.some((resource) => resource.uri === widgetUri),
  "MCP endpoint must list the ChatGPT widget resource"
);
const mcpWidget = await postJson("/mcp", {
  jsonrpc: "2.0",
  id: 3,
  method: "resources/read",
  params: { uri: widgetUri },
});
assert(
  mcpWidget.result.contents[0].mimeType === "text/html;profile=mcp-app",
  "MCP widget resource must use the MCP app HTML mime type"
);
const widgetHtml = mcpWidget.result.contents[0].text;
assert(
  widgetUri.includes("v27-shared-markers"),
  `MCP widget URI must advertise the current shared-marker widget: ${widgetUri}`
);
assert(
  widgetHtml.includes('id="widgetVersion">v27</span>'),
  "MCP widget must expose one compact v27 version badge"
);
assert(
  !widgetHtml.includes('id="workbenchFrame"'),
  "MCP widget must not depend on an iframe that ChatGPT's widget sandbox does not load"
);
assert(widgetHtml.includes("overview-grid"), "MCP widget must include its native overview grid");
assert(widgetHtml.includes("overview-tile"), "MCP widget must include clickable overview tiles");
assert(
  widgetHtml.includes("schematic-preview"),
  "MCP widget schematic preview must render natively inside the sandbox"
);
assert(
  !widgetHtml.includes("TWGS_schematic.widget.svg"),
  "MCP widget must not load the full schematic SVG preview"
);
assert(
  widgetHtml.includes("TWGS_schematic.widget.jpg"),
  "MCP widget must use the lightweight widget schematic asset"
);
assert(
  widgetHtml.includes("TwgsPhotoMarkers") &&
    widgetHtml.includes("photoAssetFromRow") &&
    widgetHtml.includes("loadBoardPhotos") &&
    widgetHtml.includes("/api/board-photos"),
  "MCP widget must use the shared photo marker renderer and API-backed photo metadata"
);
assert(!widgetHtml.includes("photoAssets"), "MCP widget must not hard-code photo metadata");
assert(!widgetHtml.includes("bboxFromRow"), "MCP widget must not duplicate body-box conversion");
assert(!widgetHtml.includes("markerGroup"), "MCP widget must not duplicate marker drawing");
assert(!widgetHtml.includes("photoSvg"), "MCP widget must not use a separate SVG photo renderer");
assert(!widgetHtml.includes("data:image/"), "MCP widget resource must not inline large image data");
assert(!widgetHtml.includes(";base64,"), "MCP widget resource must not inline base64 payloads");
assert(
  widgetHtml.includes('target="twgs-workbench"'),
  "MCP widget external links must target the reusable workbench window"
);
assert(
  !widgetHtml.includes('id="viewerStage"'),
  "MCP widget must not ship the legacy pan/zoom viewer stage"
);
assert(
  !widgetHtml.includes('id="loadVector"'),
  "MCP widget must not ship the legacy vector-load button"
);
assert(
  !widgetHtml.includes('data-tab="schematic"'),
  "MCP widget must not ship the legacy tabbed mini-workbench"
);

const mcpU59Overview = await postJson("/mcp", {
  jsonrpc: "2.0",
  id: 4,
  method: "tools/call",
  params: {
    name: "show_twgs_workbench",
    arguments: { target: "Please use TWFS-Workbench Dev to show me information about U59" },
  },
});
const u59Widget = mcpU59Overview.result.structuredContent;
assert(
  u59Widget.widget_version === "v27-shared-markers",
  `U59 widget call returned unexpected widget version: ${u59Widget.widget_version}`
);
assert(
  u59Widget.widget_uri === widgetUri,
  "U59 widget call must point at the current widget resource URI"
);
assert(
  u59Widget.initial_view === "components",
  "Information-about-component prompt must open the Components overview tab"
);
assert(u59Widget.workbench_url, "U59 widget call must include a direct workbench base URL");
assert(
  u59Widget.workbench_deep_link === "/#tab=tables&table=components&component=U59",
  `U59 widget call must point the embedded workbench at U59 component detail: ${u59Widget.workbench_deep_link}`
);
assert(
  u59Widget.workbench_href?.endsWith("/#tab=tables&table=components&component=U59"),
  `U59 widget call must include an absolute embedded workbench href: ${u59Widget.workbench_href}`
);
assert(
  u59Widget.resolved_targets?.some((target) => target.components?.includes("U59")),
  "U59 widget call must resolve natural wording to component U59"
);
assert(
  u59Widget.targets?.some((target) => target.refdes === "U59"),
  "U59 widget call must fetch the U59 visual target payload"
);
const serializedU59Widget = JSON.stringify(u59Widget);
assert(
  !serializedU59Widget.includes("data:image/"),
  "U59 widget tool result must not inline image data"
);
assert(
  !serializedU59Widget.includes(";base64,"),
  "U59 widget tool result must not inline base64 payloads"
);
assert(
  !("footprint_targets" in u59Widget),
  "U59 widget result must not advertise widget-only footprint fetch targets"
);

const debugU59Widget = await getText("/debug/widget?component=U59&view=components");
assert(
  debugU59Widget.includes('"initial_view": "components"'),
  "Browser debug widget must honor the requested Components tab"
);
assert(
  debugU59Widget.includes('"refdes": "U59"'),
  "Browser debug widget must serialize the U59 visual target"
);
assert(
  debugU59Widget.includes("overview-grid"),
  "Browser debug widget must render the native overview grid"
);
assert(
  debugU59Widget.includes('"workbench_deep_link": "/#tab=tables&table=components&component=U59"'),
  "Browser debug widget must serialize the U59 workbench route"
);
assert(
  !debugU59Widget.includes("TWGS_schematic.widget.svg"),
  "Browser debug widget must not load the full schematic SVG preview"
);
assert(
  debugU59Widget.includes("/api/v1/components/${encodeURIComponent(refdes)}/footprint"),
  "Browser debug widget must fetch footprints through the canonical component endpoint"
);
assert(
  debugU59Widget.includes("/assets/photos/"),
  "Browser debug widget must reference canonical app photo assets"
);
assert(
  debugU59Widget.includes('"board_photos"'),
  "Browser debug widget must serialize the canonical board photo catalog"
);
assert(
  debugU59Widget.includes("/#tab=tables") && debugU59Widget.includes("component=U59"),
  "Browser debug widget must include the canonical U59 component-table route"
);
assert(!debugU59Widget.includes("data:image/"), "Browser debug widget must not inline image data");
assert(
  !debugU59Widget.includes(";base64,"),
  "Browser debug widget must not inline base64 payloads"
);

const repairGuide = await getJson("/api/repair-guide");
assert(repairGuide.title === "Repair Guide", "Repair Guide API must expose a title");
assert(
  repairGuide.sources.some((source) => source.id === "rm_wiki"),
  "Repair Guide must record ReActiveMicro wiki provenance"
);
assert(
  repairGuide.validation_states.some((state) => state.id === "needs_board_validation"),
  "Repair Guide must explain validation states"
);
assert(
  repairGuide.symptoms.some((symptom) => symptom.id === "no_boot_black_screen"),
  "Repair Guide must include a no-boot symptom"
);
assert(
  repairGuide.subsystems.some((subsystem) => subsystem.id === "cache_board"),
  "Repair Guide must include a cache-board subsystem"
);
assert(
  repairGuide.known_validation_traps.some((trap) => trap.title.includes("32k cache trace-cut")),
  "Repair Guide must retain the known trace-cut validation trap"
);

const schematicNetDryRun = await getJson("/api/schematic-net-dry-run");
assert(
  schematicNetDryRun.summary?.wire_group_count > 0,
  "Schematic net dry run has no wire groups"
);
assert(Array.isArray(schematicNetDryRun.groups), "Schematic net dry run groups are not an array");
assert(
  Array.isArray(schematicNetDryRun.segments),
  "Schematic net dry run segments are not an array"
);
assert(
  Array.isArray(schematicNetDryRun.component_symbol_shapes),
  "Schematic net dry run must expose precise red component symbol shapes"
);
const u15SymbolShape = schematicNetDryRun.component_symbol_shapes.find(
  (row) => row.refdes === "U15"
);
assert(
  u15SymbolShape?.segment_count > 0,
  "U15 schematic symbol shape must include red vector segments"
);
assert(
  html.includes("symbol_shape_segments") && html.includes("schematicSymbolShapeForPosition"),
  "Schematic component navigation must prefer precise red symbol geometry over label boxes"
);
assert(
  !html.includes('circle.setAttribute("r", "8")'),
  "Schematic component markers must not fall back to circle/crosshair-style point markers"
);
assert(
  html.includes("schematicNetAuthoritativeGroupSignals"),
  "Schematic net selection must distinguish local/tap signals from DB-only candidates"
);
assert(
  html.includes("schematicNetExpandStaticMates"),
  "Schematic net selection must expand over static connector/jumper mates"
);
assert(
  html.includes("schematicNetStaticMateColorKey"),
  "Schematic net static connector/jumper mates must share one highlight color key"
);
assert(
  html.includes("schematicNetWorkbenchColorKey") &&
    html.includes("rebuildSchematicNetColorKeys") &&
    html.indexOf("const workbenchKey = schematicNetState.colorKeyByGroupId") <
      html.indexOf("const staticMateKey = schematicNetStaticMateColorKey(group)"),
  "Schematic net overlay colors must prefer the matched workbench net before local fallback colors"
);
assert(
  html.includes("schematicNetTapPointKey") && html.includes("entry.tapPoints.size < 2"),
  "Schematic bus signal overlay must count unique physical tap points, not duplicate split-wire rows"
);
assert(
  !html.includes("schematic-net-static-mate"),
  "Schematic net static connector mates must not be rendered as synthetic overlay lines"
);
const schematicGroupsById = new Map(
  schematicNetDryRun.groups.map((group) => [group.group_id, group])
);
const schematicBusTaps = schematicNetDryRun.bus_tap_candidates || [];
const schematicStaticMates = schematicNetDryRun.static_connector_mates || [];
const duplicateCpuPh2CrossingTaps = schematicBusTaps.filter(
  (tap) =>
    tap.bus_group_id === "B0006" &&
    tap.wire_group_id === "N0178" &&
    tap.inferred_signal_label === "CPU_PH2"
);
assert(
  duplicateCpuPh2CrossingTaps.length === 0,
  "CPU_PH2 split-wire crossing on B0006 must be reported as a crossing, not as duplicate bus taps"
);
function staticMateFor(fromPin, toPin) {
  return schematicStaticMates.find((mate) => mate.from_pin === fromPin && mate.to_pin === toPin);
}
[
  ["J6", "H3"],
  ["J4", "H2"],
  ["J3", "H1"],
].forEach(([fromRefdes, toRefdes]) => {
  for (let pin = 1; pin <= 20; pin += 1) {
    const mate = staticMateFor(`${fromRefdes}.${pin}`, `${toRefdes}.${pin}`);
    assert(mate, `${fromRefdes}.${pin} must statically mate to ${toRefdes}.${pin}`);
    assert(mate.from_group_id, `${fromRefdes}.${pin} static mate must have a source group`);
    assert(mate.to_group_id, `${toRefdes}.${pin} static mate must have a target group`);
    assert(
      mate.group_status === "linked_groups" || mate.group_status === "same_group",
      `${fromRefdes}.${pin}-${toRefdes}.${pin} must link detected groups`
    );
  }
});
assert(staticMateFor("U28.12", "U44.2"), "U28.12 must statically mate to U44.2");
assert(
  staticMateFor("J6.2", "H3.2").status === "linked",
  "J6.2-H3.2 static assignment must be linked"
);
assert(
  Number.isFinite(Number(staticMateFor("J6.2", "H3.2").from_x)),
  "J6.2-H3.2 must expose a from endpoint coordinate"
);
assert(
  Number.isFinite(Number(staticMateFor("J6.2", "H3.2").to_x)),
  "J6.2-H3.2 must expose a to endpoint coordinate"
);
assert(
  staticMateFor("J3.5", "H1.5").from_group_id !== staticMateFor("J3.6", "H1.6").from_group_id,
  "J3.5/TAG-AL13 must not share the J-side group with J3.6/TAG-AD0"
);
assert(
  staticMateFor("J3.5", "H1.5").to_group_id !== staticMateFor("J3.6", "H1.6").to_group_id,
  "H1.5/TAG-AL13 must not share the H-side group with H1.6/TAG-AD0"
);
const localSignalExceptions = new Set(["MLB", "RDY", "VDA", "VPA", "VPB"]);
function uniqueSignalLabels(labels) {
  return Array.from(
    new Set(
      labels
        .map((label) =>
          String(label || "")
            .trim()
            .toUpperCase()
        )
        .filter(Boolean)
    )
  );
}
function signalLike(label) {
  const value = String(label || "")
    .trim()
    .toUpperCase();
  return value.length >= 2 && /^[~/+]?[A-Z][A-Z0-9_./+-]*$/.test(value);
}
function tapSignals(tap) {
  if (tap.inferred_signal_label) return [tap.inferred_signal_label];
  return [];
}
function wireBusTapSignals(groupId) {
  return uniqueSignalLabels(
    schematicBusTaps
      .filter((tap) => tap.wire_group_id === groupId)
      .flatMap((tap) => tapSignals(tap))
  );
}
function localSignalTextLabels(group) {
  return uniqueSignalLabels(
    (group?.text_candidates || [])
      .filter((row) => {
        const role = row.role || "";
        const value = String(row.text || "")
          .trim()
          .toUpperCase();
        const bareValue = value.replace(/^[~/]/, "");
        if (!["signal_label", "power_label", "component_text"].includes(role)) return false;
        if (
          role === "component_text" &&
          !bareValue.includes("_") &&
          !localSignalExceptions.has(bareValue)
        )
          return false;
        return signalLike(value);
      })
      .map((row) => row.text)
  );
}
function authoritativeSignals(group) {
  const tapLabels = wireBusTapSignals(group?.group_id || "");
  if (tapLabels.length) return tapLabels;
  return localSignalTextLabels(group);
}
const selGsRelatedWireIds = new Set(
  schematicNetDryRun.groups
    .filter((group) => group.kind === "wire")
    .filter((group) => authoritativeSignals(group).includes("SEL_GS_PH2"))
    .map((group) => group.group_id)
);
schematicBusTaps
  .filter((tap) => tapSignals(tap).includes("SEL_GS_PH2"))
  .forEach((tap) => selGsRelatedWireIds.add(tap.wire_group_id));
assert(selGsRelatedWireIds.has("N0319"), "SEL_GS_PH2 must keep the J1/J5 bus tap wire N0319");
assert(
  selGsRelatedWireIds.has("N0356"),
  "SEL_GS_PH2 must keep the second qualified bus tap wire N0356"
);
assert(!selGsRelatedWireIds.has("N0178"), "SEL_GS_PH2 selection must not include CPU_PH2");
const u35aPin6WireIds = schematicNetDryRun.groups
  .filter((group) => group.kind === "wire")
  .filter((group) =>
    (group.pin_candidates || []).some(
      (row) => row.refdes === "U35" && row.symbol_label === "U35A" && String(row.pin_number) === "6"
    )
  )
  .map((group) => group.group_id);
assert(u35aPin6WireIds.length > 0, "U35A pin 6 must remain findable in schematic extraction");
u35aPin6WireIds.forEach((groupId) => {
  assert(
    !selGsRelatedWireIds.has(groupId),
    `SEL_GS_PH2 selection must not include U35A pin 6 group ${groupId}`
  );
  assert(
    authoritativeSignals(schematicGroupsById.get(groupId)).length === 0,
    `U35A pin 6 group ${groupId} must not get a DB-only authoritative signal`
  );
});
const clrCacheWireIds = schematicNetDryRun.groups
  .filter((group) => group.kind === "wire")
  .filter((group) => authoritativeSignals(group).includes("~CLR_CACHE"))
  .map((group) => group.group_id);
assert(clrCacheWireIds.length > 0, "~CLR_CACHE must remain a local schematic signal");
clrCacheWireIds.forEach((groupId) => {
  assert(
    !selGsRelatedWireIds.has(groupId),
    `SEL_GS_PH2 selection must not include ~CLR_CACHE group ${groupId}`
  );
});

const status = await getJson("/api/status");
assert(/^\d+\.\d+\.\d+$/.test(status.webapp_version), `Unexpected webapp version: ${status.webapp_version}`);
assert(apiHelp.info.version === status.webapp_version, "The API must report the version of the workbench");
assert(status.foreign_key_ok === true, "Database foreign key check is not OK");
assert(status.mutations_enabled === false, "Mutation endpoints must default to disabled");
assert(
  String(status.schema?.version || "") === "001_workbench",
  `Unexpected schema version: ${status.schema?.version}`
);
assert(!("connection_claims" in status.counts), "Status counts must not expose connection_claims");
assert(!("human_decisions" in status.counts), "Status counts must not expose human_decisions");
assert(status.counts.pin_truth > 0, "Pin truth count must survive SSOT migration");
assert(!("pin_locks" in status.counts), "Pin locks must not be exposed");
assert(status.counts.component_photo_pin1_positions > 0, "Photo Pin 1 marker rows must be present");
assert(
  status.counts.component_photo_pin_positions >= 3315,
  "Derived photo pin position rows must be present"
);
assert((await getStatus("/api/review-queue")) === 404, "Review queue endpoint must be removed");
assert(
  (await getStatus("/api/missing-pin-truth")) === 404,
  "Missing pin truth endpoint must be removed"
);
assert(
  (await postStatus("/api/component-photo-position", {
    refdes: "U1",
    photo_id: 1,
    x: 0.5,
    y: 0.5,
  })) === 405,
  "Photo marker writes must be disabled"
);
assert(
  (await postStatus("/api/component-photo-position/remove", { refdes: "U1", photo_id: 1 })) === 405,
  "Photo marker removal must be disabled"
);
assert(
  (await postStatus("/api/component-pin1-orientation", { refdes: "U1" })) === 405,
  "Photo Pin 1 writes must be disabled"
);
assert(
  (await postStatus("/api/component-schematic-position", {
    refdes: "U1",
    occurrence_index: 1,
    x: 1,
    y: 1,
  })) === 405,
  "Schematic marker writes must default to disabled"
);
assert(
  (await postStatus("/api/component-schematic-position/remove", {
    refdes: "U1",
    occurrence_index: 1,
  })) === 405,
  "Schematic marker removal must default to disabled"
);

const photoAssignments = await getJson("/api/component-photo-assignments");
assert(
  Array.isArray(photoAssignments.assignments),
  "Photo assignment payload is not an assignment array"
);
const frontExposedAssignments = photoAssignments.assignments.filter(
  (row) => row.view_name === "front_exposed"
);
const cacheBoardRefs = new Set([
  "CB_C1",
  "CB_C2",
  "CB_C3",
  "CB_C4",
  "CB_C5",
  "DATA",
  "H1",
  "H2",
  "H3",
  "ROM",
  "TAG1",
  "TAG2",
]);
assert(
  frontExposedAssignments.length === 120,
  `front_exposed assignment count is wrong: ${frontExposedAssignments.length}`
);
assert(
  frontExposedAssignments.every((row) => !cacheBoardRefs.has(row.refdes)),
  "front_exposed must not include cache-board components"
);
for (const refdes of ["U1", "J1", "J3", "J4", "J6", "R14", "U64"]) {
  assert(
    frontExposedAssignments.some((row) => row.refdes === refdes),
    `${refdes} must be assigned to front_exposed`
  );
}
assert(
  !photoAssignments.assignments.some(
    (row) => row.refdes === "R14" && row.view_name === "cache_board_front"
  ),
  "R14 must not be assigned to cache_board_front"
);
for (const refdes of ["R17", "R30", "U1", "U20", "U64"]) {
  assert(
    !photoAssignments.assignments.some((row) => row.refdes === refdes && row.view_name === "back"),
    `${refdes} is a front-side SMD component and must not be mirrored onto the back photo`
  );
}
const photoPositions = await getJson("/api/component-photo-positions");
assert(Array.isArray(photoPositions.positions), "Photo positions payload is not a positions array");
const photoPin1Positions = await getJson("/api/component-photo-pin1-positions");
assert(
  Array.isArray(photoPin1Positions.positions),
  "Photo Pin 1 positions payload is not a positions array"
);
const photoPin1Keys = new Set(
  photoPin1Positions.positions.map((row) => `${Number(row.photo_id)}:${row.refdes}`)
);
const photoMarkersWithoutPin1 = photoPositions.positions.filter(
  (row) => !photoPin1Keys.has(`${Number(row.photo_id)}:${row.refdes}`)
);
assert(
  photoMarkersWithoutPin1.every((row) => row.category === "trace_cut"),
  `Only trace cuts may lack Pin 1 markers: ${photoMarkersWithoutPin1.map((row) => `${row.refdes}:${row.category || ""}`).join(", ")}`
);
assert(
  photoPin1Positions.positions.length + photoMarkersWithoutPin1.length ===
    photoPositions.positions.length,
  `Photo Pin 1 position coverage is inconsistent: ${photoPin1Positions.positions.length} + ${photoMarkersWithoutPin1.length} != ${photoPositions.positions.length}`
);
const reviewedFrontExposedPositions = photoPositions.positions.filter(
  (row) => row.view_name === "front_exposed"
);
function confirmedVisualPosition(row) {
  return (
    row &&
    row.confidence === "confirmed" &&
    ["human", "derived"].includes(row.source_kind) &&
    row.visual_geometry_source === "component_photo_positions"
  );
}
assert(
  reviewedFrontExposedPositions.length === 120 &&
    reviewedFrontExposedPositions.every((row) => confirmedVisualPosition(row)),
  `front_exposed reviewed marker state is wrong: ${reviewedFrontExposedPositions.length}`
);
function photoPosition(viewName, refdes) {
  return photoPositions.positions.find(
    (row) => row.view_name === viewName && row.refdes === refdes
  );
}
function photoPin1Position(viewName, refdes) {
  return photoPin1Positions.positions.find(
    (row) => row.view_name === viewName && row.refdes === refdes
  );
}
const u15BackPosition = photoPosition("back", "U15");
assert(
  u15BackPosition,
  "U15 must have a mirrored solder-side footprint marker on the main board back photo"
);
assert(
  confirmedVisualPosition(u15BackPosition),
  "U15 back footprint marker must be marked as a confirmed reviewed visual position"
);
assertNear(u15BackPosition.x, 0.7253787115335666, "U15 back marker x");
assertNear(u15BackPosition.y, 0.3864974456730984, "U15 back marker y");
const u15BackPin1 = photoPin1Position("back", "U15");
assert(
  u15BackPin1,
  "U15 must have a mirrored solder-side Pin 1 marker on the main board back photo"
);
assert(
  u15BackPin1.anchor === "arrow_180" &&
    u15BackPin1.confidence === "confirmed" &&
    u15BackPin1.source_kind === "human" &&
    hasDerivationStep(u15BackPin1.derivation_method, "mirrored_front_solder_side_projection_v1"),
  "U15 back Pin 1 marker must preserve mirrored solder-side provenance after human review"
);
for (const refdes of ["CB_C1", "DATA", "ROM", "TAG1", "TAG2"]) {
  const position = photoPosition("cache_board_back", refdes);
  assert(
    position,
    `${refdes} must have a reviewed solder-side footprint marker on cache_board_back`
  );
  assert(
    confirmedVisualPosition(position),
    `${refdes} cache_board_back marker must be marked as a confirmed visual position`
  );
  const pin1 = photoPin1Position("cache_board_back", refdes);
  assert(pin1, `${refdes} must have a reviewed solder-side Pin 1 marker on cache_board_back`);
  assert(
    pin1.confidence === "confirmed" &&
      pin1.source_kind === "human" &&
      hasDerivationStep(pin1.derivation_method, "human_cache_board_body_pin_review_109"),
    `${refdes} cache_board_back Pin 1 marker must use reviewed cache-board derivation`
  );
}
for (const refdes of ["C6", "C31", "C34"]) {
  for (const viewName of ["front", "front_exposed"]) {
    assert(photoPosition(viewName, refdes), `${refdes} must have a marker on ${viewName}`);
    assert(
      photoPin1Position(viewName, refdes),
      `${refdes} must have a Pin 1 marker on ${viewName}`
    );
  }
}
assertNear(photoPosition("front", "C31").x, 0.9072582689862814, "C31 front marker x");
assertNear(photoPosition("front", "C31").y, 0.7982047297486404, "C31 front marker y");
assertNear(photoPosition("front", "C37").x, 0.9330823776446711, "C37 front marker x");
assertNear(photoPosition("front", "C37").y, 0.30891757262690356, "C37 front marker y");
assertNear(
  photoPosition("front_exposed", "C38").x,
  0.971461155979197,
  "C38 front_exposed marker x"
);
assertNear(
  photoPosition("front_exposed", "C38").y,
  0.838092159768002,
  "C38 front_exposed marker y"
);
assertNear(photoPin1Position("front", "C31").x, 0.8952725316930947, "C31 front Pin 1 x");
assertNear(
  photoPin1Position("front_exposed", "C37").y,
  0.3483793972515299,
  "C37 front_exposed Pin 1 y"
);
assert(confirmedVisualPosition(photoPosition("front", "C6")), "C6 front marker must be confirmed");
assertNear(photoPin1Position("front", "C6").x, 0.144218672431925, "C6 front Pin 1 x");
assertNear(photoPin1Position("front", "C6").y, 0.621975701500866, "C6 front Pin 1 y");
assert(
  photoPin1Position("front", "U10").anchor === "arrow_270",
  "U10 front Pin 1 photo marker must use the reviewed arrow anchor"
);
const galRefs = ["U28", "U29", "U38", "U39", "U41", "U42", "U43", "U44"];
for (const viewName of ["front", "front_exposed"]) {
  for (const refdes of galRefs) {
    const position = photoPosition(viewName, refdes);
    assert(position, `Missing ${refdes} GAL photo position for ${viewName}`);
    assert(
      confirmedVisualPosition(position),
      `${refdes} GAL marker must be confirmed on ${viewName}`
    );
  }
}
const humanReviewedFrontGalClicks = new Map([
  ["U28", { x: 0.7909784329867473, y: 0.14921494172640037 }],
  ["U29", { x: 0.7916230265172399, y: 0.273149454546585 }],
  ["U38", { x: 0.8056612277901292, y: 0.4858579509291227 }],
  ["U39", { x: 0.9215698917427542, y: 0.4826250825613222 }],
  ["U41", { x: 0.8072871295229305, y: 0.609445827057518 }],
  ["U42", { x: 0.9214252112561767, y: 0.618868645356291 }],
  ["U43", { x: 0.8067557951944095, y: 0.7346953165479231 }],
  ["U44", { x: 0.9234743051461448, y: 0.7323857936139806 }],
]);
for (const [refdes, expected] of humanReviewedFrontGalClicks.entries()) {
  const position = photoPosition("front", refdes);
  assert(position, `Missing human-reviewed ${refdes} GAL photo position for front`);
  assertNear(position.x, expected.x, `${refdes} human-reviewed front x`);
  assertNear(position.y, expected.y, `${refdes} human-reviewed front y`);
}
const humanReviewedFrontExposedGalClicks = new Map([
  [
    "U28",
    {
      x: 0.8011283582790347,
      y: 0.14978238804038463,
      bbox_x1: 0.7534590322830221,
      bbox_y1: 0.11304360418565013,
      bbox_x2: 0.8487976842750472,
      bbox_y2: 0.18652117189511913,
    },
  ],
  [
    "U29",
    {
      x: 0.80149797814808,
      y: 0.2781511339289394,
      bbox_x1: 0.7543257920765535,
      bbox_y1: 0.2419130189579904,
      bbox_x2: 0.8486701642196065,
      bbox_y2: 0.3143892488998884,
    },
  ],
  [
    "U38",
    {
      x: 0.8168767028507481,
      y: 0.49019384988909587,
      bbox_x1: 0.7592326440362716,
      bbox_y1: 0.45218842213914334,
      bbox_x2: 0.8745207616652246,
      bbox_y2: 0.5281992776390484,
    },
  ],
  ["U39", { x: 0.9335454125004834, y: 0.4992819512186248 }],
  ["U41", { x: 0.8179719459280358, y: 0.6236363597034351 }],
  ["U42", { x: 0.9334933579469342, y: 0.6342064358185321 }],
  ["U43", { x: 0.8171094048916518, y: 0.7515475802280607 }],
  ["U44", { x: 0.9349602127017432, y: 0.7528704630574721 }],
]);
for (const [refdes, expected] of humanReviewedFrontExposedGalClicks.entries()) {
  const position = photoPosition("front_exposed", refdes);
  assert(position, `Missing human-reviewed ${refdes} GAL photo position for front_exposed`);
  assertNear(position.x, expected.x, `${refdes} human-reviewed front_exposed x`);
  assertNear(position.y, expected.y, `${refdes} human-reviewed front_exposed y`);
  for (const key of ["bbox_x1", "bbox_y1", "bbox_x2", "bbox_y2"]) {
    if (Object.hasOwn(expected, key)) {
      assertNear(position[key], expected[key], `${refdes} human-reviewed front_exposed ${key}`);
    }
  }
}
const fixedFrontExposedGalPin1 = new Map([
  ["U28", { x: 0.7591974135761823, y: 0.1954669677167688 }],
  ["U29", { x: 0.760030376527777, y: 0.3202184919803018 }],
  ["U38", { x: 0.7660488485350151, y: 0.5314053513302732 }],
]);
for (const [refdes, expected] of fixedFrontExposedGalPin1.entries()) {
  const position = photoPin1Position("front_exposed", refdes);
  assert(position, `Missing fixed ${refdes} front_exposed Pin 1 marker`);
  assertNear(position.x, expected.x, `${refdes} fixed front_exposed Pin 1 x`);
  assertNear(position.y, expected.y, `${refdes} fixed front_exposed Pin 1 y`);
}
const pin1Orientations = await getJson("/api/component-pin1-orientations");
assert(
  Array.isArray(pin1Orientations.orientations),
  "Pin 1 orientation payload is not an orientation array"
);
for (const refdes of ["H1", "H2", "H3"]) {
  assert(
    photoAssignments.assignments.some(
      (row) => row.refdes === refdes && row.view_name === "cache_board_back"
    ),
    `${refdes} must be assigned to cache_board_back`
  );
}

const components = await getJson("/api/components");
assert(
  components.components.find((row) => row.refdes === "U10")?.pin1_anchor === "top-left",
  "U10 component Pin 1 orientation must remain top-left"
);
const componentsWithDrafts = await getJson("/api/components?include_drafts=1");
assert(
  componentsWithDrafts.components
    .find((row) => row.refdes === "U29")
    ?.understanding?.some((item) => item.status === "ai_draft"),
  "Draft component understanding must be available to the Components UI"
);
const schematicPositions = await getJson("/api/component-schematic-positions");
assert(
  Array.isArray(schematicPositions.positions),
  "Schematic positions payload is not a positions array"
);
const schematicPositionRefs = new Set(schematicPositions.positions.map((row) => row.refdes));
const activeComponentsWithoutSchematicMarker = components.components
  .filter((row) => row.status === "active")
  .filter((row) => !schematicPositionRefs.has(row.refdes))
  .map((row) => row.refdes);
assert(
  activeComponentsWithoutSchematicMarker.length === 0,
  `Active components without schematic markers: ${activeComponentsWithoutSchematicMarker.join(", ")}`
);
const cacheBoardCapSchematicPositions = ["CB_C1", "CB_C2", "CB_C3", "CB_C4", "CB_C5"].map(
  (refdes) => schematicPositions.positions.find((row) => row.refdes === refdes)
);
assert(
  cacheBoardCapSchematicPositions.every(Boolean),
  "All invented cache-board capacitor refs must have schematic markers"
);
assert(
  cacheBoardCapSchematicPositions.every(
    (row) => row.source_kind === "human" && row.confidence === "confirmed"
  ),
  "Invented cache-board capacitor schematic markers must record human confirmation"
);
assert(
  cacheBoardCapSchematicPositions.every(
    (row, index, rows) => index === 0 || Number(rows[index - 1].x) < Number(row.x)
  ),
  "Invented cache-board capacitor schematic markers must be assigned left-to-right"
);
const resistorRefs = components.components
  .filter((row) => row.category === "resistor")
  .slice(0, 10)
  .map((row) => row.refdes);
assert(
  resistorRefs.join(",") === "R1,R2,R3,R4,R5,R6,R7,R8,R9,R10",
  `Resistor natural order is wrong: ${resistorRefs.join(",")}`
);

const pins = await getJson("/api/component-pins");
assert(
  pins.component_pins.every((row) => !("open_claim_count" in row)),
  "Component pin payload must not expose open claim counts"
);
const u1Pins = pins.component_pins
  .filter((row) => row.refdes === "U1")
  .slice(0, 10)
  .map((row) => row.pin_number);
assert(
  u1Pins.join(",") === "1,2,3,4,5,6,7,8,9,10",
  `U1 pin natural order is wrong: ${u1Pins.join(",")}`
);

const nets = await getJson("/api/nets");
const unusedGoSlow = nets.nets.find((row) => row.display_name === "UNUSED_GOSLOW");
assert(unusedGoSlow, "UNUSED_GOSLOW net must be present");
const netsWithDrafts = await getJson("/api/nets?include_drafts=1");
assert(
  netsWithDrafts.nets
    .find((row) => row.display_name === "CPU_PH2")
    ?.understanding?.some((item) => item.status === "ai_draft"),
  "Draft net understanding must be available to the Nets UI"
);
const highLevelUnderstanding = await getJson("/api/v1/understanding?include_drafts=1");
assert(
  highLevelUnderstanding.understanding.some(
    (item) => item.target_kind === "board" && item.status === "ai_draft"
  ),
  "Overview understanding payload must include the draft board-level row"
);
const unusedGoSlowPins = (unusedGoSlow.participant_rows || [])
  .map((row) => `${row.refdes}.${row.pin_number}`)
  .sort((a, b) => a.localeCompare(b, undefined, { numeric: true, sensitivity: "base" }));
assert(
  unusedGoSlowPins.join(",") === "J2.2,R5.4,U61.5",
  `UNUSED_GOSLOW must not absorb other R5 pins: ${unusedGoSlowPins.join(",")}`
);

console.log("TWGS Workbench HTTP E2E smoke passed");
