#!/usr/bin/env python3
"""Browser UI E2E checks for core TWGS Workbench journeys via Chrome DevTools."""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import signal
import subprocess
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import websocket
from PIL import Image

from old_browser import OldBrowserProxy

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REQUIRED_UI_SCENARIOS = (
    "initial workbench boot",
    "large data loads with the first view that needs it",
    "pending schematic work leaves navigation available",
    "AI setup stays usable during the board lookup",
    "main workspace tabs activate",
    "global find opens component details",
    "component pin link opens exact photo pin",
    "photo comparison preserves the viewport and control positions",
    "photo source can change before the board data loads",
    "global find opens net table",
    "global find opens schematic pin focus",
    "schematic text search uses external index",
    "schematic layers and net overlays follow the selection",
    "schematic clicks select in the sidebar and lead to the other views",
    "the tabs show the selected item in every view",
    "the drawing moves to a selected net only if wanted",
    "graph renders selected net",
    "going back leaves nothing out and can be repeated",
    "supply rails show every pin to measure",
    "a searched pin stays selected when its net opens",
    "both pictures of a photo show the same place",
    "trace a pin from the overview to its connected pins",
    "pin guidance distinguishes unconnected pads",
    "repair and AI panels render actionable controls",
    "about dialog reports build status",
    "overview credits ReActiveMicro and links parts to the shop",
    "imprint and reference links are reachable",
)


UI_SCENARIOS = r"""
(async () => {
  const results = [];
  const nextFrame = () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const text = (selector) => document.querySelector(selector)?.textContent?.trim() || "";
  const value = (selector) => document.querySelector(selector)?.value || "";
  const visiblePanel = () => document.querySelector(".tab-panel.active")?.id || "";
  const loadFailed = () =>
    document.querySelector("body > main.workspace > h1")?.textContent?.trim() === "Load failed";
  const isVisible = (node) => {
    if (!node) return false;
    if (node.hidden) return false;
    const style = window.getComputedStyle(node);
    return style.display !== "none" && style.visibility !== "hidden";
  };
  const assert = (condition, message, details = {}) => {
    if (!condition) {
      const suffix = Object.keys(details).length ? ` ${JSON.stringify(details)}` : "";
      throw new Error(`${message}${suffix}`);
    }
  };
  const waitUntil = async (predicate, timeoutMs, message) => {
    const deadline = performance.now() + timeoutMs;
    let lastError = null;
    while (performance.now() < deadline) {
      try {
        const result = predicate();
        if (result) return result;
      } catch (error) {
        lastError = error;
      }
      await sleep(100);
    }
    throw new Error(`${message}${lastError ? `: ${lastError.message}` : ""}`);
  };
  const click = (selector) => {
    const node = document.querySelector(selector);
    assert(node, `Missing clickable ${selector}`);
    node.click();
    return node;
  };
  const activateTab = async (tab) => {
    click(`[data-tab="${tab}"]`);
    await nextFrame();
    await waitUntil(() => document.querySelector(`#${tab}.tab-panel.active`), 5000, `Tab ${tab} did not activate`);
    return {
      tab,
      selected: document.querySelector(`[data-tab="${tab}"]`)?.getAttribute("aria-current"),
    };
  };
  const selected = () => (selection ? describeItem(selection)[0] : "");
  const runGlobalFind = async (query, target) => {
    const input = document.querySelector("#globalFindInput");
    const select = document.querySelector("#globalFindTarget");
    assert(input && select, "Global find controls are missing");
    input.value = query;
    select.value = target;
    input.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertText", data: query }));
    select.dispatchEvent(new Event("change", { bubbles: true }));
    const ok = await performGlobalFind();
    await nextFrame();
    assert(ok, "Global find returned false", { query, target, status: text("#globalFindStatus") });
    return { query, target, status: text("#globalFindStatus") };
  };
  const runScenario = async (name, body) => {
    const start = performance.now();
    try {
      const details = await body();
      results.push({
        name,
        ok: true,
        elapsed_ms: Math.round(performance.now() - start),
        details: details || {},
      });
    } catch (error) {
      results.push({
        name,
        ok: false,
        elapsed_ms: Math.round(performance.now() - start),
        message: error?.message || String(error),
        stack: error?.stack || "",
      });
    }
  };
  const bootSnapshot = () => ({
    readyState: document.readyState,
    href: location.href,
    loadFailed: loadFailed(),
    componentOptions: document.querySelector("#componentSelect")?.options.length || 0,
    netOptions: document.querySelector("#netSelect")?.options.length || 0,
    repairOptions: document.querySelector("#repairSymptomSelect")?.options.length || 0,
    schematicSvg: Boolean(document.querySelector("#schematicViewer svg")),
    graphOptions: document.querySelector("#graphNetSelect")?.options.length || 0,
    photoTitle: text("#photoTitle"),
    schema: text("#aboutSchemaVersion"),
    activePanel: visiblePanel(),
  });

  try {
    await waitUntil(
      () =>
        document.readyState === "complete" &&
        document.querySelector("#componentSelect")?.options.length > 0 &&
        document.querySelector("#netSelect")?.options.length > 0 &&
        document.querySelector("#repairSymptomSelect")?.options.length > 0 &&
        document.querySelector("#graphNetSelect")?.options.length > 0 &&
        text("#photoTitle") &&
        text("#aboutSchemaVersion") &&
        !loadFailed(),
      90000,
      "Workbench did not finish loading data and major UI surfaces",
    );
  } catch (error) {
    results.push({
      name: "workbench boot precondition",
      ok: false,
      elapsed_ms: 90000,
      message: error?.message || String(error),
      details: bootSnapshot(),
    });
    return { ok: false, results };
  }

  const clickDrawing = (x, y) => {
    const { stage } = viewerState.schematic;
    const { view } = viewerState.schematic;
    const rect = stage.getBoundingClientRect();
    for (const type of ["pointerdown", "pointerup"]) {
      const event = new MouseEvent(type, {
        bubbles: true,
        clientX: rect.left + ((x - view.x) / view.width) * rect.width,
        clientY: rect.top + ((y - view.y) / view.height) * rect.height,
      });
      Object.defineProperty(event, "pointerId", { value: 1 });
      stage.dispatchEvent(event);
    }
  };

  await runScenario("initial workbench boot", async () => {
    const componentOptions = document.querySelector("#componentSelect").options.length;
    const netOptions = document.querySelector("#netSelect").options.length;
    const photoTitle = text("#photoTitle");
    assert(componentOptions > 50, "Component selector has unexpectedly low coverage", { componentOptions });
    assert(netOptions > 50, "Net selector has unexpectedly low coverage", { netOptions });
    assert(photoTitle, "Photo title did not render");
    assert(!selection && !value("#componentSelect") && !value("#netSelect") && !value("#graphNetSelect"),
      "Something is selected that the user did not choose");
    return { componentOptions, netOptions, photoTitle };
  });

  await runScenario("large data loads with the first view that needs it", async () => {
    const heavy = /\/assets\/(schematic|photos)\/|schematic-net-dry-run|component-photo-pin-positions/;
    const loaded = () => performance.getEntriesByType("resource").map((entry) => entry.name)
      .filter((name) => heavy.test(name));
    assert(!loaded().length, "The overview downloaded data that it does not show", { files: loaded() });
    await activateTab("photos");
    await waitUntil(() => document.querySelector("#photoViewer img")?.naturalWidth && photoPinsReady,
      15000, "The photo and its pins did not load");
    assert(document.querySelector("#photoNetSelect").options.length > 50, "Photo nets are missing");
    assert(!loaded().some((name) => name.includes("schematic")), "The photos downloaded the schematic");
    await activateTab("dashboard");
    return { files: loaded().length };
  });

  await runScenario("pending schematic work leaves navigation available", async () => {
    const bar = document.querySelector("#workbenchBusy");
    const idle = () => bar && !bar.textContent;
    await waitUntil(idle, 15000, "Initial work never finished");
    const originalFetch = window.fetch;
    let fail;
    let finish;
    const delayed = new Promise((_, reject) => { fail = reject; });
    const other = withBusyIndicator(() => new Promise(resolve => { finish = resolve; }));
    try {
      window.fetch = (url, ...args) =>
        url === "/api/schematic-net-dry-run" ? delayed : originalFetch(url, ...args);
      await activateTab("schematic");
      assert(!idle() && getComputedStyle(bar).pointerEvents === "none", "Missing non-blocking status");
      await activateTab("dashboard");
      fail(new Error("Simulated network failure"));
      await waitUntil(() => text("#schematicNetDetail").includes("Net data failed"), 5000,
        "A failed schematic load did not report an error");
      assert(!idle(), "Status cleared while another job was pending");
    } finally {
      window.fetch = originalFetch;
      finish();
      await other;
    }
    await waitUntil(idle, 5000, "Busy status stuck after a failed request");
    await activateTab("schematic");
    await ensureSchematicNetDryRunLoaded();
    await waitUntil(idle, 5000, "Successful retry did not clear the busy status");
    const layers = document.querySelectorAll("#schematicViewer svg [data-layer]").length;
    assert(layers >= 3, "Schematic SVG layers did not render", { layers });
  });

  await runScenario("AI setup stays usable during the board lookup", async () => {
    const originalFetch = window.fetch;
    let release;
    const delayed = new Promise((resolve) => { release = resolve; });
    try {
      window.fetch = async (url, ...args) => {
        if (String(url).startsWith("/api/v1/visual-targets?")) await delayed;
        return originalFetch(url, ...args);
      };
      await activateTab("ai");
      assert(text("#aiConnector").includes("Connector URL"), "AI setup waits for the probe");
      click('[data-ai-provider-mode="claude"]');
      await waitUntil(() => text("#aiToolStatus").includes("Ready"), 5000,
        "MCP check did not run independently");
      assert(text("#aiDataStatus").includes("Checking"), "Missing pending board status");
    } finally {
      release();
      window.fetch = originalFetch;
    }
    await waitUntil(() => text("#aiDataStatus").includes("Ready"), 15000,
      "Board lookup did not finish");
    assert(!document.querySelector('[data-ai-provider-panel="claude"]').hidden,
      "Completing the probe reset the provider selection");
    click('[data-ai-provider-mode="chatgpt"]');
  });

  await runScenario("main workspace tabs activate", async () => {
    const checks = {
      dashboard: "#dashboardSummary",
      repair: "#repairGuideDetail",
      photos: "#photoViewer",
      schematic: "#schematicViewer svg",
      tables: "#componentsTable",
      graph: "#graphNetSelect option:nth-child(100)",
      ai: "#aiConnector",
    };
    const tabs = [];
    for (const [tab, selector] of Object.entries(checks)) {
      const state = await activateTab(tab);
      assert(document.querySelector(selector), `Tab ${tab} missing expected content`, { selector });
      tabs.push(state);
    }
    return { tabs };
  });

  await runScenario("global find opens component details", async () => {
    await runGlobalFind("U20", "component");
    await waitUntil(
      () =>
        visiblePanel() === "tables" &&
        document.querySelector("#componentsTable.table-panel.active") &&
        value("#componentSelect") === "U20",
      5000,
      "U20 component details did not open",
    );
    const pinRows = document.querySelectorAll("#componentPinsSection [data-component-pin-row]").length;
    const schematicLinks = document.querySelectorAll("#componentPinsSection [data-nav-schematic-pin-net]").length;
    const photoPinLinks = () => document.querySelectorAll("#componentPinsSection [data-nav-photo-pin]").length;
    await waitUntil(photoPinLinks, 10000, "U20 photo links did not appear");
    const photoLinks = photoPinLinks();
    assert(pinRows >= 20, "U20 pin table did not render expected rows", { pinRows });
    assert(schematicLinks >= 20, "U20 pin table did not expose schematic links", { schematicLinks });
    assert(photoLinks >= 20, "U20 pin table did not expose photo links", { photoLinks });
    return { selectedComponent: value("#componentSelect"), pinRows, schematicLinks, photoLinks };
  });

  await runScenario("component pin link opens exact photo pin", async () => {
    if (value("#componentSelect") !== "U20") {
      await runGlobalFind("U20", "component");
    }
    const link =
      document.querySelector('#componentPinsSection [data-nav-photo-pin][data-refdes="U20"][data-pin-number="1"]') ||
      document.querySelector("#componentPinsSection [data-nav-photo-pin]");
    assert(link, "No component photo-pin navigation link rendered");
    const expected = {
      photoId: link.dataset.navPhotoPin,
      refdes: link.dataset.refdes,
      pinNumber: link.dataset.pinNumber,
    };
    link.click();
    await waitUntil(
      () =>
        visiblePanel() === "photos" &&
        value("#photoComponentSelect") === expected.refdes &&
        document.querySelector(
          `.photo-pin-marker.is-pin-selected[data-refdes="${CSS.escape(expected.refdes)}"][data-pin-number="${CSS.escape(expected.pinNumber)}"]`,
        ),
      10000,
      "Photo pin navigation did not select the exact pin marker",
    );
    return {
      ...expected,
      markerCount: document.querySelectorAll(".photo-pin-marker.is-pin-selected").length,
      photoTitle: text("#photoTitle"),
    };
  });

  await runScenario("photo comparison preserves the viewport and control positions", async () => {
    const state = viewerState.photos;
    const select = document.querySelector("#photoSource");
    const next = document.querySelector('[data-viewer="photos"][data-action="next"]');
    const choose = (source) => {
      select.value = source;
      select.dispatchEvent(new Event("change", { bubbles: true }));
    };
    const loaded = () => waitUntil(
      () => state.image?.naturalWidth && !state.needsFit && !pendingPhotoFocus,
      10000, "Photo did not settle",
    );
    const controls = () => [select, next].map((node) => node.getBoundingClientRect().top);
    const measure = () => {
      const body = currentPhotoPositions().find((row) => row.refdes === "U15");
      const { x, y } = positionToViewerPoint(body);
      return [state.image.getBoundingClientRect().width, x, y, ...controls()];
    };
    const check = (actual, expected) => assert(
      actual.every((v, i) => Math.abs(v - expected[i]) < 1),
      "The photo or controls moved", { actual, expected },
    );

    choose("restored");
    await loaded();
    // Keep U20 selected while inspecting a different part at a custom zoom.
    navigateToPhoto(2, "U20", false, { pinNumber: "1" });
    await loaded();
    focusPhotoPosition("U15");
    const stage = state.stage.getBoundingClientRect();
    zoomViewer("photos", 1.5, stage.left + stage.width / 2 + 72, stage.top + stage.height / 2 + 36);
    const before = measure();
    choose("original");
    await loaded();
    check(measure(), before);
    assert(document.querySelector(".photo-pin-marker.is-pin-selected"), "Selected pin lost on source change");
    choose("restored");
    choose("original");
    choose("restored");
    await loaded();
    check(measure(), before);

    clearSelection();
    const positions = controls();
    for (let i = 0; i < 5; i++) {
      next.click();
      await loaded();
      check(controls(), positions);
      assert(state.scale === state.fitScale, "Changing board view should still fit the new photo");
    }
    choose("original");
    await loaded();
    return { width: before[0], controlPositions: positions };
  });

  await runScenario("photo source can change before the board data loads", async () => {
    const frame = document.createElement("iframe");
    frame.style.cssText = "position:fixed;inset:0;width:1200px;height:800px";
    // The query makes it another address, because Firefox loads no page inside itself.
    frame.src = "/?frame#tab=photos";
    document.body.append(frame);
    try {
      const find = (selector) => frame.contentDocument?.querySelector(selector);
      const choose = (source) => {
        const select = find("#photoSource");
        select.value = source;
        select.dispatchEvent(new Event("change", { bubbles: true }));
      };
      const shows = (type) => {
        const image = find("#photos .asset-image");
        return image?.getAttribute("src").endsWith(type) && image.naturalWidth > image.naturalHeight;
      };
      for (let wait = 0; wait < 2000 && !find("#photos .asset-image"); wait += 1) await sleep(2);
      const early = !find("#photoComponentSelect")?.options.length;
      assert(find("#photoSource").value === "original", "The original photo is not the first choice");
      await waitUntil(() => find("#photoComponentSelect")?.options.length, 15000, "Board data did not load");
      await waitUntil(() => shows(".jpg"), 8000, "Original photo is not displayed");
      choose("restored");
      await waitUntil(() => shows(".png"), 8000, "The AI-generated picture is not displayed in landscape");
      assert(find("#photos .viewer-label").textContent.includes("AI-generated"), "The AI-generated picture has no label");
      return { early };
    } finally {
      frame.remove();
    }
  });

  await runScenario("global find opens net table", async () => {
    const find = await runGlobalFind("TWGS_PH2", "net");
    await waitUntil(
      () =>
        visiblePanel() === "tables" &&
        document.querySelector("#netsTable.table-panel.active") &&
        text("#netDetailSection").includes("TWGS_PH2"),
      5000,
      "TWGS_PH2 net details did not open",
    );
    const connectedPins = document.querySelectorAll("#netPinsSection tbody tr").length;
    assert(connectedPins >= 2, "TWGS_PH2 connected pins did not render", { connectedPins });
    return { ...find, selectedNet: value("#netSelect"), connectedPins };
  });

  await runScenario("global find opens schematic pin focus", async () => {
    const find = await runGlobalFind("U29.18", "schematic");
    await waitUntil(
      () =>
        visiblePanel() === "schematic" &&
        isVisible(document.querySelector("#schematicNetsPanel")) &&
        text("#schematicNetDetail").includes("TWGS_PH2"),
      15000,
      "U29.18 schematic focus did not select TWGS_PH2",
    );
    return {
      ...find,
      selectedNet: value("#schematicNetSelect"),
      detail: text("#schematicNetDetail").slice(0, 120),
      searchMarkers: document.querySelectorAll(".schematic-net-highlight").length,
    };
  });

  await runScenario("schematic text search uses external index", async () => {
    await activateTab("schematic");
    const input = document.querySelector("#schematicTextSearch");
    assert(input, "Schematic search input missing");
    input.value = "U20";
    input.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertText", data: "U20" }));
    await nextFrame();
    await waitUntil(() => text("#schematicSearchCount") === "1/1", 5000, "U20 schematic search count did not settle");
    const details = {
      count: text("#schematicSearchCount"),
      markers: document.querySelectorAll(".schematic-search-marker").length,
      runtimeSvgTextHits: Array.from(document.querySelectorAll("#schematicViewer svg text")).filter(
        (node) => node.textContent.trim() === "U20",
      ).length,
      visiblePinOverlayHits: Array.from(document.querySelectorAll("#schematicViewer svg text")).filter((node) =>
        /^U20\.\d+$/.test(node.textContent.trim()),
      ).length,
    };
    assert(details.markers === 1, "Schematic search did not render one marker", details);
    assert(details.runtimeSvgTextHits === 0, "Runtime SVG should use externalized text-search data", details);
    assert(details.visiblePinOverlayHits === 0, "Runtime SVG should not expose pin overlay text hits", details);
    return details;
  });

  await runScenario("schematic layers and net overlays follow the selection", async () => {
    const svg = document.querySelector("#schematicViewer svg");
    const layers = svg.querySelectorAll("image[data-layer]");
    assert(layers.length === 4, "Expected four independent vector layers");
    const label = viewerState.schematic.searchIndex.find(entry => entry.label === "U24B");
    const point = schematicBoxCenter(label.bbox);
    assert(schematicComponentLabelAtPoint(point)?.refdes === "U24", "Gate label lookup failed");
    const body = componentSchematicPositions("U20")[0];
    assert(nearestSchematicPosition(body)?.refdes === "U20", "Component body lookup failed");
    click('[data-schematic-layer="text"]');
    assert(!isVisible(svg.querySelector("#twgs-layer-text")) && !schematicComponentLabelAtPoint(point),
      "Hidden text remained clickable");
    assert(!svg.querySelector(".schematic-search-marker"), "Hidden text retained a search hit");
    click('[data-schematic-layer="text"]');
    assert(text("#schematicSearchCount") === "1/1", "Text layer did not restore search results");
    await runGlobalFind("U20.13", "schematic");
    const groups = () => svg.querySelectorAll(".schematic-net-group");
    const selected = groups().length;
    assert(selected > 0 && selected === schematicNetSelectedVisibleGroupIds().size,
      "The default overlay must only contain selected and related wires");
    const bus = svg.querySelector('.schematic-net-bus-signal[data-signal="DS1"] line');
    const wire = svg.querySelector('[data-net-kind="wire"] line');
    assert(wire && bus, "Missing DS1 wire or bus highlight");
    const stroke = node => parseFloat(getComputedStyle(node).strokeWidth);
    const wireWidth = stroke(wire);
    const busWidth = stroke(bus);
    fitSchematic();
    assert(stroke(wire) === wireWidth * 4 && stroke(bus) === busWidth,
      "Fit must boost wires and preserve bus widths");
    click("#schematicNetSelectedOnlyToggle");
    assert(text("#workbenchBusy"), "Full overlay did not show progress before rendering");
    await waitUntil(() => !text("#workbenchBusy"), 10000, "Full overlay never finished");
    const all = groups().length;
    assert(all === schematicNetGroups().length && all > selected, "Full overlay is incomplete");
    click("#schematicNetSelectedOnlyToggle");
    assert(groups().length === selected, "Unused wires remained in the selected overlay");
    click("#schematicAdvancedToggle");
    click("#schematicNetPinsToggle");
    assert(svg.querySelector(".schematic-net-pins circle"), "Pin overlay was not built");
    click("#schematicNetOverlayToggle");
    assert(!svg.querySelector("#twgs-net-trace-overlay"), "Disabled overlay remained active");
    click("#schematicNetPinsToggle");
    click("#schematicAdvancedToggle");
    click("#schematicNetOverlayToggle");
    assert(groups().length === selected, "Re-enabled overlay lost the selection");
    return { selected, all };
  });

  await runScenario("schematic clicks select in the sidebar and lead to the other views", async () => {
    await runGlobalFind("U20", "schematic");
    await waitUntil(() => viewerState.schematic.svg && schematicNetState.payload && photoPinsReady,
      15000, "Schematic did not load");
    await nextFrame();
    fitSchematic();
    const stage = viewerState.schematic.stage;
    // Only the pointer of a real device can be captured.
    stage.setPointerCapture = stage.releasePointerCapture = () => {};
    const opens = (panel, message) => waitUntil(() => visiblePanel() === panel && !openingTab, 15000, message);
    const chip = schematicBoxCenter(schematicPositionBox(componentSchematicPositions("U15")[0]));
    assert(chip, "U15 has no place in the schematic");

    const before = JSON.stringify(viewerState.schematic.view);
    clickDrawing(chip.x, chip.y);
    await nextFrame();
    assert(visiblePanel() === "schematic", "Clicking a component left the schematic");
    assert(isVisible(document.querySelector("#schematicComponentsPanel")) &&
      text("#schematicComponentDetail").includes("U15"), "Clicked component is not in the sidebar");
    assert(document.querySelector('.schematic-marker[data-refdes="U15"]'), "Clicked component is not marked");
    assert(JSON.stringify(viewerState.schematic.view) === before, "Clicking a component moved the drawing");
    assert(location.hash.includes("schematic=U15"), "Clicked component is not in the address");
    assert(selected() === "U15", "Clicked component is not named above the drawing");
    click('.tab-button[data-tab="photos"]');
    await opens("photos", "Component did not open its photo");
    assert(value("#photoComponentSelect") === "U15" && document.querySelector(".photo-marker"),
      "Component is not marked on its photo");
    await waitUntil(() => viewerState.photos.scale > viewerState.photos.fitScale * 1.5, 8000,
      "The photo does not zoom in on the component");
    click('.tab-button[data-tab="tables"]');
    await opens("tables", "Photo did not open the component");
    assert(value("#componentSelect") === "U15", "Another component opened");
    click('.tab-button[data-tab="schematic"]');
    await opens("schematic", "Component page did not open the schematic");

    await nextFrame();
    fitSchematic();
    const isFree = ({ x, y }) => !nearestSchematicPosition({ x, y }) && !schematicComponentLabelAtPoint({ x, y });
    const middle = (wire) => ({ x: (wire.x1 + wire.x2) / 2, y: (wire.y1 + wire.y2) / 2 });
    const netAt = (point) => {
      const hit = nearestSchematicNetAtPoint(point);
      return hit && schematicWorkbenchNetForGroupId(hit.groupId);
    };
    const isAlone = ({ x, y }) => [[4, 0], [-4, 0], [0, 4], [0, -4]]
      .every(([right, down]) => netAt({ x: x + right, y: y + down }) === netAt({ x, y }));
    const wire = schematicNetState.payload.segments
      .filter((segment) => segment.kind === "wire")
      .map(middle)
      .find((point) => isFree(point) && netAt(point)?.participant_count > 2 && isAlone(point));
    assert(wire, "No wire to click on");
    // Old browsers round the place of a click to whole pixels, so go near.
    focusSchematicPoint(wire.x, wire.y, 200);
    const netId = String(netAt(wire).net_id);
    clickDrawing(wire.x, wire.y);
    await nextFrame();
    const net = tableState.nets.find((row) => String(row.net_id) === netId);
    assert(isVisible(document.querySelector("#schematicNetsPanel")) &&
      text("#schematicNetDetail").includes(net.display_name) && selected() === net.display_name,
      "Clicked net is not in the sidebar", { netId, detail: text("#schematicNetDetail").slice(0, 80) });
    click('.tab-button[data-tab="photos"]');
    await opens("photos", "Net did not open a photo");
    const pads = document.querySelectorAll(".photo-pin-marker").length;
    assert(value("#photoNetSelect") === netId && pads > 0, "Net is not marked on the photo", { pads });
    click('.tab-button[data-tab="tables"]');
    await opens("tables", "Photo did not open the net");
    assert(value("#netSelect") === netId, "Another net opened");
    click('.tab-button[data-tab="schematic"]');
    await opens("schematic", "Net page did not open the schematic");
    await sleep(200);
    const { view } = viewerState.schematic;
    const box = schematicNetSelectionBox();
    assert(box.x1 >= view.x && box.x2 <= view.x + view.width && box.y1 >= view.y && box.y2 <= view.y + view.height,
      "The net is not in view", { box, view });
    delete stage.setPointerCapture;
    delete stage.releasePointerCapture;
    return { netId, pads };
  });

  await runScenario("the tabs show the selected item in every view", async () => {
    const places = new Set();
    const go = async (view, name) => {
      const tab = document.querySelector(`.tab-button[data-tab="${view}"]`);
      tab.focus();
      tab.click();
      await waitUntil(() => visiblePanel() === view && !openingTab && !text("#workbenchBusy"), 15000,
        `${view} did not open`);
      await nextFrame();
      assert(selected() === name, "The tab does not show the selected item", { view, name, selected: selected() });
      assert(document.activeElement === tab, "The keyboard lost its place", { view });
      const clear = document.querySelector(`#${view} [data-clear-selection]`);
      if (!clear) return;
      const { left, top } = clear.getBoundingClientRect();
      places.add(`${Math.round(left)},${Math.round(top)}`);
      assert(clear.disabled === !name, "Clear selection has the wrong state", { view, name });
      const strays = document.querySelectorAll(`#${view} aside .view-link`);
      assert(!strays.length, "The sidebar has a control that leaves the view", { html: strays[0]?.outerHTML });
    };

    await runGlobalFind("R5", "component");
    for (const view of ["photos", "schematic", "graph", "repair", "tables", "schematic"]) await go(view, "R5");
    const symbols = document.querySelectorAll("#schematicComponentDetail [data-occurrence-index]");
    assert(symbols.length === 12, "R5 does not offer its 12 symbols", { symbols: symbols.length });
    symbols[3].click();
    await nextFrame();
    const symbol = activeSchematicTarget.occurrence_index;
    zoomViewer("schematic", 1.2);
    const place = JSON.stringify(viewerState.schematic.view);
    await go("photos", "R5");
    assert(document.querySelector('.photo-marker.selected[data-refdes="R5"]'), "The component is not marked on the photo");
    await go("schematic", "R5");
    assert(activeSchematicTarget.occurrence_index === symbol && JSON.stringify(viewerState.schematic.view) === place,
      "The way back does not lead to the same place");

    const pin = findPinByQuery("U1.3");
    const net = tableState.nets.find((row) => row.net_id === pin.net_id);
    navigateToComponent("U1");
    selectComponentPin("U1", "3");
    for (const view of ["photos", "schematic", "graph", "photos"]) await go(view, "U1 pin 3");
    assert(document.querySelector('.photo-pin-marker.is-pin-selected[data-refdes="U1"][data-pin-number="3"]'),
      "The pin is not marked on the photo");
    const photo = selectedPhotoId();
    const other = document.querySelector("[data-other-photo]");
    assert(other, "The other photo of U1 is not offered");
    other.click();
    await nextFrame();
    assert(visiblePanel() === "photos" && selectedPhotoId() !== photo && selected() === "U1 pin 3",
      "The other photo does not show the pin");
    showPhoto(3);
    await nextFrame();
    assert(selected() === "U1 pin 3" && text("#photos [data-selection-name]").includes("is not on this photo"),
      "A photo without the item does not say so", { name: text("#photos [data-selection-name]") });
    await go("tables", "U1 pin 3");
    assert(document.querySelector("tr.is-pin-selected")?.dataset.pinNumber === "3", "The row of the pin is not marked");
    await go("graph", "U1 pin 3");
    const part = net.participant_rows.find((row) => row.refdes !== "U1").refdes;
    handleGraphPointerPayload(graphPointerPayloadFromElement(
      document.querySelector(`#graphViewer [data-graph-focus-id="${part}"]`)));
    await nextFrame();
    assert(visiblePanel() === "graph" && selected() === part && location.hash.includes(`component=${part}`),
      "A click on a part in the graph does not select it", { hash: location.hash });
    click("#graphResetFocusButton");
    await nextFrame();
    assert(selected() === net.display_name && location.hash.includes(`net=${net.net_id}`),
      "Focus net does not lead back to the net", { hash: location.hash });
    await go("photos", net.display_name);
    assert(document.querySelector(".photo-pin-marker.net-highlight"), "The pins of the net are not marked on the photo");

    const history = window.history.length;
    click("#photos [data-clear-selection]");
    assert(window.history.length === history && !document.querySelector(".photo-marker, .photo-pin-marker"),
      "Clear selection leaves markers on the photo");
    for (const view of ["schematic", "graph", "photos"]) await go(view, "");
    assert(!document.querySelector(".schematic-marker, .schematic-net-group"), "Clear selection leaves marks in the schematic");
    assert(text("#graphViewer").includes("Choose a net"), "The empty graph does not say what to do");
    assert(places.size === 1, "Clear selection moves from view to view", { places: [...places] });
    return { place: [...places][0] };
  });

  await runScenario("the drawing moves to a selected net only if wanted", async () => {
    const setting = document.querySelector("#schematicNetAutoFitToggle");
    const netId = (name) => String(tableState.nets.find((net) => net.display_name === name).net_id);
    const place = async () => {
      await nextFrame();
      await nextFrame();
      return JSON.stringify(viewerState.schematic.view);
    };
    const choose = async (name) => {
      const select = document.querySelector("#schematicNetSelect");
      select.value = netId(name);
      select.dispatchEvent(new Event("change", { bubbles: true }));
      return place();
    };
    navigateToSchematic("U48");
    assert(!document.querySelector("#schematic .viewer-options").open && isVisible(setting),
      "The setting is hidden while a component is selected");
    const atComponent = await place();
    setting.click();
    setting.click();
    assert(setting.checked && (await place()) === atComponent, "The setting moves the drawing away from a component");
    await navigateToSchematicNet(netId("DS1"));
    assert(isVisible(setting), "The setting is hidden while a net is selected");
    const start = await place();
    setting.click();
    assert((await choose("DS2")) === start, "The drawing moves although this is switched off");
    click("#schematicFocusButton");
    const focused = await place();
    assert(focused !== start, "Focus net does not move the drawing");
    setting.click();
    assert((await choose("TWGS_PH2")) !== focused, "The drawing stays although it should move");
  });

  await runScenario("a component drawn in parts shows all of them", async () => {
    await ensureSchematicNetDryRunLoaded();
    const marks = () => Array.from(document.querySelectorAll(".schematic-marker"));
    const inView = () => {
      const view = document.querySelector("#schematicViewer").getBoundingClientRect();
      return marks().filter((mark) => {
        const box = mark.getBoundingClientRect();
        return box.left >= view.left && box.right <= view.right && box.top >= view.top && box.bottom <= view.bottom;
      }).length;
    };
    const chosen = () => text('#schematicComponentDetail [aria-pressed="true"]');
    const settle = async () => { await nextFrame(); await nextFrame(); };
    navigateToSchematic("U24");
    await settle();
    assert(marks().length === 6 && inView() === 6 && !chosen(), "The six gates of U24 are not all shown",
      { marks: marks().length, inView: inView(), chosen: chosen() });
    const gate = componentSchematicPositions("U24").find((row) => row.symbol_label === "U24C");
    const clickGate = async () => {
      focusSchematicPoint(gate.x, gate.y, 300);
      await settle();
      clickDrawing(gate.x, gate.y);
      await settle();
    };
    await clickGate();
    assert(chosen() === "U24C" && inView() === 6, "A click on a gate does not show the whole component",
      { chosen: chosen(), inView: inView() });
    const pale = marks().filter((mark) => mark.getAttribute("opacity")).length;
    assert(pale === 5, "The chosen gate does not stand out", { pale });
    document.querySelector('#schematicComponentDetail [data-occurrence-index]').click();
    await settle();
    assert(chosen() === "U24A" && location.hash.includes("occurrence=") && marks().length === 6 && inView() < 6,
      "A gate cannot be looked at alone", { chosen: chosen(), inView: inView() });
    click("#schematicFocusButton");
    await settle();
    assert(!chosen() && inView() === 6 && !location.hash.includes("occurrence="),
      "Focus component does not show the whole component", { hash: location.hash });
    const setting = document.querySelector("#schematicNetAutoFitToggle");
    setting.click();
    await clickGate();
    assert(marks().length === 6 && inView() < 6, "The drawing moves although this is switched off");
    setting.click();
    await settle();
    assert(inView() === 6, "Switching the setting on does not show the whole component");
    for (const { refdes } of tableState.components) {
      if (!componentSchematicPositions(refdes).length) continue;
      selectSchematicComponent(refdes, "", false);
      assert(marks().length === componentSchematicPositions(refdes).length, "A place in the drawing has no mark", { refdes });
    }
    await navigateToSchematicNet(String(findNetByQuery("DS1").net_id));
    assert(!marks().length, "A component stays marked while a net is shown");
    const wires = () => document.querySelectorAll(".schematic-net-group").length;
    assert(wires(), "The net is not marked");
    navigateToSchematic("U24");
    assert(marks().length === 6 && !wires(), "The old net stays marked while a component is shown");
    click('[data-schematic-tab="schematicNetsPanel"]');
    assert(wires() && !marks().length && selected() === "DS1", "The net is not marked again");
    const names = tableState.components.map((row) => row.refdes);
    assert(new Set(names).size === names.length, "Components are listed twice");
  });

  await runScenario("late data does not replace a newer choice", async () => {
    const hold = () => {
      const held = {};
      held.promise = new Promise((resolve) => { held.release = resolve; });
      return held;
    };
    const open = (view) => document.querySelector(`.tab-button[data-tab="${view}"]`).click();
    const net = String(findNetByQuery("DS1").net_id);
    const pins = photoPinLoadPromise;
    const payload = schematicNetState.payload;
    try {
      let late = hold();
      photoPinLoadPromise = late.promise;
      navigateToNet(net);
      open("photos");
      assert(openingTab && selected() === "DS1", "The photo does not wait for its pins");
      selectPhotoComponent("U15");
      assert(!openingTab && selected() === "U15", "A choice made while waiting is not shown", { selected: selected() });
      late.release();
      await sleep(50);
      assert(selected() === "U15" && location.hash.includes("component=U15"), "Late pins replaced the choice",
        { selected: selected(), hash: location.hash });

      late = hold();
      photoPinLoadPromise = late.promise;
      navigateToNet(net);
      open("photos");
      open("dashboard");
      navigateToComponent("U15");
      open("graph");
      assert(selected() === "U15", "An abandoned tab keeps its old selection", { selected: selected() });
      late.release();
      await sleep(50);
      assert(visiblePanel() === "graph" && selected() === "U15", "Late pins opened the photos again");

      late = hold();
      photoPinLoadPromise = late.promise;
      await activateTab("dashboard");
      click('[data-example-pin][data-view="photos"]');
      await activateTab("repair");
      late.release();
      await sleep(50);
      assert(visiblePanel() === "repair", "The example opened after the user had left");

      late = hold();
      schematicNetState.payload = null;
      schematicNetLoadPromise = late.promise;
      const first = runGlobalFind("U20.13", "schematic");
      await runGlobalFind("U15", "component");
      schematicNetState.payload = payload;
      late.release();
      await first;
      await sleep(50);
      assert(visiblePanel() === "tables" && value("#componentSelect") === "U15", "An older search replaced a newer one",
        { panel: visiblePanel(), component: value("#componentSelect") });
    } finally {
      photoPinLoadPromise = pins;
      schematicNetState.payload = payload;
      schematicNetLoadPromise = null;
    }
  });

  await runScenario("addresses and filters keep what the user chose", async () => {
    const open = async (hash) => {
      window.history.replaceState(null, "", hash);
      applyHashRoute();
      await waitUntil(() => !openingTab && !text("#workbenchBusy"), 15000, `${hash} did not open`);
      await sleep(50);
    };
    navigateToComponent("U20");
    selectComponentPin("U20", "13");
    const addresses = [];
    for (const view of ["schematic", "graph", "photos", "tables"]) {
      document.querySelector(`.tab-button[data-tab="${view}"]`).click();
      await waitUntil(() => visiblePanel() === view && !openingTab, 15000, `${view} did not open`);
      addresses.push(location.hash);
    }
    for (const address of addresses) {
      await open("#tab=dashboard");
      await open("#tab=graph&component=U1");
      await open(address);
      assert(selected() === "U20 pin 13", "The address does not bring back the pin", { address, selected: selected() });
    }
    await open("#tab=tables&table=nets");
    const filter = document.querySelector("#netFilter");
    filter.value = "DS";
    filter.dispatchEvent(new Event("input", { bubbles: true }));
    const net = value("#netSelect");
    assert(net && location.hash.includes(`net=${net}`), "The address does not name the net that the filter shows");
    for (const view of ["photos", "tables"]) {
      document.querySelector(`.tab-button[data-tab="${view}"]`).click();
      await waitUntil(() => visiblePanel() === view && !openingTab, 15000, `${view} did not open`);
    }
    assert(filter.value === "DS" && value("#netSelect") === net, "The way back lost the filter");
    navigateToNet(String(findNetByQuery("TWGS_PH2").net_id));
    assert(!filter.value && text("#netSelect option:checked").includes("TWGS_PH2"), "A filter hides the net that was opened");
    for (const address of ["#tab=graph&net=99999", "#tab=schematic&schematic=U999", "#component=U999"]) {
      await open(address);
      assert(selected() === "" && text("#globalFindStatus").includes("unknown"), "An unknown item is not reported", { address });
    }
    setGlobalFindStatus("");
    await open("#tab=photos&component=u20");
    assert(visiblePanel() === "photos" && selected() === "U20" && document.querySelector(".photo-marker.selected"),
      "An address without a photo number does not show the component");
  });

  await runScenario("graph renders selected net", async () => {
    const find = await runGlobalFind("TWGS_PH2", "graph");
    await waitUntil(
      () => visiblePanel() === "graph" && text("#graphViewer svg").includes("TWGS_PH2"),
      5000,
      "TWGS_PH2 graph did not open",
    );
    const graph = document.querySelector("#graphViewer svg");
    const graphText = Array.from(graph?.querySelectorAll("text") || []).map((node) => node.textContent.trim());
    assert(graph && graphText.some((item) => item.includes("TWGS_PH2")), "Graph SVG did not include TWGS_PH2 labels");
    await runGlobalFind("U7", "graph");
    assert(!value("#graphNetSelect") && !isVisible(document.querySelector("#graphResetFocusButton")),
      "The graph of a component still offers a net that nobody chose");
    await runGlobalFind("DS1", "graph");
    handleGraphPointerPayload(graphPointerPayloadFromElement(
      document.querySelector('#graphViewer [data-graph-focus-id="U6"]')));
    const backButton = document.querySelector("#graphResetFocusButton");
    assert(selected() === "U6" && isVisible(backButton) && backButton.textContent === "Back to DS1",
      "The graph has no way back to the net");
    backButton.click();
    assert(selected() === "DS1" && !isVisible(backButton), "The graph did not return to the net");
    return { ...find, textNodes: graphText.length };
  });

  await runScenario("going back leaves nothing out and can be repeated", async () => {
    clearSelection();
    await activateTab("photos");
    const start = location.hash;
    navigateToPhoto(1, "U7");
    navigateToPhoto(1, "U4");
    await activateTab("schematic");
    const back = async (expected, name) => {
      history.back();
      await waitUntil(() => visiblePanel() === "photos" && selected() === name, 5000, `Back did not lead to ${name || "nothing"}`);
      assert(location.hash === expected || !expected, "Back changed the address", { hash: location.hash });
    };
    await back("", "U4");
    await back("", "U7");
    await back(start, "");
    history.forward();
    await waitUntil(() => selected() === "U7", 5000, "Forward does not work after going back");
  });

  await runScenario("supply rails show every pin to measure", async () => {
    await runGlobalFind("VCC", "auto");
    const rail = tableState.nets.find((net) => net.canonical_name === "+5V");
    await waitUntil(() => visiblePanel() === "tables" && selected() === "+5V rail", 5000, "VCC did not open the +5V rail");
    assert(rail.participant_count > 100, "The rail misses pins", { pins: rail.participant_count });
    await activateTab("photos");
    await waitUntil(() => document.querySelectorAll("#photos .net-highlight").length > 50, 10000, "The photo does not mark the rail");
    const shown = document.querySelectorAll("#photos .net-highlight").length;
    assert(text("#photos [data-selection-name]").includes(`${shown} of ${rail.participant_count} pins on this photo`),
      "The header does not tell how many pins the photo shows");
    await runGlobalFind("U20.20", "component");
    assert(text("#componentPinConnection").includes("is on the +5V rail"), "Pin 20 is not shown as a supply pin");
    await runGlobalFind("GND", "photos");
    assert(selected() === "GND rail" && visiblePanel() === "photos", "GND did not open on the photo");
    return { pins: rail.participant_count, shown };
  });

  await runScenario("a searched pin stays selected when its net opens", async () => {
    await runGlobalFind("U20.13", "auto");
    assert(document.querySelector("#netsTable.active") && selected() === "U20 pin 13", "The pin is not selected");
    await runGlobalFind("DS1", "auto");
    assert(selected() === "DS1", "Searching for the net did not select it");
  });

  await runScenario("both pictures of a photo show the same place", async () => {
    clearSelection();
    await activateTab("photos");
    const state = viewerState.photos;
    const isReady = (type) => () => state.image?.src.endsWith(type) && state.image.complete && !state.needsFit;
    const place = () => [state.x / (state.image.naturalWidth * state.scale), state.image.naturalWidth * state.scale];
    await waitUntil(isReady(".jpg"), 10000, "The photo did not load");
    zoomViewer("photos", 3);
    state.x = 300;
    renderViewer("photos");
    const before = place();
    const choose = async (source, type) => {
      const select = document.querySelector("#photoSource");
      select.value = source;
      select.dispatchEvent(new Event("change", { bubbles: true }));
      await waitUntil(isReady(type), 10000, `The ${source} picture did not load`);
      await waitUntil(() => Math.abs(place()[0] - before[0]) < 0.01 && Math.abs(place()[1] / before[1] - 1) < 0.01,
        3000, "Another place is visible after changing the picture");
    };
    await choose("restored", ".png");
    await choose("original", ".jpg");
  });

  await runScenario("trace a pin from the overview to its connected pins", async () => {
    await activateTab("dashboard");
    const rows = new Set(Array.from(document.querySelectorAll(".welcome-actions button"), (button) => button.offsetTop));
    assert(rows.size === 1, "The buttons on the overview do not fit on one row", { rows: rows.size });
    click('[data-example-pin="U63.4"][data-view="photos"]');
    await waitUntil(() => visiblePanel() === "photos" && text("#photoPinConnection").includes("U61 pin 6"),
      5000, "Example did not explain the far end of U63 pin 4");
    click('.tab-button[data-tab="schematic"]');
    await waitUntil(() => visiblePanel() === "schematic" && text("#schematicNetDetail").includes("U63 pin 4"),
      5000, "Trace did not show the selected pins");
    assert(!document.querySelector("#schematicNetsPanel").hidden, "Trace controls are hidden");
    click('.tab-button[data-tab="tables"]');
    await waitUntil(() => visiblePanel() === "tables" && text("#componentPinConnection").includes("U61 pin 6"),
      5000, "The pin table did not explain the far end of U63 pin 4");
    click("#componentPinConnection [data-connected-pins]");
    await nextFrame();
    assert(visiblePanel() === "tables" && document.activeElement?.id === "netPinsSection",
      "Connected pins did not focus the pin list");
    const isBelowHeader = (selector) => document.querySelector(selector).getBoundingClientRect().top >=
      document.querySelector("body > header").getBoundingClientRect().bottom;
    assert(isBelowHeader("#netPinsSection"), "The header covers the pin list");
    const pins = document.querySelectorAll("#netPinsSection tbody tr").length;
    assert(pins === 2 && text("#netPinsSection").includes("U61"), "Expected both ends of U63.4");
    return { pins };
  });

  await runScenario("pin guidance distinguishes unconnected pads", async () => {
    await runGlobalFind("U63.4", "photos");
    await waitUntil(() => text("#photoPinConnection").includes("U61 pin 6"), 5000,
      "Photos search did not open the exact pad");
    selectPhotoPinPosition(preferredComponentPhotoPinPosition("U63", "4"));
    selectPhotoPinPosition(preferredComponentPhotoPinPosition("U63", "5"));
    assert(text("#photoPinConnection").includes("unconnected") &&
      !document.querySelector("#photoPinConnection button, .photo-pin-marker.net-highlight"),
      "An unconnected pad kept a previous trace");
    await runGlobalFind("U63", "component");
    click('#componentPinsSection [data-pin-number="4"]');
    assert(text("#componentPinConnection").includes("U61 pin 6"), "Selected pin row has no guidance");
    click('#componentPinsSection [data-pin-number="5"]');
    assert(text("#componentPinConnection").includes("unconnected") &&
      !document.querySelector("#componentPinConnection button"), "Unconnected row offers tracing");
    return { message: text("#componentPinConnection") };
  });

  await runScenario("a pin clicked on the photo keeps the list on the left", async () => {
    const clickPhoto = (position) => {
      const image = document.querySelector("#photoViewer img").getBoundingClientRect();
      for (const type of ["pointerdown", "pointerup"]) {
        const event = new MouseEvent(type, {
          bubbles: true,
          clientX: image.left + Number(position.x) * image.width,
          clientY: image.top + Number(position.y) * image.height,
        });
        Object.defineProperty(event, "pointerId", { value: 1 });
        viewerState.photos.stage.dispatchEvent(event);
      }
    };
    // J1 is a pin header: nearly every click on it lands on a pin. U3 is for comparison.
    for (const [refdes, pinNumber] of [["J1", "1"], ["U3", "1"]]) {
      location.hash = `#tab=photos&photo=2&component=${refdes}`;
      await waitUntil(() => selectedPhotoId() === 2 && value("#photoComponentSelect") === refdes &&
        viewerState.photos.image?.complete && !viewerState.photos.needsFit, 10000, `${refdes} did not open`);
      click('[data-photo-tab="photoComponentsPanel"]');
      const pin = currentPhotoPinPositions().find((item) => item.refdes === refdes && String(item.pin_number) === pinNumber);
      assert(pin, `${refdes} pin ${pinNumber} has no place on the photo`);
      clickPhoto(pin);
      await waitUntil(() => document.querySelector(
        `.photo-pin-marker.is-pin-selected[data-refdes="${refdes}"][data-pin-number="${pinNumber}"]`),
      5000, `The click did not select ${refdes} pin ${pinNumber}`);
      assert(!document.querySelector("#photoComponentsPanel").hidden && document.querySelector("#photoNetsPanel").hidden,
        `The list on the left changed when ${refdes} pin ${pinNumber} was clicked`);
      assert(text("#photoPinConnection").startsWith(`${refdes} pin ${pinNumber} connects to`) &&
        document.querySelectorAll(".photo-pin-marker.net-highlight").length > 1,
      `The pins connected to ${refdes} pin ${pinNumber} are not shown`, { info: text("#photoPinConnection") });
    }
  });

  await runScenario("repair and AI panels render actionable controls", async () => {
    await activateTab("dashboard");
    click('[data-dashboard-action="repair"]');
    assert(visiblePanel() === "repair", "Overview did not open the repair guide");
    const symptoms = document.querySelector("#repairSymptomSelect").options.length;
    const subsystems = document.querySelector("#repairSubsystemSelect").options.length;
    assert(symptoms > 0 && subsystems > 0, "Repair selectors did not populate", { symptoms, subsystems });
    assert(text("#repairGuideDetail").includes("Repair Guide"), "Repair guide detail did not render");
    const symptom = document.querySelector("#repairSymptomSelect");
    assert(symptom.size === symptoms, "Repair choices should all be visible");
    symptom.value = "cache_or_self_test_errors";
    symptom.dispatchEvent(new Event("change", { bubbles: true }));
    assert(text("#repairGuideDetail").includes("Cache or self-test errors") &&
      value("#repairSubsystemSelect") === selectedRepairSymptom().subsystem_ids[0],
      "Repair guide kept the previous subsystem");
    await activateTab("ai");
    await waitUntil(() => text("#aiConnector").includes("Connector URL"), 15000,
      "AI connector panel did not render setup details");
    return { symptoms, subsystems, aiPanel: text("#aiConnector").slice(0, 80) };
  });

  await runScenario("about dialog reports build status", async () => {
    click("#aboutButton");
    await waitUntil(
      () =>
        document.querySelector("#aboutDialog")?.open &&
        text("#aboutTitle").includes("TWGS-Workbench") &&
        text("#aboutSchemaVersion") &&
        text("#aboutSchemaVersion") !== "Loading",
      5000,
      "About dialog did not open with status metadata",
    );
    const details = {
      title: text("#aboutTitle"),
      schema: text("#aboutSchemaVersion"),
      database: text("#aboutDbPath"),
    };
    const credits = document.querySelector("#aboutDialog blockquote[cite$=':Copyrights']");
    assert(credits && text("#aboutDialog").includes("Henry S. Courbis") &&
      text("#aboutDialog").includes("Geoff Body"), "Missing source credits");
    const shop = "a[href$='/product-category/apple2/iigs/transwarp-gs/']";
    assert(document.querySelector("#aboutDialog section.credit-panel")?.nextElementSibling &&
      document.querySelector(`#aboutDialog .credit-panel ${shop}`)?.getClientRects().length,
      "ReActiveMicro credit and shop link are not visible in About");
    credits.closest("details").querySelector("summary").click();
    assert(credits.getClientRects().length && /prior\s+written consent/.test(credits.textContent),
      "ReActiveMicro copyright notice did not open");
    const software = Array.from(document.querySelectorAll("#aboutDialog details"))
      .find((section) => section.querySelector("summary").textContent === "Software and licenses");
    software.querySelector("summary").click();
    const licenses = software.querySelector("a[href='/assets/software-licenses.txt']");
    assert(software.open && licenses.getClientRects().length && software.textContent.includes("Pillow"),
      "Software license notices are not reachable");
    click("#aboutClose");
    return details;
  });

  await runScenario("overview credits ReActiveMicro and links parts to the shop", async () => {
    click('.tab-button[data-tab="dashboard"]');
    const credit = document.querySelector("#dashboard .credit-panel");
    assert(credit?.getClientRects().length && credit.textContent.includes("Henry S. Courbis") &&
      credit.querySelector("a[href$='/product-category/apple2/iigs/transwarp-gs/']"),
      "Overview credit or shop link is missing");
    const links = [...document.querySelectorAll("#dashboardShop a")];
    assert(links.length === 11 && links.every((link) =>
      link.href.startsWith("https://www.reactivemicro.com/product/") && link.rel.includes("noopener")),
      "Overview shop parts are incomplete");
    document.querySelector("#dashboardShop [data-nav-component='J5']").click();
    await waitUntil(
      () => document.querySelector("#componentDetailSection a[href$='/product/transwarp-gs-cpu-cable/']"),
      5000,
      "J5 does not link to the CPU cable",
    );
    return { parts: links.length };
  });

  await runScenario("imprint and reference links are reachable", async () => {
    const before = visiblePanel();
    const button = document.querySelector("#aboutButton");
    button.focus();
    button.click();
    const about = document.querySelector("#aboutDialog");
    const imprint = about.querySelector("#imprint");
    assert(about.open && imprint.getClientRects().length && !imprint.closest("details") &&
      text("#imprintTitle") === "Imprint", "About does not show the imprint");
    const marked = (link) => getComputedStyle(link, "::after").borderTopStyle === "solid";
    assert(imprint.textContent.includes("Links to other websites") &&
      marked(about.querySelector("a[href^='https:']")) &&
      !marked(about.querySelector("a[href^='/assets/']")),
      "Links to other sites are not marked");
    assert(["Section 5 DDG", "Section 18 (1) MStV", "Koehler, Jens", "c/o Impressumservice Dein-Impressum",
      "Stettiner Str. 41", "35410 Hungen, Germany"].every((line) => imprint.innerText.includes(line)),
      "Imprint address is incomplete");
    const email = imprint.querySelector("address a");
    assert(email.href === "mailto:anliegen.jk@koehler-speyer.de" &&
      email.href === "mailto:" + email.innerText, "Incorrect email link");
    click("#aboutClose");
    assert(!about.open && document.activeElement === button && visiblePanel() === before,
      "Closing About did not restore the workspace");
    await activateTab("dashboard");
    const links = [...document.querySelectorAll("#dashboardReference a.reference-inline-link")];
    const prefix = "https://downloads.reactivemicro.com/";
    assert(links.length === 2 && links.every((link) => link.getAttribute("href").startsWith(prefix)),
      "Wrong manual links");
    document.querySelector("#dashboardReference [data-nav-component='ROM']").click();
    const roms = () => [...document.querySelectorAll("#componentDetailSection .reference-download a")]
      .filter((link) => link.getAttribute("href").startsWith(prefix));
    await waitUntil(() => roms().length === 2, 5000, "The ROM page does not list its two files");
    assert(roms().every((link) => link.getAttribute("href").endsWith("/") &&
      link.parentElement.textContent.includes(".bin")) &&
      text("#componentDetailSection").includes("Only for restoring original TransWarp GS cards"),
      "ROM links must open the folder and name the file");
    assert([...links, ...roms()].every((link) => !link.hasAttribute("download") &&
      link.rel.includes("noreferrer")), "External references must open as source links");
  });

  return { ok: results.every((result) => result.ok), results };
})()
"""


def http_json(url: str, *, method: str = "GET") -> Any:
    request = urllib.request.Request(url, method=method)
    with urllib.request.urlopen(request, timeout=5) as response:
        return json.loads(response.read().decode("utf-8"))


class CdpPage:
    def __init__(self, websocket_url: str) -> None:
        self.ws = websocket.create_connection(websocket_url, timeout=120, suppress_origin=True)
        self.next_id = 1

    def close(self) -> None:
        self.ws.close()

    def send(self, method: str, params: dict[str, Any] | None = None) -> Any:
        message_id = self.next_id
        self.next_id += 1
        self.ws.send(json.dumps({"id": message_id, "method": method, "params": params or {}}))
        while True:
            payload = json.loads(self.ws.recv())
            if payload.get("id") == message_id:
                if "error" in payload:
                    raise RuntimeError(f"CDP {method} failed: {payload['error']}")
                return payload.get("result")

    def evaluate(self, expression: str, await_promise: bool = False) -> Any:
        result = self.send(
            "Runtime.evaluate",
            {
                "expression": expression,
                "awaitPromise": await_promise,
                "returnByValue": True,
            },
        )
        remote = result.get("result", {})
        if "exceptionDetails" in result:
            raise RuntimeError(result["exceptionDetails"])
        return remote.get("value")


def wait_for(predicate, timeout: float = 20.0, interval: float = 0.1) -> Any:
    deadline = time.monotonic() + timeout
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            value = predicate()
            if value:
                return value
        except Exception as exc:  # noqa: BLE001 - keep polling browser startup/state.
            last_error = exc
        time.sleep(interval)
    if last_error:
        raise TimeoutError(str(last_error))
    raise TimeoutError("condition did not become true")


def launch_browser(
    executable: Path,
    cdp_port: int,
    user_data_dir: Path,
    *,
    headless: bool,
) -> subprocess.Popen[bytes]:
    user_data_dir.mkdir(parents=True, exist_ok=True)
    command = [
        str(executable),
        f"--remote-debugging-port={cdp_port}",
        "--remote-debugging-address=127.0.0.1",
        f"--user-data-dir={user_data_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-networking",
        "--disable-dev-shm-usage",
        "--disable-extensions",
        "--disable-sync",
        "--window-size=1440,1100",
    ]
    if headless:
        command.extend(["--headless=new", "--disable-gpu"])
    command.append("about:blank")
    return subprocess.Popen(
        command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True
    )


def stop_browser(browser: subprocess.Popen[bytes]) -> None:
    """Stop everything the command started. On Linux it is often a script, and stopping only that
    leaves the browser running and writing to its profile."""
    if os.name == "nt":
        browser.terminate()
        browser.wait(timeout=10)
        return

    def is_gone() -> bool:
        browser.poll()  # A finished process counts as running until its status is collected.
        try:
            os.killpg(browser.pid, 0)
        except ProcessLookupError:
            return True
        return False

    if is_gone():
        return
    os.killpg(browser.pid, signal.SIGTERM)
    try:
        wait_for(is_gone, timeout=10)
    except TimeoutError:
        os.killpg(browser.pid, signal.SIGKILL)
        wait_for(is_gone, timeout=10)


def open_cdp_page(cdp_base: str, app_url: str) -> tuple[str, str]:
    encoded = urllib.parse.quote(app_url, safe=":/?#&=%")
    target_url = f"{cdp_base.rstrip('/')}/json/new?{encoded}"
    try:
        target = http_json(target_url, method="PUT")
    except urllib.error.HTTPError as exc:
        if exc.code != 405:
            raise
        target = http_json(target_url)
    return target["id"], target["webSocketDebuggerUrl"]


def close_cdp_page(cdp_base: str, target_id: str) -> None:
    try:
        http_json(f"{cdp_base.rstrip('/')}/json/close/{target_id}")
    except Exception:
        pass


def coverage_config() -> dict[str, Any]:
    pyproject = REPO_ROOT / "pyproject.toml"
    if not pyproject.exists():
        return {}
    with pyproject.open("rb") as handle:
        data = tomllib.load(handle)
    return data.get("tool", {}).get("twgs", {}).get("coverage", {})


def required_ui_scenarios() -> tuple[str, ...]:
    configured = coverage_config().get("ui_e2e_required_scenarios")
    if isinstance(configured, list) and configured:
        return tuple(str(item) for item in configured)
    return DEFAULT_REQUIRED_UI_SCENARIOS


def ui_e2e_target_percent() -> float:
    return float(coverage_config().get("ui_e2e_target", 95.0))


def annotate_ui_e2e_coverage(result: dict[str, Any]) -> dict[str, Any]:
    required = required_ui_scenarios()
    by_name = {str(item.get("name")): item for item in result.get("results", [])}
    passed = [name for name in required if by_name.get(name, {}).get("ok")]
    missing = [name for name in required if name not in by_name]
    failed = [name for name in required if name in by_name and not by_name[name].get("ok")]
    percent = 100.0 if not required else (len(passed) / len(required)) * 100.0
    coverage = {
        "target_percent": ui_e2e_target_percent(),
        "required": len(required),
        "passed": len(passed),
        "percent": round(percent, 2),
        "missing": missing,
        "failed": failed,
    }
    result["ui_e2e_coverage"] = coverage
    return coverage


def profile_schematic(page: CdpPage, app_url: str, slowdown: float) -> None:
    """Measure renderer main-thread time independently of network and frame waits."""
    page.send("Emulation.setCPUThrottlingRate", {"rate": slowdown})
    page.send("Performance.enable")
    page.send("Page.addScriptToEvaluateOnNewDocument", {"source": """
        window.longestTask = 0;
        new PerformanceObserver(list => {
            for (const task of list.getEntries()) longestTask = Math.max(longestTask, task.duration);
        }).observe({type: "longtask"});
    """})
    results = {}

    def metrics() -> dict[str, float]:
        data = page.send("Performance.getMetrics")["metrics"]
        return {item["name"]: item["value"] for item in data}

    def record(name: str, before: dict[str, float]) -> None:
        after = metrics()
        results[name] = {
            label: round((after[key] - before[key]) * 1000, 1)
            for label, key in (
                ("elapsed", "Timestamp"),
                ("main_thread", "TaskDuration"),
                ("script", "ScriptDuration"),
                ("layout", "LayoutDuration"),
                ("style", "RecalcStyleDuration"),
            )
        }
        results[name]["longest_task_over_50ms"] = page.evaluate("window.longestTask")

    def measure(name: str, action: str) -> None:
        before = metrics()
        page.evaluate(f"""(async () => {{
            window.longestTask = 0;
            const frame = () => new Promise(requestAnimationFrame);
            const stage = document.querySelector('#schematicViewer');
            {action}
            await frame();
            await frame();
        }})()""", await_promise=True)
        record(name, before)

    before = metrics()
    page.send("Page.navigate", {"url": app_url})
    wait_for(lambda: page.evaluate(
        "document.readyState === 'complete' && workbenchDataReady "
        "&& !document.querySelector('#workbenchBusy')?.textContent"
    ), timeout=90)
    record("boot", before)
    measure("open", """
        document.querySelector('[data-tab="schematic"]').click();
        await ensureSchematicNetDryRunLoaded();
    """)
    measure("select", """
        if (!await navigateToSchematicNet(findNetByQuery("DS1").net_id)) throw Error("DS1 not found");
    """)
    measure("filter", """
        const filter = document.querySelector("#schematicNetFilter");
        for (const value of ["D", "DS", "DS1", ""]) {
            filter.value = value;
            filter.dispatchEvent(new Event("input"));
            await frame();
        }
    """)
    measure("hover", """
        const rect = stage.getBoundingClientRect();
        for (let i = 0; i < 16; i++) {
            stage.dispatchEvent(new PointerEvent("pointermove", {
                clientX: rect.left + rect.width * (i + 1) / 17, clientY: rect.top + rect.height / 2,
            }));
            await frame();
        }
    """)
    measure("zoom", """
        const rect = stage.getBoundingClientRect();
        for (let i = 0; i < 12; i++) {
            stage.dispatchEvent(new WheelEvent("wheel", {
                clientX: rect.left + rect.width / 2, clientY: rect.top + rect.height / 2, deltaY: -100,
            }));
            await frame();
        }
    """)
    measure("pan", """
        for (let i = 0; i < 12; i++) {
            viewerState.schematic.view.x += 3;
            applySchematicView();
            await frame();
        }
    """)
    selected_elements = page.evaluate("viewerState.schematic.svg.querySelectorAll('*').length")
    measure("all_nets", """
        document.querySelector("#schematicNetSelectedOnlyToggle").click();
        await frame();
    """)
    print(json.dumps({
        "cpu_slowdown": slowdown,
        "selected_svg_elements": selected_elements,
        "milliseconds": results,
    }, indent=2))


def run_browser_ui_checks(cdp_base: str, app_url: str) -> None:
    target_id, ws_url = open_cdp_page(cdp_base, "about:blank")
    page = CdpPage(ws_url)
    try:
        page.send("Page.enable")
        page.send("Runtime.enable")
        if slowdown := os.environ.get("TWGS_SCHEMATIC_PROFILE"):
            profile_schematic(page, app_url, float(slowdown))
            return
        page.send("Page.navigate", {"url": app_url})
        wait_for(
            lambda: page.evaluate(
                f"location.href.startsWith({json.dumps(app_url)}) && "
                "document.readyState === 'complete'"
            ),
            timeout=30,
        )
        result = page.evaluate(UI_SCENARIOS, await_promise=True)
        if preview := os.environ.get("TWGS_PREVIEW"):
            page.send("Emulation.setDeviceMetricsOverride", {
                "width": 1440, "height": 640, "deviceScaleFactor": 1, "mobile": False,
            })
            page.evaluate("""
                document.querySelector('#globalFindInput').value = 'U15';
                document.querySelector('#globalFindTarget').value = 'photos';
                document.querySelector('#globalFind').requestSubmit();
            """)
            wait_for(lambda: page.evaluate(
                "document.querySelector('#photoViewer img')?.naturalWidth && !pendingPhotoFocus"
            ))
            page.evaluate("new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))", await_promise=True)
            image = base64.b64decode(page.send("Page.captureScreenshot", {"format": "png"})["data"])
            # Published pictures carry no color profile.
            Image.open(io.BytesIO(image)).convert("RGB").save(preview, quality=90, icc_profile=None)
        coverage = annotate_ui_e2e_coverage(result)
        print(json.dumps(result, indent=2))
        failures = [item for item in result["results"] if not item["ok"]]
        if failures:
            raise AssertionError(f"Browser UI E2E failures: {json.dumps(failures, indent=2)}")
        if coverage["percent"] < coverage["target_percent"] or coverage["missing"]:
            raise AssertionError(f"Browser UI E2E coverage below target: {json.dumps(coverage)}")
    finally:
        page.close()
        close_cdp_page(cdp_base, target_id)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-url", default=os.environ.get("TWGS_WORKBENCH_URL"))
    parser.add_argument("--cdp-base", default=os.environ.get("TWGS_CDP_BASE"))
    parser.add_argument("--browser-exe", type=Path, default=os.environ.get("TWGS_BROWSER_EXE"))
    parser.add_argument(
        "--browser-user-data-dir", type=Path, default=Path("/tmp/twgs-browser-e2e-profile")
    )
    parser.add_argument("--launch-browser", action="store_true")
    parser.add_argument("--headless", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if not args.app_url:
        raise SystemExit(
            "--app-url or TWGS_WORKBENCH_URL is required. Use tools/run_browser_e2e.py "
            "for a disposable private workbench port."
        )
    if not args.cdp_base:
        raise SystemExit(
            "--cdp-base or TWGS_CDP_BASE is required. Use tools/run_browser_e2e.py "
            "to launch a disposable browser/CDP port."
        )
    browser = None
    if args.launch_browser:
        if not args.browser_exe:
            raise SystemExit("--browser-exe is required with --launch-browser")
        browser = launch_browser(
            args.browser_exe,
            urllib.parse.urlparse(args.cdp_base).port or 9222,
            args.browser_user_data_dir,
            headless=args.headless,
        )
    try:
        wait_for(lambda: http_json(f"{args.cdp_base.rstrip('/')}/json/version"), timeout=15)
        if old_browser := os.environ.get("TWGS_OLD_BROWSER"):
            with OldBrowserProxy(args.app_url, old_browser) as app_url:
                run_browser_ui_checks(args.cdp_base, app_url)
        else:
            run_browser_ui_checks(args.cdp_base, args.app_url)
    finally:
        if browser:
            stop_browser(browser)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
