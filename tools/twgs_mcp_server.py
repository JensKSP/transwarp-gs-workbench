#!/usr/bin/env python3
"""Read-only connector core for future ChatGPT/MCP workbench tools."""

from __future__ import annotations

import argparse
import base64
import json
import math
import os
import re
import sys
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlparse
from urllib.request import Request, urlopen

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from webapp import __version__

DEFAULT_WORKBENCH = os.environ.get("TWGS_WORKBENCH_URL", "http://127.0.0.1:8080")
DEFAULT_MCP_HOST = os.environ.get("TWGS_MCP_HOST", "127.0.0.1")
DEFAULT_MCP_PORT = os.environ.get("TWGS_MCP_PORT", "8765")
DEFAULT_MCP_PATH = os.environ.get("TWGS_MCP_PATH", "/mcp")
DEFAULT_MCP_ALLOWED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get("TWGS_MCP_ALLOW_ORIGINS", "").split(",")
    if origin.strip()
]
MCP_PROTOCOL_VERSION = "2025-06-18"
MAX_MCP_BODY_BYTES = 1 << 20
SERVER_INSTRUCTIONS = (
    "Read-only TransWarp GS workbench connector. "
    "PHYSICAL MEASUREMENT RULES: Only propose probe points that are physically accessible "
    "with the default board configuration: Main board - component side, cache installed, or "
    "Main board - solder side. Choose the actual requested component or pin directly "
    "when it is accessible. If that direct target is available on Main board - component "
    "side, cache installed, use that first. If it is not visible there but is available "
    "on Main board - solder side, use the solder-side/back target. Do not ask the user to "
    "measure on cache-board-only photos, "
    "the cache-removed main-board photo, or any component hidden under the installed "
    "cache board, and do not show those photos as measurement locations. If the best "
    "electrical node is hidden, choose an accessible same-net substitute with the same "
    "front-then-back priority, or say that no accessible probe target is available yet. "
    "When a tool result includes accessible_measurement_targets, use only that list for "
    "physical probe choices. NO REPEAT MEASUREMENTS: measurements already recorded and "
    "interpreted in the current conversation are baseline facts, not a "
    "checklist to repeat. Do not ask the user to repeat one unless there is a concrete reason "
    "to expect a different result, such as changed hardware state, a different operating "
    "condition, a source-vs-load comparison, a contradiction, or suspicion that the prior "
    "measurement was taken at the wrong point. If a repeat is necessary, state that reason "
    "explicitly before asking. FIRST MEASUREMENT INTERACTION: before asking the user "
    "to take measurements, ask what instruments are available: whether they have a DMM/MDD, "
    "whether they have an oscilloscope, and if so how many usable scope channels are available. "
    "Wait for that answer before proposing the first measurement. Plan scope steps around "
    "that channel count; for one channel, use sequential single-point checks instead of "
    "simultaneous comparisons. MEASUREMENT WORKFLOW: explain the diagnostic plan before "
    "starting a measurement sequence, and it is fine to say that several checks may be "
    "needed. However, ask the user for exactly one measurement at a time, wait for that result, "
    "interpret it, and then choose the next step. Work step by step; do not hand over a "
    "batch measurement checklist as the expected user action. "
    "VISUAL REQUESTS: When the user asks to show, locate, or highlight a component, "
    "pin, net, or bus, call show_twgs_workbench ONCE and present the result immediately. "
    "The tool returns text descriptions with absolute workbench links and SVG locator "
    "images — relay these directly to the user. "
    "CRITICAL: After show_twgs_workbench returns, do NOT call get_component, get_pin, "
    "get_net, or any other tool to supplement the visual result. "
    "Do NOT build HTML artifacts, SVG diagrams, interactive widgets, or pin tables yourself. "
    "Do NOT mention interactive zoom or clickable overlays. "
    "If the tool finds no position data, say so and give the workbench link from the result. "
    "LOOKUP REQUESTS: Use get_pin/get_component/get_net only when the user explicitly "
    "asks for electrical facts or diagnostic detail, not to supplement visual requests. "
    "Use get_power_rail for questions about every pin connected to +5V or GND. Pin lookup "
    "results also include connected_to_5v and connected_to_gnd booleans. "
    "Use get_swappable_parts when the user asks about replacements or substitutions. "
    "Do not claim or write project truth; the user must confirm measurements and promotions."
)

DIAGNOSTIC_MEASUREMENT_RULES = {
    "schema": "twgs-diagnostic-measurement-rules-v1",
    "allowed_physical_views": [
        {
            "view_name": "front",
            "title": "Main board - component side, cache installed",
            "probe_surface": "component_side",
        },
        {
            "view_name": "back",
            "title": "Main board - solder side",
            "probe_surface": "solder_side",
        },
    ],
    "disallowed_physical_views": [
        {
            "view_name": "front_exposed",
            "title": "Main board - component side, cache removed",
            "reason": "The default view assumes an installed cache board.",
        },
        {
            "view_name": "cache_board_front",
            "title": "Cache board - chip side",
            "reason": "Do not propose direct cache-board photo targets for the current measurement flow.",
        },
        {
            "view_name": "cache_board_back",
            "title": "Cache board - connector side",
            "reason": "Do not propose direct cache-board photo targets for the current measurement flow.",
        },
    ],
    "target_selection": (
        "Before asking for a physical measurement, first try the actual requested component "
        "or pin. If it has a front position, use that. If it has no front position but has "
        "a back position, use back. If the direct target is only visible on front_exposed, "
        "cache_board_front, or cache_board_back, do not show or use those photos; choose "
        "an accessible same-net substitute on front/back or state that no accessible target "
        "is available."
    ),
    "selection_priority": [
        "direct requested component or pin on front",
        "direct requested component or pin on back",
        "accessible same-net substitute on front",
        "accessible same-net substitute on back",
    ],
    "no_repeat_measurements": (
        "Treat measurements already recorded and interpreted in the current "
        "conversation as baseline facts. Do not ask the user to repeat a measurement unless there is "
        "a concrete reason to expect a different result, such as changed hardware state, a "
        "different operating condition, a source-vs-load comparison, a newly discovered "
        "contradiction, or suspicion that the earlier measurement was taken at the wrong point. "
        "When a repeat is justified, state the reason explicitly before asking."
    ),
    "first_measurement_equipment_gate": (
        "On the first measurement request in a diagnostic conversation, ask whether the user has "
        "a DMM/MDD, whether they have an oscilloscope, and how many usable scope channels are "
        "available. Wait for that answer before planning channel-dependent scope steps."
    ),
    "scope_planning": (
        "Do not propose simultaneous scope comparisons that require more channels than the user "
        "confirmed. With one channel, plan sequential single-node checks and explicit reference "
        "comparisons."
    ),
    "step_by_step_workflow": (
        "Before a measurement sequence, briefly state the plan and say if several checks may be "
        "needed. Then request exactly one measurement, wait for the result, interpret it, and "
        "only then ask for the next measurement. Do not expect the user to perform a batch checklist."
    ),
}
MEASUREMENT_ALLOWED_VIEW_PRIORITY = ("front", "back")
MEASUREMENT_DISALLOWED_VIEWS = frozenset({"front_exposed", "cache_board_front", "cache_board_back"})


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]
    meta: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_schema,
            "read_only": True,
        }
        if self.meta:
            payload["_meta"] = self.meta
        return payload

    def to_mcp_tool(self) -> dict[str, Any]:
        payload = {
            "name": self.name,
            "title": self.name.replace("_", " ").title(),
            "description": self.description,
            "inputSchema": self.input_schema,
            "annotations": {"readOnlyHint": True},
        }
        if self.meta:
            payload["_meta"] = self.meta
        return payload


PROJECT_ROOT = Path(__file__).resolve().parent.parent
WEBAPP_ROOT = PROJECT_ROOT / "webapp"
PHOTO_MARKER_CSS_PATH = WEBAPP_ROOT / "assets" / "css" / "photo-markers.css"
PHOTO_MARKER_JS_PATH = WEBAPP_ROOT / "assets" / "js" / "photo-markers.js"


WIDGET_DISPLAY_VERSION = "v27-shared-markers"
WIDGET_BADGE_VERSION = WIDGET_DISPLAY_VERSION.split("-", 1)[0]
WIDGET_ASSET_VERSION = "20260629-1"
WIDGET_URI = "ui://widget/twgs-workbench-v27-shared-markers.html"
WIDGET_COMPAT_URIS = {
    WIDGET_URI,
    "ui://widget/twgs-workbench-v26-native.html",
    "ui://widget/twgs-workbench-v25-workbench.html",
    "ui://widget/twgs-workbench-v24-light.html",
    "ui://widget/twgs-workbench-v23-overview.html",
    "ui://widget/twgs-workbench-v22-vector.html",
    "ui://widget/twgs-workbench-v21-natural.html",
}
WIDGET_MIME_TYPE = "text/html;profile=mcp-app"
WIDGET_TOOL_META = {
    "ui": {"resourceUri": WIDGET_URI},
    "openai/outputTemplate": WIDGET_URI,
    "openai/toolInvocation/invoking": "Opening TWGS Workbench...",
    "openai/toolInvocation/invoked": "Opened TWGS Workbench.",
}


def widget_shared_asset(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


WIDGET_HTML_LIGHT = """
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>TWGS Workbench</title>
  <style>
    :root {
      color-scheme: light dark;
      font-family: ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      background: transparent;
      color: CanvasText;
      --border: color-mix(in srgb, CanvasText 16%, Canvas 84%);
      --panel: color-mix(in srgb, Canvas 97%, CanvasText 3%);
      --panel-strong: color-mix(in srgb, Canvas 92%, CanvasText 8%);
      --muted: color-mix(in srgb, CanvasText 65%, Canvas 35%);
      --accent: #127e8a;
      --warn: #a45c00;
    }
    * { box-sizing: border-box; }
    body { margin: 0; background: transparent; color: CanvasText; }
    .shell {
      display: grid;
      gap: 12px;
      min-height: 360px;
      padding: 18px;
    }
    .header {
      display: grid;
      grid-template-columns: minmax(0, 1fr) auto;
      gap: 10px;
      align-items: start;
    }
    h1, h2, h3, p { margin: 0; }
    h1 { font-size: 16px; line-height: 1.2; }
    h2 { font-size: 14px; line-height: 1.25; }
    h3 { font-size: 12px; color: var(--muted); }
    .title-link {
      color: CanvasText;
      text-decoration: none;
    }
    .title-link:hover {
      color: var(--accent);
      text-decoration: underline;
      text-underline-offset: 3px;
    }
    .subtle { color: var(--muted); font-size: 12px; line-height: 1.35; }
    .toolbar, .actions, .meta {
      display: flex;
      flex-wrap: wrap;
      gap: 7px;
      align-items: center;
    }
    .toolbar { justify-content: flex-end; }
    .version-badge, .pill {
      border: 1px solid var(--border);
      border-radius: 999px;
      background: var(--panel);
      color: CanvasText;
      font-size: 11px;
      line-height: 1;
      white-space: nowrap;
    }
    .version-badge {
      border-color: color-mix(in srgb, var(--accent) 45%, var(--border) 55%);
      background: color-mix(in srgb, var(--accent) 16%, Canvas 84%);
      font-weight: 700;
      padding: 6px 8px;
    }
    .pill { padding: 5px 7px; }
    a.button, .overview-tile {
      border: 1px solid var(--border);
      border-radius: 7px;
      background: var(--panel);
      color: CanvasText;
      text-decoration: none;
    }
    a.button {
      display: inline-flex;
      align-items: center;
      min-height: 30px;
      padding: 6px 9px;
      font-size: 12px;
    }
    a.button:hover, .overview-tile:hover {
      background: var(--panel-strong);
      border-color: color-mix(in srgb, var(--accent) 55%, var(--border) 45%);
    }
    .cards {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
      gap: 10px;
    }
    .card {
      display: grid;
      gap: 9px;
      min-width: 0;
      border: 1px solid var(--border);
      border-radius: 8px;
      background: color-mix(in srgb, Canvas 99%, CanvasText 1%);
      padding: 10px;
    }
    .component-overview { grid-column: 1 / -1; }
    .overview-grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
      gap: 8px;
    }
    .overview-tile {
      display: grid;
      grid-template-rows: auto 132px auto;
      gap: 6px;
      min-width: 0;
      overflow: hidden;
    }
    .overview-title,
    .overview-caption {
      min-width: 0;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      padding: 0 8px;
    }
    .overview-title {
      padding-top: 7px;
      font-size: 12px;
      font-weight: 700;
    }
    .overview-caption {
      padding-bottom: 7px;
      color: var(--muted);
      font-size: 11px;
    }
    .overview-viewport {
      display: grid;
      place-items: center;
      width: 100%;
      min-height: 120px;
      background:
        linear-gradient(45deg, color-mix(in srgb, Canvas 94%, CanvasText 6%) 25%, transparent 25%),
        linear-gradient(-45deg, color-mix(in srgb, Canvas 94%, CanvasText 6%) 25%, transparent 25%),
        linear-gradient(45deg, transparent 75%, color-mix(in srgb, Canvas 94%, CanvasText 6%) 75%),
        linear-gradient(-45deg, transparent 75%, color-mix(in srgb, Canvas 94%, CanvasText 6%) 75%);
      background-size: 18px 18px;
      background-position: 0 0, 0 9px, 9px -9px, -9px 0;
    }
    .overview-viewport svg {
      display: block;
      width: 100%;
      height: 100%;
    }
    .overview-footprint {
      padding: 5px;
      background: Canvas;
    }
    .overview-footprint svg {
      display: block;
      width: 100%;
      height: 100%;
      max-height: 124px;
    }
    .overview-viewport .twgs-photo-crop {
      height: 100%;
    }
    .schematic-preview {
      background: Canvas;
    }
    .empty {
      display: grid;
      place-items: center;
      min-height: 118px;
      padding: 8px;
      color: var(--muted);
      font-size: 12px;
      text-align: center;
    }
    .field-list {
      display: grid;
      grid-template-columns: auto minmax(0, 1fr);
      gap: 5px 8px;
      margin: 0;
      font-size: 12px;
    }
    .field-list dt { color: var(--muted); }
    .field-list dd {
      margin: 0;
      min-width: 0;
      overflow-wrap: anywhere;
    }
    .compact-list {
      margin: 0;
      padding-left: 18px;
      font-size: 12px;
      color: var(--muted);
    }
    @media (max-width: 560px) {
      .shell { padding: 16px; }
      .header { grid-template-columns: 1fr; }
      .toolbar { justify-content: flex-start; }
      .overview-grid { grid-template-columns: 1fr; }
    }
    __PHOTO_MARKER_CSS__
  </style>
</head>
<body>
  <main class="shell">
    <header class="header">
      <div>
        <h1>TWGS Workbench</h1>
        <p class="subtle" id="summary">Waiting for target data.</p>
      </div>
      <div class="toolbar">
        <span class="version-badge" id="widgetVersion">__WIDGET_BADGE_VERSION__</span>
        <a class="button" id="openWorkbench" href="#" target="twgs-workbench" rel="noopener noreferrer">Open</a>
      </div>
    </header>
    <section class="cards" id="cards"></section>
  </main>
  <!-- __TWGS_WIDGET_DEBUG_SCRIPT__ -->
  <script>
__PHOTO_MARKER_JS__
  </script>
  <script>
    const WIDGET_DISPLAY_VERSION = "__WIDGET_DISPLAY_VERSION__";
    const WIDGET_ASSET_VERSION = "__WIDGET_ASSET_VERSION__";
    const EXTERNAL_WINDOW_NAME = "twgs-workbench";
    const SVG_NS = "http://www.w3.org/2000/svg";
    const schematicAsset = {
      width: 2835,
      height: 1772,
      url: `/assets/widget/TWGS_schematic.widget.jpg?v=${WIDGET_ASSET_VERSION}`,
    };
    const photoTitleByView = new Map([
      ["front", ["Main board - component side, cache installed", "Component side"]],
      ["front_exposed", ["Main board - component side, cache removed", "Cache removed"]],
      ["back", ["Main board - solder side", "Solder side"]],
      ["cache_board_front", ["Cache board - chip side", "Cache board"]],
      ["cache_board_back", ["Cache board - connector side", "Cache connectors"]],
    ]);
    const summary = document.getElementById("summary");
    const cards = document.getElementById("cards");
    const openWorkbench = document.getElementById("openWorkbench");
    let currentData = window.openai?.toolOutput || null;
    let boardPhotos = Array.isArray(currentData?.board_photos)
      ? currentData.board_photos
      : Array.isArray(currentData?.boardPhotos)
        ? currentData.boardPhotos
        : [];
    let boardPhotosRequest = null;

    function text(value) {
      return value == null ? "" : String(value);
    }

    function workbenchUrl() {
      return text(currentData?.workbench_url || currentData?.workbenchUrl).replace(/[/]+$/, "");
    }

    function fullUrl(path) {
      if (!path) return "";
      if (path.startsWith("http://") || path.startsWith("https://")) return path;
      const base = workbenchUrl();
      return base ? `${base}${path.startsWith("/") ? path : `/${path}`}` : path;
    }

    function openExternalHref(href, event) {
      if (!href) return;
      if (event) event.preventDefault();
      if (window.openai?.openExternal) {
        Promise.resolve(window.openai.openExternal({ href, redirectUrl: false }))
          .catch(() => window.open(href, EXTERNAL_WINDOW_NAME, "noopener,noreferrer"));
        return;
      }
      window.open(href, EXTERNAL_WINDOW_NAME, "noopener,noreferrer");
    }

    function createElement(tag, className = "", content = "") {
      const node = document.createElement(tag);
      if (className) node.className = className;
      if (content !== "") node.textContent = content;
      return node;
    }

    function svgElement(tag, attrs = {}) {
      const node = document.createElementNS(SVG_NS, tag);
      for (const [key, value] of Object.entries(attrs)) {
        if (value != null) node.setAttribute(key, String(value));
      }
      return node;
    }

    function targets() {
      return Array.isArray(currentData?.targets) ? currentData.targets : [];
    }

    function componentLike(target) {
      if (!target || typeof target !== "object") return null;
      if (target.kind === "component") return target;
      return target.visual_component || null;
    }

    function uniqueComponentTargets() {
      const seen = new Set();
      const out = [];
      for (const target of targets()) {
        const item = componentLike(target);
        const refdes = text(item?.refdes || item?.component?.refdes);
        if (!refdes || seen.has(refdes)) continue;
        seen.add(refdes);
        out.push(item);
      }
      return out;
    }

    function pinTargets() {
      return targets().filter((target) => target?.kind === "pin");
    }

    function netTargets() {
      return targets().filter((target) => target?.kind === "net");
    }

    function updateBoardPhotosFromData(data) {
      if (Array.isArray(data?.board_photos)) boardPhotos = data.board_photos;
      else if (Array.isArray(data?.boardPhotos)) boardPhotos = data.boardPhotos;
    }

    function boardPhotoFor(row) {
      const photoId = Number(row?.photo_id || 0);
      const viewName = text(row?.view_name);
      return boardPhotos.find(
        (photo) =>
          (photoId && Number(photo.photo_id) === photoId) ||
          (viewName && text(photo.view_name) === viewName)
      ) || null;
    }

    function loadBoardPhotos() {
      if (boardPhotos.length) return Promise.resolve(boardPhotos);
      if (boardPhotosRequest) return boardPhotosRequest;
      const href = fullUrl("/api/board-photos");
      if (!href) return Promise.resolve([]);
      boardPhotosRequest = fetch(href, { cache: "no-store" })
        .then((response) => {
          if (!response.ok) throw new Error(`HTTP ${response.status}`);
          return response.json();
        })
        .then((payload) => {
          boardPhotos = Array.isArray(payload?.board_photos) ? payload.board_photos : [];
          if (currentData && typeof currentData === "object") currentData.board_photos = boardPhotos;
          return boardPhotos;
        })
        .catch((error) => {
          boardPhotosRequest = null;
          throw error;
        });
      return boardPhotosRequest;
    }

    function positionCoordinate(value, limit) {
      return TwgsPhotoMarkers.coordinateToPixels(value, limit);
    }

    function schematicBoxFromRow(row, width, height) {
      const x1 = positionCoordinate(row?.bbox_x1, width);
      const y1 = positionCoordinate(row?.bbox_y1, height);
      const x2 = positionCoordinate(row?.bbox_x2, width);
      const y2 = positionCoordinate(row?.bbox_y2, height);
      if ([x1, y1, x2, y2].every((value) => value != null)) {
        return { x1: Math.min(x1, x2), y1: Math.min(y1, y2), x2: Math.max(x1, x2), y2: Math.max(y1, y2) };
      }
      const x = positionCoordinate(row?.x, width);
      const y = positionCoordinate(row?.y, height);
      if (x == null || y == null) return null;
      return { x1: x - 24, y1: y - 24, x2: x + 24, y2: y + 24 };
    }

    function schematicBoundsFor(markers, asset, minWidth, minHeight) {
      if (!markers.length) return { x1: 0, y1: 0, x2: asset.width, y2: asset.height };
      let x1 = Infinity;
      let y1 = Infinity;
      let x2 = -Infinity;
      let y2 = -Infinity;
      for (const marker of markers) {
        const pad = Number(marker.pad || 70);
        const box = marker.bbox || { x1: marker.x - pad, y1: marker.y - pad, x2: marker.x + pad, y2: marker.y + pad };
        x1 = Math.min(x1, box.x1 - pad * 0.2);
        y1 = Math.min(y1, box.y1 - pad * 0.2);
        x2 = Math.max(x2, box.x2 + pad * 0.2);
        y2 = Math.max(y2, box.y2 + pad * 0.2);
      }
      if (x2 - x1 < minWidth) {
        const center = (x1 + x2) / 2;
        x1 = center - minWidth / 2;
        x2 = center + minWidth / 2;
      }
      if (y2 - y1 < minHeight) {
        const center = (y1 + y2) / 2;
        y1 = center - minHeight / 2;
        y2 = center + minHeight / 2;
      }
      return {
        x1: Math.max(0, x1),
        y1: Math.max(0, y1),
        x2: Math.min(asset.width, x2),
        y2: Math.min(asset.height, y2),
      };
    }

    function schematicPreviewSvg(row) {
      const bbox = schematicBoxFromRow(row, schematicAsset.width, schematicAsset.height);
      const marker = bbox
        ? { bbox, pad: 220 }
        : { x: Number(row?.x || schematicAsset.width / 2), y: Number(row?.y || schematicAsset.height / 2), pad: 180 };
      const bounds = schematicBoundsFor([marker], schematicAsset, 320, 210);
      const svg = svgElement("svg", {
        class: "schematic-preview",
        viewBox: `${bounds.x1} ${bounds.y1} ${Math.max(1, bounds.x2 - bounds.x1)} ${Math.max(1, bounds.y2 - bounds.y1)}`,
        preserveAspectRatio: "xMidYMid meet",
        role: "img",
      });
      svg.appendChild(svgElement("image", {
        href: fullUrl(schematicAsset.url),
        x: 0,
        y: 0,
        width: schematicAsset.width,
        height: schematicAsset.height,
        preserveAspectRatio: "none",
      }));
      return svg;
    }

    function tile(path, title, caption) {
      const href = fullUrl(path);
      const node = document.createElement(href ? "a" : "div");
      node.className = "overview-tile";
      if (href) {
        node.href = href;
        node.target = EXTERNAL_WINDOW_NAME;
        node.rel = "noopener noreferrer";
        node.addEventListener("click", (event) => openExternalHref(href, event));
      }
      node.appendChild(createElement("div", "overview-title", title));
      const viewport = createElement("div", "overview-viewport");
      node.appendChild(viewport);
      node.appendChild(createElement("div", "overview-caption", caption));
      return { node, viewport };
    }

    function addPill(parent, value) {
      const valueText = text(value).trim();
      if (valueText) parent.appendChild(createElement("span", "pill", valueText));
    }

    function addField(parent, label, value) {
      const valueText = text(value).trim();
      if (!valueText) return;
      parent.append(createElement("dt", "", label), createElement("dd", "", valueText));
    }

    function addAction(parent, label, path) {
      const href = fullUrl(path);
      if (!href) return;
      const link = createElement("a", "button", label);
      link.href = href;
      link.target = EXTERNAL_WINDOW_NAME;
      link.rel = "noopener noreferrer";
      link.addEventListener("click", (event) => openExternalHref(href, event));
      parent.appendChild(link);
    }

    function photoPathFromRow(row) {
      const catalog = boardPhotoFor(row);
      const localPath = text(row?.local_path || catalog?.local_path);
      if (localPath.startsWith("webapp/assets/")) return `/assets/${localPath.slice("webapp/assets/".length)}`;
      if (localPath.startsWith("assets/")) return `/${localPath}`;
      if (localPath.startsWith("/assets/")) return localPath;
      return "";
    }

    function photoTitleParts(row) {
      const catalog = boardPhotoFor(row);
      const viewName = text(row?.view_name || catalog?.view_name);
      return photoTitleByView.get(viewName) || [`Photo ${row?.photo_id || ""}`, `Photo ${row?.photo_id || ""}`];
    }

    function photoAssetFromRow(row) {
      const catalog = boardPhotoFor(row);
      const [title, shortTitle] = photoTitleParts(row);
      const path = photoPathFromRow(row);
      return {
        photoId: row?.photo_id,
        viewName: row?.view_name || catalog?.view_name,
        title,
        shortTitle,
        url: fullUrl(path ? `${path}?v=${WIDGET_ASSET_VERSION}` : ""),
        width: Number(row?.width_px || catalog?.width_px || 0),
        height: Number(row?.height_px || catalog?.height_px || 0),
      };
    }

    function componentPhotoTile(component, refdes) {
      const row = component?.positions?.photos?.[0];
      const linkPath = row?.deep_link || component?.deep_links?.photo || component?.deep_links?.primary;
      const item = tile(linkPath, "Photo", "Direct photo crop");
      if (row?.photo_id) {
        const asset = photoAssetFromRow(row);
        if (!asset.url || !asset.width || !asset.height) {
          item.viewport.appendChild(createElement("div", "empty", boardPhotos.length ? "Photo unavailable" : "Loading photo..."));
          item.node.lastChild.textContent = boardPhotos.length ? "Photo metadata unavailable" : "Loading photo metadata...";
          if (!boardPhotos.length) {
            loadBoardPhotos()
              .then((rows) => {
                if (rows.length) render(currentData);
              })
              .catch((error) => {
                item.viewport.replaceChildren(createElement("div", "empty", "Photo unavailable"));
                item.node.lastChild.textContent = text(error.message || "Photo metadata unavailable");
              });
          }
          return item.node;
        }
        const markers = [{ kind: "component", position: row, component: component?.component, selected: true, title: `${refdes} body` }];
        const pin1 = (component?.positions?.pin1 || []).find((candidate) => Number(candidate.photo_id) === Number(row.photo_id));
        if (pin1) markers.push({ kind: "pin1", position: pin1, title: `${refdes} pin 1` });
        item.viewport.appendChild(
          TwgsPhotoMarkers.createPhotoCrop(asset, markers, {
            paddingPx: 42,
            minWidthPx: 220,
            minHeightPx: 150,
          })
        );
        item.node.lastChild.textContent = `${asset.shortTitle} - opens photo`;
      } else {
        item.viewport.appendChild(createElement("div", "empty", "No photo marker"));
      }
      return item.node;
    }

    function componentSchematicTile(component, refdes) {
      const row = component?.positions?.schematic?.[0];
      const item = tile(row?.deep_link || component?.deep_links?.schematic || component?.deep_links?.primary, "Schematic", "Preview crop");
      if (row) {
        item.viewport.appendChild(schematicPreviewSvg(row));
        item.node.lastChild.textContent = "Preview crop - opens schematic";
      } else {
        item.viewport.appendChild(createElement("div", "empty", "No schematic marker"));
      }
      return item.node;
    }

    function componentFootprintTile(component, refdes) {
      const item = tile(component?.deep_links?.component || component?.deep_links?.primary, "Footprint", "Loading footprint...");
      item.viewport.classList.add("overview-footprint");
      item.viewport.appendChild(createElement("div", "empty", "Loading footprint..."));
      fetch(fullUrl(`/api/v1/components/${encodeURIComponent(refdes)}/footprint`), { cache: "no-store" })
        .then((response) => {
          if (!response.ok) throw new Error(`HTTP ${response.status}`);
          return response.json();
        })
        .then((payload) => {
          const view = Array.isArray(payload?.views) ? payload.views[0] : null;
          item.viewport.replaceChildren();
          if (view?.svg) {
            item.viewport.innerHTML = text(view.svg);
            item.node.lastChild.textContent = "Opens component details";
          } else {
            item.viewport.appendChild(createElement("div", "empty", "No footprint"));
            item.node.lastChild.textContent = "Opens component details";
          }
        })
        .catch((error) => {
          item.viewport.replaceChildren(createElement("div", "empty", "Footprint unavailable"));
          item.node.lastChild.textContent = text(error.message || "Fetch failed");
        });
      return item.node;
    }

    function renderComponentCard(component, primary = false) {
      const row = component?.component || {};
      const refdes = text(component?.refdes || row.refdes || "Component");
      const card = createElement("article", primary ? "card component-overview" : "card");
      const title = createElement("h2");
      const componentHref = fullUrl(component?.deep_links?.component);
      if (componentHref) {
        const link = createElement("a", "title-link", refdes);
        link.href = componentHref;
        link.target = EXTERNAL_WINDOW_NAME;
        link.rel = "noopener noreferrer";
        link.addEventListener("click", (event) => openExternalHref(componentHref, event));
        title.appendChild(link);
      } else {
        title.textContent = refdes;
      }
      card.appendChild(title);
      const meta = createElement("div", "meta");
      addPill(meta, row.category);
      addPill(meta, row.family_or_type);
      addPill(meta, row.package_name);
      addPill(meta, row.is_socketed ? "socketed" : "");
      card.appendChild(meta);
      const overview = createElement("div", "overview-grid");
      overview.append(
        componentPhotoTile(component, refdes),
        componentSchematicTile(component, refdes),
        componentFootprintTile(component, refdes),
      );
      card.appendChild(overview);
      const fields = createElement("dl", "field-list");
      addField(fields, "Value", row.value_text);
      addField(fields, "Type", row.component_type_name);
      addField(fields, "Pin 1", row.pin1_anchor);
      addField(fields, "Datasheet", row.datasheet_title);
      card.appendChild(fields);
      return card;
    }

    function renderPinCard(target) {
      const pin = target.pin || {};
      const label = text(target.label || `${target.refdes}.${target.pin_number}`);
      const card = createElement("article", "card");
      card.appendChild(createElement("h2", "", label));
      const meta = createElement("div", "meta");
      addPill(meta, pin.pin_label || pin.type_function_name);
      addPill(meta, pin.type_direction);
      addPill(meta, pin.net_display_name || target.net?.display_name);
      card.appendChild(meta);
      const fields = createElement("dl", "field-list");
      addField(fields, "Component", target.refdes || pin.refdes);
      addField(fields, "Pin", target.pin_number || pin.pin_number);
      addField(fields, "Net", pin.net_display_name || target.net?.display_name);
      card.appendChild(fields);
      const actions = createElement("div", "actions");
      addAction(actions, "Photo", target.deep_links?.photo);
      addAction(actions, "Schematic pin", target.deep_links?.schematic_pin || target.deep_links?.schematic_component);
      addAction(actions, "Schematic net", target.deep_links?.schematic_net);
      card.appendChild(actions);
      return card;
    }

    function renderNetCard(target) {
      const net = target.net || {};
      const label = text(target.label || net.display_name || net.canonical_name || "Net");
      const card = createElement("article", "card");
      card.appendChild(createElement("h2", "", label));
      const meta = createElement("div", "meta");
      addPill(meta, net.net_class);
      addPill(meta, net.source_label || net.name_source);
      addPill(meta, net.participant_count ? `${net.participant_count} pins` : "");
      card.appendChild(meta);
      if (Array.isArray(net.participant_rows) && net.participant_rows.length) {
        const list = createElement("ul", "compact-list");
        for (const row of net.participant_rows.slice(0, 8)) {
          list.appendChild(createElement("li", "", `${row.refdes}.${row.pin_number} ${text(row.pin_label || row.type_function_name)}`));
        }
        card.appendChild(list);
      }
      const actions = createElement("div", "actions");
      addAction(actions, "Schematic", target.deep_links?.schematic || target.deep_links?.schematic_net || `/#tab=schematic&net=${encodeURIComponent(net.net_id || label)}`);
      addAction(actions, "Graph", target.deep_links?.graph || `/#tab=graph&net=${encodeURIComponent(net.net_id || label)}`);
      card.appendChild(actions);
      return card;
    }

    function render(data) {
      currentData = data || {};
      updateBoardPhotosFromData(currentData);
      cards.replaceChildren();
      const base = workbenchUrl();
      const workbenchHref = text(currentData.workbench_href || currentData.workbenchHref || "");
      const workbenchDeepLink = text(currentData.workbench_deep_link || currentData.workbenchDeepLink || "");
      openWorkbench.href = workbenchHref || fullUrl(workbenchDeepLink) || base || "#";
      openWorkbench.style.display = openWorkbench.href !== "#" ? "inline-flex" : "none";
      summary.textContent = text(currentData.summary) || (targets().length ? `${targets().length} target(s)` : "No target selected.");

      const components = uniqueComponentTargets();
      components.forEach((component, index) => cards.appendChild(renderComponentCard(component, index === 0 && components.length === 1)));
      pinTargets().forEach((target) => cards.appendChild(renderPinCard(target)));
      netTargets().forEach((target) => cards.appendChild(renderNetCard(target)));

      if (!cards.children.length) {
        const empty = createElement("article", "card");
        empty.appendChild(createElement("h2", "", "No target selected"));
        cards.appendChild(empty);
      }
      const height = Math.ceil(document.documentElement.scrollHeight);
      window.openai?.notifyIntrinsicHeight?.(height);
    }

    openWorkbench.addEventListener("click", (event) => openExternalHref(openWorkbench.href, event));
    window.addEventListener("openai:set_globals", (event) => {
      render(event.detail?.globals?.toolOutput || window.openai?.toolOutput);
    });
    render(currentData);
  </script>
</body>
</html>
""".strip()


def widget_html(debug_script: str = "") -> str:
    return (
        WIDGET_HTML_LIGHT.replace("__WIDGET_BADGE_VERSION__", WIDGET_BADGE_VERSION)
        .replace("__WIDGET_DISPLAY_VERSION__", WIDGET_DISPLAY_VERSION)
        .replace("__WIDGET_ASSET_VERSION__", WIDGET_ASSET_VERSION)
        .replace("__PHOTO_MARKER_CSS__", widget_shared_asset(PHOTO_MARKER_CSS_PATH))
        .replace("__PHOTO_MARKER_JS__", widget_shared_asset(PHOTO_MARKER_JS_PATH))
        .replace("  <!-- __TWGS_WIDGET_DEBUG_SCRIPT__ -->", debug_script)
    )


def widget_debug_html(tool_output: dict[str, Any]) -> str:
    mock = {
        "toolOutput": tool_output,
        "widgetState": {},
    }
    # The output names what the address asked for, so it must not be able to end the script.
    mock_json = json.dumps(mock, ensure_ascii=False).replace("<", "\\u003c")
    debug_script = f"""
  <script>
    window.openai = Object.assign({mock_json}, {{
      setWidgetState(value) {{ window.openai.widgetState = value || {{}}; console.debug("setWidgetState", value); }},
      notifyIntrinsicHeight(value) {{ console.debug("notifyIntrinsicHeight", value); }},
      openExternal(value) {{ console.debug("openExternal", value); window.open(value?.href || value, "twgs-workbench", "noreferrer"); return Promise.resolve(); }}
    }});
  </script>
""".rstrip()
    return widget_html(debug_script)


def origin_from_url(value: str) -> str:
    parsed = urlparse(value)
    if not parsed.scheme or not parsed.netloc:
        return ""
    return f"{parsed.scheme}://{parsed.netloc}"


def widget_csp_domains() -> list[str]:
    candidates = [
        DEFAULT_WORKBENCH,
        os.environ.get("TWGS_PUBLIC_BASE_URL", ""),
        os.environ.get("TWGS_PUBLIC_MCP_URL", ""),
    ]
    origins: list[str] = []
    seen: set[str] = set()
    for candidate in candidates:
        origin = origin_from_url(str(candidate or "").strip())
        if origin and origin not in seen:
            seen.add(origin)
            origins.append(origin)
    return origins


WIDGET_TOOL_INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "component": {
            "oneOf": [
                {"type": "string"},
                {"type": "array", "items": {"type": "string"}},
            ]
        },
        "pin": {
            "oneOf": [
                {"type": "string"},
                {"type": "array", "items": {"type": "string"}},
            ],
            "description": "Pin target in REFDES.PIN_NUMBER form.",
        },
        "net": {
            "oneOf": [
                {"type": "string"},
                {"type": "array", "items": {"type": "string"}},
            ]
        },
        "target": {
            "oneOf": [
                {"type": "string"},
                {"type": "array", "items": {"type": "string"}},
            ],
            "description": "Raw natural-language target phrase from the user, e.g. 'show U21 pin 3 in the photo' or 'internal address bus'.",
        },
        "request": {
            "type": "string",
            "description": "Optional raw user request to resolve when the user did not structure component/pin/net fields.",
        },
        "view": {
            "type": "string",
            "enum": ["schematic", "photo", "components", "nets"],
            "description": "Initial widget view to open.",
        },
        "summary": {"type": "string"},
    },
    "additionalProperties": False,
}


TOOL_SPECS = [
    ToolSpec(
        name="show_twgs_workbench",
        description=(
            "Use this first for any user request to show, locate, highlight, inspect, or open "
            "a TransWarp GS component, pin, net, or bus in the photo or schematic. Pass the "
            "raw user sentence in target/request and let the tool resolve natural wording; "
            "when the user lists multiple visual requests, call this once per request so each "
            "query gets its own widget instance. "
            "Do not call get_component, get_pin, or get_net first for visual requests. "
            "For physical measurements, use accessible_measurement_targets when present: direct "
            "component/pin first, front with cache installed first, then back/solder side only "
            "if front is unavailable. Do not show cache-board photos or the cache-removed "
            "main-board photo as measurement locations. Do not ask the user to repeat already "
            "interpreted measurements unless a concrete reason is stated."
        ),
        input_schema=WIDGET_TOOL_INPUT_SCHEMA,
        meta=WIDGET_TOOL_META,
    ),
    ToolSpec(
        name="get_api_help",
        description="Return the workbench OpenAPI/help document.",
        input_schema={
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name="get_component",
        description=(
            "Return non-visual component facts: specs, downloads, pins, nets, and positions. "
            "Do not use this to show/locate/highlight a component; use show_twgs_workbench. "
            "Before proposing a measurement on this component, prefer the direct component on "
            "front with cache installed; use back/solder side only if front is unavailable. "
            "Do not ask the user to repeat already interpreted measurements unless a concrete "
            "reason is stated."
        ),
        input_schema={
            "type": "object",
            "required": ["refdes"],
            "properties": {"refdes": {"type": "string"}},
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name="get_swappable_parts",
        description=(
            "Return component swapability/replacement facts: socketed parts, soldering difficulty, "
            "preferred replacement candidates, and cautions. Use easy_only for a quick list of "
            "confirmed socketed/easy-to-swap parts."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "refdes": {
                    "oneOf": [
                        {"type": "string"},
                        {"type": "array", "items": {"type": "string"}},
                    ],
                    "description": "Optional component reference designator(s), e.g. U29 or [U29, ROM].",
                },
                "component": {
                    "oneOf": [
                        {"type": "string"},
                        {"type": "array", "items": {"type": "string"}},
                    ],
                    "description": "Alias for refdes.",
                },
                "easy_only": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name="get_pin",
        description=(
            "Return one component pin, its net, and same-net connections. Use this for "
            "electrical facts or diagnostic reasoning, not as a prerequisite for visual "
            "show/locate requests; use show_twgs_workbench for visuals. Before asking the user "
            "to measure this pin, prefer the direct pin on front with cache installed; use "
            "back/solder side only if front is unavailable; otherwise choose an accessible "
            "same-net substitute. Do not ask the user to repeat already interpreted measurements "
            "unless a concrete reason is stated."
        ),
        input_schema={
            "type": "object",
            "required": ["refdes", "pin_number"],
            "properties": {
                "refdes": {"type": "string"},
                "pin_number": {"type": "string"},
            },
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name="get_net",
        description=(
            "Return non-visual electrical net facts by id, display name, explicit name, "
            "generated name, or technical name. Do not use this to show/locate/highlight "
            "a net or bus; use show_twgs_workbench. +5V/GND names return the aggregate power "
            "rail view; get_power_rail is the explicit tool for rail-wide questions. "
            "For measurements, choose a same-net "
            "participant using this priority: direct requested point, front with cache installed, "
            "then back/solder side. Do not ask the user to repeat already interpreted measurements "
            "unless a concrete reason is stated."
        ),
        input_schema={
            "type": "object",
            "required": ["identifier"],
            "properties": {"identifier": {"type": "string"}},
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name="get_power_rail",
        description=(
            "Return every Workbench pin connected to the +5V or GND rail, including each "
            "pin's local schematic-net context. Use this for questions such as 'which pins "
            "are connected to +5V/GND?'. For one specific pin, use get_pin and inspect its "
            "connected_to_5v/connected_to_gnd booleans."
        ),
        input_schema={
            "type": "object",
            "required": ["rail"],
            "properties": {
                "rail": {
                    "type": "string",
                    "description": "Power rail name or alias, e.g. +5V, GND, VCC, VDD, or VSS.",
                }
            },
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name="get_understanding",
        description=(
            "Return reviewed understanding rows for the board, a subsystem, component, net, or pin. "
            "Confirmed rows are returned by default; include_drafts can expose AI draft rows. "
            "Diagnostic suggestions from these rows still must obey the current physical "
            "measurement rules, no-repeat discipline, and equipment gate."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "target_kind": {
                    "type": "string",
                    "enum": ["board", "subsystem", "component", "net", "pin"],
                },
                "identifier": {
                    "type": "string",
                    "description": "Examples: twgs, cpu_phase_control, U29, TWGS_PH2, U29.18.",
                },
                "target": {
                    "type": "string",
                    "description": "Optional kind:value shorthand, e.g. component:U29 or net:TWGS_PH2.",
                },
                "include_drafts": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name="get_visual_targets",
        description=(
            "Return deterministic workbench visual targets and deep links for components, pins, and nets. "
            "This is a lower-level lookup; for ChatGPT visual display, prefer show_twgs_workbench. "
            "For probe planning, use accessible_measurement_targets when present: direct "
            "component/pin first, front with cache installed before back/solder side. Do not "
            "show cache-board or cache-removed-main-board photos as measurement locations. "
            "Do not ask the user to repeat already interpreted measurements unless a concrete "
            "reason is stated."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "component": {
                    "oneOf": [
                        {"type": "string"},
                        {"type": "array", "items": {"type": "string"}},
                    ]
                },
                "pin": {
                    "oneOf": [
                        {"type": "string"},
                        {"type": "array", "items": {"type": "string"}},
                    ],
                    "description": "Pin target in REFDES.PIN_NUMBER form.",
                },
                "net": {
                    "oneOf": [
                        {"type": "string"},
                        {"type": "array", "items": {"type": "string"}},
                    ]
                },
            },
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name="open_workbench_widget",
        description=(
            "Compatibility visual tool: render a TWGS Workbench widget inside ChatGPT. For new visual "
            "requests prefer show_twgs_workbench; this tool accepts the same target/request fields."
        ),
        input_schema=WIDGET_TOOL_INPUT_SCHEMA,
        meta=WIDGET_TOOL_META,
    ),
    ToolSpec(
        name="open_workbench_widget_v21_natural",
        description=(
            "Legacy compatibility tool for the v21 natural-target TWGS Workbench widget. "
            "For new visual requests prefer show_twgs_workbench; this tool accepts the same target/request fields."
        ),
        input_schema=WIDGET_TOOL_INPUT_SCHEMA,
        meta=WIDGET_TOOL_META,
    ),
    ToolSpec(
        name="open_workbench_widget_v22_vector",
        description=(
            "Legacy compatibility tool for the v22 vector-schematic TWGS Workbench widget. "
            "For new visual requests prefer show_twgs_workbench; this tool accepts the same target/request fields."
        ),
        input_schema=WIDGET_TOOL_INPUT_SCHEMA,
        meta=WIDGET_TOOL_META,
    ),
    ToolSpec(
        name="open_workbench_widget_v23_overview",
        description=(
            "Legacy compatibility tool for the v23 component-overview TWGS Workbench widget. "
            "For new visual requests prefer show_twgs_workbench; this tool accepts the same target/request fields."
        ),
        input_schema=WIDGET_TOOL_INPUT_SCHEMA,
        meta=WIDGET_TOOL_META,
    ),
    ToolSpec(
        name="open_workbench_widget_v24_light",
        description=(
            "Legacy compatibility tool for the v24 lightweight TWGS Workbench target widget. "
            "For new visual requests prefer show_twgs_workbench; this tool accepts the same target/request fields."
        ),
        input_schema=WIDGET_TOOL_INPUT_SCHEMA,
        meta=WIDGET_TOOL_META,
    ),
    ToolSpec(
        name="open_workbench_widget_v25_workbench",
        description=(
            "Legacy compatibility tool for the v25 TWGS Workbench iframe wrapper. "
            "For new visual requests prefer show_twgs_workbench; this tool accepts the same target/request fields."
        ),
        input_schema=WIDGET_TOOL_INPUT_SCHEMA,
        meta=WIDGET_TOOL_META,
    ),
    ToolSpec(
        name="open_workbench_widget_v26_native",
        description=(
            "Legacy compatibility tool for the v26 native TWGS Workbench target widget. "
            "For new visual requests prefer show_twgs_workbench; this tool accepts the same target/request fields."
        ),
        input_schema=WIDGET_TOOL_INPUT_SCHEMA,
        meta=WIDGET_TOOL_META,
    ),
    ToolSpec(
        name="open_workbench_widget_v27_shared_markers",
        description=(
            "Versioned compatibility tool for the current v27 TWGS Workbench widget with shared photo markers. "
            "For new visual requests prefer show_twgs_workbench; this tool accepts the same target/request fields."
        ),
        input_schema=WIDGET_TOOL_INPUT_SCHEMA,
        meta=WIDGET_TOOL_META,
    ),
]
TOOL_SPECS_BY_NAME = {spec.name: spec for spec in TOOL_SPECS}


class WorkbenchClient:
    def __init__(
        self,
        base_url: str = DEFAULT_WORKBENCH,
        timeout: float = 5.0,
        fetcher: Callable[[Request, float], Any] | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.fetcher = fetcher or urlopen

    def get_json(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        if params:
            normalized = {
                key: value
                for key, value in params.items()
                if value is not None and value != "" and value != []
            }
            if normalized:
                url = f"{url}?{urlencode(normalized, doseq=True)}"
        request = Request(url, headers={"Accept": "application/json"})
        try:
            if self.fetcher is urlopen:
                response_context = self.fetcher(request, timeout=self.timeout)
            else:
                response_context = self.fetcher(request, self.timeout)
            with response_context as response:
                body = response.read()
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Workbench returned HTTP {exc.code}: {detail}") from exc
        except URLError as exc:
            raise RuntimeError(
                f"Could not reach workbench at {self.base_url}: {exc.reason}"
            ) from exc
        except TimeoutError as exc:
            raise RuntimeError(f"Timed out connecting to workbench at {self.base_url}") from exc
        try:
            payload = json.loads(body.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"Workbench returned invalid JSON from {url}") from exc
        if not isinstance(payload, dict):
            raise RuntimeError(f"Workbench returned non-object JSON from {url}")
        return payload


def as_list(value: Any) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, list):
        return [str(item) for item in value if str(item)]
    return [str(value)]


def require_arg(args: dict[str, Any], name: str) -> str:
    value = str(args.get(name) or "").strip()
    if not value:
        raise ValueError(f"missing required argument: {name}")
    return value


def truthy_arg(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def normalized_widget_view(value: Any) -> str:
    view = str(value or "").strip().lower().replace("_", "-")
    if view in {"components", "nets", "schematic", "photo"}:
        return view
    return ""


def normalized_phrase(value: Any) -> str:
    phrase = str(value or "").lower().replace("_", " ")
    phrase = re.sub(r"[^a-z0-9~+.-]+", " ", phrase)
    return re.sub(r"\s+", " ", phrase).strip()


def normalized_token(value: Any) -> str:
    return re.sub(r"[^a-z0-9~+]+", "", str(value or "").lower())


def add_unique(values: list[str], value: Any) -> None:
    text_value = str(value or "").strip()
    if not text_value:
        return
    if text_value not in values:
        values.append(text_value)


def widget_target_phrases(tool_args: dict[str, Any]) -> list[str]:
    phrases: list[str] = []
    for key in ("target", "request"):
        for value in as_list(tool_args.get(key)):
            add_unique(phrases, value)
    if not phrases and not any(as_list(tool_args.get(key)) for key in ("component", "pin", "net")):
        add_unique(phrases, tool_args.get("summary"))
    return phrases


def infer_view_from_phrase(phrase: str) -> str:
    normalized = normalized_phrase(phrase)
    if re.search(r"\b(photo|picture|image|board photo)\b", normalized):
        return "photo"
    if re.search(r"\b(schematic|schematics|diagram)\b", normalized):
        return "schematic"
    if re.search(r"\b(info|information|details?|about|overview)\b", normalized):
        return "components"
    if re.search(r"\b(pinout|footprint|package)\b", normalized):
        return "components"
    return ""


def resolve_component_and_pin_phrases(phrase: str) -> tuple[list[str], list[str]]:
    components: list[str] = []
    pins: list[str] = []
    pin_spans: list[tuple[int, int]] = []
    for match in re.finditer(
        r"\b([A-Z]{1,5}\d{1,4})\s*(?:\.|\bpin\s*)\s*([A-Z0-9]+)\b", phrase, re.IGNORECASE
    ):
        refdes = match.group(1).upper()
        pin_number = match.group(2).upper()
        add_unique(pins, f"{refdes}.{pin_number}")
        pin_spans.append(match.span())
    for match in re.finditer(
        r"\bpin\s*([A-Z0-9]+)\s+(?:of|on|at)\s+(?:the\s+)?([A-Z]{1,5}\d{1,4})\b",
        phrase,
        re.IGNORECASE,
    ):
        add_unique(pins, f"{match.group(2).upper()}.{match.group(1).upper()}")
        pin_spans.append(match.span())
    for match in re.finditer(
        r"\b((?:RN|TAG|SW|U|C|R|J|H|Y|L|D|Q)\d{1,4}|ROM|DATA|SLOT)\b",
        phrase,
        re.IGNORECASE,
    ):
        if any(start <= match.start() < end for start, end in pin_spans):
            continue
        add_unique(components, match.group(1).upper())
    return components, pins


def bus_net_identifiers_for_phrase(client: WorkbenchClient, phrase: str) -> list[str]:
    normalized = normalized_phrase(phrase)
    if "bus" not in normalized and not re.search(r"\ba\d+\s*(?:-|through|to)\s*a\d+\b", normalized):
        return []
    try:
        payload = client.get_json("/api/v1/buses")
    except RuntimeError:
        return []
    buses = payload.get("buses") if isinstance(payload.get("buses"), list) else []
    best_score = 0
    best_bus: dict[str, Any] | None = None
    for bus in buses:
        if not isinstance(bus, dict):
            continue
        score = 0
        aliases = [
            bus.get("canonical_name"),
            bus.get("domain"),
            *list(bus.get("aliases") if isinstance(bus.get("aliases"), list) else []),
        ]
        for alias in aliases:
            alias_norm = normalized_phrase(alias)
            if alias_norm and alias_norm in normalized:
                score = max(score, len(alias_norm.split()) + 4)
        domain = normalized_phrase(bus.get("domain"))
        if "address" in normalized and domain == "address":
            score += 8
        if "data" in normalized and domain == "data":
            score += 8
        if "internal" in normalized or "local" in normalized:
            score += 1
        if score > best_score:
            best_score = score
            best_bus = bus
    if not best_bus:
        return []
    identifiers = best_bus.get("net_identifiers")
    if isinstance(identifiers, list):
        return [str(identifier) for identifier in identifiers if str(identifier or "").strip()]
    members = best_bus.get("members") if isinstance(best_bus.get("members"), list) else []
    out: list[str] = []
    for member in members:
        if not isinstance(member, dict):
            continue
        net = member.get("net") if isinstance(member.get("net"), dict) else {}
        add_unique(out, net.get("display_name") or net.get("canonical_name") or net.get("net_id"))
    return out


def net_rows_for_resolution(client: WorkbenchClient) -> list[dict[str, Any]]:
    try:
        payload = client.get_json("/api/v1/nets")
    except RuntimeError:
        return []
    nets = payload.get("nets")
    return [net for net in nets if isinstance(net, dict)] if isinstance(nets, list) else []


def net_labels(row: dict[str, Any]) -> list[str]:
    labels = []
    for key in (
        "display_name",
        "canonical_name",
        "technical_name",
        "explicit_name",
        "base_signal",
        "generated_name",
    ):
        add_unique(labels, row.get(key))
    return labels


POWER_RAIL_WORDS = {
    "+5v": "+5V",
    "5v": "+5V",
    "vcc": "+5V",
    "vdd": "+5V",
    "gnd": "GND",
    "ground": "GND",
    "vss": "GND",
}


def phrase_words(value: Any) -> list[str]:
    return [
        word for word in re.split(r"[^a-z0-9~+]+", str(value or "").lower()) if word
    ]


def named_net_identifiers_for_phrase(
    nets: list[dict[str, Any]], phrase: str
) -> list[str]:
    """Nets named in the phrase. A name must fill whole words: TWGS_PH2 does not mean GS_PH2."""
    words = phrase_words(phrase)
    places = {
        (start, end): "".join(words[start:end])
        for start in range(len(words))
        for end in range(start + 1, len(words) + 1)
    }
    found: list[tuple[int, int, str]] = []
    for net in nets:
        for label in net_labels(net):
            name = "".join(phrase_words(label))
            hits = [
                place
                for place, text in places.items()
                if len(name) > 1 and text == name
            ]
            found.extend((start, end, label) for start, end in hits)
            if hits:
                break
    out: list[str] = []
    for start, end, label in found:
        if not any(
            a <= start and end <= b and (a, b) != (start, end) for a, b, _ in found
        ):
            add_unique(out, label)
    return out


def power_rails_for_phrase(phrase: str) -> list[str]:
    return list(
        dict.fromkeys(
            POWER_RAIL_WORDS[word]
            for word in phrase_words(phrase)
            if word in POWER_RAIL_WORDS
        )
    )


def add_same_net_components(client: WorkbenchClient, payload: dict[str, Any]) -> None:
    """Give a pin that cannot be reached with the cache installed other places on its net."""
    for target in payload.get("targets") or []:
        net = target.get("net") if isinstance(target.get("net"), dict) else {}
        component = target.get("visual_component") or {}
        if target.get("kind") != "pin" or net.get("net_id") is None:
            continue
        if first_measurement_position(component.get("positions") or {}):
            continue
        nets = client.get_json("/api/v1/visual-targets", {"net": [str(net["net_id"])]})
        target["component_targets"] = [
            {
                "kind": "component",
                "label": row.get("label"),
                "refdes": row.get("refdes"),
                "net_pin": row.get("net_pin"),
                "positions": {
                    "photos": (row.get("positions") or {}).get("photos") or []
                },
            }
            for found in nets.get("targets") or []
            for row in found.get("component_targets") or []
            if row.get("refdes") != target.get("refdes")
        ]


def clock_net_identifier_for_phrase(nets: list[dict[str, Any]], phrase: str) -> str:
    normalized = normalized_phrase(phrase)
    if not re.search(r"\b(clock|clk|phase|ph2|phi2|7m)\b", normalized):
        return ""
    by_label: dict[str, str] = {}
    for net in nets:
        if str(net.get("net_class") or "").lower() != "clock":
            continue
        label = str(net.get("display_name") or net.get("canonical_name") or "").strip()
        if label:
            by_label[label.upper()] = label
    preferences: list[str] = []
    if "twgs" in normalized:
        preferences.extend(["TWGS_PH2", "~TWGS_PH2"])
    if "gs" in normalized and "twgs" not in normalized:
        preferences.extend(["GS_PH2", "GS_PH2_R3", "~GS_PH2"])
    if "7m" in normalized:
        preferences.append("SLOT_7M")
    if "cpu" in normalized or "internal" in normalized or "local" in normalized:
        preferences.extend(["CPU_PH2", "CPU_PH2_IN", "~CPU_PH2"])
    preferences.extend(["CPU_PH2", "TWGS_PH2", "GS_PH2", "SLOT_7M"])
    for label in preferences:
        if label in by_label:
            return by_label[label]
    return ""


def resolve_widget_target_phrases(
    client: WorkbenchClient,
    tool_args: dict[str, Any],
    params: dict[str, list[str]],
) -> tuple[dict[str, list[str]], str, list[dict[str, object]]]:
    phrases = widget_target_phrases(tool_args)
    initial_view = normalized_widget_view(tool_args.get("view"))
    resolved: list[dict[str, object]] = []
    nets_cache: list[dict[str, Any]] | None = None
    for phrase in phrases:
        if not initial_view:
            initial_view = infer_view_from_phrase(phrase)
        components, pins = resolve_component_and_pin_phrases(phrase)
        for component in components:
            add_unique(params["component"], component)
        for pin in pins:
            add_unique(params["pin"], pin)
        bus_nets = bus_net_identifiers_for_phrase(client, phrase)
        for net in bus_nets:
            add_unique(params["net"], net)
        if bus_nets:
            resolved.append({"phrase": phrase, "kind": "bus", "nets": bus_nets})
            continue
        if nets_cache is None:
            nets_cache = net_rows_for_resolution(client)
        named_nets = named_net_identifiers_for_phrase(nets_cache, phrase)
        if not named_nets:
            clock_net = clock_net_identifier_for_phrase(nets_cache, phrase)
            named_nets = [clock_net] if clock_net else []
        if not named_nets and not components and not pins:
            named_nets = power_rails_for_phrase(phrase)
        for net in named_nets:
            add_unique(params["net"], net)
        if named_nets:
            resolved.append({"phrase": phrase, "kind": "net", "nets": named_nets})
        elif components or pins:
            resolved.append(
                {
                    "phrase": phrase,
                    "kind": "component_or_pin",
                    "components": components,
                    "pins": pins,
                }
            )
        else:
            resolved.append(
                {
                    "phrase": phrase,
                    "kind": "unresolved",
                    "hint": "Name a component such as U20, a pin such as U20.13 or a net such as DS1.",
                }
            )
    return params, initial_view, resolved


def _target_deep_links(target: dict[str, Any]) -> dict[str, Any]:
    deep_links = target.get("deep_links")
    return deep_links if isinstance(deep_links, dict) else {}


def _first_deep_link(*values: Any) -> str:
    for value in values:
        link = str(value or "").strip()
        if link:
            return link
    return ""


def widget_default_deep_link(initial_view: str) -> str:
    if initial_view == "photo":
        return "/#tab=photos"
    if initial_view == "schematic":
        return "/#tab=schematic"
    if initial_view == "nets":
        return "/#tab=tables&table=nets"
    if initial_view == "components":
        return "/#tab=tables&table=components"
    return "/"


def widget_target_deep_link(target: dict[str, Any], initial_view: str) -> str:
    links = _target_deep_links(target)
    if initial_view == "photo":
        return _first_deep_link(links.get("photo"), links.get("component"), links.get("primary"))
    if initial_view == "schematic":
        return _first_deep_link(
            links.get("schematic_net"),
            links.get("schematic_pin"),
            links.get("schematic_component"),
            links.get("schematic"),
            links.get("primary"),
        )
    if initial_view == "nets":
        return _first_deep_link(
            links.get("net"),
            links.get("graph"),
            links.get("schematic_net"),
            links.get("primary"),
        )
    if initial_view == "components":
        return _first_deep_link(links.get("component"), links.get("pin"), links.get("primary"))
    return _first_deep_link(
        links.get("primary"),
        links.get("component"),
        links.get("pin"),
        links.get("photo"),
        links.get("schematic"),
        links.get("schematic_component"),
        links.get("schematic_pin"),
        links.get("schematic_net"),
        links.get("net"),
        links.get("graph"),
    )


def widget_preferred_deep_link(payload: dict[str, Any]) -> str:
    initial_view = normalized_widget_view(payload.get("initial_view"))
    targets = payload.get("targets")
    if isinstance(targets, list):
        for target in targets:
            if isinstance(target, dict):
                link = widget_target_deep_link(target, initial_view)
                if link:
                    return link
    return widget_default_deep_link(initial_view)


def absolute_workbench_href(base_url: str, deep_link: str) -> str:
    base = base_url.rstrip("/")
    link = deep_link.strip() or "/"
    if link.startswith(("http://", "https://")):
        return link
    if not base:
        return link
    path = link if link.startswith("/") else f"/{link}"
    return f"{base}{path}"


def add_widget_workbench_route(payload: dict[str, Any]) -> None:
    base_url = str(payload.get("workbench_url") or payload.get("workbenchUrl") or "").strip()
    deep_link = widget_preferred_deep_link(payload)
    payload["workbench_deep_link"] = deep_link
    payload["workbench_href"] = absolute_workbench_href(base_url, deep_link)


def first_measurement_position(positions: dict[str, Any]) -> dict[str, Any] | None:
    photos = positions.get("photos")
    if not isinstance(photos, list):
        return None
    for view_name in MEASUREMENT_ALLOWED_VIEW_PRIORITY:
        for photo in photos:
            if isinstance(photo, dict) and photo.get("view_name") == view_name:
                return photo
    return None


def measurement_refdes(target: dict[str, Any]) -> str:
    component = target.get("component") if isinstance(target.get("component"), dict) else {}
    pin = target.get("pin") if isinstance(target.get("pin"), dict) else {}
    visual_component = (
        target.get("visual_component") if isinstance(target.get("visual_component"), dict) else {}
    )
    return str(
        target.get("refdes")
        or pin.get("refdes")
        or component.get("refdes")
        or visual_component.get("refdes")
        or ""
    ).strip()


def measurement_pin_number(target: dict[str, Any]) -> str:
    pin = target.get("pin") if isinstance(target.get("pin"), dict) else {}
    return str(
        target.get("pin_number") or pin.get("pin_number") or target.get("net_pin") or ""
    ).strip()


def measurement_label(target: dict[str, Any]) -> str:
    label = str(target.get("label") or "").strip()
    refdes = measurement_refdes(target)
    pin_number = measurement_pin_number(target)
    if refdes and pin_number:
        return f"{refdes}.{pin_number}"
    return label or refdes or str(target.get("id") or "").strip()


def target_measurement_entry(
    target: dict[str, Any],
    *,
    direct: bool,
    source: str,
) -> dict[str, Any] | None:
    positions = target.get("positions") if isinstance(target.get("positions"), dict) else {}
    photo = first_measurement_position(positions)
    if photo is None:
        return None
    view_name = str(photo.get("view_name") or "")
    refdes = measurement_refdes(target)
    pin_number = measurement_pin_number(target)
    entry: dict[str, Any] = {
        "label": measurement_label(target),
        "kind": str(target.get("kind") or source or "target"),
        "direct_target": direct,
        "source": source,
        "refdes": refdes,
        "pin_number": pin_number,
        "selected_view_name": view_name,
        "selected_photo_id": photo.get("photo_id"),
        "deep_link": photo.get("deep_link") or target.get("deep_link") or "",
        "selection_reason": (
            "direct target on front with cache installed"
            if direct and view_name == "front"
            else "direct target on main-board solder side"
            if direct
            else "same-net substitute on front with cache installed"
            if view_name == "front"
            else "same-net substitute on main-board solder side"
        ),
    }
    return {key: value for key, value in entry.items() if value not in ("", None)}


def suppress_disallowed_measurement_photos(
    target: dict[str, Any], selected_entry: dict[str, Any] | None
) -> list[str]:
    positions = target.get("positions") if isinstance(target.get("positions"), dict) else {}
    suppressed: list[str] = []
    for key in ("photos", "pin1"):
        rows = positions.get(key)
        if not isinstance(rows, list):
            continue
        allowed_rows = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            view_name = str(row.get("view_name") or "")
            if view_name in MEASUREMENT_DISALLOWED_VIEWS:
                if view_name not in suppressed:
                    suppressed.append(view_name)
                continue
            allowed_rows.append(row)

        def row_priority(row: dict[str, Any]) -> int:
            view_name = str(row.get("view_name") or "")
            if view_name in MEASUREMENT_ALLOWED_VIEW_PRIORITY:
                return MEASUREMENT_ALLOWED_VIEW_PRIORITY.index(view_name)
            return len(MEASUREMENT_ALLOWED_VIEW_PRIORITY)

        positions[key] = sorted(allowed_rows, key=row_priority)
    if selected_entry and isinstance(target.get("deep_links"), dict):
        deep_link = str(selected_entry.get("deep_link") or "")
        if deep_link:
            target["deep_links"]["photo"] = deep_link
    return suppressed


def add_accessible_measurement_targets(payload: dict[str, Any]) -> None:
    targets = payload.get("targets")
    if not isinstance(targets, list):
        return

    direct_entries: list[dict[str, Any]] = []
    substitute_entries: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str]] = set()

    def add_entry(entry: dict[str, Any] | None, bucket: list[dict[str, Any]]) -> None:
        if not entry:
            return
        key = (
            str(entry.get("refdes") or ""),
            str(entry.get("pin_number") or ""),
            str(entry.get("selected_view_name") or ""),
            str(entry.get("source") or ""),
        )
        if key in seen:
            return
        seen.add(key)
        bucket.append(entry)

    for target in targets:
        if not isinstance(target, dict):
            continue
        target_kind = str(target.get("kind") or "")
        direct = target_kind in {"component", "pin"}
        entry = target_measurement_entry(target, direct=direct, source="requested_target")
        suppressed_views = suppress_disallowed_measurement_photos(target, entry)
        if direct:
            add_entry(entry, direct_entries)
        elif entry:
            add_entry(entry, substitute_entries)

        positions = target.get("positions") if isinstance(target.get("positions"), dict) else {}
        photos = positions.get("photos") if isinstance(positions.get("photos"), list) else []
        blocked_views = [
            str(photo.get("view_name"))
            for photo in photos
            if isinstance(photo, dict) and photo.get("view_name") in MEASUREMENT_DISALLOWED_VIEWS
        ]
        blocked_views.extend(view for view in suppressed_views if view not in blocked_views)
        if blocked_views and not entry:
            blocked.append(
                {
                    "label": measurement_label(target),
                    "kind": target_kind,
                    "blocked_views": blocked_views,
                    "reason": "not accessible with cache installed measurement rule",
                }
            )

        child = target.get("visual_component")
        if isinstance(child, dict):
            child_entry = target_measurement_entry(child, direct=False, source="visual_component")
            suppress_disallowed_measurement_photos(child, child_entry)
            add_entry(child_entry, substitute_entries)
        component_targets = target.get("component_targets")
        if isinstance(component_targets, list):
            for child in component_targets:
                if isinstance(child, dict):
                    child_entry = target_measurement_entry(
                        child, direct=False, source="same_net_component_target"
                    )
                    suppress_disallowed_measurement_photos(child, child_entry)
                    add_entry(
                        child_entry,
                        substitute_entries,
                    )

    payload["accessible_measurement_targets"] = direct_entries or substitute_entries
    if blocked:
        payload["blocked_measurement_targets"] = blocked


_SCHEMATIC_W = 2835
_SCHEMATIC_H = 1772
_PHOTO_META: dict[int, dict[str, Any]] = {
    1: {
        "filename": "front.widget.jpg",
        "width": 2400,
        "height": 698,
        "title": "Component side (cache installed)",
    },
    2: {
        "filename": "front_exposed.widget.jpg",
        "width": 2400,
        "height": 709,
        "title": "Component side (cache removed)",
    },
    3: {"filename": "back.widget.jpg", "width": 2400, "height": 721, "title": "Solder side"},
    4: {
        "filename": "cache_board.widget.jpg",
        "width": 2200,
        "height": 1426,
        "title": "Cache board — chip side",
    },
    5: {
        "filename": "cache_board_back.widget.jpg",
        "width": 2200,
        "height": 1434,
        "title": "Cache board — connector side",
    },
}


def _is_claude_client(client_name: str) -> bool:
    return "claude" in client_name.lower()


def _pil_font(size: int = 14) -> Any:
    try:
        from PIL import ImageFont

        for path in (
            "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationMono-Bold.ttf",
            "/usr/share/fonts/truetype/freefont/FreeMono.ttf",
        ):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
        return ImageFont.load_default()
    except Exception:
        return None


def _schematic_locator_png(row: dict[str, Any], label: str) -> bytes:
    from PIL import Image, ImageDraw
    import io as _io

    IMG_W, IMG_H = 400, 290
    x = float(row.get("x") or _SCHEMATIC_W / 2)
    y = float(row.get("y") or _SCHEMATIC_H / 2)
    raw = [row.get(k) for k in ("bbox_x1", "bbox_y1", "bbox_x2", "bbox_y2")]
    has_bbox = all(v is not None for v in raw)
    if has_bbox:
        bx1, by1, bx2, by2 = (float(v) for v in raw)
        cx, cy = (bx1 + bx2) / 2, (by1 + by2) / 2
        hw = max(90.0, (bx2 - bx1) / 2 + 80)
        hh = max(65.0, (by2 - by1) / 2 + 80)
    else:
        cx, cy = x, y
        bx1, by1, bx2, by2 = cx - 12, cy - 12, cx + 12, cy + 12
        hw, hh = 90.0, 65.0
    vx1 = max(0.0, cx - hw)
    vy1 = max(0.0, cy - hh)
    vx2 = min(float(_SCHEMATIC_W), cx + hw)
    vy2 = min(float(_SCHEMATIC_H), cy + hh)
    vw, vh = max(1.0, vx2 - vx1), max(1.0, vy2 - vy1)

    def to_px(sx: float, sy: float) -> tuple[int, int]:
        return (int((sx - vx1) / vw * IMG_W), int((sy - vy1) / vh * IMG_H))

    img = Image.new("RGB", (IMG_W, IMG_H), "#f4f9f8")
    draw = ImageDraw.Draw(img)
    step_svgu = 50
    gx = math.floor(vx1 / step_svgu) * step_svgu
    while gx <= vx2:
        px, _ = to_px(gx, vy1)
        draw.line([(px, 0), (px, IMG_H)], fill="#b8d8d4", width=1)
        gx += step_svgu
    gy = math.floor(vy1 / step_svgu) * step_svgu
    while gy <= vy2:
        _, py = to_px(vx1, gy)
        draw.line([(0, py), (IMG_W, py)], fill="#b8d8d4", width=1)
        gy += step_svgu
    color = (31, 122, 77)
    px1, py1 = to_px(bx1, by1)
    px2, py2 = to_px(bx2, by2)
    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)
    odraw.rectangle([px1, py1, px2, py2], fill=(31, 122, 77, 33), outline=color + (255,), width=3)
    img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
    draw = ImageDraw.Draw(img)
    lx, ly = px1 + 4, py1 - 20 if py1 > 24 else py2 + 4
    font = _pil_font(14)
    if font:
        draw.text((lx, ly), label, fill=color, font=font)
    buf = _io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def _photo_locator_png(row: dict[str, Any], label: str, workbench_url: str) -> bytes:
    from PIL import Image, ImageDraw
    import io as _io

    photo_id = int(row.get("photo_id") or 1)
    meta = _PHOTO_META.get(photo_id, _PHOTO_META[1])
    pw, ph = meta["width"], meta["height"]

    def to_px(v: Any, dim: int) -> float:
        n = float(v)
        return n * dim if abs(n) <= 1.5 else n

    cx = to_px(row.get("x", 0.5), pw)
    cy = to_px(row.get("y", 0.5), ph)
    raw = [row.get(k) for k in ("bbox_x1", "bbox_y1", "bbox_x2", "bbox_y2")]
    has_bbox = all(v is not None for v in raw)
    if has_bbox:
        bx1 = to_px(raw[0], pw)
        by1 = to_px(raw[1], ph)
        bx2 = to_px(raw[2], pw)
        by2 = to_px(raw[3], ph)
        cx, cy = (bx1 + bx2) / 2, (by1 + by2) / 2
        hw = max(95.0, (bx2 - bx1) / 2 + 90)
        hh = max(65.0, (by2 - by1) / 2 + 90)
    else:
        bx1, by1, bx2, by2 = cx - 24, cy - 24, cx + 24, cy + 24
        hw, hh = 95.0, 65.0
    vx1 = max(0.0, cx - hw)
    vy1 = max(0.0, cy - hh)
    vx2 = min(float(pw), cx + hw)
    vy2 = min(float(ph), cy + hh)

    try:
        photo_url = f"{workbench_url}/assets/widget/{meta['filename']}"
        with urlopen(photo_url, timeout=4) as resp:
            jpg_bytes = resp.read()
        photo = Image.open(_io.BytesIO(jpg_bytes))
        crop = photo.crop((int(vx1), int(vy1), int(vx2), int(vy2)))
        out_w = 400
        out_h = max(1, int((vy2 - vy1) / max(1, vx2 - vx1) * out_w))
        crop = crop.resize((out_w, out_h), Image.LANCZOS)
        draw = ImageDraw.Draw(crop)
        sx = out_w / max(1, vx2 - vx1)
        sy = out_h / max(1, vy2 - vy1)
        mx1 = int((bx1 - vx1) * sx)
        my1 = int((by1 - vy1) * sy)
        mx2 = int((bx2 - vx1) * sx)
        my2 = int((by2 - vy1) * sy)
        sw = max(3, out_w // 80)
        draw.rectangle([mx1, my1, mx2, my2], outline=(255, 102, 0), width=sw)
        font = _pil_font(max(12, sw * 4))
        lx = mx1
        ly = my1 - sw * 5 - 4
        if ly < 2:
            ly = my2 + 4
        if font:
            draw.text((lx + 3, ly), label, fill=(255, 102, 0), font=font)
        buf = _io.BytesIO()
        crop.save(buf, format="PNG", optimize=True)
        return buf.getvalue()
    except Exception:
        img = Image.new("RGB", (400, 80), "#222")
        draw = ImageDraw.Draw(img)
        draw.text((10, 30), f"{label} — photo unavailable", fill="white")
        buf = _io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()


def _png_image_content(png: bytes) -> dict[str, Any]:
    data = base64.standard_b64encode(png).decode("ascii")
    return {"type": "image", "data": data, "mimeType": "image/png"}


def _claude_visual_content(payload: dict[str, Any], workbench_url: str) -> list[dict[str, Any]]:
    view = str(payload.get("initial_view") or "")
    show_schematic = view in ("", "schematic", "components", "nets")
    show_photo = view in ("", "photo")

    items: list[dict[str, Any]] = []
    for target in payload.get("targets") or []:
        label = str(target.get("label") or target.get("refdes") or "?")
        component = target.get("component") or {}
        value = str(component.get("value_text") or component.get("family_or_type") or "")
        type_desc = f" ({value})" if value else ""
        positions = target.get("positions") or {}
        deep_links = target.get("deep_links") or {}

        if show_schematic:
            for row in positions.get("schematic") or []:
                occ = row.get("occurrence_index")
                occ_label = label if not occ or str(occ) == "1" else f"{label} #{occ}"
                link = (
                    row.get("deep_link")
                    or deep_links.get("schematic")
                    or deep_links.get("primary")
                    or ""
                )
                abs_link = f"{workbench_url}{link}" if link.startswith("/") else link
                x = row.get("x")
                y = row.get("y")
                pos = (
                    f" at ({float(x):.0f}, {float(y):.0f})"
                    if x is not None and y is not None
                    else ""
                )
                items.append(
                    {
                        "type": "text",
                        "text": (
                            f"{occ_label}{type_desc} — schematic location{pos}. "
                            f"[Open in workbench]({abs_link})"
                        ),
                    }
                )
                items.append(_png_image_content(_schematic_locator_png(row, occ_label)))

        if show_photo:
            for row in (positions.get("photos") or [])[:1]:
                link = (
                    row.get("deep_link")
                    or deep_links.get("photo")
                    or deep_links.get("primary")
                    or ""
                )
                abs_link = f"{workbench_url}{link}" if link.startswith("/") else link
                meta = _PHOTO_META.get(int(row.get("photo_id") or 1), _PHOTO_META[1])
                items.append(
                    {
                        "type": "text",
                        "text": (
                            f"{label}{type_desc} — photo location on {meta['title']}. "
                            f"[Open in workbench]({abs_link})"
                        ),
                    }
                )
                items.append(_png_image_content(_photo_locator_png(row, label, workbench_url)))

    if not items:
        summary = str(payload.get("summary") or "TWGS Workbench")
        items.append(
            {
                "type": "text",
                "text": (
                    f"{summary} — no visual position data found for this target. "
                    f"[Open workbench]({workbench_url})"
                ),
            }
        )
    return items


def call_tool(
    client: WorkbenchClient, name: str, args: dict[str, Any] | None = None, client_name: str = ""
) -> dict[str, Any]:
    if name not in TOOL_SPECS_BY_NAME:
        raise ValueError(f"unknown tool: {name}")
    tool_args = args or {}

    if name == "get_api_help":
        return client.get_json("/api/v1/help")
    if name == "get_component":
        refdes = quote(require_arg(tool_args, "refdes"), safe="")
        return client.get_json(f"/api/v1/components/{refdes}")
    if name == "get_swappable_parts":
        params = {
            "refdes": as_list(tool_args.get("refdes")) + as_list(tool_args.get("component")),
            "easy_only": "1" if truthy_arg(tool_args.get("easy_only")) else "",
        }
        return client.get_json("/api/v1/swapability", params)
    if name == "get_pin":
        refdes = quote(require_arg(tool_args, "refdes"), safe="")
        pin_number = quote(require_arg(tool_args, "pin_number"), safe="")
        return client.get_json(f"/api/v1/components/{refdes}/pins/{pin_number}")
    if name == "get_net":
        identifier = quote(require_arg(tool_args, "identifier"), safe="")
        return client.get_json(f"/api/v1/nets/{identifier}")
    if name == "get_power_rail":
        rail = quote(require_arg(tool_args, "rail"), safe="")
        return client.get_json(f"/api/v1/power-rails/{rail}")
    if name == "get_understanding":
        params = {
            "target_kind": str(tool_args.get("target_kind") or "").strip(),
            "identifier": str(tool_args.get("identifier") or "").strip(),
            "target": str(tool_args.get("target") or "").strip(),
            "include_drafts": "1" if truthy_arg(tool_args.get("include_drafts")) else "",
        }
        return client.get_json("/api/v1/understanding", params)
    if name == "get_visual_targets":
        params = {
            "component": as_list(tool_args.get("component")),
            "pin": as_list(tool_args.get("pin")),
            "net": as_list(tool_args.get("net")),
        }
        return client.get_json("/api/v1/visual-targets", params)
    if name in {
        "show_twgs_workbench",
        "open_workbench_widget",
        "open_workbench_widget_v21_natural",
        "open_workbench_widget_v22_vector",
        "open_workbench_widget_v23_overview",
        "open_workbench_widget_v24_light",
        "open_workbench_widget_v25_workbench",
        "open_workbench_widget_v26_native",
        "open_workbench_widget_v27_shared_markers",
    }:
        params = {
            "component": as_list(tool_args.get("component")),
            "pin": as_list(tool_args.get("pin")),
            "net": as_list(tool_args.get("net")),
        }
        params, initial_view, resolved_targets = resolve_widget_target_phrases(
            client, tool_args, params
        )
        has_targets = any(params.values())
        payload = (
            client.get_json("/api/v1/visual-targets", params)
            if has_targets
            else {"schema": "twgs-workbench-widget-v1", "targets": [], "missing": []}
        )
        if resolved_targets:
            payload["resolved_targets"] = resolved_targets
        if initial_view:
            payload["initial_view"] = initial_view
        payload["summary"] = str(tool_args.get("summary") or "").strip() or (
            f"{len(payload.get('targets', []))} workbench target(s)"
            if payload.get("targets")
            else f"Nothing found for {resolved_targets[0]['phrase']!r}."
            if resolved_targets
            else "TWGS Workbench connector is ready."
        )
        payload["widget_version"] = WIDGET_DISPLAY_VERSION
        payload["workbench_url"] = client.base_url
        add_same_net_components(client, payload)
        add_accessible_measurement_targets(payload)
        add_widget_workbench_route(payload)
        if _is_claude_client(client_name):
            payload["_claude_content"] = _claude_visual_content(payload, client.base_url)
        else:
            payload["widget_uri"] = WIDGET_URI
        return payload

    raise AssertionError(f"tool dispatch missing for {name}")


def jsonrpc_result(message_id: object, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": message_id, "result": result}


def jsonrpc_error(
    message_id: object, code: int, message: str, data: object | None = None
) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": message_id, "error": error}


def tool_result_payload(payload: dict[str, Any]) -> dict[str, Any]:
    claude_content = payload.pop("_claude_content", None)
    if claude_content is not None:
        # Omit structuredContent so Claude Desktop uses the content array
        # (when both are present, Claude Desktop prefers structuredContent).
        return {
            "content": claude_content,
            "isError": False,
        }
    add_accessible_measurement_targets(payload)
    if payload.get("widget_uri"):
        add_widget_workbench_route(payload)
    payload.setdefault("diagnostic_measurement_rules", DIAGNOSTIC_MEASUREMENT_RULES)
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    result = {
        "structuredContent": payload,
        "content": [{"type": "text", "text": text}],
        "isError": False,
    }
    if payload.get("widget_uri"):
        result["_meta"] = {
            "ui": {"resourceUri": payload["widget_uri"]},
            "openai/outputTemplate": payload["widget_uri"],
            "widget_uri": payload["widget_uri"],
            "widget_version": payload.get("widget_version", WIDGET_DISPLAY_VERSION),
        }
    return result


def tool_error_payload(message: str) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": message}],
        "isError": True,
    }


def resources_list_payload() -> dict[str, Any]:
    return {
        "resources": [
            {
                "uri": WIDGET_URI,
                "name": "TWGS Workbench widget",
                "title": "TWGS Workbench",
                "description": "ChatGPT-hosted native TWGS Workbench target viewer.",
                "mimeType": WIDGET_MIME_TYPE,
            }
        ]
    }


def resource_read_payload(uri: str) -> dict[str, Any]:
    if uri not in WIDGET_COMPAT_URIS:
        raise ValueError(f"unknown resource: {uri}")
    domains = widget_csp_domains()
    return {
        "contents": [
            {
                "uri": uri,
                "mimeType": WIDGET_MIME_TYPE,
                "text": widget_html(),
                "_meta": {
                    "ui": {
                        "prefersBorder": True,
                        "csp": {
                            "connectDomains": domains,
                            "resourceDomains": domains,
                        },
                    },
                    "openai/widgetDescription": (
                        "Read-only native TransWarp GS target widget backed by canonical workbench data."
                    ),
                    "openai/widgetPrefersBorder": True,
                    "openai/widgetCSP": {
                        "connect_domains": domains,
                        "resource_domains": domains,
                        "redirect_domains": domains,
                    },
                },
            }
        ]
    }


def handle_mcp_message(
    client: WorkbenchClient, message: dict[str, Any], client_name: str = ""
) -> dict[str, Any] | None:
    if message.get("jsonrpc") != "2.0":
        return jsonrpc_error(message.get("id"), -32600, "Invalid JSON-RPC version")

    method = message.get("method")
    message_id = message.get("id")
    is_request = "id" in message
    if not isinstance(method, str):
        return jsonrpc_error(message_id, -32600, "Missing JSON-RPC method")

    if method == "notifications/initialized":
        return None

    if not is_request:
        return None

    if method == "initialize":
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        requested_version = str(params.get("protocolVersion") or MCP_PROTOCOL_VERSION)
        return jsonrpc_result(
            message_id,
            {
                "protocolVersion": requested_version,
                "capabilities": {
                    "tools": {"listChanged": False},
                    "resources": {"subscribe": False, "listChanged": False},
                },
                "serverInfo": {
                    "name": "twgs-workbench",
                    "title": "TransWarp GS Workbench",
                    "version": __version__,
                },
                "instructions": SERVER_INSTRUCTIONS,
            },
        )

    if method == "ping":
        return jsonrpc_result(message_id, {})

    if method == "tools/list":
        return jsonrpc_result(
            message_id,
            {
                "tools": [spec.to_mcp_tool() for spec in TOOL_SPECS],
            },
        )

    if method == "tools/call":
        params = message.get("params")
        if not isinstance(params, dict):
            return jsonrpc_error(message_id, -32602, "tools/call params must be an object")
        name = params.get("name")
        arguments = params.get("arguments", {})
        if not isinstance(name, str):
            return jsonrpc_error(message_id, -32602, "tools/call params.name must be a string")
        if not isinstance(arguments, dict):
            return jsonrpc_error(
                message_id, -32602, "tools/call params.arguments must be an object"
            )
        try:
            return jsonrpc_result(
                message_id, tool_result_payload(call_tool(client, name, arguments, client_name))
            )
        except ValueError as exc:
            return jsonrpc_error(message_id, -32602, str(exc))
        except RuntimeError as exc:
            return jsonrpc_result(message_id, tool_error_payload(str(exc)))

    if method == "resources/list":
        return jsonrpc_result(message_id, resources_list_payload())

    if method == "resources/read":
        params = message.get("params")
        if not isinstance(params, dict):
            return jsonrpc_error(message_id, -32602, "resources/read params must be an object")
        uri = params.get("uri")
        if not isinstance(uri, str):
            return jsonrpc_error(message_id, -32602, "resources/read params.uri must be a string")
        try:
            return jsonrpc_result(message_id, resource_read_payload(uri))
        except ValueError as exc:
            return jsonrpc_error(message_id, -32602, str(exc))

    if method == "prompts/list":
        return jsonrpc_result(message_id, {"prompts": []})

    return jsonrpc_error(message_id, -32601, f"Method not found: {method}")


def list_tools_payload() -> dict[str, Any]:
    return {
        "schema": "twgs-connector-tools-v1",
        "mode": "read-only",
        "tools": [spec.to_dict() for spec in TOOL_SPECS],
    }


def check_payload(client: WorkbenchClient) -> dict[str, Any]:
    status = client.get_json("/api/status")
    api_root = client.get_json("/api/v1")
    visual_targets = client.get_json("/api/v1/visual-targets", {"component": "U29"})
    understanding = client.get_json(
        "/api/v1/understanding", {"target_kind": "board", "identifier": "twgs"}
    )
    return {
        "schema": "twgs-connector-check-v1",
        "mode": "read-only",
        "workbench": client.base_url,
        "status": status,
        "api_root": {
            "name": api_root.get("name"),
            "version": api_root.get("version"),
            "has_visual_targets": "/api/v1/visual-targets" in api_root.get("endpoints", []),
            "has_understanding": "/api/v1/understanding" in api_root.get("endpoints", []),
        },
        "visual_targets_ok": bool(visual_targets.get("targets")),
        "understanding_ok": understanding.get("schema") == "twgs-understanding-v1",
    }


def parse_json_arg(raw: str) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc
    if not isinstance(value, dict):
        raise argparse.ArgumentTypeError("JSON argument must be an object")
    return value


def parse_int_arg(raw: str) -> int:
    try:
        return int(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid integer: {raw!r}") from exc


def print_json(payload: object) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def run_mcp_stdio(client: WorkbenchClient) -> int:
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            print(json.dumps(jsonrpc_error(None, -32700, "Parse error")), flush=True)
            continue
        if not isinstance(message, dict):
            print(json.dumps(jsonrpc_error(None, -32600, "Invalid request")), flush=True)
            continue
        response = handle_mcp_message(client, message)
        if response is not None:
            print(json.dumps(response, ensure_ascii=False, separators=(",", ":")), flush=True)
    return 0


class McpHttpHandler(BaseHTTPRequestHandler):
    client: WorkbenchClient
    endpoint_path = "/mcp"
    allowed_origins: set[str]

    def log_message(self, fmt: str, *args: object) -> None:
        if not getattr(self.server, "quiet", False):
            super().log_message(fmt, *args)

    def origin_allowed(self) -> bool:
        origin = self.headers.get("Origin")
        if not origin:
            return True
        if origin in self.allowed_origins:
            return True
        parsed = urlparse(origin)
        return parsed.hostname in {"127.0.0.1", "localhost"}

    def send_json(self, payload: object, status: int = HTTPStatus.OK) -> None:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if urlparse(self.path).path != self.endpoint_path:
            self.send_json({"error": "not found"}, HTTPStatus.NOT_FOUND)
            return
        self.send_response(HTTPStatus.METHOD_NOT_ALLOWED)
        self.send_header("Allow", "POST")
        self.end_headers()

    def do_POST(self) -> None:
        if urlparse(self.path).path != self.endpoint_path:
            self.send_json({"error": "not found"}, HTTPStatus.NOT_FOUND)
            return
        if not self.origin_allowed():
            self.send_json({"error": "origin not allowed"}, HTTPStatus.FORBIDDEN)
            return
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            self.send_json(
                jsonrpc_error(None, -32600, "Invalid Content-Length"), HTTPStatus.BAD_REQUEST
            )
            return
        if length > MAX_MCP_BODY_BYTES:
            self.send_json(
                jsonrpc_error(None, -32600, "Request body too large"),
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
            )
            return
        try:
            message = json.loads(self.rfile.read(max(length, 0)).decode("utf-8"))
        except json.JSONDecodeError:
            self.send_json(jsonrpc_error(None, -32700, "Parse error"), HTTPStatus.BAD_REQUEST)
            return
        if not isinstance(message, dict):
            self.send_json(jsonrpc_error(None, -32600, "Invalid request"), HTTPStatus.BAD_REQUEST)
            return
        response = handle_mcp_message(self.client, message)
        if response is None:
            self.send_response(HTTPStatus.ACCEPTED)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_json(response)


def run_mcp_http(
    client: WorkbenchClient,
    host: str,
    port: int,
    endpoint_path: str,
    allowed_origins: set[str],
    quiet: bool,
) -> int:
    handler_cls = type(
        "ConfiguredMcpHttpHandler",
        (McpHttpHandler,),
        {
            "client": client,
            "endpoint_path": endpoint_path,
            "allowed_origins": allowed_origins,
        },
    )
    server = ThreadingHTTPServer((host, port), handler_cls)
    server.quiet = quiet  # type: ignore[attr-defined]
    print(
        f"TWGS MCP HTTP server listening on http://{host}:{port}{endpoint_path}",
        file=sys.stderr,
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        return 130
    finally:
        server.server_close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--workbench",
        default=DEFAULT_WORKBENCH,
        help=f"Workbench base URL, default {DEFAULT_WORKBENCH!r}",
    )
    parser.add_argument("--timeout", type=float, default=5.0, help="HTTP timeout in seconds")
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("list-tools", help="Print read-only tool schemas as JSON")
    subparsers.add_parser("check", help="Check workbench API and visual-target availability")
    subparsers.add_parser("mcp-stdio", help="Run a newline-delimited MCP stdio server")

    http_parser = subparsers.add_parser(
        "serve-http", help="Run a minimal Streamable HTTP MCP endpoint"
    )
    http_parser.add_argument(
        "--host", default=DEFAULT_MCP_HOST, help=f"Bind host, default {DEFAULT_MCP_HOST}"
    )
    http_parser.add_argument(
        "--port",
        type=parse_int_arg,
        default=DEFAULT_MCP_PORT,
        help=f"Bind port, default {DEFAULT_MCP_PORT}",
    )
    http_parser.add_argument(
        "--path", default=DEFAULT_MCP_PATH, help=f"MCP endpoint path, default {DEFAULT_MCP_PATH}"
    )
    http_parser.add_argument(
        "--allow-origin",
        action="append",
        default=DEFAULT_MCP_ALLOWED_ORIGINS,
        help="Allowed Origin value. Repeatable. localhost origins are always allowed.",
    )
    http_parser.add_argument("--quiet", action="store_true", help="Suppress HTTP request logging")

    call_parser = subparsers.add_parser("call", help="Call one read-only tool and print JSON")
    call_parser.add_argument("tool", choices=sorted(TOOL_SPECS_BY_NAME))
    call_parser.add_argument(
        "--args",
        default={},
        type=parse_json_arg,
        help='Tool arguments as JSON object, e.g. \'{"refdes":"U29"}\'',
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    client = WorkbenchClient(args.workbench, args.timeout)
    try:
        if args.command == "list-tools":
            print_json(list_tools_payload())
            return 0
        if args.command == "check":
            print_json(check_payload(client))
            return 0
        if args.command == "mcp-stdio":
            return run_mcp_stdio(client)
        if args.command == "serve-http":
            return run_mcp_http(
                client,
                args.host,
                args.port,
                args.path,
                set(args.allow_origin),
                args.quiet,
            )
        if args.command == "call":
            print_json(call_tool(client, args.tool, args.args))
            return 0
    except (RuntimeError, ValueError) as exc:
        print_json({"error": str(exc)})
        return 1
    parser.error(f"unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
