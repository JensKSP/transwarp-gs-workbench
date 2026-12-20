#!/usr/bin/env python3
"""SQLite-first TransWarp GS knowledge base and repair workbench."""

from __future__ import annotations

import argparse
import copy
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
import gzip
import hashlib
from html import escape as html_escape
import json
import math
import mimetypes
import os
import re
import sqlite3
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from time import perf_counter
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlencode, urlparse

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from webapp import __version__
from webapp.db import (
    ASSETS_DIR,
    DEFAULT_DB,
    WEBAPP_ROOT,
    connect_db,
    database_readonly,
    query_one,
    query_rows,
    status_payload,
)
from tools import twgs_mcp_server

__all__ = [
    "connect_db",
    "query_one",
    "query_rows",
    "send_no_cache_headers",
    "status_payload",
]

SCHEMATIC_PIN_NAME_FIELDS = ("pin_name_schematic", "schematic_pin_label")


ROBOTS_POLICY = "noindex, nofollow, noarchive, noimageindex, nosnippet"


def send_no_cache_headers(handler: BaseHTTPRequestHandler) -> None:
    handler.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
    handler.send_header("Pragma", "no-cache")
    handler.send_header("Expires", "0")
    handler.send_header("X-Robots-Tag", ROBOTS_POLICY)


def send_revalidate_headers(handler: BaseHTTPRequestHandler, etag: str) -> None:
    """Let the browser keep a copy, and ask each time whether it is still current."""
    handler.send_header("Cache-Control", "no-cache")
    handler.send_header("ETag", etag)
    handler.send_header("Vary", "Accept-Encoding")
    handler.send_header("X-Robots-Tag", ROBOTS_POLICY)


COMPRESSIBLE_TYPES = ("text/", "application/json", "application/javascript", "image/svg+xml")
MIN_COMPRESSED_BYTES = 1024


def compress(body: bytes) -> bytes:
    # Without a timestamp, the same body always compresses to the same bytes.
    return gzip.compress(body, compresslevel=6, mtime=0)


def body_etag(body: bytes) -> str:
    # Weak, because the compressed and the plain form share it.
    return f'W/"{hashlib.sha256(body).hexdigest()[:32]}"'


def accepts_gzip(handler: BaseHTTPRequestHandler) -> bool:
    for choice in str(handler.headers.get("Accept-Encoding") or "").split(","):
        name, _, options = choice.partition(";")
        if name.strip().lower() in {"gzip", "*"}:
            quality = options.replace(" ", "").lower().removeprefix("q=") or "1"
            return quality.strip("0.") != ""
    return False


def has_current_copy(handler: BaseHTTPRequestHandler, etag: str) -> bool:
    known = str(handler.headers.get("If-None-Match") or "")
    tags = {tag.strip().removeprefix("W/") for tag in known.split(",")}
    return "*" in tags or etag.removeprefix("W/") in tags


@dataclass(frozen=True)
class PreparedBody:
    """A response that is compressed once and then sent many times."""

    etag: str
    size: int
    compressed: bytes

    @classmethod
    def of(cls, body: bytes) -> PreparedBody:
        return cls(body_etag(body), len(body), compress(body))

    def plain(self) -> bytes:
        return gzip.decompress(self.compressed)


def send_reusable_body(
    handler: BaseHTTPRequestHandler,
    body: bytes | PreparedBody,
    content_type: str,
    send_extra_headers: Callable[[BaseHTTPRequestHandler], None] | None = None,
) -> None:
    """Send a successful GET response, or only its headers if the browser's copy is current."""
    etag = body.etag if isinstance(body, PreparedBody) else body_etag(body)
    is_current = has_current_copy(handler, etag)
    payload = b""
    encoding = ""
    if not is_current:
        if isinstance(body, PreparedBody):
            encoding = "gzip" if accepts_gzip(handler) else ""
            payload = body.compressed if encoding else body.plain()
        else:
            payload = body
            if (
                len(body) >= MIN_COMPRESSED_BYTES
                and content_type.startswith(COMPRESSIBLE_TYPES)
                and accepts_gzip(handler)
            ):
                encoding = "gzip"
                payload = compress(body)
    handler.send_response(HTTPStatus.NOT_MODIFIED if is_current else HTTPStatus.OK)
    send_revalidate_headers(handler, etag)
    if send_extra_headers is not None:
        send_extra_headers(handler)
    if not is_current:
        handler.send_header("Content-Type", content_type)
        if encoding:
            handler.send_header("Content-Encoding", encoding)
        handler.send_header("Content-Length", str(len(payload)))
    handler.end_headers()
    handler.wfile.write(payload)


def send_cross_origin_asset_headers(handler: BaseHTTPRequestHandler) -> None:
    handler.send_header("Access-Control-Allow-Origin", "*")
    handler.send_header("Access-Control-Allow-Methods", "GET, HEAD, OPTIONS")
    handler.send_header("Access-Control-Allow-Headers", "Content-Type, Range")
    handler.send_header("Timing-Allow-Origin", "*")
    handler.send_header("Cross-Origin-Resource-Policy", "cross-origin")
    handler.send_header("X-Content-Type-Options", "nosniff")


def send_cross_origin_api_headers(handler: BaseHTTPRequestHandler) -> None:
    handler.send_header("Access-Control-Allow-Origin", "*")
    handler.send_header("Access-Control-Allow-Methods", "GET, HEAD, OPTIONS")
    handler.send_header("Access-Control-Allow-Headers", "Content-Type")
    handler.send_header("Timing-Allow-Origin", "*")
    handler.send_header("X-Content-Type-Options", "nosniff")


def send_cross_origin_mcp_headers(handler: BaseHTTPRequestHandler) -> None:
    handler.send_header("Access-Control-Allow-Origin", "*")
    handler.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
    handler.send_header(
        "Access-Control-Allow-Headers",
        "Content-Type, MCP-Protocol-Version, MCP-Session-Id",
    )
    handler.send_header("Timing-Allow-Origin", "*")
    handler.send_header("X-Content-Type-Options", "nosniff")


ROBOTS_TXT = """User-agent: *
Disallow: /
"""

MCP_PATH = "/mcp"
MCP_PATHS = {MCP_PATH, "/mcp-v21"}
DEFAULT_PUBLIC_BASE_URL = "http://127.0.0.1:8080"
DEFAULT_PUBLIC_MCP_URL = f"{DEFAULT_PUBLIC_BASE_URL}{MCP_PATH}"
WIDGET_EVENT_LAST_LOG: dict[tuple[str, str], float] = {}
MAX_MCP_BODY_BYTES = 1 << 20


CHATGPT_WIDGET_HOST_MARKERS = ("web-sandbox.oaiusercontent.com",)
HEAVY_SCHEMATIC_ASSET = "schematic/TWGS_schematic.runtime.svg"
WIDGET_SCHEMATIC_PREVIEW = "widget/TWGS_schematic.widget.jpg"


def truthy(value: str | None) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def timestamp() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def log_event(message: str, **fields: object) -> None:
    detail = " ".join(f"{key}={value}" for key, value in fields.items())
    print(f"[twgs-app] {timestamp()} {message}{(' ' + detail) if detail else ''}", flush=True)


def mcp_trace_enabled() -> bool:
    return truthy(os.environ.get("TWGS_MCP_TRACE"))


def widget_trace_enabled() -> bool:
    return mcp_trace_enabled() or truthy(os.environ.get("TWGS_WIDGET_TRACE"))


def safe_log_value(value: object, *, limit: int = 180) -> str:
    text = str(value if value is not None else "")
    text = " ".join(text.split())
    if len(text) > limit:
        return f"{text[:limit]}..."
    return text


def is_chatgpt_widget_request(handler: BaseHTTPRequestHandler) -> bool:
    signals = " ".join(
        str(handler.headers.get(name, ""))
        for name in ("Origin", "Referer", "Sec-Fetch-Site", "User-Agent")
    ).lower()
    return any(marker in signals for marker in CHATGPT_WIDGET_HOST_MARKERS)


def json_bytes(payload: object, *, compact: bool = False) -> bytes:
    if compact:
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")


def json_response(
    handler: BaseHTTPRequestHandler, payload: object, status: int = 200, *, compact: bool = False
) -> None:
    send_json_bytes(handler, json_bytes(payload, compact=compact), status)


def send_json_bytes(
    handler: BaseHTTPRequestHandler, body: bytes | PreparedBody, status: int = 200
) -> None:
    if status == HTTPStatus.OK:
        send_reusable_body(
            handler, body, "application/json; charset=utf-8", send_cross_origin_api_headers
        )
        return
    if isinstance(body, PreparedBody):
        body = body.plain()
    handler.send_response(status)
    send_no_cache_headers(handler)
    send_cross_origin_api_headers(handler)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def mcp_json_response(handler: BaseHTTPRequestHandler, payload: object, status: int = 200) -> None:
    body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    handler.send_response(status)
    send_no_cache_headers(handler)
    send_cross_origin_mcp_headers(handler)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def query_flag(params: dict[str, list[str]], name: str, default: bool = True) -> bool:
    values = params.get(name)
    if not values:
        return default
    value = values[-1].strip().lower()
    if value in {"0", "false", "no", "off"}:
        return False
    if value in {"1", "true", "yes", "on"}:
        return True
    return default


def apply_pin_payload_options(payload: object, params: dict[str, list[str]]) -> object:
    if query_flag(params, "include_schematic_pin_name", True):
        return payload

    def scrub(value: object) -> None:
        if isinstance(value, dict):
            for field in SCHEMATIC_PIN_NAME_FIELDS:
                value.pop(field, None)
            for child in value.values():
                scrub(child)
        elif isinstance(value, list):
            for child in value:
                scrub(child)

    scrub(payload)
    return payload


@lru_cache(maxsize=4)
def prepared_page(body: str) -> PreparedBody:
    return PreparedBody.of(body.encode("utf-8"))


def html_response(handler: BaseHTTPRequestHandler, body: str, status: int = 200) -> None:
    if status == HTTPStatus.OK:
        send_reusable_body(handler, prepared_page(body), "text/html; charset=utf-8")
        return
    payload = body.encode("utf-8")
    handler.send_response(status)
    send_no_cache_headers(handler)
    handler.send_header("Content-Type", "text/html; charset=utf-8")
    handler.send_header("Content-Length", str(len(payload)))
    handler.end_headers()
    handler.wfile.write(payload)


def head_response(
    handler: BaseHTTPRequestHandler,
    content_type: str,
    content_length: int,
    status: int = 200,
) -> None:
    handler.send_response(status)
    send_no_cache_headers(handler)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(content_length))
    handler.end_headers()


def text_response(
    handler: BaseHTTPRequestHandler,
    body: str,
    content_type: str = "text/plain; charset=utf-8",
    status: int = 200,
) -> None:
    payload = body.encode("utf-8")
    handler.send_response(status)
    send_no_cache_headers(handler)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(payload)))
    handler.end_headers()
    handler.wfile.write(payload)


def safe_asset_path(relative: str) -> Path | None:
    asset_ref = PurePosixPath(relative)
    if asset_ref.is_absolute() or not asset_ref.parts or ".." in asset_ref.parts:
        return None
    assets_root = ASSETS_DIR.resolve()
    asset_path = ASSETS_DIR.joinpath(*asset_ref.parts).resolve()
    if asset_path != assets_root and assets_root not in asset_path.parents:
        return None
    # Serve provenance indexes only, even if a stale checkout still has copies.
    if asset_path.is_relative_to(assets_root / "reference") and asset_path.name != "Index.md":
        return None
    if asset_path.suffix.lower() in {".pdf", ".bin", ".rom", ".abl", ".jed"}:
        return None
    return asset_path if asset_path.is_file() else None


def asset_content_type(path: Path) -> str:
    if path.suffix in {".md", ".txt"}:
        return "text/plain; charset=utf-8"
    return mimetypes.guess_type(path.name)[0] or "application/octet-stream"


@lru_cache(maxsize=64)
def prepared_asset_for_stat(path_text: str, size: int, mtime_ns: int) -> PreparedBody:
    del size, mtime_ns
    return PreparedBody.of(Path(path_text).read_bytes())


def asset_body(path: Path, content_type: str) -> bytes | PreparedBody:
    stat = path.stat()
    # Photos are compressed already, so only text is worth keeping in memory.
    if stat.st_size < MIN_COMPRESSED_BYTES or not content_type.startswith(COMPRESSIBLE_TYPES):
        return path.read_bytes()
    return prepared_asset_for_stat(str(path), stat.st_size, stat.st_mtime_ns)


def asset_response(handler: BaseHTTPRequestHandler, request_path: str) -> None:
    request_started = perf_counter()
    relative = unquote(request_path.removeprefix("/assets/"))
    if relative == HEAVY_SCHEMATIC_ASSET and is_chatgpt_widget_request(handler):
        location = f"/assets/{WIDGET_SCHEMATIC_PREVIEW}?v={twgs_mcp_server.WIDGET_ASSET_VERSION}"
        log_event(
            "asset redirected",
            path=safe_log_value(f"/assets/{relative}"),
            location=location,
            host=safe_log_value(handler.headers.get("Host", "")),
            origin=safe_log_value(handler.headers.get("Origin", "")),
            referer=safe_log_value(handler.headers.get("Referer", "")),
        )
        handler.send_response(HTTPStatus.FOUND)
        send_no_cache_headers(handler)
        send_cross_origin_asset_headers(handler)
        handler.send_header("Location", location)
        handler.send_header("Content-Length", "0")
        handler.end_headers()
        return
    if relative == "install_twgs_workbench.py":
        asset_path = safe_asset_path(relative)
        if asset_path is None:
            json_response(handler, {"error": "not found"}, status=HTTPStatus.NOT_FOUND)
            return
        public_base_url = (
            os.environ.get("TWGS_PUBLIC_BASE_URL", "").strip().rstrip("/")
            or DEFAULT_PUBLIC_BASE_URL
        )
        public_mcp_url = os.environ.get("TWGS_PUBLIC_MCP_URL", "").strip()
        if not public_mcp_url:
            public_mcp_url = f"{public_base_url}{MCP_PATH}"
        source = asset_path.read_text(encoding="utf-8")
        source = source.replace(
            f'MCP_URL = "{DEFAULT_PUBLIC_MCP_URL}"',
            f'MCP_URL = "{public_mcp_url}"',
        ).replace(
            f'PROXY_URL = "{DEFAULT_PUBLIC_BASE_URL}/assets/twgs_mcp_proxy.py"',
            f'PROXY_URL = "{public_base_url}/assets/twgs_mcp_proxy.py"',
        )
        payload = source.encode("utf-8")
        handler.send_response(HTTPStatus.OK)
        send_no_cache_headers(handler)
        handler.send_header("Content-Type", "text/x-python; charset=utf-8")
        handler.send_header(
            "Content-Disposition", 'attachment; filename="install_twgs_workbench.py"'
        )
        handler.send_header("Content-Length", str(len(payload)))
        handler.end_headers()
        handler.wfile.write(payload)
        return
    asset_path = safe_asset_path(relative)
    if asset_path is None:
        json_response(handler, {"error": "not found"}, status=HTTPStatus.NOT_FOUND)
        return
    content_type = asset_content_type(asset_path)
    payload = asset_body(asset_path, content_type)
    payload_size = payload.size if isinstance(payload, PreparedBody) else len(payload)
    trace_asset = widget_trace_enabled() and (
        relative.startswith("widget/")
        or relative.startswith("schematic/")
        or relative.startswith("photos/")
    )
    if trace_asset:
        log_event(
            "asset request",
            path=safe_log_value(f"/assets/{relative}"),
            bytes=payload_size,
            host=safe_log_value(handler.headers.get("Host", "")),
            origin=safe_log_value(handler.headers.get("Origin", "")),
            referer=safe_log_value(handler.headers.get("Referer", "")),
        )
    send_reusable_body(handler, payload, content_type, send_cross_origin_asset_headers)
    if trace_asset:
        log_event(
            "asset response",
            path=safe_log_value(f"/assets/{relative}"),
            elapsed_ms=round((perf_counter() - request_started) * 1000, 2),
            bytes=payload_size,
        )


PROJECT_ROOT = WEBAPP_ROOT.parent
DEFAULT_RUNTIME_CACHE_DIR = PROJECT_ROOT / ".tmp" / "webapp-cache"
PHOTO_PIN_CLICKER_SCRATCH = PROJECT_ROOT / ".tmp" / "photo-pin-clicker-clicks.json"
PHOTO_COMPONENT_CLICKER_SCRATCH = PROJECT_ROOT / ".tmp" / "photo-component-clicker-clicks.json"
PHOTO_COMPONENT_CLICKER_HISTORY = (
    PROJECT_ROOT / ".tmp" / "photo-component-clicker-click-history.jsonl"
)
PLCC_EDGE_CLICKER_SCRATCH = PROJECT_ROOT / ".tmp" / "plcc-edge-clicker-clicks.json"
def runtime_cache_dir() -> Path:
    return Path(os.environ.get("TWGS_CACHE_DIR", str(DEFAULT_RUNTIME_CACHE_DIR)))


def display_path(path: Path) -> Path | str:
    try:
        return path.relative_to(PROJECT_ROOT)
    except ValueError:
        return path.name


def schematic_net_dry_run_disk_cache_path() -> Path:
    return runtime_cache_dir() / "schematic-net-dry-run.json"


def widget_log_response(handler: BaseHTTPRequestHandler) -> None:
    try:
        length = int(handler.headers.get("Content-Length") or "0")
    except ValueError:
        length = 0
    raw = handler.rfile.read(min(max(length, 0), 8192))
    event: dict[str, object] = {}
    if raw:
        try:
            decoded = raw.decode("utf-8", errors="replace")
            parsed = json.loads(decoded)
            if isinstance(parsed, dict):
                event = parsed
        except json.JSONDecodeError:
            event = {"event": "invalid_json", "raw": raw[:160].decode("utf-8", errors="replace")}
    if widget_trace_enabled():
        event_name = safe_log_value(event.get("event", "event"))
        session_id = safe_log_value(event.get("session_id", ""))
        if event_name == "tab_render":
            event = {}
        elif event_name in {"mounted", "rerender"} and session_id:
            now = perf_counter()
            key = (session_id, event_name)
            previous = WIDGET_EVENT_LAST_LOG.get(key, 0.0)
            if now - previous < 2.0:
                event = {}
            else:
                WIDGET_EVENT_LAST_LOG[key] = now
        allowed = (
            "event",
            "session_id",
            "age_ms",
            "active_tab",
            "mode",
            "tab",
            "phase",
            "asset_kind",
            "asset_title",
            "asset_url",
            "elapsed_ms",
            "natural_width",
            "natural_height",
            "target_count",
            "component_count",
            "net_count",
            "pin_count",
            "marker_count",
            "hidden",
            "ready_state",
            "message",
            "filename",
            "line",
            "column",
            "workbench_url",
            "path",
            "status",
            "bytes",
            "fetch_ms",
            "body_ms",
            "parse_ms",
            "read_ms",
            "json_ms",
            "svg_parse_ms",
            "import_ms",
            "normalize_ms",
            "render_ms",
            "entries",
        )
        fields = {
            ("event_message" if key == "message" else key): safe_log_value(event[key])
            for key in allowed
            if key in event and event[key] not in (None, "")
        }
        if fields:
            fields["host"] = safe_log_value(handler.headers.get("Host", ""))
            fields["origin"] = safe_log_value(handler.headers.get("Origin", ""))
            log_event("widget event", **fields)
    payload = b'{"ok":true}\n'
    handler.send_response(HTTPStatus.OK)
    send_no_cache_headers(handler)
    handler.send_header("Access-Control-Allow-Origin", "*")
    handler.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
    handler.send_header("Access-Control-Allow-Headers", "Content-Type")
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(payload)))
    handler.end_headers()
    handler.wfile.write(payload)


def app_status_payload(db_path: Path = DEFAULT_DB) -> dict[str, object]:
    payload = status_payload(db_path)
    payload["webapp_version"] = __version__
    payload["mutations_enabled"] = False
    public_base_url = (
        os.environ.get("TWGS_PUBLIC_BASE_URL", "").strip().rstrip("/") or DEFAULT_PUBLIC_BASE_URL
    )
    public_mcp_url = os.environ.get("TWGS_PUBLIC_MCP_URL", "").strip()
    if not public_mcp_url:
        public_mcp_url = f"{public_base_url}{MCP_PATH}"
    payload["ai_connector"] = {
        "mcp_path": MCP_PATH,
        "public_base_url": public_base_url,
        "public_mcp_url": public_mcp_url,
    }
    return payload


def read_required_webapp_html(filename: str) -> str:
    return (WEBAPP_ROOT / filename).read_text(encoding="utf-8")


def read_optional_webapp_html(filename: str) -> str:
    path = WEBAPP_ROOT / filename
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        log_event("optional webapp html missing", path=path)
        return ""


PIN_CLICKER_HTML = read_optional_webapp_html("pin_clicker.html")
PHOTO_CLICKER_HTML = read_optional_webapp_html("photo_clicker.html")
PLCC_CLICKER_HTML = read_optional_webapp_html("plcc_clicker.html")
REPAIR_GUIDE_JSON = WEBAPP_ROOT / "data" / "repair_guide.json"
SCHEMATIC_NET_DRY_RUN_CACHE: dict[str, object] = {}


def repair_guide_payload() -> dict[str, object]:
    return json.loads(REPAIR_GUIDE_JSON.read_text(encoding="utf-8"))


NET_SOURCE_LABELS = {
    "schematic_label": "Schematic label",
    "human_assigned": "Assigned name",
    "generated": "Internal unnamed net",
    "datasheet": "Datasheet name",
    "legacy_reference": "Legacy reference name",
    "unknown": "Unknown source",
}

UNDERSTANDING_DETAIL_FIELDS = {
    "board": (
        "purpose",
        "architecture_summary",
        "bus_domain_summary",
        "clocking_summary",
        "memory_cache_summary",
        "host_interface_summary",
        "reset_config_summary",
        "known_good_baseline",
        "current_diagnostic_summary",
        "simulation_scope",
        "open_questions",
    ),
    "subsystem": (
        "purpose",
        "boundaries",
        "key_components",
        "key_nets",
        "data_flow",
        "control_flow",
        "diagnostic_relevance",
        "open_questions",
    ),
    "component": (
        "component_role",
        "generic_function",
        "board_specific_function",
        "inputs_summary",
        "outputs_summary",
        "control_pins_summary",
        "important_nets",
        "expected_behavior",
        "diagnostic_relevance",
        "failure_modes",
        "simulation_model_hint",
        "open_questions",
    ),
    "net": (
        "signal_role",
        "polarity_meaning",
        "source_summary",
        "sink_summary",
        "expected_behavior",
        "related_nets",
        "bus_domain",
        "diagnostic_relevance",
        "measurement_expectation",
        "simulation_signal_hint",
        "open_questions",
    ),
    "pin": (
        "pin_role",
        "gate_or_unit",
        "function_summary",
        "expected_behavior",
        "diagnostic_relevance",
        "measurement_expectation",
        "simulation_signal_hint",
        "open_questions",
    ),
}

UNDERSTANDING_DETAIL_TABLES = {
    "board": "board_understanding_details",
    "subsystem": "subsystem_understanding_details",
    "component": "component_understanding_details",
    "net": "net_understanding_details",
    "pin": "pin_understanding_details",
}

UNDERSTANDING_TARGET_COLUMNS = {
    "board": "board_id",
    "subsystem": "subsystem_id",
    "component": "component_id",
    "net": "net_id",
    "pin": "component_pin_id",
}

REFERENCE_FILES = {
    "manuals": [
        {
            "title": "TransWarp GS Manual",
            "path": "reference/manuals/transwarp-gs-manual-reactivemicro.pdf",
            "action": "Open",
        },
        {
            "title": "GAL and Oscillator Upgrade Guide",
            "path": "reference/manuals/transwarp-gs-gal-oscillator-upgrade-2010-09-25.pdf",
            "action": "Open",
        },
    ],
    "roms": [
        {
            "title": "8k Cache ROM TWGS1.5w",
            "detail": "27256 binary reference for 8k-cache cards",
            "path": "reference/rom/TransWarp IIgs 8k Cache ROM - TWGS1.5w - 27256.bin",
            "action": "Open folder",
        },
        {
            "title": "32k Cache ROM TWGS1.8S",
            "detail": "27256 binary reference for 32k-cache cards",
            "path": "reference/rom/TransWarp IIgs 32k Cache ROM - TWGS1.8S - 27256.bin",
            "action": "Open folder",
        },
    ],
}

GAL_DOWNLOADS_BY_REFDES = {
    "U28": {"name": "GAL1 TWGS1A.I", "family": "GAL16V8"},
    "U29": {"name": "GAL2 TWGS2B.I", "family": "GAL16V8"},
    "U38": {"name": "GAL3 TWGS3E.I", "family": "GAL20V8"},
    "U41": {"name": "GAL4 TWGS4B.I", "family": "GAL20V8"},
    "U43": {"name": "GAL5 TWGS5A.I", "family": "GAL20V8"},
    "U39": {"name": "GAL6 TWGS6A.I", "family": "GAL16V8"},
    "U42": {"name": "GAL7 TWGS7A.I", "family": "GAL16V8"},
    "U44": {"name": "GAL8 TWGS8B.I", "family": "GAL16V8"},
}


def local_download_url(local_path: object) -> str | None:
    relative = str(local_path or "").removeprefix("webapp/assets/")
    if not relative.startswith("photos/") or safe_asset_path(relative) is None:
        return None
    return "/assets/" + quote(relative)


def reference_sources() -> dict[str, str]:
    """Use the archive URLs recorded alongside the file checksums.

    Manuals link to the file. ROM and GAL files link to the folder that holds them.
    """
    sources = {}
    for index in (ASSETS_DIR / "reference").rglob("Index.md"):
        for name, url in re.findall(
            r"^\| `([^`\n]+)` \| [^|\n]+ \| (https://downloads\.reactivemicro\.com/[^ |\n]+) \|",
            index.read_text(encoding="utf-8"), re.MULTILINE,
        ):
            sources[(index.parent / name).relative_to(ASSETS_DIR).as_posix()] = url
    return sources


REFERENCE_SOURCES = reference_sources()


def reference_download_payload(file_row: dict[str, object]) -> dict[str, object]:
    path = str(file_row["path"])
    source_url = REFERENCE_SOURCES[path]
    return {
        **file_row,
        "source_url": source_url,
        "asset_url": source_url,
        "download_url": None,
        "filename": Path(path).name,
    }


def gal_reference_files(refdes: str) -> list[dict[str, object]]:
    gal = GAL_DOWNLOADS_BY_REFDES.get(refdes)
    if not gal:
        return []
    gal_name = str(gal["name"])
    family = str(gal["family"])
    basename = gal_name.split(" ", 1)[1]
    able_file = f"TransWarp IIgs - {basename} - {family}.ABL"
    jed_file = f"TransWarp IIgs - {basename} - {family}.jed"
    return [
        {
            "title": f"{gal_name} Program",
            "detail": f"{family} ABLE source",
            "path": f"reference/gal/set2/able/{able_file}",
            "action": "Open folder",
        },
        {
            "title": f"{gal_name} Binary",
            "detail": f"{family} JEDEC programming file",
            "path": f"reference/gal/set2/jed/{jed_file}",
            "action": "Open folder",
        },
    ]


def component_reference_downloads(component: dict[str, object]) -> list[dict[str, object]]:
    refdes = str(component.get("refdes") or "")
    files: list[dict[str, object]] = []
    if refdes == "ROM":
        files.extend(REFERENCE_FILES["roms"])
    files.extend(gal_reference_files(refdes))
    return [reference_download_payload(file_row) for file_row in files]


def _build_index_html() -> str:
    html = read_required_webapp_html("index.html")
    public_base_url = os.environ.get("TWGS_PUBLIC_BASE_URL", "").strip().rstrip("/")
    public_mcp_url = os.environ.get("TWGS_PUBLIC_MCP_URL", "").strip()
    if not public_mcp_url and public_base_url:
        public_mcp_url = f"{public_base_url}{MCP_PATH}"
    config = json.dumps({
        "mcpUrl": public_mcp_url,
        "references": {
            "manuals": [reference_download_payload(file) for file in REFERENCE_FILES["manuals"]],
            "roms": component_reference_downloads({"refdes": "ROM"}),
            "gals": {
                refdes: component_reference_downloads({"refdes": refdes})
                for refdes in GAL_DOWNLOADS_BY_REFDES
            },
        },
    }).replace("<", r"\u003c")
    script = f"<script>window.TWGS_CONFIG={config};</script>"
    return html.replace("</head>", script + "</head>", 1)


INDEX_HTML = _build_index_html()


def net_display_label(net: dict[str, object]) -> str:
    explicit_name = str(net.get("explicit_name") or "")
    if explicit_name:
        return explicit_name
    generated = str(net.get("computed_participant_name") or "")
    if generated:
        return generated
    return f"NET-{net['net_id']}"


POWER_RAIL_ALIASES = {
    "+5V": "+5V",
    "5V": "+5V",
    "VCC": "+5V",
    "VDD": "+5V",
    "SLOT_+5V": "+5V",
    "GND": "GND",
    "VSS": "GND",
    "SLOT_GND": "GND",
}
POWER_RAIL_ORDER = ("+5V", "GND")


def normalized_power_rail(value: object) -> str:
    return POWER_RAIL_ALIASES.get(str(value or "").strip().upper(), "")


def power_rail_flags(rail_ties: object) -> dict[str, object]:
    rails = []
    if isinstance(rail_ties, list):
        for value in rail_ties:
            rail = normalized_power_rail(value)
            if rail and rail not in rails:
                rails.append(rail)
    return {
        "rail_ties": rails,
        "power_rails": rails,
        "power_rail": rails[0] if len(rails) == 1 else "",
        "connected_to_5v": "+5V" in rails,
        "connected_to_gnd": "GND" in rails,
    }


def participant_net_name(participants: list[dict[str, object]], net_id: object) -> str:
    if not participants:
        return f"NET-{net_id}"
    by_refdes: OrderedDict[str, list[str]] = OrderedDict()
    for participant in participants:
        refdes = str(participant["refdes"])
        pin = str(participant["pin_number"])
        by_refdes.setdefault(refdes, [])
        if pin not in by_refdes[refdes]:
            by_refdes[refdes].append(pin)
    return (
        "_".join(f"{refdes}-{'-'.join(pins)}" for refdes, pins in by_refdes.items() if pins)
        or f"NET-{net_id}"
    )


def capacitor_rail_tail_metadata(
    net: dict[str, object], participants: list[dict[str, object]]
) -> dict[str, object]:
    rail_ties = [str(label) for label in net.get("rail_ties", []) if str(label)]
    if len(rail_ties) != 1 or not participants:
        return {}
    if any(str(participant.get("category") or "") != "capacitor" for participant in participants):
        return {}
    pin_labels = [
        f"{participant['refdes']}.{participant['pin_number']}" for participant in participants
    ]
    if all(str(participant.get("refdes") or "").startswith("CB_") for participant in participants):
        scope = "cache board"
    elif len(pin_labels) == 1:
        scope = pin_labels[0]
    else:
        scope = "main board"
    rail = rail_ties[0]
    pin_count_label = (
        f"{len(pin_labels)} pin" if len(pin_labels) == 1 else f"{len(pin_labels)} pins"
    )
    return {
        "rail_tail": True,
        "rail_tail_kind": "capacitor_only",
        "rail_tail_label": rail,
        "rail_tail_scope": scope,
        "display_net_class": "ground" if rail == "GND" else "power",
        "display_name": f"{rail} capacitor tail ({scope}, {pin_count_label})",
    }


def include_understanding_drafts(params: dict[str, list[str]]) -> bool:
    return query_flag(params, "include_drafts", False) or query_flag(
        params, "include_understanding_drafts", False
    )


def include_understanding_payload(params: dict[str, list[str]]) -> bool:
    return query_flag(params, "include_understanding", True)


def board_instance(db_path: Path) -> dict[str, object] | None:
    row = query_one(
        db_path,
        """
        SELECT *
        FROM board_instances
        WHERE board_key = 'twgs'
        """,
    )
    return row or None


def understanding_evidence_rows(db_path: Path, understanding_id: object) -> list[dict[str, object]]:
    return query_rows(
        db_path,
        """
        SELECT *
        FROM understanding_evidence
        WHERE understanding_id = ?
        ORDER BY evidence_id
        """,
        [understanding_id],
    )


def understanding_id_key(value: object) -> str:
    return str(value if value is not None else "")


def understanding_details_by_id(
    db_path: Path,
    rows: list[dict[str, object]],
) -> dict[str, dict[str, object]]:
    ids_by_kind: dict[str, list[object]] = {}
    for row in rows:
        target_kind = str(row.get("target_kind") or "")
        if target_kind not in UNDERSTANDING_DETAIL_TABLES:
            continue
        understanding_id = row.get("understanding_id")
        if understanding_id is not None:
            ids_by_kind.setdefault(target_kind, []).append(understanding_id)

    details: dict[str, dict[str, object]] = {}
    for target_kind, ids in ids_by_kind.items():
        table_name = UNDERSTANDING_DETAIL_TABLES[target_kind]
        fields = UNDERSTANDING_DETAIL_FIELDS.get(target_kind, ())
        if not ids or not fields:
            continue
        placeholders = ", ".join("?" for _ in ids)
        selected = ", ".join(("understanding_id", *fields))
        detail_rows = query_rows(
            db_path,
            f"""
            SELECT {selected}
            FROM {table_name}
            WHERE understanding_id IN ({placeholders})
            """,
            ids,
        )
        for detail in detail_rows:
            details[understanding_id_key(detail.get("understanding_id"))] = {
                field: detail.get(field, "") for field in fields
            }
    return details


def understanding_evidence_by_id(
    db_path: Path,
    rows: list[dict[str, object]],
) -> dict[str, list[dict[str, object]]]:
    ids = [row.get("understanding_id") for row in rows if row.get("understanding_id") is not None]
    if not ids:
        return {}
    placeholders = ", ".join("?" for _ in ids)
    evidence_rows = query_rows(
        db_path,
        f"""
        SELECT *
        FROM understanding_evidence
        WHERE understanding_id IN ({placeholders})
        ORDER BY understanding_id, evidence_id
        """,
        ids,
    )
    evidence: dict[str, list[dict[str, object]]] = {}
    for row in evidence_rows:
        evidence.setdefault(understanding_id_key(row.get("understanding_id")), []).append(row)
    return evidence


def understanding_detail_payload(db_path: Path, row: dict[str, object]) -> dict[str, object]:
    target_kind = str(row.get("target_kind") or "")
    table_name = UNDERSTANDING_DETAIL_TABLES.get(target_kind)
    fields = UNDERSTANDING_DETAIL_FIELDS.get(target_kind, ())
    if not table_name or not fields:
        return {}
    selected = ", ".join(fields)
    detail = query_one(
        db_path,
        f"""
        SELECT {selected}
        FROM {table_name}
        WHERE understanding_id = ?
        """,
        [row.get("understanding_id")],
    )
    return {field: detail.get(field, "") for field in fields}


def understanding_target_payload(row: dict[str, object]) -> dict[str, object]:
    target_kind = str(row.get("target_kind") or "")
    payload = {
        "kind": target_kind,
        "label": row.get("target_label"),
        "ref": row.get("target_ref"),
    }
    for key in (
        "board_id",
        "board_key",
        "subsystem_id",
        "subsystem_key",
        "subsystem_name",
        "component_id",
        "refdes",
        "net_id",
        "net_canonical_name",
        "component_pin_id",
        "pin_refdes",
        "pin_number",
    ):
        value = row.get(key)
        if value is not None and value != "":
            payload[key] = value
    return payload


def understanding_item_payload(
    db_path: Path,
    row: dict[str, object],
    include_evidence: bool = True,
    detail: dict[str, object] | None = None,
    evidence: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    understanding_id = row.get("understanding_id")
    payload = {
        "understanding_id": understanding_id,
        "target_kind": row.get("target_kind"),
        "target_label": row.get("target_label"),
        "target_ref": row.get("target_ref"),
        "target": understanding_target_payload(row),
        "title": row.get("title"),
        "summary": row.get("summary"),
        "details": row.get("details"),
        "functional_block": row.get("functional_block"),
        "status": row.get("status"),
        "confidence": row.get("confidence"),
        "source_kind": row.get("source_kind"),
        "created_by": row.get("created_by"),
        "created_at": row.get("created_at"),
        "reviewed_by": row.get("reviewed_by"),
        "reviewed_at": row.get("reviewed_at"),
        "supersedes_understanding_id": row.get("supersedes_understanding_id"),
        "notes": row.get("notes"),
        "detail": detail if detail is not None else understanding_detail_payload(db_path, row),
    }
    if include_evidence:
        payload["evidence"] = (
            evidence
            if evidence is not None
            else understanding_evidence_rows(db_path, understanding_id)
        )
    return payload


def understanding_rows(
    db_path: Path,
    include_drafts: bool = False,
    target_kind: str | None = None,
    target_column: str | None = None,
    target_value: object | None = None,
    include_evidence: bool = True,
) -> list[dict[str, object]]:
    where = ["(? OR status = 'human_confirmed')"]
    params: list[object] = [1 if include_drafts else 0]
    if target_kind:
        where.append("target_kind = ?")
        params.append(target_kind)
    if target_column:
        if target_column not in UNDERSTANDING_TARGET_COLUMNS.values():
            raise ValueError(f"unsupported understanding target column: {target_column}")
        where.append(f"{target_column} = ?")
        params.append(target_value)
    rows = query_rows(
        db_path,
        f"""
        SELECT *
        FROM v_understanding_items_current
        WHERE {" AND ".join(where)}
        ORDER BY
          CASE status WHEN 'human_confirmed' THEN 0 ELSE 1 END,
          target_kind,
          target_label,
          understanding_id
        """,
        params,
    )
    details_by_id = understanding_details_by_id(db_path, rows)
    evidence_by_id = understanding_evidence_by_id(db_path, rows) if include_evidence else {}
    return [
        understanding_item_payload(
            db_path,
            row,
            include_evidence=include_evidence,
            detail=details_by_id.get(understanding_id_key(row.get("understanding_id")), {}),
            evidence=evidence_by_id.get(understanding_id_key(row.get("understanding_id")), []),
        )
        for row in rows
    ]


def understanding_rows_for_target(
    db_path: Path,
    target_kind: str,
    target_value: object,
    include_drafts: bool = False,
    include_evidence: bool = True,
) -> list[dict[str, object]]:
    target_column = UNDERSTANDING_TARGET_COLUMNS[target_kind]
    return understanding_rows(
        db_path,
        include_drafts=include_drafts,
        target_kind=target_kind,
        target_column=target_column,
        target_value=target_value,
        include_evidence=include_evidence,
    )


def net_rows_with_participants(
    db_path: Path,
    include_understanding: bool = True,
    include_drafts: bool = False,
    include_evidence: bool = False,
) -> list[dict[str, object]]:
    nets = query_rows(
        db_path,
        """
        SELECT *
        FROM v_web_nets
        ORDER BY
          canonical_name_sort_prefix,
          canonical_name_sort_has_number,
          canonical_name_sort_number,
          canonical_name
        """,
    )
    net_metadata = {
        int(row["net_id"]): row
        for row in query_rows(
            db_path,
            """
            SELECT net_id, description, notes
            FROM nets
            """,
        )
    }
    participants = query_rows(
        db_path,
        """
        SELECT
                          c.refdes,
                          c.component_id,
                          c.category,
                          c.family_or_type,
                          c.value_text,
                          cp.pin_number,
                          cp.component_pin_id,
                          cp.pin_label,
                          cp.pin_label AS schematic_pin_label,
                          cp.pin_label AS pin_name_schematic,
                          COALESCE(cpta.type_function_name, '') AS type_function_name,
                          COALESCE(cpta.type_function_name, '') AS pin_function_spec,
                          COALESCE(cpta.type_direction, '') AS type_direction,
                          cpta.type_active_low,
                          COALESCE(cpta.type_pin_evidence_status, '') AS type_pin_evidence_status,
                          COALESCE(cpta.type_pin_source_detail, '') AS type_pin_source_detail,
                          COALESCE(cpta.audit_status, '') AS pin_label_audit_status,
                          pt.net_id
        FROM pin_truth AS pt
        INNER JOIN component_pins AS cp ON pt.component_pin_id = cp.component_pin_id
        INNER JOIN components AS c ON cp.component_id = c.component_id
        INNER JOIN v_component_refdes_sort AS crs ON c.component_id = crs.component_id
        INNER JOIN v_component_pin_sort AS cps ON cp.component_pin_id = cps.component_pin_id
        LEFT JOIN v_component_pin_type_audit AS cpta
          ON cpta.component_pin_id = cp.component_pin_id
        WHERE pt.connectivity_state = 'connected'
        ORDER BY
          pt.net_id,
          crs.refdes_sort_prefix,
          crs.refdes_sort_has_number,
          crs.refdes_sort_number,
          c.refdes,
          cps.pin_sort_is_number DESC,
          cps.pin_sort_number,
          cps.pin_sort_text
        """,
    )
    by_net_id: dict[int, list[dict[str, object]]] = {}
    for participant in participants:
        by_net_id.setdefault(int(participant["net_id"]), []).append(participant)

    for net in nets:
        metadata = net_metadata.get(int(net["net_id"]), {})
        notes = str(metadata.get("notes") or "")
        note_payload: dict[str, object] = {}
        if notes:
            try:
                decoded = json.loads(notes)
                if isinstance(decoded, dict):
                    note_payload = decoded
            except json.JSONDecodeError:
                note_payload = {}
        net["description"] = str(metadata.get("description") or "")
        net["notes"] = notes
        net["schematic_labels"] = [
            str(label) for label in note_payload.get("labels", []) if str(label)
        ]
        net.update(power_rail_flags(note_payload.get("rail_ties", [])))
        net["configuration_notes"] = [
            str(note) for note in note_payload.get("configuration_notes", []) if str(note)
        ]
        net_participants = by_net_id.get(int(net["net_id"]), [])
        net["computed_participant_name"] = participant_net_name(net_participants, net["net_id"])
        tail_metadata = capacitor_rail_tail_metadata(net, net_participants)
        net["display_name"] = str(tail_metadata.get("display_name") or net_display_label(net))
        net["rail_tail"] = bool(tail_metadata.get("rail_tail"))
        net["rail_tail_kind"] = str(tail_metadata.get("rail_tail_kind") or "")
        net["rail_tail_label"] = str(tail_metadata.get("rail_tail_label") or "")
        net["rail_tail_scope"] = str(tail_metadata.get("rail_tail_scope") or "")
        net["display_net_class"] = str(
            tail_metadata.get("display_net_class") or net.get("net_class") or ""
        )
        net["source_label"] = NET_SOURCE_LABELS.get(
            str(net["name_source"]), str(net["name_source"])
        )
        net["technical_name"] = net["canonical_name"]
        labels = [
            f"{participant['refdes']}.{participant['pin_number']}"
            for participant in net_participants
        ]
        net["participants"] = ", ".join(labels)
        net["participant_rows"] = [
            {
                "refdes": participant["refdes"],
                "component_id": participant["component_id"],
                "component_pin_id": participant["component_pin_id"],
                "pin_number": participant["pin_number"],
                "pin_label": participant["pin_label"],
                "schematic_pin_label": participant["schematic_pin_label"],
                "pin_name_schematic": participant["pin_name_schematic"],
                "type_function_name": participant["type_function_name"],
                "pin_function_spec": participant["pin_function_spec"],
                "type_direction": participant["type_direction"],
                "type_active_low": participant["type_active_low"],
                "type_pin_evidence_status": participant["type_pin_evidence_status"],
                "type_pin_source_detail": participant["type_pin_source_detail"],
                "pin_label_audit_status": participant["pin_label_audit_status"],
                "net_id": participant["net_id"],
                "category": participant["category"],
                "family_or_type": participant["family_or_type"],
                "value_text": participant["value_text"],
                **power_rail_flags(net["rail_ties"]),
            }
            for participant in net_participants
        ]
        if include_understanding:
            net["understanding"] = understanding_rows_for_target(
                db_path,
                "net",
                net["net_id"],
                include_drafts=include_drafts,
                include_evidence=include_evidence,
            )
    return nets


def power_rail_rows(db_path: Path) -> list[dict[str, object]]:
    nets = net_rows_with_participants(db_path, include_understanding=False)
    rows: list[dict[str, object]] = []
    for rail in POWER_RAIL_ORDER:
        member_nets = [net for net in nets if rail in net.get("rail_ties", [])]
        participants: list[dict[str, object]] = []
        seen_pin_ids: set[int] = set()
        for net in member_nets:
            for participant in net.get("participant_rows", []):
                if not isinstance(participant, dict):
                    continue
                component_pin_id = int(participant["component_pin_id"])
                if component_pin_id in seen_pin_ids:
                    continue
                seen_pin_ids.add(component_pin_id)
                participants.append(
                    {
                        **participant,
                        "local_net_id": net["net_id"],
                        "local_net_display_name": net["display_name"],
                        "local_net_technical_name": net["technical_name"],
                    }
                )
        rows.append(
            {
                "schema": "twgs-workbench-power-rail-v1",
                "rail": rail,
                "canonical_name": rail,
                "aliases": sorted(
                    alias for alias, canonical in POWER_RAIL_ALIASES.items() if canonical == rail
                ),
                "net_class": "ground" if rail == "GND" else "power",
                "member_net_count": len(member_nets),
                "participant_count": len(participants),
                "pins": [
                    f"{participant['refdes']}.{participant['pin_number']}"
                    for participant in participants
                ],
                "participant_rows": participants,
                "member_nets": [
                    {
                        "net_id": net["net_id"],
                        "display_name": net["display_name"],
                        "technical_name": net["technical_name"],
                        "schematic_labels": net["schematic_labels"],
                        "configuration_notes": net["configuration_notes"],
                        "participant_count": net["participant_count"],
                    }
                    for net in member_nets
                ],
            }
        )
    return rows


def find_power_rail(db_path: Path, identifier: str) -> dict[str, object] | None:
    wanted = normalized_power_rail(identifier)
    if not wanted:
        return None
    return next((row for row in power_rail_rows(db_path) if row["rail"] == wanted), None)


def bus_aliases(row: dict[str, object]) -> list[str]:
    canonical = str(row.get("canonical_name") or "").strip()
    domain = str(row.get("domain") or "").strip()
    width = int(number_value(row.get("width"), 0))
    aliases = [canonical]
    if canonical and width > 1:
        aliases.extend(
            [
                f"{canonical}0-{canonical}{width - 1}",
                f"{canonical}0 through {canonical}{width - 1}",
            ]
        )
    if domain:
        aliases.extend(
            [
                f"{domain} bus",
                f"internal {domain} bus",
                f"local {domain} bus",
            ]
        )
    if canonical == "A" and width == 16:
        aliases.extend(
            [
                "address bus",
                "internal address bus",
                "local address bus",
                "A0-A15 local address bus",
                "A0 through A15 local address bus",
            ]
        )
    seen: set[str] = set()
    out: list[str] = []
    for alias in aliases:
        if not alias or alias.lower() in seen:
            continue
        seen.add(alias.lower())
        out.append(alias)
    return out


def derived_bus_member_rows(
    bus: dict[str, object],
    nets: list[dict[str, object]],
) -> list[dict[str, object]]:
    canonical = str(bus.get("canonical_name") or "").strip()
    if not canonical:
        return []
    width = int(bus.get("width") or 0)
    pattern = re.compile(rf"^{re.escape(canonical)}(\d+)$", re.IGNORECASE)
    rows: dict[int, dict[str, object]] = {}
    for net in nets:
        labels = [
            net.get("display_name"),
            net.get("canonical_name"),
            net.get("explicit_name"),
            net.get("base_signal"),
            net.get("technical_name"),
            net.get("generated_name"),
        ]
        for label in labels:
            match = pattern.match(str(label or "").strip())
            if not match:
                continue
            bit_index = int(match.group(1))
            if width and bit_index >= width:
                continue
            rows.setdefault(
                bit_index,
                {
                    "bus_id": bus.get("bus_id"),
                    "net_id": net.get("net_id"),
                    "bit_index": bit_index,
                    "role": "derived_from_net_name",
                    "status": "active",
                },
            )
            break
    return [rows[bit] for bit in sorted(rows)]


def bus_rows(db_path: Path) -> list[dict[str, object]]:
    rows = query_rows(
        db_path,
        """
        SELECT *
        FROM buses
        WHERE status = 'active'
        ORDER BY canonical_name
        """,
    )
    members = query_rows(
        db_path,
        """
        SELECT *
        FROM bus_members
        WHERE status = 'active'
        ORDER BY bus_id, bit_index IS NULL, bit_index, bus_member_id
        """,
    )
    nets = net_rows_with_participants(db_path, include_understanding=False)
    nets_by_id = {int(net["net_id"]): net for net in nets}
    members_by_bus: dict[int, list[dict[str, object]]] = {}
    for member in members:
        members_by_bus.setdefault(int(member["bus_id"]), []).append(member)
    for row in rows:
        row["aliases"] = bus_aliases(row)
        bus_members = []
        net_identifiers = []
        member_rows = members_by_bus.get(int(row["bus_id"]), [])
        if not member_rows:
            member_rows = derived_bus_member_rows(row, nets)
        for member in member_rows:
            net = nets_by_id.get(int(member["net_id"]))
            if net is None:
                continue
            display = str(net.get("display_name") or net.get("canonical_name") or net.get("net_id"))
            net_identifiers.append(display)
            bus_members.append(
                {
                    "bit_index": member.get("bit_index"),
                    "role": member.get("role"),
                    "net": {
                        "net_id": net.get("net_id"),
                        "display_name": net.get("display_name"),
                        "canonical_name": net.get("canonical_name"),
                        "technical_name": net.get("technical_name"),
                        "net_class": net.get("net_class"),
                        "participant_count": net.get("participant_count"),
                    },
                }
            )
        row["members"] = bus_members
        row["net_identifiers"] = net_identifiers
    return rows


def find_bus(db_path: Path, identifier: str) -> dict[str, object] | None:
    normalized = identifier.strip().lower().replace("_", " ")
    for row in bus_rows(db_path):
        values = [
            str(row.get("canonical_name") or ""),
            str(row.get("domain") or ""),
            *[str(alias) for alias in row.get("aliases", [])],
        ]
        if any(normalized == value.strip().lower().replace("_", " ") for value in values):
            return row
    return None


def component_rows(
    db_path: Path,
    include_understanding: bool = True,
    include_drafts: bool = False,
    include_evidence: bool = False,
) -> list[dict[str, object]]:
    rows = query_rows(
        db_path,
        """
        SELECT *
        FROM v_web_components
        ORDER BY
          refdes_sort_prefix,
          refdes_sort_has_number,
          refdes_sort_number,
          refdes
        """,
    )
    for row in rows:
        row["datasheet_local_download_url"] = None
        row["datasheet_link_url"] = row.get("datasheet_url")
        row["shop_parts"] = json.loads(str(row["shop_parts"]))
        if include_understanding:
            row["understanding"] = understanding_rows_for_target(
                db_path,
                "component",
                row["component_id"],
                include_drafts=include_drafts,
                include_evidence=include_evidence,
            )
    return rows


def component_by_refdes(db_path: Path, refdes: str) -> dict[str, object] | None:
    row = query_one(
        db_path,
        """
        SELECT *
        FROM v_web_components
        WHERE UPPER(refdes) = UPPER(?)
        """,
        [refdes],
    )
    if row:
        row["datasheet_local_download_url"] = None
        row["datasheet_link_url"] = row.get("datasheet_url")
        row["shop_parts"] = json.loads(str(row["shop_parts"]))
    return row or None


def component_pin_rows(db_path: Path, refdes: str | None = None) -> list[dict[str, object]]:
    component_pins = query_rows(
        db_path,
        """
        SELECT
          c.refdes,
          c.component_id,
          cp.component_pin_id,
          cp.pin_number,
          cp.pin_label,
          cp.pin_label AS schematic_pin_label,
          cp.pin_label AS pin_name_schematic,
          COALESCE(cpta.type_function_name, '') AS type_function_name,
          COALESCE(cpta.type_function_name, '') AS pin_function_spec,
          COALESCE(cpta.type_direction, '') AS type_direction,
          cpta.type_active_low,
          COALESCE(cpta.type_pin_evidence_status, '') AS type_pin_evidence_status,
          COALESCE(cpta.type_pin_source_detail, '') AS type_pin_source_detail,
          COALESCE(cpta.audit_status, '') AS pin_label_audit_status,
          pt.net_id,
          pt.connectivity_state,
          CASE
            WHEN n.explicit_name IS NOT NULL THEN n.explicit_name
            WHEN pt.net_id IS NOT NULL THEN 'Net ' || pt.net_id
            ELSE ''
          END AS net_display_name,
          dn.canonical_name AS net_technical_name,
          dn.canonical_name_source AS net_name_source,
          CASE dn.canonical_name_source
            WHEN 'schematic_label' THEN 'Schematic label'
            WHEN 'human_assigned' THEN 'Assigned name'
            WHEN 'generated' THEN 'Internal unnamed net'
            WHEN 'datasheet' THEN 'Datasheet name'
            WHEN 'legacy_reference' THEN 'Legacy reference name'
            WHEN 'unknown' THEN 'Unknown source'
            ELSE dn.canonical_name_source
          END AS net_name_source_label,
          crs.refdes_sort_prefix,
          crs.refdes_sort_has_number,
          crs.refdes_sort_number,
          cps.pin_sort_text,
          cps.pin_sort_is_number,
          cps.pin_sort_number
        FROM component_pins AS cp
        INNER JOIN components AS c ON cp.component_id = c.component_id
        INNER JOIN v_component_refdes_sort AS crs ON c.component_id = crs.component_id
        INNER JOIN v_component_pin_sort AS cps ON cp.component_pin_id = cps.component_pin_id
        LEFT JOIN pin_truth AS pt ON cp.component_pin_id = pt.component_pin_id
        LEFT JOIN nets AS n ON pt.net_id = n.net_id
        LEFT JOIN v_net_display_names AS dn ON pt.net_id = dn.net_id
        LEFT JOIN v_component_pin_type_audit AS cpta
          ON cpta.component_pin_id = cp.component_pin_id
        WHERE (? IS NULL OR UPPER(c.refdes) = UPPER(?))
        ORDER BY
          refdes_sort_prefix,
          refdes_sort_has_number,
          refdes_sort_number,
          c.refdes,
          pin_sort_is_number DESC,
          pin_sort_number,
          pin_sort_text
        """,
        [refdes, refdes],
    )
    nets_by_id = {
        str(net["net_id"]): net
        for net in net_rows_with_participants(db_path, include_understanding=False)
    }
    for pin in component_pins:
        net_id = pin.get("net_id")
        net = nets_by_id.get(str(net_id)) if net_id is not None else None
        pin.update(power_rail_flags(net.get("rail_ties", []) if net else []))
        if net is not None:
            pin["net_display_name"] = str(net["display_name"])
            if (
                len(pin["power_rails"]) == 1
                and not net.get("schematic_labels")
                and not net.get("rail_tail")
            ):
                pin["net_display_name"] = str(pin["power_rail"])
    return component_pins


def component_photo_pin_position_rows(
    db_path: Path,
    refdes: str | None = None,
    pin_number: str | None = None,
    photo_id: int | None = None,
) -> list[dict[str, object]]:
    return query_rows(
        db_path,
        """
        SELECT *
        FROM v_component_photo_pin_positions
        WHERE (? IS NULL OR UPPER(refdes) = UPPER(?))
          AND (? IS NULL OR pin_number = ?)
          AND (? IS NULL OR photo_id = ?)
        ORDER BY
          photo_id,
          refdes_sort_prefix,
          refdes_sort_has_number,
          refdes_sort_number,
          refdes,
          pin_sort_is_number DESC,
          pin_sort_number,
          pin_sort_text
        """,
        [refdes, refdes, pin_number, pin_number, photo_id, photo_id],
    )


def json_object_value(value: object) -> dict[str, object]:
    if not isinstance(value, str) or not value.strip():
        return {}
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def component_photo_pin_calibration_rows(
    db_path: Path,
    refdes: str | None = None,
    photo_id: int | None = None,
    footprint_view: str | None = None,
) -> list[dict[str, object]]:
    try:
        rows = query_rows(
            db_path,
            """
            SELECT *
            FROM v_component_photo_pin_calibrations
            WHERE (? IS NULL OR UPPER(refdes) = UPPER(?))
              AND (? IS NULL OR photo_id = ?)
              AND (? IS NULL OR footprint_view = ?)
            ORDER BY
              photo_id,
              refdes_sort_prefix,
              refdes_sort_has_number,
              refdes_sort_number,
              refdes,
              footprint_view
            """,
            [refdes, refdes, photo_id, photo_id, footprint_view, footprint_view],
        )
    except sqlite3.OperationalError as error:
        message = str(error).lower()
        if "no such table" not in message and "no such column" not in message:
            raise
        return []
    for row in rows:
        row["pin1"] = {
            "x": row.get("pin1_x"),
            "y": row.get("pin1_y"),
            "x_px": row.get("pin1_x_px"),
            "y_px": row.get("pin1_y_px"),
        }
        row["reference_pin"] = {
            "pin_number": row.get("reference_pin_number"),
            "x": row.get("reference_x"),
            "y": row.get("reference_y"),
            "x_px": row.get("reference_x_px"),
            "y_px": row.get("reference_y_px"),
        }
        row["body_box"] = {
            "x1": row.get("bbox_x1"),
            "y1": row.get("bbox_y1"),
            "x2": row.get("bbox_x2"),
            "y2": row.get("bbox_y2"),
            "x1_px": row.get("bbox_x1_px"),
            "y1_px": row.get("bbox_y1_px"),
            "x2_px": row.get("bbox_x2_px"),
            "y2_px": row.get("bbox_y2_px"),
        }
        row["pin_ring_box"] = {
            "x1": row.get("pin_ring_x1"),
            "y1": row.get("pin_ring_y1"),
            "x2": row.get("pin_ring_x2"),
            "y2": row.get("pin_ring_y2"),
            "x1_px": row.get("pin_ring_x1_px"),
            "y1_px": row.get("pin_ring_y1_px"),
            "x2_px": row.get("pin_ring_x2_px"),
            "y2_px": row.get("pin_ring_y2_px"),
        }
        row["side_pin_counts"] = json_object_value(row.get("side_pin_counts_json"))
        row["pad_geometry"] = json_object_value(row.get("pad_geometry_json"))
    return rows


def source_artifact_rows(db_path: Path) -> list[dict[str, object]]:
    rows = query_rows(
        db_path,
        """
        SELECT *
        FROM source_artifacts
        ORDER BY artifact_type, title, local_path
        """,
    )
    for row in rows:
        row["local_download_url"] = local_download_url(row.get("local_path"))
    return rows


def component_supplier_rows(db_path: Path, refdes: str) -> list[dict[str, object]]:
    return query_rows(
        db_path,
        """
        SELECT *
        FROM v_component_supplier_parts
        WHERE UPPER(refdes) = UPPER(?)
        ORDER BY is_preferred DESC, supplier_name, supplier_part_number
        """,
        [refdes],
    )


def component_position_payload(db_path: Path, refdes: str) -> dict[str, object]:
    return {
        "schematic": query_rows(
            db_path,
            """
            SELECT *
            FROM component_schematic_positions AS csp
            INNER JOIN components AS c ON csp.component_id = c.component_id
            WHERE UPPER(c.refdes) = UPPER(?)
            ORDER BY csp.schematic_page_id, csp.occurrence_index
            """,
            [refdes],
        ),
        "photos": query_rows(
            db_path,
            """
            SELECT
              view_name,
              photo_id,
              local_path,
              width_px,
              height_px,
              x,
              y,
              bbox_x1,
              bbox_y1,
              bbox_x2,
              bbox_y2,
              bbox_x1_px,
              bbox_y1_px,
              bbox_x2_px,
              bbox_y2_px,
              confidence,
              source_kind,
              visual_geometry_source,
              photo_pin_count,
              calibration_count
            FROM v_component_photo_visual_positions
            WHERE UPPER(refdes) = UPPER(?)
            ORDER BY photo_id
            """,
            [refdes],
        ),
        "pin1": query_rows(
            db_path,
            """
            SELECT *
            FROM v_component_photo_pin1_positions
            WHERE UPPER(refdes) = UPPER(?)
            ORDER BY photo_id
            """,
            [refdes],
        ),
    }


def component_specs_payload(component: dict[str, object]) -> dict[str, object]:
    return {
        "category": component.get("category"),
        "family_or_type": component.get("family_or_type"),
        "component_type_id": component.get("component_type_id"),
        "component_type_name": component.get("component_type_name"),
        "value_text": component.get("value_text"),
        "package_name": component.get("package_name"),
        "pin_count": component.get("pin_count"),
        "pin1_anchor": component.get("pin1_anchor"),
        "pin1_numbering_direction": component.get("pin1_numbering_direction"),
        "socket": {
            "is_socketed": bool(component.get("is_socketed")),
            "type": component.get("socket_type"),
            "mounting": component.get("socket_mounting"),
            "pin_count": component.get("socket_pin_count"),
            "confidence": component.get("socket_confidence"),
            "notes": component.get("socket_notes"),
        },
        "datasheet": {
            "title": component.get("datasheet_title"),
            "local_path": None,
            "local_download_url": None,
            "source_url": component.get("datasheet_url"),
            "source_scope": component.get("datasheet_source_scope"),
        },
    }


def preferred_supplier_candidates(db_path: Path) -> dict[int, list[dict[str, object]]]:
    rows = query_rows(
        db_path,
        """
        SELECT *
        FROM v_component_supplier_parts
        WHERE is_preferred = 1
        ORDER BY
          component_id,
          CASE fit_status
            WHEN 'verified_fit' THEN 0
            WHEN 'candidate' THEN 1
            ELSE 2
          END,
          supplier_name,
          supplier_part_number
        """,
    )
    by_component: dict[int, list[dict[str, object]]] = {}
    for row in rows:
        by_component.setdefault(int(row["component_id"]), []).append(row)
    return by_component


def package_looks_through_hole(package_name: str) -> bool:
    lowered = package_name.lower()
    through_hole_terms = [
        "dip",
        "axial",
        "radial",
        "ceramic-disc",
        "through-hole",
        "tht",
        "right-angle",
        "header",
        "card-edge",
        "vertical",
        "osc",
    ]
    return any(term in lowered for term in through_hole_terms)


def package_looks_smd(package_name: str) -> bool:
    lowered = package_name.lower()
    smd_terms = ["soic", "smd", "smt", "chip-resistor", "plcc"]
    return any(term in lowered for term in smd_terms)


def swapability_kind(component: dict[str, object]) -> tuple[str, int, bool, str]:
    category = str(component.get("category") or "")
    package_name = str(component.get("package_name") or "")
    if bool(component.get("is_socketed")):
        return (
            "socketed",
            10,
            True,
            "Confirmed socketed part; mechanically removable without desoldering.",
        )
    if category == "trace_cut":
        return (
            "non_replaceable_marker",
            90,
            False,
            "Workbench trace-cut marker, not a replaceable component.",
        )
    if package_looks_smd(package_name):
        return (
            "smd_desolder",
            60,
            False,
            "Surface-mount package; replacement normally requires hot-air or fine SMD rework.",
        )
    if package_looks_through_hole(package_name):
        return (
            "through_hole_desolder",
            40,
            False,
            "Through-hole or leaded part; replacement requires desoldering.",
        )
    return (
        "unknown",
        80,
        False,
        "Workbench does not yet have enough package/socket data to rank swap difficulty.",
    )


def replacement_candidate_payload(row: dict[str, object]) -> dict[str, object]:
    return {
        "supplier_name": row.get("supplier_name"),
        "supplier_part_number": row.get("supplier_part_number"),
        "manufacturer_part_number": row.get("manufacturer_part_number"),
        "product_url": row.get("product_url"),
        "fit_status": row.get("fit_status"),
        "lifecycle_status": row.get("lifecycle_status"),
        "source_scope": row.get("source_scope"),
        "is_preferred": bool(row.get("is_preferred")),
        "notes": row.get("notes"),
    }


def replacement_cautions(
    component: dict[str, object], candidates: list[dict[str, object]]
) -> list[str]:
    cautions: list[str] = []
    refdes = str(component.get("refdes") or "")
    family = " ".join(
        str(component.get(key) or "")
        for key in ("component_type_name", "family_or_type", "value_text")
    ).lower()
    if refdes in GAL_DOWNLOADS_BY_REFDES or "gal" in family:
        cautions.append(
            "Programmable GAL/PAL-class part; blank replacements must be programmed with the correct TWGS JEDEC."
        )
    if refdes == "ROM" or "eprom" in family or "27c256" in family:
        cautions.append(
            "Programmable ROM/EPROM-class part; replacement must contain the correct TWGS ROM image and speed/package."
        )
    if str(component.get("category") or "") == "oscillator":
        cautions.append(
            "Oscillator replacement must match frequency, output type, voltage, package, and enable/pinout."
        )
    if candidates and not any(
        str(row.get("fit_status") or "") == "verified_fit" for row in candidates
    ):
        cautions.append("Replacement part rows are candidates, not verified-fit parts.")
    return cautions


def component_swapability_payload(
    component: dict[str, object],
    candidates: list[dict[str, object]],
) -> dict[str, object]:
    swap_kind, rank, easy, reason = swapability_kind(component)
    socket = component_specs_payload(component)["socket"]
    return {
        "refdes": component.get("refdes"),
        "category": component.get("category"),
        "family_or_type": component.get("family_or_type"),
        "component_type_name": component.get("component_type_name"),
        "value_text": component.get("value_text"),
        "package_name": component.get("package_name"),
        "pin_count": component.get("pin_count"),
        "swapability": swap_kind,
        "swapability_rank": rank,
        "easy_to_swap": easy,
        "reason": reason,
        "socket": socket,
        "replacement_candidates": [replacement_candidate_payload(row) for row in candidates],
        "replacement_candidate_count": len(candidates),
        "has_verified_replacement": any(
            str(row.get("fit_status") or "") == "verified_fit" for row in candidates
        ),
        "has_replacement_candidate": bool(candidates),
        "cautions": replacement_cautions(component, candidates),
        "deep_links": {
            "component": f"/#tab=tables&table=components&component={quote(str(component.get('refdes') or ''), safe='')}",
            "photo": f"/#tab=photos&component={quote(str(component.get('refdes') or ''), safe='')}",
        },
    }


def swapability_payload(db_path: Path, params: dict[str, list[str]]) -> dict[str, object]:
    requested_refdes = {
        value.strip().upper()
        for value in params.get("refdes", []) + params.get("component", [])
        if value.strip()
    }
    easy_only = query_flag(params, "easy_only", False) or query_flag(params, "easy", False)
    supplier_by_component = preferred_supplier_candidates(db_path)
    rows: list[dict[str, object]] = []
    for component in component_rows(db_path, include_understanding=False):
        if requested_refdes and str(component.get("refdes") or "").upper() not in requested_refdes:
            continue
        candidates = supplier_by_component.get(int(component["component_id"]), [])
        row = component_swapability_payload(component, candidates)
        if easy_only and not row["easy_to_swap"]:
            continue
        rows.append(row)
    rows.sort(key=lambda row: (int(row["swapability_rank"]), str(row["refdes"])))
    counts: dict[str, int] = {}
    for row in rows:
        counts[str(row["swapability"])] = counts.get(str(row["swapability"]), 0) + 1
    return {
        "schema": "twgs-workbench-swapability-v1",
        "query": {
            "refdes": sorted(requested_refdes),
            "easy_only": easy_only,
        },
        "counts": counts,
        "components": rows,
    }


DEFAULT_KICAD_FOOTPRINT_CACHE = PROJECT_ROOT / "third-party/kicad-footprints"
DEFAULT_FOOTPRINT_ARTIFACT = ASSETS_DIR / "footprints" / "component_footprints.json"


@lru_cache(maxsize=32)
def file_sha256_for_stat(path_text: str, size: int, mtime_ns: int) -> str:
    del size, mtime_ns
    digest = hashlib.sha256()
    with Path(path_text).open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def file_sha256(path: Path) -> str:
    stat = path.stat()
    return file_sha256_for_stat(str(path.resolve()), stat.st_size, stat.st_mtime_ns)


def footprint_artifact_path() -> Path:
    return Path(os.environ.get("TWGS_FOOTPRINT_ARTIFACT", str(DEFAULT_FOOTPRINT_ARTIFACT)))


@lru_cache(maxsize=8)
def load_footprint_artifact_for_stat(path_text: str, size: int, mtime_ns: int) -> dict[str, object]:
    del size, mtime_ns
    return json.loads(Path(path_text).read_text(encoding="utf-8"))


def load_footprint_artifact() -> dict[str, object] | None:
    if os.environ.get("TWGS_USE_PRERENDERED_FOOTPRINTS", "1").lower() in {
        "0",
        "false",
        "no",
    }:
        return None
    path = footprint_artifact_path()
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    try:
        artifact = load_footprint_artifact_for_stat(
            str(path.resolve()), stat.st_size, stat.st_mtime_ns
        )
    except (OSError, json.JSONDecodeError) as exc:
        log_event(
            "WARNING footprint artifact could not be loaded",
            path=safe_log_value(str(display_path(path))),
            error=safe_log_value(str(exc)),
        )
        return None
    if artifact.get("schema") != "twgs-footprint-artifacts-v1":
        log_event(
            "WARNING footprint artifact has unsupported schema",
            path=safe_log_value(str(display_path(path))),
            schema=safe_log_value(str(artifact.get("schema"))),
        )
        return None
    return artifact


def prerendered_component_footprint_payload(db_path: Path, refdes: str) -> dict[str, object] | None:
    artifact = load_footprint_artifact()
    if not artifact:
        return None
    try:
        current_db_sha256 = file_sha256(db_path)
    except OSError:
        return None
    if artifact.get("db_sha256") != current_db_sha256:
        log_event(
            "footprint artifact ignored because DB hash differs",
            artifact=safe_log_value(str(display_path(footprint_artifact_path()))),
        )
        return None
    payloads = artifact.get("components")
    if not isinstance(payloads, dict):
        return None
    payload = payloads.get(str(refdes).upper())
    return copy.deepcopy(payload) if isinstance(payload, dict) else None


def kicad_footprint_roots() -> tuple[Path, ...]:
    """Prefer an explicit override, then the bundled sources, then system libraries."""

    return tuple(
        Path(path)
        for path in [
            os.environ.get("KICAD_FOOTPRINT_DIR", ""),
            str(DEFAULT_KICAD_FOOTPRINT_CACHE),
            "/usr/share/kicad/footprints",
            "/usr/local/share/kicad/footprints",
        ]
        if path
    )


KICAD_FOOTPRINT_CANDIDATES: dict[str, list[str]] = {
    "DIP-8": [
        "Package_DIP.pretty/DIP-8_W7.62mm_Socket.kicad_mod",
        "Package_DIP.pretty/DIP-8_W7.62mm.kicad_mod",
    ],
    "DIP-20": [
        "Package_DIP.pretty/DIP-20_W7.62mm_Socket.kicad_mod",
        "Package_DIP.pretty/DIP-20_W7.62mm.kicad_mod",
    ],
    "DIP-24": [
        "Package_DIP.pretty/DIP-24_W7.62mm_Socket.kicad_mod",
        "Package_DIP.pretty/DIP-24_W7.62mm.kicad_mod",
    ],
    "DIP-28": [
        "Package_DIP.pretty/DIP-28_W15.24mm_Socket.kicad_mod",
        "Package_DIP.pretty/DIP-28_W15.24mm.kicad_mod",
        "Package_DIP.pretty/DIP-28_W7.62mm_Socket.kicad_mod",
        "Package_DIP.pretty/DIP-28_W7.62mm.kicad_mod",
    ],
    "DIP-8-OSC-4-lead": [
        "Oscillator.pretty/Oscillator_DIP-8.kicad_mod",
        "Package_DIP.pretty/DIP-8_W7.62mm.kicad_mod",
    ],
    "SOIC-14": ["Package_SO.pretty/SOIC-14_3.9x8.7mm_P1.27mm.kicad_mod"],
    "SOIC-16": ["Package_SO.pretty/SOIC-16_3.9x9.9mm_P1.27mm.kicad_mod"],
    "SOIC-20W": ["Package_SO.pretty/SOIC-20W_7.5x12.8mm_P1.27mm.kicad_mod"],
    "PLCC-44": [
        "Package_LCC.pretty/PLCC-44.kicad_mod",
        "Package_LCC.pretty/PLCC-44_16.6x16.6mm_P1.27mm.kicad_mod",
        "Package_LCC.pretty/PLCC-44_THT-Socket.kicad_mod",
    ],
    "PLCC-68": [
        "Package_LCC.pretty/PLCC-68.kicad_mod",
        "Package_LCC.pretty/PLCC-68_24.2x24.2mm_P1.27mm.kicad_mod",
    ],
    "1x10-vertical-male-header": [
        "Connector_PinHeader_2.54mm.pretty/PinHeader_1x10_P2.54mm_Vertical.kicad_mod"
    ],
    "10-pin-header": [
        "Connector_PinHeader_2.54mm.pretty/PinHeader_1x10_P2.54mm_Vertical.kicad_mod"
    ],
    "2x10-vertical-male-header": [
        "Connector_PinHeader_2.54mm.pretty/PinHeader_2x10_P2.54mm_Vertical.kicad_mod"
    ],
    "2x20-vertical-male-header": [
        "Connector_PinHeader_2.54mm.pretty/PinHeader_2x20_P2.54mm_Vertical.kicad_mod"
    ],
    "2x10-vertical-female-socket": [
        "Connector_PinSocket_2.54mm.pretty/PinSocket_2x10_P2.54mm_Vertical.kicad_mod"
    ],
    "2x20-shrouded-idc-header": [
        "Connector_PinHeader_2.54mm.pretty/PinHeader_2x20_P2.54mm_Vertical.kicad_mod"
    ],
    "2x20-male-pin-header": [
        "Connector_PinHeader_2.54mm.pretty/PinHeader_2x20_P2.54mm_Vertical.kicad_mod"
    ],
    "2x10-female-socket": [
        "Connector_PinSocket_2.54mm.pretty/PinSocket_2x10_P2.54mm_Vertical.kicad_mod"
    ],
    "2x10-short-male-pin-header": [
        "Connector_PinHeader_2.54mm.pretty/PinHeader_2x10_P2.54mm_Vertical.kicad_mod"
    ],
    "10-pin-resistor-network": ["Resistor_THT.pretty/R_Array_SIP10.kicad_mod"],
    "axial-1-4w-metal-film-resistor": [
        "Resistor_THT.pretty/R_Axial_DIN0207_L6.3mm_D2.5mm_P7.62mm_Horizontal.kicad_mod"
    ],
    "smd-chip-resistor-3.0x1.5mm": ["Resistor_SMD.pretty/R_0805_2012Metric.kicad_mod"],
    "axial-leaded-ceramic-capacitor": [
        "Capacitor_THT.pretty/C_Axial_L5.1mm_D3.1mm_P7.50mm_Horizontal.kicad_mod"
    ],
    "ceramic-disc-capacitor": ["Capacitor_THT.pretty/C_Disc_D5.0mm_W2.5mm_P5.00mm.kicad_mod"],
    "radial-electrolytic-capacitor": ["Capacitor_THT.pretty/CP_Radial_D5.0mm_P2.50mm.kicad_mod"],
    "right-angle-through-hole-led": [
        "LED_THT.pretty/LED_D3.0mm_Horizontal_O3.81mm_Z2.0mm.kicad_mod"
    ],
    "3-pin-discrete": ["Package_TO_SOT_THT.pretty/TO-92_Inline.kicad_mod"],
}

KICAD_SOCKET_FOOTPRINT_CANDIDATES: dict[str, list[str]] = {
    "PLCC-44": ["Package_LCC.pretty/PLCC-44_THT-Socket.kicad_mod"],
    "PLCC-68": ["Package_LCC.pretty/PLCC-68_THT-Socket.kicad_mod"],
}


def kicad_footprint_paths_for_package(component: dict[str, object]) -> list[str]:
    package_name = str(component.get("package_name") or "")
    candidates = list(KICAD_FOOTPRINT_CANDIDATES.get(package_name, []))
    if package_name.startswith("DIP-") and not candidates:
        pin_count = package_name.removeprefix("DIP-").split("-", 1)[0]
        if pin_count.isdigit():
            width = "15.24mm" if pin_count in {"28", "32", "40"} else "7.62mm"
            candidates.extend(
                [
                    f"Package_DIP.pretty/DIP-{pin_count}_W{width}_Socket.kicad_mod",
                    f"Package_DIP.pretty/DIP-{pin_count}_W{width}.kicad_mod",
                ]
            )
    if not component.get("is_socketed"):
        candidates = [
            candidate for candidate in candidates if "_Socket" not in Path(candidate).name
        ] or candidates
    return candidates


def kicad_solder_footprint_paths_for_package(component: dict[str, object]) -> list[str]:
    package_name = str(component.get("package_name") or "")
    socket_candidates = list(KICAD_SOCKET_FOOTPRINT_CANDIDATES.get(package_name, []))
    if component.get("is_socketed") and socket_candidates:
        package_candidates = kicad_footprint_paths_for_package(component)
        return [
            *socket_candidates,
            *[candidate for candidate in package_candidates if candidate not in socket_candidates],
        ]
    return kicad_footprint_paths_for_package(component)


def resolve_kicad_footprint_from_candidates(candidates: list[str]) -> tuple[Path | None, str]:
    for relative in candidates:
        for root in kicad_footprint_roots():
            candidate = root / relative
            if candidate.is_file():
                return candidate, relative
    return None, ""


def resolve_kicad_footprint_path(component: dict[str, object]) -> tuple[Path | None, str]:
    return resolve_kicad_footprint_from_candidates(kicad_footprint_paths_for_package(component))


def warn_if_kicad_footprints_missing() -> None:
    """Log loudly when the KiCad footprint libraries are absent.

    The footprint API still serves generated-fallback geometry, but it is wrong
    for parts like PLCC packages, so make the degraded state obvious instead of
    silent. The footprint sources are included in the repository.
    """

    if load_footprint_artifact() is not None:
        return
    sentinel, _ = resolve_kicad_footprint_from_candidates(["Package_LCC.pretty/PLCC-44.kicad_mod"])
    if sentinel is not None:
        return
    log_event(
        "WARNING kicad footprint libraries missing; footprint rendering will use "
        "generated fallbacks (wrong geometry for PLCC and similar parts). "
        "Restore them with `python tools/fetch_kicad_footprints.py`, or set "
        "KICAD_FOOTPRINT_DIR.",
        searched=";".join(str(root) for root in kicad_footprint_roots()),
    )


def sexpr_tokens(source: str) -> list[str]:
    tokens: list[str] = []
    index = 0
    while index < len(source):
        char = source[index]
        if char.isspace():
            index += 1
            continue
        if char in "()":
            tokens.append(char)
            index += 1
            continue
        if char == '"':
            index += 1
            value = []
            while index < len(source):
                char = source[index]
                if char == "\\" and index + 1 < len(source):
                    value.append(source[index + 1])
                    index += 2
                    continue
                if char == '"':
                    index += 1
                    break
                value.append(char)
                index += 1
            tokens.append("".join(value))
            continue
        start = index
        while index < len(source) and not source[index].isspace() and source[index] not in "()":
            index += 1
        tokens.append(source[start:index])
    return tokens


def parse_sexpr_tokens(tokens: list[str]) -> list[object]:
    def parse_at(index: int) -> tuple[list[object], int]:
        node: list[object] = []
        while index < len(tokens):
            token = tokens[index]
            index += 1
            if token == "(":
                child, index = parse_at(index)
                node.append(child)
            elif token == ")":
                return node, index
            else:
                node.append(token)
        return node, index

    root, _ = parse_at(0)
    if len(root) == 1 and isinstance(root[0], list):
        return root[0]
    return root


def sexpr_child(node: list[object], name: str) -> list[object] | None:
    for child in node:
        if isinstance(child, list) and child and child[0] == name:
            return child
    return None


def sexpr_children(node: list[object], name: str) -> list[list[object]]:
    return [child for child in node if isinstance(child, list) and child and child[0] == name]


def number_value(value: object, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def point_from_child(
    node: list[object] | None, default: tuple[float, float] = (0.0, 0.0)
) -> tuple[float, float]:
    if not node or len(node) < 3:
        return default
    return number_value(node[1]), number_value(node[2])


@lru_cache(maxsize=128)
def parse_kicad_footprint(path_text: str) -> dict[str, object]:
    path = Path(path_text)
    tree = parse_sexpr_tokens(sexpr_tokens(path.read_text(encoding="utf-8")))
    footprint_name = str(tree[1]) if len(tree) > 1 else path.stem
    pads = []
    graphics = []
    for child in tree:
        if not isinstance(child, list) or not child:
            continue
        kind = str(child[0])
        if kind == "pad" and len(child) >= 4:
            at = sexpr_child(child, "at")
            size = sexpr_child(child, "size")
            drill = sexpr_child(child, "drill")
            pads.append(
                {
                    "number": str(child[1]),
                    "pad_type": str(child[2]),
                    "shape": str(child[3]),
                    "x": number_value(at[1]) if at and len(at) > 1 else 0.0,
                    "y": number_value(at[2]) if at and len(at) > 2 else 0.0,
                    "rotation": number_value(at[3]) if at and len(at) > 3 else 0.0,
                    "width": number_value(size[1], 1.0) if size and len(size) > 1 else 1.0,
                    "height": number_value(size[2], 1.0) if size and len(size) > 2 else 1.0,
                    "drill": number_value(drill[1], 0.0) if drill and len(drill) > 1 else 0.0,
                }
            )
            continue
        layer = sexpr_child(child, "layer")
        layer_name = str(layer[1]) if layer and len(layer) > 1 else ""
        if layer_name not in {"F.Fab", "F.SilkS"}:
            continue
        if kind == "fp_line":
            graphics.append(
                {
                    "kind": "line",
                    "layer": layer_name,
                    "start": point_from_child(sexpr_child(child, "start")),
                    "end": point_from_child(sexpr_child(child, "end")),
                }
            )
        elif kind == "fp_rect":
            graphics.append(
                {
                    "kind": "rect",
                    "layer": layer_name,
                    "start": point_from_child(sexpr_child(child, "start")),
                    "end": point_from_child(sexpr_child(child, "end")),
                }
            )
        elif kind == "fp_circle":
            graphics.append(
                {
                    "kind": "circle",
                    "layer": layer_name,
                    "center": point_from_child(sexpr_child(child, "center")),
                    "end": point_from_child(sexpr_child(child, "end")),
                }
            )
        elif kind == "fp_arc":
            graphics.append(
                {
                    "kind": "arc",
                    "layer": layer_name,
                    "start": point_from_child(sexpr_child(child, "start")),
                    "mid": point_from_child(sexpr_child(child, "mid")),
                    "end": point_from_child(sexpr_child(child, "end")),
                }
            )
        elif kind == "fp_poly":
            pts = sexpr_child(child, "pts")
            points = [
                point_from_child(point)
                for point in (pts or [])[1:]
                if isinstance(point, list) and point and point[0] == "xy"
            ]
            if points:
                graphics.append({"kind": "poly", "layer": layer_name, "points": points})
    return {
        "name": footprint_name,
        "source_path": path_text,
        "pads": pads,
        "graphics": graphics,
    }


def synthetic_footprint(
    component: dict[str, object], pins: list[dict[str, object]]
) -> dict[str, object]:
    component_category = str(component.get("category") or "")
    package_name = str(component.get("package_name") or "")
    pin_numbers = [str(pin["pin_number"]) for pin in pins] or [
        str(i) for i in range(1, int(component.get("pin_count") or 0) + 1)
    ]
    pin_count = len(pin_numbers)
    pads = []

    def add_pad(number: str, x: float, y: float, pad_type: str = "thru_hole") -> None:
        pads.append(
            {
                "number": number,
                "pad_type": pad_type,
                "shape": "circle" if pad_type == "thru_hole" else "rect",
                "x": x,
                "y": y,
                "rotation": 0.0,
                "width": 1.6 if pad_type == "thru_hole" else 1.2,
                "height": 1.6 if pad_type == "thru_hole" else 1.9,
                "drill": 0.8 if pad_type == "thru_hole" else 0.0,
            }
        )

    if component_category == "trace_cut" or package_name == "trace-cut-marker":
        endpoint_numbers = (pin_numbers + ["1", "2"])[:2]
        pads = [
            {
                "number": endpoint_numbers[0],
                "pad_type": "trace_cut",
                "shape": "rect",
                "x": -5.0,
                "y": 0.0,
                "rotation": 0.0,
                "width": 8.0,
                "height": 12.0,
                "drill": 0.0,
            },
            {
                "number": endpoint_numbers[1],
                "pad_type": "trace_cut",
                "shape": "rect",
                "x": 5.0,
                "y": 0.0,
                "rotation": 0.0,
                "width": 8.0,
                "height": 12.0,
                "drill": 0.0,
            },
        ]
        return {
            "name": package_name or "trace-cut-marker",
            "source_path": "",
            "pads": pads,
            "graphics": [
                {
                    "kind": "line",
                    "class": "fp-trace-cut-lead",
                    "start": (-9.0, 0.0),
                    "end": (-5.0, 0.0),
                },
                {
                    "kind": "line",
                    "class": "fp-trace-cut-lead",
                    "start": (5.0, 0.0),
                    "end": (9.0, 0.0),
                },
                {
                    "kind": "poly",
                    "class": "fp-trace-cut",
                    "points": [(-5.0, -5.0), (-5.0, 5.0), (0.0, 0.0)],
                },
                {
                    "kind": "poly",
                    "class": "fp-trace-cut",
                    "points": [(5.0, -5.0), (5.0, 5.0), (0.0, 0.0)],
                },
            ],
        }

    if package_name.startswith(("DIP-", "SOIC-")) and pin_count >= 4:
        per_side = max(1, pin_count // 2)
        pad_type = "smd" if package_name.startswith("SOIC-") else "thru_hole"
        row_width = 7.62 if package_name.startswith("DIP-") else 7.5
        for index, number in enumerate(pin_numbers[:per_side]):
            add_pad(number, 0.0, index * 2.54, pad_type)
        for index, number in enumerate(reversed(pin_numbers[per_side:])):
            add_pad(number, row_width, index * 2.54, pad_type)
    elif "2x" in package_name and pin_count >= 4:
        for index, number in enumerate(pin_numbers):
            add_pad(number, (index % 2) * 2.54, (index // 2) * 2.54)
    elif "1x" in package_name or "header" in package_name or "network" in package_name:
        for index, number in enumerate(pin_numbers):
            add_pad(number, 0.0, index * 2.54)
    elif package_name.startswith("PLCC-") and pin_count >= 20:
        side = max(1, math.ceil(pin_count / 4))
        for index, number in enumerate(pin_numbers):
            edge = index // side
            offset = index % side
            if edge == 0:
                add_pad(number, offset * 1.27, 0.0, "smd")
            elif edge == 1:
                add_pad(number, side * 1.27, offset * 1.27, "smd")
            elif edge == 2:
                add_pad(number, (side - offset) * 1.27, side * 1.27, "smd")
            else:
                add_pad(number, 0.0, (side - offset) * 1.27, "smd")
    else:
        for index, number in enumerate(pin_numbers):
            add_pad(number, index * 2.54, 0.0)
    return {
        "name": package_name or "generated",
        "source_path": "",
        "pads": pads,
        "graphics": [],
    }


def geometry_points(footprint: dict[str, object]) -> list[tuple[float, float]]:
    points: list[tuple[float, float]] = []
    for pad in footprint.get("pads", []):
        if not isinstance(pad, dict):
            continue
        x = number_value(pad.get("x"))
        y = number_value(pad.get("y"))
        half_width = number_value(pad.get("width"), 1.0) / 2.0
        half_height = number_value(pad.get("height"), 1.0) / 2.0
        points.extend(
            [
                (x - half_width, y - half_height),
                (x + half_width, y + half_height),
            ]
        )
    for graphic in footprint.get("graphics", []):
        if not isinstance(graphic, dict):
            continue
        kind = graphic.get("kind")
        if kind in {"line", "rect", "arc"}:
            for key in ("start", "mid", "end"):
                value = graphic.get(key)
                if isinstance(value, tuple):
                    points.append(value)
        elif kind == "circle":
            center = graphic.get("center")
            end = graphic.get("end")
            if isinstance(center, tuple) and isinstance(end, tuple):
                radius = math.hypot(end[0] - center[0], end[1] - center[1])
                points.extend(
                    [
                        (center[0] - radius, center[1] - radius),
                        (center[0] + radius, center[1] + radius),
                    ]
                )
        elif kind == "poly":
            points.extend(point for point in graphic.get("points", []) if isinstance(point, tuple))
    return points or [(0.0, 0.0), (1.0, 1.0)]


def bounds_for_points(points: list[tuple[float, float]]) -> tuple[float, float, float, float]:
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    return min(xs), min(ys), max(xs), max(ys)


def anchor_vector(anchor: str) -> tuple[int, int] | None:
    value = str(anchor or "").strip().lower()
    if not value or value == "unknown":
        return None
    parts = value.split("-")
    horizontal = 0
    vertical = 0
    for part in parts:
        if part == "left":
            horizontal = -1
        elif part == "right":
            horizontal = 1
        elif part == "top":
            vertical = -1
        elif part == "bottom":
            vertical = 1
        elif part == "center":
            continue
    return horizontal, vertical


def vector_anchor(vector: tuple[int, int]) -> str:
    horizontal, vertical = vector
    y_part = "top" if vertical < 0 else "bottom" if vertical > 0 else "center"
    x_part = "left" if horizontal < 0 else "right" if horizontal > 0 else "center"
    if y_part == "center" and x_part == "center":
        return "center-center"
    return f"{y_part}-{x_part}"


def rotate_vector(vector: tuple[float, float], degrees: int) -> tuple[float, float]:
    radians = math.radians(degrees)
    cos_value = math.cos(radians)
    sin_value = math.sin(radians)
    return (
        vector[0] * cos_value - vector[1] * sin_value,
        vector[0] * sin_value + vector[1] * cos_value,
    )


def source_pin1_anchor(footprint: dict[str, object]) -> str:
    pads = [pad for pad in footprint.get("pads", []) if isinstance(pad, dict)]
    if not pads:
        return "unknown"
    pad_points = [(number_value(pad.get("x")), number_value(pad.get("y"))) for pad in pads]
    min_x, min_y, max_x, max_y = bounds_for_points(pad_points)
    center_x = (min_x + max_x) / 2.0
    center_y = (min_y + max_y) / 2.0
    half_width = max((max_x - min_x) / 2.0, 0.0001)
    half_height = max((max_y - min_y) / 2.0, 0.0001)
    pin1 = next((pad for pad in pads if str(pad.get("number")) == "1"), pads[0])
    dx = (number_value(pin1.get("x")) - center_x) / half_width
    dy = (number_value(pin1.get("y")) - center_y) / half_height
    horizontal = -1 if dx < -0.33 else 1 if dx > 0.33 else 0
    vertical = -1 if dy < -0.33 else 1 if dy > 0.33 else 0
    return vector_anchor((horizontal, vertical))


def orientation_rotation_degrees(source_anchor: str, target_anchor: str) -> int:
    source = anchor_vector(source_anchor)
    target = anchor_vector(target_anchor)
    if source is None or target is None:
        return 0
    best_degrees = 0
    best_score = float("inf")
    for degrees in (0, 90, 180, 270):
        rotated = rotate_vector(source, degrees)
        score = (rotated[0] - target[0]) ** 2 + (rotated[1] - target[1]) ** 2
        if score < best_score:
            best_score = score
            best_degrees = degrees
    return best_degrees


def mirror_anchor(anchor: str) -> str:
    vector = anchor_vector(anchor)
    if vector is None:
        return "unknown"
    return vector_anchor((-vector[0], vector[1]))


def transformed_point(
    point: tuple[float, float],
    center: tuple[float, float],
    degrees: int,
    mirror_x: bool,
) -> tuple[float, float]:
    rotated = rotate_vector((point[0] - center[0], point[1] - center[1]), degrees)
    x = -rotated[0] if mirror_x else rotated[0]
    return x, rotated[1]


def svg_point_mapper(
    footprint: dict[str, object],
    degrees: int,
    mirror_x: bool,
) -> tuple[Any, float, float, float]:
    raw_points = geometry_points(footprint)
    min_x, min_y, max_x, max_y = bounds_for_points(raw_points)
    center = ((min_x + max_x) / 2.0, (min_y + max_y) / 2.0)
    transformed_points = [
        transformed_point(point, center, degrees, mirror_x) for point in raw_points
    ]
    tx1, ty1, tx2, ty2 = bounds_for_points(transformed_points)
    drawing_width = max(tx2 - tx1, 0.1)
    drawing_height = max(ty2 - ty1, 0.1)
    svg_width = 460.0
    svg_height = 320.0
    margin = 24.0
    scale = min(
        (svg_width - margin * 2) / drawing_width, (svg_height - margin * 2) / drawing_height
    )
    offset_x = (svg_width - drawing_width * scale) / 2.0
    offset_y = (svg_height - drawing_height * scale) / 2.0

    def map_point(point: tuple[float, float]) -> tuple[float, float]:
        x, y = transformed_point(point, center, degrees, mirror_x)
        return offset_x + (x - tx1) * scale, offset_y + (y - ty1) * scale

    return map_point, svg_width, svg_height, scale


def component_pin_label_map(pins: list[dict[str, object]]) -> dict[str, str]:
    labels = {}
    for pin in pins:
        label = " ".join(
            str(value)
            for value in [
                pin.get("pin_label"),
                pin.get("type_function_name"),
                pin.get("net_display_name"),
            ]
            if value
        )
        labels[str(pin.get("pin_number"))] = label
    return labels


def render_footprint_svg(
    component: dict[str, object],
    footprint: dict[str, object],
    pins: list[dict[str, object]],
    *,
    view_name: str,
    title: str,
    degrees: int,
    mirror_x: bool,
    pin1_anchor: str,
) -> str:
    map_point, svg_width, svg_height, scale = svg_point_mapper(footprint, degrees, mirror_x)
    label_map = component_pin_label_map(pins)
    refdes = str(component.get("refdes") or "")
    classes = "twgs-footprint-svg"
    if mirror_x:
        classes += " solder-side"
    elements = [
        f'<svg class="{classes}" data-refdes="{html_escape(refdes)}" data-view-name="{html_escape(view_name)}" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {svg_width:.0f} {svg_height:.0f}" role="img" aria-label="{html_escape(refdes)} {html_escape(title)} footprint">',
        "<style>",
        ".fp-bg{fill:#fbfbfa}.fp-fab{fill:none;stroke:#58717a;stroke-width:1.15}.fp-silk{fill:none;stroke:#22363d;stroke-width:1.35}.fp-trace-cut{fill:#c94b45;stroke:#7e2522;stroke-width:1.15}.fp-trace-cut-lead{fill:none;stroke:#7e2522;stroke-width:1.2}.fp-pad{fill:#d7e4dc;stroke:#33535b;stroke-width:1.2;cursor:pointer}.fp-pad.smd{fill:#d9e1ef}.fp-pad.trace-cut{fill:transparent;stroke:transparent;stroke-width:0}.fp-pad.pin1{fill:#ffe0dc;stroke:#c33b32;stroke-width:2}.fp-pad.trace-cut.pin1{fill:transparent;stroke:transparent}.fp-pad.is-pin-selected,.fp-pad:focus{fill:#ffe38a;stroke:#8d5b00;stroke-width:3;outline:none}.fp-pad.trace-cut.is-pin-selected,.fp-pad.trace-cut:focus{fill:#ffe38a;fill-opacity:.45;stroke:#8d5b00;stroke-width:2}.fp-drill{fill:#fff;stroke:#78909a;stroke-width:.8;pointer-events:none}.fp-label{font:700 9px system-ui,sans-serif;fill:#1e2930;text-anchor:middle;dominant-baseline:middle;pointer-events:none}.fp-label.fp-small{font-size:7px}",
        "</style>",
        '<rect class="fp-bg" x="0" y="0" width="100%" height="100%" rx="6"/>',
        f"<title>{html_escape(refdes)} {html_escape(title)} footprint</title>",
    ]
    for graphic in footprint.get("graphics", []):
        if not isinstance(graphic, dict):
            continue
        class_name = str(
            graphic.get("class") or ("fp-silk" if graphic.get("layer") == "F.SilkS" else "fp-fab")
        )
        kind = graphic.get("kind")
        if kind == "line":
            start = map_point(graphic["start"])  # type: ignore[index]
            end = map_point(graphic["end"])  # type: ignore[index]
            elements.append(
                f'<line class="{class_name}" x1="{start[0]:.2f}" y1="{start[1]:.2f}" x2="{end[0]:.2f}" y2="{end[1]:.2f}"/>'
            )
        elif kind == "rect":
            x1, y1 = graphic["start"]  # type: ignore[index]
            x2, y2 = graphic["end"]  # type: ignore[index]
            points = [map_point(point) for point in [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]]
            point_text = " ".join(f"{x:.2f},{y:.2f}" for x, y in points)
            elements.append(f'<polygon class="{class_name}" points="{point_text}"/>')
        elif kind == "circle":
            center = map_point(graphic["center"])  # type: ignore[index]
            raw_center = graphic["center"]  # type: ignore[index]
            raw_end = graphic["end"]  # type: ignore[index]
            radius = math.hypot(raw_end[0] - raw_center[0], raw_end[1] - raw_center[1]) * scale
            elements.append(
                f'<circle class="{class_name}" cx="{center[0]:.2f}" cy="{center[1]:.2f}" r="{radius:.2f}"/>'
            )
        elif kind == "arc":
            start = map_point(graphic["start"])  # type: ignore[index]
            mid = map_point(graphic["mid"])  # type: ignore[index]
            end = map_point(graphic["end"])  # type: ignore[index]
            elements.append(
                f'<path class="{class_name}" d="M {start[0]:.2f} {start[1]:.2f} Q {mid[0]:.2f} {mid[1]:.2f} {end[0]:.2f} {end[1]:.2f}"/>'
            )
        elif kind == "poly":
            points = [
                map_point(point) for point in graphic.get("points", []) if isinstance(point, tuple)
            ]
            point_text = " ".join(f"{x:.2f},{y:.2f}" for x, y in points)
            elements.append(f'<polygon class="{class_name}" points="{point_text}"/>')
    pads = [pad for pad in footprint.get("pads", []) if isinstance(pad, dict)]
    small = len(pads) > 44
    for pad in pads:
        number = str(pad.get("number") or "")
        center = map_point((number_value(pad.get("x")), number_value(pad.get("y"))))
        width = number_value(pad.get("width"), 1.0) * scale
        height = number_value(pad.get("height"), 1.0) * scale
        if degrees in {90, 270}:
            width, height = height, width
        shape = str(pad.get("shape") or "")
        pad_type = str(pad.get("pad_type") or "")
        pin1 = number == "1"
        class_name = "fp-pad"
        if pad_type == "smd":
            class_name += " smd"
        elif pad_type == "trace_cut":
            class_name += " trace-cut"
        if pin1:
            class_name += " pin1"
        title_text = f"{refdes}.{number}"
        if label_map.get(number):
            title_text += f" {label_map[number]}"
        pin_attrs = f'data-pin-number="{html_escape(number)}" tabindex="0" role="button" aria-label="{html_escape(title_text)}" aria-pressed="false"'
        if shape in {"circle", "oval"}:
            elements.append(
                f'<ellipse class="{class_name}" {pin_attrs} cx="{center[0]:.2f}" cy="{center[1]:.2f}" rx="{max(width / 2, 2):.2f}" ry="{max(height / 2, 2):.2f}"><title>{html_escape(title_text)}</title></ellipse>'
            )
        else:
            radius = min(width, height) * (0.18 if shape == "roundrect" else 0.08)
            elements.append(
                f'<rect class="{class_name}" {pin_attrs} x="{center[0] - width / 2:.2f}" y="{center[1] - height / 2:.2f}" width="{width:.2f}" height="{height:.2f}" rx="{radius:.2f}"><title>{html_escape(title_text)}</title></rect>'
            )
        drill = number_value(pad.get("drill"))
        if drill > 0:
            elements.append(
                f'<circle class="fp-drill" cx="{center[0]:.2f}" cy="{center[1]:.2f}" r="{max(drill * scale / 2, 1.5):.2f}"/>'
            )
        label_class = "fp-label" + (" fp-small" if small else "")
        elements.append(
            f'<text class="{label_class}" x="{center[0]:.2f}" y="{center[1]:.2f}">{html_escape(number)}</text>'
        )
    elements.append("</svg>")
    return "".join(elements)


def footprint_source_metadata(
    source_kind: str,
    footprint: dict[str, object],
    kicad_relative_path: str,
) -> dict[str, object]:
    return {
        "kind": source_kind,
        "kicad_footprint": footprint.get("name"),
        "kicad_relative_path": kicad_relative_path,
    }


def footprint_pad_payload(footprint: dict[str, object]) -> list[dict[str, object]]:
    return [
        {
            "pin_number": pad.get("number"),
            "pad_type": pad.get("pad_type"),
            "shape": pad.get("shape"),
            "x": pad.get("x"),
            "y": pad.get("y"),
        }
        for pad in footprint.get("pads", [])
        if isinstance(pad, dict)
    ]


def transformed_footprint_pad_payload(
    footprint: dict[str, object],
    degrees: int,
    mirror_x: bool,
) -> list[dict[str, object]]:
    raw_points = geometry_points(footprint)
    min_x, min_y, max_x, max_y = bounds_for_points(raw_points)
    center = ((min_x + max_x) / 2.0, (min_y + max_y) / 2.0)
    transformed = []
    for pad in footprint.get("pads", []):
        if not isinstance(pad, dict):
            continue
        x, y = transformed_point(
            (number_value(pad.get("x")), number_value(pad.get("y"))),
            center,
            degrees,
            mirror_x,
        )
        transformed.append(
            {
                "pin_number": pad.get("number"),
                "pad_type": pad.get("pad_type"),
                "shape": pad.get("shape"),
                "x": x,
                "y": y,
            }
        )
    return transformed


def component_footprint_payload(db_path: Path, refdes: str) -> dict[str, object] | None:
    prerendered = prerendered_component_footprint_payload(db_path, refdes)
    if prerendered is not None:
        return prerendered
    component = component_by_refdes(db_path, refdes)
    if component is None:
        return None
    pins = component_pin_rows(db_path, str(component["refdes"]))
    kicad_path, kicad_relative_path = resolve_kicad_footprint_path(component)
    if kicad_path:
        footprint = parse_kicad_footprint(str(kicad_path))
        source_kind = "kicad_library"
    else:
        footprint = synthetic_footprint(component, pins)
        source_kind = "generated_fallback"
    source_anchor = source_pin1_anchor(footprint)
    source = footprint_source_metadata(source_kind, footprint, kicad_relative_path)
    target_anchor = str(component.get("pin1_anchor") or "")
    degrees = orientation_rotation_degrees(source_anchor, target_anchor)
    pads = footprint_pad_payload(footprint)
    transformed_pads = transformed_footprint_pad_payload(footprint, degrees, False)
    photo_pads = [dict(pad) for pad in transformed_pads]
    through_hole = any(str(pad.get("pad_type")) == "thru_hole" for pad in pads)
    needs_solder_side = bool(component.get("is_socketed")) or through_hole
    component_side_svg = render_footprint_svg(
        component,
        footprint,
        pins,
        view_name="component_side",
        title="Component Side",
        degrees=degrees,
        mirror_x=False,
        pin1_anchor=target_anchor or source_anchor,
    )
    views = [
        {
            "view": "component_side",
            "title": "Component Side",
            "mirrored": False,
            "pin1_anchor": target_anchor or source_anchor,
            "rotation_degrees": degrees,
            "source": source,
            "pads": pads,
            "transformed_pads": transformed_pads,
            "photo_pads": photo_pads,
            "svg": component_side_svg,
        }
    ]
    solder_source_anchor = source_anchor
    if needs_solder_side:
        solder_footprint = footprint
        solder_source = source
        solder_degrees = degrees
        if component.get("is_socketed"):
            solder_kicad_path, solder_kicad_relative_path = resolve_kicad_footprint_from_candidates(
                kicad_solder_footprint_paths_for_package(component)
            )
            if solder_kicad_path:
                solder_footprint = parse_kicad_footprint(str(solder_kicad_path))
                solder_source = footprint_source_metadata(
                    "kicad_library",
                    solder_footprint,
                    solder_kicad_relative_path,
                )
                solder_source_anchor = source_pin1_anchor(solder_footprint)
                solder_degrees = orientation_rotation_degrees(solder_source_anchor, target_anchor)
        solder_pads = footprint_pad_payload(solder_footprint)
        solder_transformed_pads = transformed_footprint_pad_payload(
            solder_footprint, solder_degrees, True
        )
        solder_photo_pads = [dict(pad) for pad in solder_transformed_pads]
        views.append(
            {
                "view": "solder_side",
                "title": "Solder Side",
                "mirrored": True,
                "pin1_anchor": mirror_anchor(target_anchor or source_anchor),
                "rotation_degrees": solder_degrees,
                "source": solder_source,
                "pads": solder_pads,
                "transformed_pads": solder_transformed_pads,
                "photo_pads": solder_photo_pads,
                "svg": render_footprint_svg(
                    component,
                    solder_footprint,
                    pins,
                    view_name="solder_side",
                    title="Solder Side",
                    degrees=solder_degrees,
                    mirror_x=True,
                    pin1_anchor=mirror_anchor(target_anchor or source_anchor),
                ),
            }
        )
    return {
        "schema": "twgs-component-footprint-v1",
        "refdes": component["refdes"],
        "component": {
            "refdes": component["refdes"],
            "category": component.get("category"),
            "family_or_type": component.get("family_or_type"),
            "package_name": component.get("package_name"),
            "pin_count": component.get("pin_count"),
            "is_socketed": bool(component.get("is_socketed")),
            "socket_type": component.get("socket_type"),
        },
        "source": source,
        "sources": {str(view["view"]): view.get("source") for view in views},
        "orientation": {
            "source_pin1_anchor": source_anchor,
            "solder_side_source_pin1_anchor": solder_source_anchor if needs_solder_side else None,
            "component_side_pin1_anchor": target_anchor or source_anchor,
            "rotation_degrees": degrees,
            "solder_side_available": needs_solder_side,
            "numbering_direction": component.get("pin1_numbering_direction"),
        },
        "pads": pads,
        "views": views,
    }


def photo_pin_clicker_load_clicks() -> list[dict[str, object]]:
    try:
        raw = json.loads(PHOTO_PIN_CLICKER_SCRATCH.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return []
    if not isinstance(raw, list):
        return []
    return [row for row in raw if isinstance(row, dict)]


def photo_pin_clicker_write_clicks(clicks: list[dict[str, object]]) -> None:
    PHOTO_PIN_CLICKER_SCRATCH.parent.mkdir(parents=True, exist_ok=True)
    temp_path = PHOTO_PIN_CLICKER_SCRATCH.with_suffix(".tmp")
    temp_path.write_text(json.dumps(clicks, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temp_path.replace(PHOTO_PIN_CLICKER_SCRATCH)


def photo_pin_clicker_key(row: dict[str, object]) -> tuple[str, str, str]:
    return (
        str(row.get("photo_id") or ""),
        str(row.get("refdes") or ""),
        str(row.get("target_pin_number") or ""),
    )


def photo_pin_clicker_saved_by_key() -> dict[tuple[str, str, str], dict[str, object]]:
    return {
        photo_pin_clicker_key(row): row
        for row in photo_pin_clicker_load_clicks()
        if all(photo_pin_clicker_key(row))
    }


def normalized_click_coordinate(value: object) -> float:
    coordinate = number_value(value, -1.0)
    if not 0.0 <= coordinate <= 1.0:
        raise ValueError("coordinates must be normalized values between 0 and 1")
    return coordinate


def photo_pin_clicker_store_click(db_path: Path, payload: dict[str, object]) -> dict[str, object]:
    photo_id = int(number_value(payload.get("photo_id"), 0))
    refdes = str(payload.get("refdes") or "").strip().upper()
    target_pin_number = str(payload.get("target_pin_number") or "").strip()
    if photo_id <= 0 or not refdes or not target_pin_number:
        raise ValueError("photo_id, refdes, and target_pin_number are required")
    component = component_by_refdes(db_path, refdes)
    photo = query_one(
        db_path, "SELECT photo_id, view_name FROM board_photos WHERE photo_id = ?", [photo_id]
    )
    if component is None or not photo:
        raise ValueError("unknown component or photo")
    pin = query_one(
        db_path,
        """
        SELECT 1
        FROM component_pins
        WHERE component_id = ? AND pin_number = ?
        """,
        [component["component_id"], target_pin_number],
    )
    if not pin:
        raise ValueError("target pin is not defined for this component")

    click = {
        "schema": "twgs-photo-pin-click-v1",
        "photo_id": photo_id,
        "view_name": photo["view_name"],
        "refdes": refdes,
        "target_pin_number": target_pin_number,
        "x": normalized_click_coordinate(payload.get("x")),
        "y": normalized_click_coordinate(payload.get("y")),
        "source_kind": "human",
        "confidence": "working",
        "captured_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "notes": str(
            payload.get("notes") or "temporary opposite-pin click for photo pin derivation"
        ).strip(),
    }
    clicks = photo_pin_clicker_load_clicks()
    key = photo_pin_clicker_key(click)
    clicks = [row for row in clicks if photo_pin_clicker_key(row) != key]
    clicks.append(click)
    clicks.sort(
        key=lambda row: (
            int(number_value(row.get("photo_id"), 0)),
            str(row.get("refdes") or ""),
            str(row.get("target_pin_number") or ""),
        )
    )
    photo_pin_clicker_write_clicks(clicks)
    return click


def photo_pin_clicker_view_for_photo(
    footprint: dict[str, object], view_name: str
) -> dict[str, object] | None:
    views = [view for view in footprint.get("views", []) if isinstance(view, dict)]
    if "back" in view_name.lower():
        solder = next((view for view in views if view.get("view") == "solder_side"), None)
        if solder:
            return solder
    return next((view for view in views if view.get("view") == "component_side"), None) or (
        views[0] if views else None
    )


def footprint_pad_bounds(pads: list[dict[str, object]]) -> tuple[float, float, float, float] | None:
    if not pads:
        return None
    xs = [number_value(pad.get("x")) for pad in pads]
    ys = [number_value(pad.get("y")) for pad in pads]
    return (min(xs), min(ys), max(xs), max(ys))


def footprint_pad_edge(pad: dict[str, object], bounds: tuple[float, float, float, float]) -> str:
    min_x, min_y, max_x, max_y = bounds
    x = number_value(pad.get("x"))
    y = number_value(pad.get("y"))
    distances = {
        "left": abs(x - min_x),
        "right": abs(x - max_x),
        "top": abs(y - min_y),
        "bottom": abs(y - max_y),
    }
    return min(distances, key=distances.get)


def photo_pin_clicker_opposite_center_pad(
    pads: list[dict[str, object]],
) -> dict[str, object] | None:
    bounds = footprint_pad_bounds(pads)
    pin1 = next((pad for pad in pads if str(pad.get("pin_number")) == "1"), None)
    if bounds is None or pin1 is None:
        return None
    edge_by_pad = {id(pad): footprint_pad_edge(pad, bounds) for pad in pads}
    edge_counts = {
        edge: sum(1 for pad_edge in edge_by_pad.values() if pad_edge == edge)
        for edge in ("left", "right", "top", "bottom")
    }
    if not all(edge_counts.values()):
        return None
    opposite_edge = {
        "left": "right",
        "right": "left",
        "top": "bottom",
        "bottom": "top",
    }[edge_by_pad[id(pin1)]]
    candidates = [pad for pad in pads if pad is not pin1 and edge_by_pad[id(pad)] == opposite_edge]
    if not candidates:
        return None
    pin1_x = number_value(pin1.get("x"))
    pin1_y = number_value(pin1.get("y"))
    if opposite_edge in {"top", "bottom"}:
        return min(candidates, key=lambda pad: abs(number_value(pad.get("x")) - pin1_x))
    return min(candidates, key=lambda pad: abs(number_value(pad.get("y")) - pin1_y))


def photo_pin_clicker_target_pad(view: dict[str, object]) -> dict[str, object] | None:
    view_pads = view.get("photo_pads") or view.get("transformed_pads") or view.get("pads") or []
    pads = [pad for pad in view_pads if isinstance(pad, dict) and str(pad.get("pin_number") or "")]
    pin1 = next((pad for pad in pads if str(pad.get("pin_number")) == "1"), None)
    if pin1 is None or len(pads) < 2:
        return None
    opposite_center = photo_pin_clicker_opposite_center_pad(pads)
    if opposite_center is not None:
        return opposite_center
    pin1_x = number_value(pin1.get("x"))
    pin1_y = number_value(pin1.get("y"))
    return max(
        (pad for pad in pads if str(pad.get("pin_number")) != "1"),
        key=lambda pad: (
            (number_value(pad.get("x")) - pin1_x) ** 2 + (number_value(pad.get("y")) - pin1_y) ** 2
        ),
        default=None,
    )


def r5_solder_side_endpoint_clicker_items(
    db_path: Path,
    selected_photo: dict[str, object],
    saved: dict[tuple[str, str, str], dict[str, object]],
) -> list[dict[str, object]]:
    selected_photo_id = int(number_value(selected_photo.get("photo_id"), 0))
    if selected_photo_id != 3 or str(selected_photo.get("view_name") or "") != "back":
        return []
    existing = query_one(
        db_path,
        """
        SELECT 1
        FROM v_component_photo_pin_positions
        WHERE refdes = 'R5'
          AND photo_id = ?
          AND footprint_view = 'solder_side'
        LIMIT 1
        """,
        [selected_photo_id],
    )
    if existing:
        return []
    component = query_one(db_path, "SELECT * FROM v_web_components WHERE refdes = 'R5'")
    front_position = query_one(
        db_path,
        """
        SELECT *
        FROM component_photo_positions
        WHERE component_id = (SELECT component_id FROM components WHERE refdes = 'R5')
          AND photo_id = 2
        """,
    )
    front_pin_rows = query_rows(
        db_path,
        """
        SELECT pin_number, x, y
        FROM v_component_photo_pin_positions
        WHERE refdes = 'R5'
          AND photo_id = 2
          AND footprint_view = 'component_side'
          AND pin_number IN ('1', '10')
        """,
    )
    if not component or not front_position or len(front_pin_rows) < 2:
        return []
    front_pins = {str(row["pin_number"]): row for row in front_pin_rows}
    footprint = component_footprint_payload(db_path, "R5")
    if not footprint:
        return []
    solder_view = next(
        (
            view
            for view in footprint.get("views", [])
            if isinstance(view, dict) and view.get("view") == "solder_side"
        ),
        None,
    )
    if not solder_view:
        return []
    pads = {
        str(pad.get("pin_number")): pad
        for pad in (
            solder_view.get("photo_pads")
            or solder_view.get("transformed_pads")
            or solder_view.get("pads")
            or []
        )
        if isinstance(pad, dict) and str(pad.get("pin_number") or "")
    }
    if "1" not in pads or "10" not in pads:
        return []

    def mirror_x(value: object) -> float:
        return 1.0 - number_value(value)

    x1 = mirror_x(front_position["bbox_x2"]) if front_position.get("bbox_x2") is not None else None
    x2 = mirror_x(front_position["bbox_x1"]) if front_position.get("bbox_x1") is not None else None
    pin1_x = mirror_x(front_pins["1"]["x"])
    pin1_y = number_value(front_pins["1"]["y"])
    center_x = mirror_x(front_position["x"])
    center_y = number_value(front_position["y"])
    items = []
    for pin_number in ("1", "10"):
        pad = pads[pin_number]
        saved_click = saved.get((str(selected_photo_id), "R5", pin_number))
        items.append(
            {
                "refdes": "R5",
                "category": component["category"],
                "family_or_type": component["family_or_type"],
                "value_text": component["value_text"],
                "package_name": component["package_name"],
                "pin_count": component["pin_count"],
                "x": center_x,
                "y": center_y,
                "bbox_x1": x1,
                "bbox_y1": front_position.get("bbox_y1"),
                "bbox_x2": x2,
                "bbox_y2": front_position.get("bbox_y2"),
                "pin1": {
                    "pin_number": "1",
                    "x": pin1_x,
                    "y": pin1_y,
                    "anchor": "arrow_0",
                    "body_width_px": front_position.get("body_width_px") or 0,
                    "body_height_px": front_position.get("body_height_px") or 0,
                },
                "target": {
                    "pin_number": pin_number,
                    "pad_type": pad.get("pad_type"),
                    "shape": pad.get("shape"),
                    "footprint_x": pad.get("x"),
                    "footprint_y": pad.get("y"),
                    "view": "solder_side",
                    "view_title": "Solder Side",
                    "source": solder_view.get("source"),
                },
                "click": saved_click,
                "notes": "Temporary R5 solder-side endpoint target seeded from mirrored front_exposed placement.",
            }
        )
    return items


def photo_pin_clicker_queue_payload(
    db_path: Path, photo_id: int, refdes_filter: str = ""
) -> dict[str, object]:
    photos = query_rows(db_path, "SELECT * FROM v_board_photos ORDER BY photo_id")
    selected_photo = next(
        (photo for photo in photos if int(photo["photo_id"]) == int(photo_id)), None
    )
    if selected_photo is None and photos:
        selected_photo = photos[0]
    if selected_photo is None:
        return {
            "schema": "twgs-photo-pin-clicker-v1",
            "photos": [],
            "photo": None,
            "items": [],
            "clicks": [],
        }
    selected_photo_id = int(selected_photo["photo_id"])
    saved = photo_pin_clicker_saved_by_key()
    normalized_refdes_filter = refdes_filter.strip().upper()
    if normalized_refdes_filter == "R5":
        return {
            "schema": "twgs-photo-pin-clicker-v1",
            "scratch_path": str(PHOTO_PIN_CLICKER_SCRATCH.relative_to(PROJECT_ROOT)),
            "photos": photos,
            "photo": selected_photo,
            "items": r5_solder_side_endpoint_clicker_items(db_path, selected_photo, saved),
            "clicks": photo_pin_clicker_load_clicks(),
        }
    rows = query_rows(
        db_path,
        """
        SELECT
          c.component_id,
          c.refdes,
          c.category,
          c.family_or_type,
          c.value_text,
          c.package_name,
          c.pin_count,
          cpp.x,
          cpp.y,
          cpp.bbox_x1,
          cpp.bbox_y1,
          cpp.bbox_x2,
          cpp.bbox_y2,
          cppp.x AS pin1_x,
          cppp.y AS pin1_y,
          cppp.anchor AS pin1_anchor,
          cppp.body_width_px,
          cppp.body_height_px
        FROM component_photo_positions AS cpp
        INNER JOIN v_web_components AS c ON cpp.component_id = c.component_id
        LEFT JOIN component_photo_pin1_positions AS cppp
          ON cpp.component_id = cppp.component_id
         AND cpp.photo_id = cppp.photo_id
        WHERE cpp.photo_id = ?
          AND c.pin_count > 1
          AND cppp.component_photo_pin1_position_id IS NOT NULL
        ORDER BY
          c.refdes_sort_prefix,
          c.refdes_sort_has_number,
          c.refdes_sort_number,
          c.refdes
        """,
        [selected_photo_id],
    )
    items = []
    for row in rows:
        footprint = component_footprint_payload(db_path, str(row["refdes"]))
        if not footprint:
            continue
        view = photo_pin_clicker_view_for_photo(footprint, str(selected_photo["view_name"]))
        if not view:
            continue
        target = photo_pin_clicker_target_pad(view)
        if target is None:
            continue
        target_pin_number = str(target.get("pin_number") or "")
        saved_click = saved.get((str(selected_photo_id), str(row["refdes"]), target_pin_number))
        items.append(
            {
                "refdes": row["refdes"],
                "category": row["category"],
                "family_or_type": row["family_or_type"],
                "value_text": row["value_text"],
                "package_name": row["package_name"],
                "pin_count": row["pin_count"],
                "x": row["x"],
                "y": row["y"],
                "bbox_x1": row["bbox_x1"],
                "bbox_y1": row["bbox_y1"],
                "bbox_x2": row["bbox_x2"],
                "bbox_y2": row["bbox_y2"],
                "pin1": {
                    "pin_number": "1",
                    "x": row["pin1_x"],
                    "y": row["pin1_y"],
                    "anchor": row["pin1_anchor"],
                    "body_width_px": row["body_width_px"],
                    "body_height_px": row["body_height_px"],
                },
                "target": {
                    "pin_number": target_pin_number,
                    "pad_type": target.get("pad_type"),
                    "shape": target.get("shape"),
                    "footprint_x": target.get("x"),
                    "footprint_y": target.get("y"),
                    "view": view.get("view"),
                    "view_title": view.get("title"),
                    "source": view.get("source"),
                },
                "click": saved_click,
            }
        )
    items = r5_solder_side_endpoint_clicker_items(db_path, selected_photo, saved) + items
    return {
        "schema": "twgs-photo-pin-clicker-v1",
        "scratch_path": str(PHOTO_PIN_CLICKER_SCRATCH.relative_to(PROJECT_ROOT)),
        "photos": photos,
        "photo": selected_photo,
        "items": items,
        "clicks": photo_pin_clicker_load_clicks(),
    }


def photo_pin_clicker_clicks_response() -> dict[str, object]:
    return {
        "schema": "twgs-photo-pin-clicker-clicks-v1",
        "scratch_path": str(PHOTO_PIN_CLICKER_SCRATCH.relative_to(PROJECT_ROOT)),
        "clicks": photo_pin_clicker_load_clicks(),
    }


def photo_component_clicker_load_clicks() -> list[dict[str, object]]:
    try:
        raw = json.loads(PHOTO_COMPONENT_CLICKER_SCRATCH.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return []
    if not isinstance(raw, list):
        return []
    return [row for row in raw if isinstance(row, dict)]


def photo_component_clicker_write_clicks(clicks: list[dict[str, object]]) -> None:
    PHOTO_COMPONENT_CLICKER_SCRATCH.parent.mkdir(parents=True, exist_ok=True)
    temp_path = PHOTO_COMPONENT_CLICKER_SCRATCH.with_suffix(".tmp")
    temp_path.write_text(json.dumps(clicks, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temp_path.replace(PHOTO_COMPONENT_CLICKER_SCRATCH)


def photo_component_clicker_append_history(
    click: dict[str, object],
    replaced_clicks: list[dict[str, object]],
) -> None:
    PHOTO_COMPONENT_CLICKER_HISTORY.parent.mkdir(parents=True, exist_ok=True)
    event = {
        "schema": "twgs-photo-component-click-history-v1",
        "captured_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "click": click,
        "replaced_clicks": replaced_clicks,
    }
    with PHOTO_COMPONENT_CLICKER_HISTORY.open("a", encoding="utf-8") as history:
        history.write(json.dumps(event, sort_keys=True) + "\n")


def photo_component_clicker_key(row: dict[str, object]) -> tuple[str, str, str, str]:
    return (
        str(row.get("photo_id") or ""),
        str(row.get("refdes") or ""),
        str(row.get("kind") or ""),
        str(row.get("reference_pin_number") or ""),
    )


def photo_component_clicker_saved_by_key() -> dict[tuple[str, str, str, str], dict[str, object]]:
    return {
        photo_component_clicker_key(row): row
        for row in photo_component_clicker_load_clicks()
        if all(photo_component_clicker_key(row)[:3])
    }


def package_is_through_hole_like(component: dict[str, object]) -> bool:
    package_name = str(component.get("package_name") or "").strip().lower()
    socket_mounting = str(component.get("socket_mounting") or "").strip().lower()
    if package_name.startswith("soic") or package_name.startswith("smd-"):
        return False
    return (
        bool(component.get("is_socketed"))
        or "through" in socket_mounting
        or package_name.startswith("dip-")
        or "header" in package_name
        or "socket" in package_name
        or package_name.startswith("axial-")
        or package_name.startswith("radial-")
        or package_name.startswith("ceramic-disc")
        or package_name.startswith("right-angle-through-hole")
        or package_name.startswith("3-pin-discrete")
    )


def photo_component_clicker_saved_clicks(
    saved: dict[tuple[str, str, str, str], dict[str, object]],
    photo_id: int,
    refdes: str,
    reference_pin_number: str,
) -> dict[str, object]:
    reference_pin = saved.get((str(photo_id), refdes, "reference_pin", reference_pin_number))
    if reference_pin is None and reference_pin_number:
        reference_candidates = [
            click
            for key, click in saved.items()
            if key[:3] == (str(photo_id), refdes, "reference_pin")
        ]
        if len(reference_candidates) == 1:
            reference_pin = reference_candidates[0]
    return {
        "box": saved.get((str(photo_id), refdes, "box", "")),
        "center": saved.get((str(photo_id), refdes, "center", "")),
        "pin1": saved.get((str(photo_id), refdes, "pin1", "")),
        "reference_pin": reference_pin,
    }


def photo_component_clicker_target_for_item(
    db_path: Path,
    selected_photo_id: int,
    row: dict[str, object],
) -> dict[str, object] | None:
    footprint = component_footprint_payload(db_path, str(row["refdes"]))
    if not footprint:
        return None
    view = photo_pin_clicker_view_for_photo(footprint, str(row["view_name"]))
    if not view:
        return None
    target = photo_pin_clicker_target_pad(view)
    if target is None:
        return None
    target_pin_number = str(target.get("pin_number") or "")
    existing = (
        component_photo_pin_position_rows(
            db_path,
            refdes=str(row["refdes"]),
            pin_number=target_pin_number,
            photo_id=selected_photo_id,
        )
        if target_pin_number
        else []
    )
    return {
        "pin_number": target_pin_number,
        "pad_type": target.get("pad_type"),
        "shape": target.get("shape"),
        "footprint_x": target.get("x"),
        "footprint_y": target.get("y"),
        "view": view.get("view"),
        "view_title": view.get("title"),
        "source": view.get("source"),
        "position": existing[0] if existing else None,
    }


def photo_component_clicker_queue_payload(db_path: Path, photo_id: int) -> dict[str, object]:
    photos = query_rows(db_path, "SELECT * FROM v_board_photos ORDER BY photo_id")
    selected_photo = next(
        (photo for photo in photos if int(photo["photo_id"]) == int(photo_id)), None
    )
    if selected_photo is None and photos:
        selected_photo = next(
            (photo for photo in photos if str(photo["view_name"]) == "cache_board_back"), photos[0]
        )
    if selected_photo is None:
        return {
            "schema": "twgs-photo-component-clicker-v1",
            "photos": [],
            "photo": None,
            "items": [],
            "clicks": [],
        }
    selected_photo_id = int(selected_photo["photo_id"])
    saved = photo_component_clicker_saved_by_key()
    rows = query_rows(
        db_path,
        """
        SELECT
          c.component_id,
          c.refdes,
          c.category,
          c.family_or_type,
          c.value_text,
          c.package_name,
          c.pin_count,
          c.is_socketed,
          c.socket_mounting,
          cpa.confidence AS assignment_confidence,
          cpa.source_kind AS assignment_source_kind,
          cpp.x,
          cpp.y,
          cpp.bbox_x1,
          cpp.bbox_y1,
          cpp.bbox_x2,
          cpp.bbox_y2,
          cpp.confidence AS position_confidence,
          cpp.source_kind AS position_source_kind,
          cppp.x AS pin1_x,
          cppp.y AS pin1_y,
          cppp.anchor AS pin1_anchor,
          cppp.body_width_px,
          cppp.body_height_px,
          cppp.confidence AS pin1_confidence,
          cppp.source_kind AS pin1_source_kind,
          cppp.derivation_method AS pin1_derivation_method,
          bp.view_name
        FROM component_photo_assignments AS cpa
        INNER JOIN v_web_components AS c ON cpa.component_id = c.component_id
        INNER JOIN board_photos AS bp ON cpa.photo_id = bp.photo_id
        LEFT JOIN component_photo_positions AS cpp
          ON cpp.component_id = cpa.component_id
         AND cpp.photo_id = cpa.photo_id
        LEFT JOIN component_photo_pin1_positions AS cppp
          ON cppp.component_id = cpa.component_id
         AND cppp.photo_id = cpa.photo_id
        WHERE cpa.photo_id = ?
          AND cpa.status = 'active'
        ORDER BY
          c.refdes_sort_prefix,
          c.refdes_sort_has_number,
          c.refdes_sort_number,
          c.refdes
        """,
        [selected_photo_id],
    )
    items = []
    for row in rows:
        refdes = str(row["refdes"])
        target = photo_component_clicker_target_for_item(db_path, selected_photo_id, row)
        reference_pin_number = str(target.get("pin_number") if target else "")
        center = None
        box = None
        if row.get("x") is not None and row.get("y") is not None:
            center = {
                "x": row["x"],
                "y": row["y"],
                "bbox_x1": row["bbox_x1"],
                "bbox_y1": row["bbox_y1"],
                "bbox_x2": row["bbox_x2"],
                "bbox_y2": row["bbox_y2"],
                "confidence": row["position_confidence"],
                "source_kind": row["position_source_kind"],
            }
            if row.get("bbox_x1") is not None and row.get("bbox_y1") is not None:
                box = {
                    "bbox_x1": row["bbox_x1"],
                    "bbox_y1": row["bbox_y1"],
                    "bbox_x2": row["bbox_x2"],
                    "bbox_y2": row["bbox_y2"],
                    "confidence": row["position_confidence"],
                    "source_kind": row["position_source_kind"],
                }
        pin1 = None
        if row.get("pin1_x") is not None and row.get("pin1_y") is not None:
            pin1 = {
                "x": row["pin1_x"],
                "y": row["pin1_y"],
                "anchor": row["pin1_anchor"],
                "body_width_px": row["body_width_px"],
                "body_height_px": row["body_height_px"],
                "confidence": row["pin1_confidence"],
                "source_kind": row["pin1_source_kind"],
                "derivation_method": row["pin1_derivation_method"],
            }
        items.append(
            {
                "component_id": row["component_id"],
                "refdes": refdes,
                "category": row["category"],
                "family_or_type": row["family_or_type"],
                "value_text": row["value_text"],
                "package_name": row["package_name"],
                "pin_count": row["pin_count"],
                "is_socketed": bool(row["is_socketed"]),
                "socket_mounting": row["socket_mounting"],
                "is_through_hole_like": package_is_through_hole_like(row),
                "assignment": {
                    "confidence": row["assignment_confidence"],
                    "source_kind": row["assignment_source_kind"],
                },
                "box": box,
                "center": center,
                "pin1": pin1,
                "target": target,
                "clicks": photo_component_clicker_saved_clicks(
                    saved,
                    selected_photo_id,
                    refdes,
                    reference_pin_number,
                ),
            }
        )
    return {
        "schema": "twgs-photo-component-clicker-v1",
        "scratch_path": str(PHOTO_COMPONENT_CLICKER_SCRATCH.relative_to(PROJECT_ROOT)),
        "photos": photos,
        "photo": selected_photo,
        "items": items,
        "clicks": photo_component_clicker_load_clicks(),
    }


def photo_component_clicker_store_click(
    db_path: Path, payload: dict[str, object]
) -> dict[str, object]:
    photo_id = int(number_value(payload.get("photo_id"), 0))
    refdes = str(payload.get("refdes") or "").strip().upper()
    kind = str(payload.get("kind") or "").strip().lower()
    reference_pin_number = str(payload.get("reference_pin_number") or "").strip()
    if kind not in {"box", "center", "pin1", "reference_pin"}:
        raise ValueError("kind must be box, center, pin1, or reference_pin")
    if photo_id <= 0 or not refdes:
        raise ValueError("photo_id and refdes are required")
    component = component_by_refdes(db_path, refdes)
    photo = query_one(
        db_path, "SELECT photo_id, view_name FROM board_photos WHERE photo_id = ?", [photo_id]
    )
    if component is None or not photo:
        raise ValueError("unknown component or photo")
    if kind == "reference_pin":
        if not reference_pin_number:
            raise ValueError("reference_pin_number is required for reference_pin clicks")
        pin = query_one(
            db_path,
            """
            SELECT 1
            FROM component_pins
            WHERE component_id = ? AND pin_number = ?
            """,
            [component["component_id"], reference_pin_number],
        )
        if not pin:
            raise ValueError("reference pin is not defined for this component")
    else:
        reference_pin_number = ""

    x: float
    y: float
    bbox: dict[str, float] = {}
    if kind == "box":
        x1 = normalized_click_coordinate(payload.get("bbox_x1"))
        y1 = normalized_click_coordinate(payload.get("bbox_y1"))
        x2 = normalized_click_coordinate(payload.get("bbox_x2"))
        y2 = normalized_click_coordinate(payload.get("bbox_y2"))
        if abs(x2 - x1) < 0.0005 or abs(y2 - y1) < 0.0005:
            raise ValueError("box must have non-zero width and height")
        x1, x2 = sorted((x1, x2))
        y1, y2 = sorted((y1, y2))
        x = (x1 + x2) / 2.0
        y = (y1 + y2) / 2.0
        bbox = {
            "bbox_x1": x1,
            "bbox_y1": y1,
            "bbox_x2": x2,
            "bbox_y2": y2,
        }
    else:
        x = normalized_click_coordinate(payload.get("x"))
        y = normalized_click_coordinate(payload.get("y"))

    click = {
        "schema": "twgs-photo-component-click-v1",
        "photo_id": photo_id,
        "view_name": photo["view_name"],
        "refdes": refdes,
        "kind": kind,
        "reference_pin_number": reference_pin_number,
        "x": x,
        "y": y,
        "source_kind": "human",
        "confidence": "working",
        "captured_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "notes": str(payload.get("notes") or "temporary component/photo click review").strip(),
    }
    click.update(bbox)
    clicks = photo_component_clicker_load_clicks()
    key = photo_component_clicker_key(click)
    replaced_clicks = [row for row in clicks if photo_component_clicker_key(row) == key]
    clicks = [row for row in clicks if photo_component_clicker_key(row) != key]
    clicks.append(click)
    kind_order = {"box": 0, "center": 1, "pin1": 2, "reference_pin": 3}
    clicks.sort(
        key=lambda row: (
            int(number_value(row.get("photo_id"), 0)),
            str(row.get("refdes") or ""),
            kind_order.get(str(row.get("kind") or ""), 99),
            str(row.get("reference_pin_number") or ""),
        )
    )
    photo_component_clicker_write_clicks(clicks)
    photo_component_clicker_append_history(click, replaced_clicks)
    return click


def photo_component_clicker_clicks_response() -> dict[str, object]:
    return {
        "schema": "twgs-photo-component-clicker-clicks-v1",
        "scratch_path": str(PHOTO_COMPONENT_CLICKER_SCRATCH.relative_to(PROJECT_ROOT)),
        "clicks": photo_component_clicker_load_clicks(),
    }


PLCC_EDGE_POINTS: tuple[dict[str, str], ...] = (
    {"key": "top_start", "side": "top", "edge": "left", "label": "Top side left outer"},
    {"key": "top_end", "side": "top", "edge": "right", "label": "Top side right outer"},
    {"key": "right_start", "side": "right", "edge": "upper", "label": "Right side upper outer"},
    {"key": "right_end", "side": "right", "edge": "lower", "label": "Right side lower outer"},
    {"key": "bottom_start", "side": "bottom", "edge": "right", "label": "Bottom side right outer"},
    {"key": "bottom_end", "side": "bottom", "edge": "left", "label": "Bottom side left outer"},
    {"key": "left_start", "side": "left", "edge": "lower", "label": "Left side lower outer"},
    {"key": "left_end", "side": "left", "edge": "upper", "label": "Left side upper outer"},
)
PLCC_EDGE_POINT_KEYS = {point["key"] for point in PLCC_EDGE_POINTS}


def plcc_edge_clicker_load_clicks() -> list[dict[str, object]]:
    try:
        raw = json.loads(PLCC_EDGE_CLICKER_SCRATCH.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return []
    if not isinstance(raw, list):
        return []
    return [row for row in raw if isinstance(row, dict)]


def plcc_edge_clicker_write_clicks(clicks: list[dict[str, object]]) -> None:
    PLCC_EDGE_CLICKER_SCRATCH.parent.mkdir(parents=True, exist_ok=True)
    temp_path = PLCC_EDGE_CLICKER_SCRATCH.with_suffix(".tmp")
    temp_path.write_text(json.dumps(clicks, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temp_path.replace(PLCC_EDGE_CLICKER_SCRATCH)


def plcc_edge_clicker_key(row: dict[str, object]) -> tuple[str, str, str, str]:
    return (
        str(row.get("photo_id") or ""),
        str(row.get("refdes") or ""),
        str(row.get("footprint_view") or ""),
        str(row.get("point_key") or ""),
    )


def plcc_edge_clicker_saved_by_key() -> dict[tuple[str, str, str, str], dict[str, object]]:
    return {
        plcc_edge_clicker_key(row): row
        for row in plcc_edge_clicker_load_clicks()
        if all(plcc_edge_clicker_key(row))
    }


def plcc_edge_clicker_estimate(
    calibration: dict[str, object], point_key: str
) -> dict[str, object] | None:
    box = calibration.get("pin_ring_box")
    if not isinstance(box, dict):
        return None
    x1 = number_value(box.get("x1"), -1.0)
    y1 = number_value(box.get("y1"), -1.0)
    x2 = number_value(box.get("x2"), -1.0)
    y2 = number_value(box.get("y2"), -1.0)
    if not all(0.0 <= value <= 1.0 for value in (x1, y1, x2, y2)):
        return None
    point_map = {
        "top_start": (x1, y1),
        "top_end": (x2, y1),
        "right_start": (x2, y1),
        "right_end": (x2, y2),
        "bottom_start": (x2, y2),
        "bottom_end": (x1, y2),
        "left_start": (x1, y2),
        "left_end": (x1, y1),
    }
    x, y = point_map.get(point_key, (-1.0, -1.0))
    if x < 0.0 or y < 0.0:
        return None
    return {"x": x, "y": y, "source_kind": "existing_projection"}


def plcc_edge_clicker_queue_payload(db_path: Path, photo_id: int) -> dict[str, object]:
    photos = query_rows(db_path, "SELECT * FROM v_board_photos ORDER BY photo_id")
    selected_photo = next(
        (photo for photo in photos if int(photo["photo_id"]) == int(photo_id)), None
    )
    if selected_photo is None and photos:
        selected_photo = photos[0]
    if selected_photo is None:
        return {
            "schema": "twgs-plcc-edge-clicker-v1",
            "photos": [],
            "photo": None,
            "items": [],
            "clicks": [],
        }
    selected_photo_id = int(selected_photo["photo_id"])
    saved = plcc_edge_clicker_saved_by_key()
    calibrations = [
        row
        for row in component_photo_pin_calibration_rows(db_path, photo_id=selected_photo_id)
        if str(row.get("package_family") or "").upper() == "PLCC"
    ]
    items = []
    for row in calibrations:
        refdes = str(row.get("refdes") or "")
        footprint_view = str(row.get("footprint_view") or "")
        pins = query_rows(
            db_path,
            """
            SELECT *
            FROM v_component_photo_pin_positions
            WHERE photo_id = ?
              AND UPPER(refdes) = UPPER(?)
              AND footprint_view = ?
            ORDER BY pin_sort_is_number DESC, pin_sort_number, pin_sort_text
            """,
            [selected_photo_id, refdes, footprint_view],
        )
        points = []
        for point in PLCC_EDGE_POINTS:
            click = saved.get((str(selected_photo_id), refdes, footprint_view, point["key"]))
            points.append(
                {
                    **point,
                    "estimate": plcc_edge_clicker_estimate(row, point["key"]),
                    "click": click,
                }
            )
        items.append(
            {
                "component_id": row.get("component_id"),
                "refdes": refdes,
                "category": row.get("category"),
                "family_or_type": row.get("family_or_type"),
                "package_name": row.get("package_name"),
                "pin_count": row.get("pin_count"),
                "footprint_view": footprint_view,
                "package_family": row.get("package_family"),
                "package_footprint": row.get("package_footprint"),
                "projection_method": row.get("projection_method"),
                "pad_geometry": row.get("pad_geometry"),
                "side_pin_counts": row.get("side_pin_counts"),
                "body_box": row.get("body_box"),
                "pin_ring_box": row.get("pin_ring_box"),
                "pin1": row.get("pin1"),
                "reference_pin": row.get("reference_pin"),
                "points": points,
                "pins": pins,
            }
        )
    return {
        "schema": "twgs-plcc-edge-clicker-v1",
        "scratch_path": str(PLCC_EDGE_CLICKER_SCRATCH.relative_to(PROJECT_ROOT)),
        "photos": photos,
        "photo": selected_photo,
        "point_definitions": list(PLCC_EDGE_POINTS),
        "items": items,
        "clicks": plcc_edge_clicker_load_clicks(),
    }


def plcc_edge_clicker_store_click(db_path: Path, payload: dict[str, object]) -> dict[str, object]:
    photo_id = int(number_value(payload.get("photo_id"), 0))
    refdes = str(payload.get("refdes") or "").strip().upper()
    footprint_view = str(payload.get("footprint_view") or "").strip()
    point_key = str(payload.get("point_key") or "").strip()
    if photo_id <= 0 or not refdes or not footprint_view or not point_key:
        raise ValueError("photo_id, refdes, footprint_view, and point_key are required")
    point = next(
        (candidate for candidate in PLCC_EDGE_POINTS if candidate["key"] == point_key), None
    )
    if point is None:
        raise ValueError("point_key must be one of the PLCC edge point keys")
    component = component_by_refdes(db_path, refdes)
    photo = query_one(
        db_path, "SELECT photo_id, view_name FROM board_photos WHERE photo_id = ?", [photo_id]
    )
    if component is None or photo is None:
        raise ValueError("unknown component or photo")
    calibration = next(
        (
            row
            for row in component_photo_pin_calibration_rows(
                db_path,
                refdes=refdes,
                photo_id=photo_id,
                footprint_view=footprint_view,
            )
            if str(row.get("package_family") or "").upper() == "PLCC"
        ),
        None,
    )
    if calibration is None:
        raise ValueError("no PLCC photo-pin calibration row exists for this component/photo/view")

    click = {
        "schema": "twgs-plcc-edge-click-v1",
        "photo_id": photo_id,
        "view_name": photo["view_name"],
        "refdes": refdes,
        "footprint_view": footprint_view,
        "package_family": calibration.get("package_family"),
        "package_footprint": calibration.get("package_footprint"),
        "point_key": point_key,
        "side": point["side"],
        "edge": point["edge"],
        "label": point["label"],
        "x": normalized_click_coordinate(payload.get("x")),
        "y": normalized_click_coordinate(payload.get("y")),
        "source_kind": "human",
        "confidence": "working",
        "captured_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "notes": str(payload.get("notes") or "temporary PLCC edge calibration click").strip(),
    }
    clicks = plcc_edge_clicker_load_clicks()
    key = plcc_edge_clicker_key(click)
    clicks = [row for row in clicks if plcc_edge_clicker_key(row) != key]
    clicks.append(click)
    point_order = {point["key"]: index for index, point in enumerate(PLCC_EDGE_POINTS)}
    clicks.sort(
        key=lambda row: (
            int(number_value(row.get("photo_id"), 0)),
            str(row.get("refdes") or ""),
            str(row.get("footprint_view") or ""),
            point_order.get(str(row.get("point_key") or ""), 99),
        )
    )
    plcc_edge_clicker_write_clicks(clicks)
    return click


def plcc_edge_clicker_clicks_response() -> dict[str, object]:
    return {
        "schema": "twgs-plcc-edge-clicker-clicks-v1",
        "scratch_path": str(PLCC_EDGE_CLICKER_SCRATCH.relative_to(PROJECT_ROOT)),
        "clicks": plcc_edge_clicker_load_clicks(),
    }


def component_detail_payload(
    db_path: Path,
    refdes: str,
    include_drafts: bool = False,
) -> dict[str, object] | None:
    component = component_by_refdes(db_path, refdes)
    if component is None:
        return None
    component["understanding"] = understanding_rows_for_target(
        db_path,
        "component",
        component["component_id"],
        include_drafts=include_drafts,
        include_evidence=False,
    )
    pins = component_pin_rows(db_path, str(component["refdes"]))
    net_ids = {int(pin["net_id"]) for pin in pins if pin.get("net_id") is not None}
    nets = [
        net
        for net in net_rows_with_participants(
            db_path,
            include_drafts=include_drafts,
            include_evidence=False,
        )
        if int(net["net_id"]) in net_ids
    ]
    return {
        "component": component,
        "specs": component_specs_payload(component),
        "downloads": component_reference_downloads(component),
        "supplier_parts": component_supplier_rows(db_path, str(component["refdes"])),
        "pins": pins,
        "nets": nets,
        "positions": component_position_payload(db_path, str(component["refdes"])),
        "footprint": component_footprint_payload(db_path, str(component["refdes"])),
        "understanding": understanding_rows_for_target(
            db_path,
            "component",
            component["component_id"],
            include_drafts=include_drafts,
            include_evidence=True,
        ),
    }


def find_net(
    db_path: Path,
    identifier: str,
    include_drafts: bool = False,
    include_evidence: bool = False,
) -> dict[str, object] | None:
    wanted = identifier.upper()
    # Display names can depend on participants. Annotations are needed only
    # after one of those names (or the ID) matches.
    for net in net_rows_with_participants(db_path, include_understanding=False):
        names = {
            str(net.get("net_id") or ""),
            str(net.get("display_name") or ""),
            str(net.get("canonical_name") or ""),
            str(net.get("explicit_name") or ""),
            str(net.get("generated_name") or ""),
            str(net.get("technical_name") or ""),
        }
        if wanted in {name.upper() for name in names if name}:
            net["understanding"] = understanding_rows_for_target(
                db_path,
                "net",
                net["net_id"],
                include_drafts=include_drafts,
                include_evidence=include_evidence,
            )
            return net
    return None


def pin_detail_payload(
    db_path: Path,
    refdes: str,
    pin_number: str,
    include_drafts: bool = False,
) -> dict[str, object] | None:
    pins = [
        pin
        for pin in component_pin_rows(db_path, refdes)
        if str(pin.get("pin_number")) == str(pin_number)
    ]
    if not pins:
        return None
    pin = pins[0]
    pin["understanding"] = understanding_rows_for_target(
        db_path,
        "pin",
        pin["component_pin_id"],
        include_drafts=include_drafts,
        include_evidence=False,
    )
    net = (
        find_net(
            db_path,
            str(pin["net_id"]),
            include_drafts=include_drafts,
            include_evidence=False,
        )
        if pin.get("net_id") is not None
        else None
    )
    connections = []
    if net is not None:
        connections = [
            participant
            for participant in net["participant_rows"]
            if not (
                str(participant.get("refdes")) == str(pin["refdes"])
                and str(participant.get("pin_number")) == str(pin["pin_number"])
            )
        ]
    photo_positions = component_photo_pin_position_rows(
        db_path,
        str(pin["refdes"]),
        str(pin["pin_number"]),
    )
    calibration_photo_ids = sorted(
        {
            int(position["photo_id"])
            for position in photo_positions
            if position.get("photo_id") is not None
        }
    )
    photo_calibrations = [
        calibration
        for photo_id in calibration_photo_ids
        for calibration in component_photo_pin_calibration_rows(
            db_path,
            refdes=str(pin["refdes"]),
            photo_id=photo_id,
        )
    ]
    return {
        "pin": pin,
        "net": net,
        "connections": connections,
        "photo_positions": photo_positions,
        "photo_pin_calibrations": photo_calibrations,
        "understanding": understanding_rows_for_target(
            db_path,
            "pin",
            pin["component_pin_id"],
            include_drafts=include_drafts,
            include_evidence=True,
        ),
    }


def query_param(params: dict[str, list[str]], *names: str) -> str:
    for name in names:
        values = params.get(name)
        if values:
            value = str(values[-1]).strip()
            if value:
                return value
    return ""


def subsystem_by_identifier(db_path: Path, identifier: str) -> dict[str, object] | None:
    row = query_one(
        db_path,
        """
        SELECT *
        FROM understanding_subsystems
        WHERE
          UPPER(subsystem_key) = UPPER(?)
          OR UPPER(name) = UPPER(?)
          OR CAST(subsystem_id AS TEXT) = ?
        """,
        [identifier, identifier, identifier],
    )
    return row or None


def understanding_filter_for_target(
    db_path: Path,
    target_kind: str,
    identifier: str = "",
) -> tuple[dict[str, object] | None, str | None, object | None]:
    target_kind = target_kind.strip().lower()
    if target_kind == "board":
        board = board_instance(db_path)
        if board is None:
            return None, None, None
        if identifier and identifier.upper() not in {
            "BOARD",
            "TWGS",
            str(board["board_id"]).upper(),
        }:
            return None, None, None
        return board, "board_id", board["board_id"]
    if target_kind == "subsystem":
        subsystem = subsystem_by_identifier(db_path, identifier)
        if subsystem is None:
            return None, None, None
        return subsystem, "subsystem_id", subsystem["subsystem_id"]
    if target_kind == "component":
        component = component_by_refdes(db_path, identifier)
        if component is None:
            return None, None, None
        return component, "component_id", component["component_id"]
    if target_kind == "net":
        net = find_net(db_path, identifier, include_drafts=False, include_evidence=False)
        if net is None:
            return None, None, None
        return net, "net_id", net["net_id"]
    if target_kind == "pin":
        parsed = parse_pin_identifier(identifier)
        if parsed is None:
            return None, None, None
        detail = pin_detail_payload(db_path, parsed[0], parsed[1])
        if detail is None:
            return None, None, None
        pin = detail["pin"]
        return pin, "component_pin_id", pin["component_pin_id"]
    return None, None, None


def understanding_payload(
    db_path: Path, params: dict[str, list[str]]
) -> tuple[dict[str, object], int]:
    include_drafts = include_understanding_drafts(params)
    target_kind = query_param(params, "target_kind", "kind")
    identifier = query_param(params, "identifier", "id", "target")
    if identifier and ":" in identifier and not target_kind:
        target_kind, identifier = identifier.split(":", 1)
    if not target_kind:
        for candidate_kind, param_name in (
            ("component", "component"),
            ("net", "net"),
            ("pin", "pin"),
            ("subsystem", "subsystem"),
            ("board", "board"),
        ):
            value = query_param(params, param_name)
            if value:
                target_kind = candidate_kind
                identifier = value
                break

    target: dict[str, object] | None = None
    target_column: str | None = None
    target_value: object | None = None
    if target_kind:
        target, target_column, target_value = understanding_filter_for_target(
            db_path,
            target_kind,
            identifier,
        )
        if target is None or target_column is None:
            return {
                "schema": "twgs-understanding-v1",
                "error": "understanding target not found",
                "query": {
                    "target_kind": target_kind,
                    "identifier": identifier,
                    "include_drafts": include_drafts,
                },
                "understanding": [],
            }, HTTPStatus.NOT_FOUND

    rows = understanding_rows(
        db_path,
        include_drafts=include_drafts,
        target_kind=target_kind or None,
        target_column=target_column,
        target_value=target_value,
        include_evidence=True,
    )
    return {
        "schema": "twgs-understanding-v1",
        "query": {
            "target_kind": target_kind,
            "identifier": identifier,
            "include_drafts": include_drafts,
        },
        "target": target,
        "understanding": rows,
    }, HTTPStatus.OK


def workbench_hash_link(**params: object) -> str:
    clean = {
        key: str(value) for key, value in params.items() if value is not None and str(value) != ""
    }
    return f"/#{urlencode(clean)}"


def _schematic_box_from_values(values: object) -> tuple[float, float, float, float] | None:
    if not isinstance(values, (list, tuple)) or len(values) != 4:
        return None
    try:
        x1, y1, x2, y2 = (float(value) for value in values)
    except (TypeError, ValueError):
        return None
    return min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)


def _schematic_box_from_position(
    row: dict[str, object],
) -> tuple[float, float, float, float] | None:
    values = [row.get(key) for key in ("bbox_x1", "bbox_y1", "bbox_x2", "bbox_y2")]
    try:
        if all(value is not None for value in values):
            x1, y1, x2, y2 = (float(value) for value in values)
            return min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)
        x = float(row["x"])
        y = float(row["y"])
    except (KeyError, TypeError, ValueError):
        return None
    return x - 12.0, y - 12.0, x + 12.0, y + 12.0


def _schematic_box_center(
    box: tuple[float, float, float, float] | None,
) -> tuple[float, float] | None:
    if box is None:
        return None
    return (box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0


def _schematic_boxes_overlap(
    first: tuple[float, float, float, float] | None,
    second: tuple[float, float, float, float] | None,
    padding: float = 0.0,
) -> bool:
    if first is None or second is None:
        return False
    return not (
        first[2] + padding < second[0]
        or second[2] + padding < first[0]
        or first[3] + padding < second[1]
        or second[3] + padding < first[1]
    )


def _schematic_position_label(row: dict[str, object]) -> str:
    explicit = str(row.get("symbol_label") or "").strip()
    if explicit:
        return explicit
    match = re.search(r"\bfor\s+([A-Z0-9_/-]+)\.", str(row.get("notes") or ""), re.IGNORECASE)
    if match:
        return match.group(1)
    occurrence = row.get("occurrence_index")
    if occurrence not in (None, "", 1, "1"):
        return f"{row.get('refdes')} #{occurrence}"
    return str(row.get("refdes") or "")


def _component_schematic_symbol_shapes(db_path: Path, refdes: str) -> list[dict[str, object]]:
    try:
        payload = schematic_net_dry_run_payload(db_path)
    except (
        Exception
    ) as exc:  # pragma: no cover - keep visual-targets responsive if extraction breaks
        log_event(
            "component schematic symbol shape lookup failed",
            refdes=refdes,
            error=safe_log_value(exc),
        )
        return []
    rows = payload.get("component_symbol_shapes")
    if not isinstance(rows, list):
        return []
    wanted = refdes.strip().upper()
    return [
        row
        for row in rows
        if isinstance(row, dict) and str(row.get("refdes") or "").strip().upper() == wanted
    ]


def _schematic_symbol_shape_for_position(
    position: dict[str, object],
    shapes: list[dict[str, object]],
) -> dict[str, object] | None:
    if not shapes:
        return None
    position_box = _schematic_box_from_position(position)
    position_center = _schematic_box_center(position_box)
    desired_label = _schematic_position_label(position).upper()
    desired_unit = str(position.get("unit") or "").upper()
    desired_occurrence = str(position.get("occurrence_index") or "")
    best: tuple[float, dict[str, object]] | None = None
    for shape in shapes:
        shape_box = _schematic_box_from_values(shape.get("body_bbox"))
        shape_center = _schematic_box_center(shape_box)
        if shape_box is None or shape_center is None:
            continue
        score = (
            math.hypot(shape_center[0] - position_center[0], shape_center[1] - position_center[1])
            if position_center is not None
            else 0.0
        )
        if desired_label and str(shape.get("symbol_label") or "").upper() == desired_label:
            score -= 2000.0
        if desired_unit and str(shape.get("unit") or "").upper() == desired_unit:
            score -= 1000.0
        if _schematic_boxes_overlap(position_box, shape_box, 8.0):
            score -= 500.0
        if desired_occurrence and str(shape.get("occurrence_index") or "") == desired_occurrence:
            score -= 100.0
        if best is None or score < best[0]:
            best = (score, shape)
    return best[1] if best else (shapes[0] if len(shapes) == 1 else None)


def _schematic_position_with_symbol_shape(
    position: dict[str, object],
    shapes: list[dict[str, object]],
) -> dict[str, object]:
    shape = _schematic_symbol_shape_for_position(position, shapes)
    shape_box = _schematic_box_from_values(shape.get("body_bbox")) if shape else None
    shape_center = _schematic_box_center(shape_box)
    if shape is None or shape_box is None or shape_center is None:
        return position
    return {
        **position,
        "x": round(shape_center[0], 3),
        "y": round(shape_center[1], 3),
        "bbox_x1": round(shape_box[0], 3),
        "bbox_y1": round(shape_box[1], 3),
        "bbox_x2": round(shape_box[2], 3),
        "bbox_y2": round(shape_box[3], 3),
        "symbol_label": shape.get("symbol_label") or _schematic_position_label(position),
        "symbol_shape_source_kind": shape.get("source_kind") or "",
        "symbol_shape_geometry_source": shape.get("geometry_source") or "",
        "symbol_shape_segments": shape.get("segments")
        if isinstance(shape.get("segments"), list)
        else [],
        "symbol_shape_body_boxes": shape.get("body_boxes")
        if isinstance(shape.get("body_boxes"), list)
        else [],
        "symbol_shape_refined": True,
    }


def _missing_symbol_places(
    positions: list[dict[str, object]], shapes: list[dict[str, object]]
) -> list[dict[str, object]]:
    """The gates that only the drawing lists. The web page numbers them in the same way."""
    labels = {str(position.get("symbol_label") or "") for position in positions}
    number = max(
        (int(position.get("occurrence_index") or 0) for position in positions),
        default=0,
    )
    places = []
    for shape in sorted(shapes, key=lambda row: str(row.get("symbol_label") or "")):
        label = str(shape.get("symbol_label") or "")
        if not label or label in labels:
            continue
        number += 1
        place = {
            "refdes": shape.get("refdes"),
            "symbol_label": label,
            "occurrence_index": number,
            "x": shape.get("x"),
            "y": shape.get("y"),
        }
        places.append(_schematic_position_with_symbol_shape(place, shapes))
    return places


def component_visual_target(db_path: Path, refdes: str) -> dict[str, object] | None:
    component = component_by_refdes(db_path, refdes)
    if component is None:
        return None
    resolved_refdes = str(component["refdes"])
    positions = component_position_payload(db_path, resolved_refdes)
    schematic_symbol_shapes = _component_schematic_symbol_shapes(
        db_path, resolved_refdes
    )
    places = [
        _schematic_position_with_symbol_shape(row, schematic_symbol_shapes)
        for row in positions["schematic"]
    ]
    places += _missing_symbol_places(places, schematic_symbol_shapes)
    schematic_link = workbench_hash_link(tab="schematic", schematic=resolved_refdes)
    schematic_positions = [
        {
            **place,
            "deep_link": workbench_hash_link(
                tab="schematic",
                schematic=resolved_refdes,
                occurrence=place.get("occurrence_index"),
            )
            if len(places) > 1
            else schematic_link,
        }
        for place in places
    ]
    photo_positions = []
    for row in positions["photos"]:
        photo_positions.append(
            {
                **row,
                "deep_link": workbench_hash_link(
                    tab="photos",
                    photo=row.get("photo_id"),
                    component=resolved_refdes,
                ),
            }
        )
    pin1_positions = []
    for row in positions["pin1"]:
        pin1_positions.append(
            {
                **row,
                "deep_link": workbench_hash_link(
                    tab="photos",
                    photo=row.get("photo_id"),
                    component=resolved_refdes,
                ),
            }
        )
    primary_link = (
        schematic_link
        if schematic_positions
        else workbench_hash_link(tab="tables", table="components", component=resolved_refdes)
    )
    return {
        "kind": "component",
        "id": f"component:{resolved_refdes}",
        "refdes": resolved_refdes,
        "label": resolved_refdes,
        "component": component,
        "positions": {
            "schematic": schematic_positions,
            "photos": photo_positions,
            "pin1": pin1_positions,
        },
        "deep_links": {
            "primary": primary_link,
            "component": workbench_hash_link(
                tab="tables", table="components", component=resolved_refdes
            ),
            "schematic": schematic_link if schematic_positions else None,
            "photo": photo_positions[0]["deep_link"] if photo_positions else None,
        },
    }


def parse_pin_identifier(identifier: str) -> tuple[str, str] | None:
    refdes, separator, pin_number = identifier.partition(".")
    if not separator or not refdes.strip() or not pin_number.strip():
        return None
    return refdes.strip(), pin_number.strip()


def pin_visual_target(db_path: Path, identifier: str) -> dict[str, object] | None:
    parsed = parse_pin_identifier(identifier)
    if parsed is None:
        return None
    refdes, pin_number = parsed
    detail = pin_detail_payload(db_path, refdes, pin_number)
    if detail is None:
        return None
    pin = detail["pin"]
    resolved_refdes = str(pin["refdes"])
    resolved_pin = str(pin["pin_number"])
    net = detail.get("net")
    visual_component = component_visual_target(db_path, resolved_refdes)
    schematic_net_link = None
    if isinstance(net, dict) and net.get("net_id") is not None:
        schematic_net_link = workbench_hash_link(tab="schematic", net=net.get("net_id"))
    return {
        "kind": "pin",
        "id": f"pin:{resolved_refdes}.{resolved_pin}",
        "refdes": resolved_refdes,
        "pin_number": resolved_pin,
        "label": f"{resolved_refdes}.{resolved_pin}",
        "pin": pin,
        "net": net,
        "connections": detail["connections"],
        "visual_component": visual_component,
        "deep_links": {
            "pin": workbench_hash_link(tab="tables", table="components", component=resolved_refdes),
            "component": workbench_hash_link(
                tab="tables", table="components", component=resolved_refdes
            ),
            "schematic_component": (
                visual_component.get("deep_links", {}).get("schematic")
                if isinstance(visual_component, dict)
                else None
            ),
            "schematic_net": schematic_net_link,
            "photo": (
                visual_component.get("deep_links", {}).get("photo")
                if isinstance(visual_component, dict)
                else None
            ),
        },
    }


def rail_visual_target(rail: dict[str, object]) -> dict[str, object]:
    name = str(rail["rail"])
    link = workbench_hash_link(tab="tables", table="nets", net=f"rail:{name}")
    keys = ("rail", "aliases", "net_class", "participant_count", "pins")
    return {
        "kind": "net",
        "id": f"net:rail:{name}",
        "name": name,
        "label": name,
        "net": {
            "display_name": name,
            "power_rail": name,
            **{key: rail[key] for key in keys},
        },
        "component_targets": [],
        "deep_links": {"primary": link, "net": link},
    }


def net_visual_target(db_path: Path, identifier: str) -> dict[str, object] | None:
    net = find_net(db_path, identifier)
    if net is None:
        rail = find_power_rail(db_path, identifier)
        return rail_visual_target(rail) if rail else None
    net_id = net.get("net_id")
    participant_rows = net.get("participant_rows")
    participants = participant_rows if isinstance(participant_rows, list) else []
    seen_refdes: set[str] = set()
    component_targets = []
    for participant in participants:
        if not isinstance(participant, dict):
            continue
        refdes = str(participant.get("refdes") or "")
        if not refdes or refdes in seen_refdes:
            continue
        seen_refdes.add(refdes)
        target = component_visual_target(db_path, refdes)
        if target is not None:
            component_targets.append(
                {**target, "net_pin": str(participant.get("pin_number") or "")}
            )
    return {
        "kind": "net",
        "id": f"net:{net_id}",
        "net_id": net_id,
        "name": net.get("display_name"),
        "label": net.get("display_name") or str(net_id),
        "net": net,
        "component_targets": component_targets,
        "deep_links": {
            "net": workbench_hash_link(tab="tables", table="nets", net=net_id),
            "schematic_net": workbench_hash_link(tab="schematic", net=net_id),
            "graph": workbench_hash_link(tab="graph", net=net_id),
        },
    }


def visual_targets_payload(db_path: Path, params: dict[str, list[str]]) -> dict[str, object]:
    targets: list[dict[str, object]] = []
    missing: list[dict[str, object]] = []

    for refdes in params.get("component", []) + params.get("refdes", []):
        target = component_visual_target(db_path, refdes)
        if target is None:
            missing.append({"kind": "component", "identifier": refdes})
        else:
            targets.append(target)

    for pin_identifier in params.get("pin", []):
        target = pin_visual_target(db_path, pin_identifier)
        if target is None:
            missing.append(
                {
                    "kind": "pin",
                    "identifier": pin_identifier,
                    "expected_format": "REFDES.PIN_NUMBER",
                }
            )
        else:
            targets.append(target)

    for net_identifier in params.get("net", []):
        target = net_visual_target(db_path, net_identifier)
        if target is None:
            missing.append({"kind": "net", "identifier": net_identifier})
        else:
            targets.append(target)

    return {
        "schema": "twgs-workbench-visual-targets-v1",
        "usage": {
            "component": "/api/v1/visual-targets?component=U29",
            "pin": "/api/v1/visual-targets?pin=U29.18",
            "net": "/api/v1/visual-targets?net=TWGS_PH2",
            "multi": "/api/v1/visual-targets?component=U29&pin=U31.3&net=CPU_PH2",
        },
        "board_photos": query_rows(db_path, "SELECT * FROM v_board_photos ORDER BY photo_id"),
        "query": {
            "components": params.get("component", []) + params.get("refdes", []),
            "pins": params.get("pin", []),
            "nets": params.get("net", []),
        },
        "targets": targets,
        "missing": missing,
    }


def api_v1_openapi_spec() -> dict[str, object]:
    json_response_ref = {
        "application/json": {
            "schema": {
                "type": "object",
                "additionalProperties": True,
            }
        }
    }
    error_response = {
        "description": "Error payload. 404 is used for unknown components, pins, nets, or routes.",
        "content": {
            "application/json": {
                "schema": {"$ref": "#/components/schemas/Error"},
            }
        },
    }
    return {
        "openapi": "3.1.0",
        "info": {
            "title": "TWGS Workbench REST API",
            "version": __version__,
            "summary": "Machine-readable TransWarp GS component, pin, net, source, and netlist API.",
            "description": (
                "This API exposes the active SQLite-first TransWarp GS workbench model. "
                "It is intended for agents and project tools that need to understand the card, "
                "build simulations, generate KiCad data, audit extracted schematic connectivity, "
                "or fetch component reference material. Connections are read from the active "
                "workbench database populated by the mechanical schematic import; extraction "
                "truth must still be checked against the dry-run artifacts when changing the importer."
            ),
        },
        "servers": [
            {
                "url": "/",
                "description": "Current workbench server. During local work this is usually http://127.0.0.1:8080/.",
            }
        ],
        "tags": [
            {"name": "Discovery", "description": "Self-description and help endpoints."},
            {"name": "Board Model", "description": "Whole-board exports for tools and agents."},
            {
                "name": "Components",
                "description": "Component specs, downloads, pins, and positions.",
            },
            {
                "name": "Swapability",
                "description": "Component replacement and ease-of-swap ranking.",
            },
            {"name": "Nets", "description": "Electrical net lookup and participant lists."},
            {
                "name": "Buses",
                "description": "Named multi-net bus groups such as the local address bus.",
            },
            {
                "name": "Understanding",
                "description": "Reviewed interpretation rows for board, subsystem, component, net, and pin targets.",
            },
            {
                "name": "Visual Targets",
                "description": "Deterministic photo/schematic targets and workbench deep links.",
            },
            {
                "name": "Downloads",
                "description": "Datasheets, ROMs, GAL sources/binaries, photos, and other artifacts.",
            },
        ],
        "x-agent-guidance": [
            "Start with GET /api/v1/help or GET /api/v1/openapi before writing tools against the workbench.",
            "Use GET /api/v1/understanding or target-specific understanding endpoints for board/component/net interpretation; confirmed understanding is returned by default and AI drafts require include_drafts=1.",
            "Use GET /api/v1/netlist for simulation/KiCad/netlist generation; it contains components, pins, nets, and no-connect pins.",
            "Use GET /api/v1/buses when resolving natural-language bus phrases such as internal address bus; bus members return the underlying net identifiers.",
            "Use GET /api/v1/swapability when deciding which components can be swapped easily or which replacements are known/candidate.",
            "Use GET /api/v1/components/{refdes}/pins/{pin_number} when debugging one schematic pin; it returns the pin, its net, and same-net connections.",
            "Use GET /api/v1/components/{refdes}/footprint for component-side and, where applicable, solder-side SVG footprint views aligned to the reviewed photo Pin 1 orientation.",
            "Use GET /api/v1/components/{refdes}/pins/{pin_number}/photo-positions to locate a specific component pin on reviewed board photos.",
            "Use GET /api/v1/photo-pin-calibrations to audit high-precision photo pin highlights, especially PLCC packages and solder-side sockets.",
            "Use GET /api/v1/visual-targets when an agent needs deterministic photo/schematic highlight locations or workbench deep links.",
            "For physical measurement proposals, prefer the direct requested component or pin. If it is available on Main board - component side, cache installed, use that photo; otherwise use Main board - solder side. Do not show or use cache-board photos or the cache-removed main-board photo for measurement locations unless the user has explicitly changed the board state.",
            "Do not ask the user to repeat measurements already recorded and interpreted in the current conversation. Treat prior measurements as baseline facts unless there is a concrete reason to expect a different result, such as changed hardware state, different operating condition, source-vs-load comparison, contradiction, or suspicion that the earlier measurement was taken at the wrong point; state that reason explicitly before asking.",
            "Before the first requested measurement in a diagnostic conversation, ask whether the user has a DMM/MDD, whether they have an oscilloscope, and how many usable scope channels are available; plan subsequent scope steps around that channel count.",
            "When planning physical diagnostics, briefly announce the measurement plan and mention if several checks may be needed, but ask the user for exactly one measurement at a time; wait for the result, interpret it, and then choose the next step.",
            "Use GET /api/v1/downloads and component details for the configured reference URLs.",
            "Do not infer connection truth from old review artifacts or UI-only overlays. Compare importer changes against .tmp/schematic-net-dry-run/net_candidates.json.",
        ],
        "paths": {
            "/api/v1": {
                "get": {
                    "tags": ["Discovery"],
                    "operationId": "getApiRoot",
                    "summary": "List REST API entry points.",
                    "description": "Small discovery payload with the API version, help URL, OpenAPI URL, and endpoint templates.",
                    "responses": {
                        "200": {
                            "description": "API discovery payload.",
                            "content": json_response_ref,
                        }
                    },
                }
            },
            "/api/v1/help": {
                "get": {
                    "tags": ["Discovery"],
                    "operationId": "getApiHelp",
                    "summary": "Return the complete OpenAPI documentation.",
                    "description": (
                        "Alias for /api/v1/openapi. This endpoint exists so agents can discover the full "
                        "REST contract without guessing filenames or reading app source."
                    ),
                    "responses": {
                        "200": {
                            "description": "OpenAPI 3.1 JSON document.",
                            "content": json_response_ref,
                        }
                    },
                }
            },
            "/api/v1/openapi": {
                "get": {
                    "tags": ["Discovery"],
                    "operationId": "getOpenApiDocument",
                    "summary": "Return the complete OpenAPI documentation.",
                    "description": "OpenAPI 3.1 JSON document describing every /api/v1 endpoint and reusable schema.",
                    "responses": {
                        "200": {
                            "description": "OpenAPI 3.1 JSON document.",
                            "content": json_response_ref,
                        }
                    },
                }
            },
            "/api/v1/board": {
                "get": {
                    "tags": ["Board Model"],
                    "operationId": "getBoardModel",
                    "summary": "Return the complete board model.",
                    "description": (
                        "Whole-board export for broad agents and tools. Includes status, component summaries "
                        "with specs/downloads, all pins, all nets with participants, and source artifacts. "
                        "This is intentionally larger than /api/v1/netlist."
                    ),
                    "responses": {
                        "200": {
                            "description": "Complete board model.",
                            "content": json_response_ref,
                        }
                    },
                }
            },
            "/api/v1/board/understanding": {
                "get": {
                    "tags": ["Understanding", "Board Model"],
                    "operationId": "getBoardUnderstanding",
                    "summary": "Return board-level understanding rows.",
                    "description": "Returns current interpretation rows for the single TransWarp GS board target.",
                    "parameters": [{"$ref": "#/components/parameters/include_drafts"}],
                    "responses": {
                        "200": {
                            "description": "Board understanding payload.",
                            "content": json_response_ref,
                        }
                    },
                }
            },
            "/api/v1/understanding": {
                "get": {
                    "tags": ["Understanding"],
                    "operationId": "listUnderstanding",
                    "summary": "Return reviewed understanding rows.",
                    "description": (
                        "General interpretation endpoint. Without filters it returns current confirmed understanding rows. "
                        "Filter by target_kind plus identifier, or use target strings such as component:U29, net:CPU_PH2, "
                        "pin:U29.18, subsystem:cpu_phase_control, or board:twgs. AI draft rows are hidden unless include_drafts=1."
                    ),
                    "parameters": [
                        {"$ref": "#/components/parameters/understanding_target_kind"},
                        {"$ref": "#/components/parameters/understanding_identifier"},
                        {"$ref": "#/components/parameters/include_drafts"},
                    ],
                    "responses": {
                        "200": {
                            "description": "Understanding payload.",
                            "content": json_response_ref,
                        },
                        "404": error_response,
                    },
                }
            },
            "/api/v1/netlist": {
                "get": {
                    "tags": ["Board Model", "Nets"],
                    "operationId": "getNetlist",
                    "summary": "Return the compact connection-level netlist.",
                    "description": (
                        "Preferred machine endpoint for simulation, KiCad generation, and connectivity audits. "
                        "It returns a schema marker, status, component list, pin list, net list, and explicit no-connect pins. "
                        "The test suite compares this payload against .tmp/schematic-net-dry-run/net_candidates.json."
                    ),
                    "responses": {
                        "200": {
                            "description": "Compact netlist payload.",
                            "content": json_response_ref,
                        }
                    },
                }
            },
            "/api/v1/buses": {
                "get": {
                    "tags": ["Buses", "Board Model"],
                    "operationId": "listBuses",
                    "summary": "List named board buses.",
                    "description": (
                        "Returns active bus groups with aliases and member nets. Agents should use this "
                        "to resolve natural-language phrases such as internal address bus before calling visual-target endpoints."
                    ),
                    "responses": {
                        "200": {"description": "Bus list payload.", "content": json_response_ref}
                    },
                }
            },
            "/api/v1/buses/{bus_name_or_alias}": {
                "get": {
                    "tags": ["Buses", "Board Model"],
                    "operationId": "getBus",
                    "summary": "Return one named bus by canonical name or alias.",
                    "description": "Looks up bus names and aliases such as A, address bus, internal address bus, or A0-A15 local address bus.",
                    "parameters": [
                        {
                            "name": "bus_name_or_alias",
                            "in": "path",
                            "required": True,
                            "schema": {"type": "string"},
                            "description": "Bus canonical name or alias.",
                        }
                    ],
                    "responses": {
                        "200": {"description": "Bus payload.", "content": json_response_ref},
                        "404": error_response,
                    },
                }
            },
            "/api/v1/components": {
                "get": {
                    "tags": ["Components"],
                    "operationId": "listComponents",
                    "summary": "List all active workbench components.",
                    "description": (
                        "Returns sorted component rows from v_web_components. Each row is enriched with "
                        "a normalized specs object and component-specific downloads such as ROM images or GAL files."
                    ),
                    "responses": {
                        "200": {"description": "Component list.", "content": json_response_ref}
                    },
                }
            },
            "/api/v1/components/{refdes}": {
                "get": {
                    "tags": ["Components", "Understanding"],
                    "operationId": "getComponent",
                    "summary": "Return one component with specs, downloads, pins, nets, positions, and understanding.",
                    "description": (
                        "Use this to inspect a component before generating CAD/simulation data. The payload includes "
                        "the raw component row, normalized specs, supplier parts, reference links, pins, "
                        "nets touched by those pins, schematic/photo/pin-1 positions, footprint views, and current understanding rows."
                    ),
                    "parameters": [
                        {"$ref": "#/components/parameters/refdes"},
                        {"$ref": "#/components/parameters/include_drafts"},
                    ],
                    "responses": {
                        "200": {
                            "description": "Component detail payload.",
                            "content": json_response_ref,
                        },
                        "404": error_response,
                    },
                }
            },
            "/api/v1/components/{refdes}/footprint": {
                "get": {
                    "tags": ["Components"],
                    "operationId": "getComponentFootprint",
                    "summary": "Return oriented SVG footprint views for one component.",
                    "description": (
                        "Returns a footprint payload for one component. The server prefers the installed KiCad "
                        "footprint library and falls back to generated geometry when no mapped KiCad footprint "
                        "is available. Component-side SVGs are rotated to the workbench/photo Pin 1 anchor. "
                        "Through-hole and socketed components also include a mirrored solder-side SVG view; "
                        "for U15 this uses the through-hole PLCC socket footprint, not a mirrored W65C816 package drawing."
                    ),
                    "parameters": [
                        {"$ref": "#/components/parameters/refdes"},
                    ],
                    "responses": {
                        "200": {
                            "description": "Component footprint payload.",
                            "content": json_response_ref,
                        },
                        "404": error_response,
                    },
                }
            },
            "/api/v1/components/{refdes}/understanding": {
                "get": {
                    "tags": ["Components", "Understanding"],
                    "operationId": "getComponentUnderstanding",
                    "summary": "Return understanding rows for one component.",
                    "description": "Returns component-level interpretation rows and evidence for one component instance.",
                    "parameters": [
                        {"$ref": "#/components/parameters/refdes"},
                        {"$ref": "#/components/parameters/include_drafts"},
                    ],
                    "responses": {
                        "200": {
                            "description": "Component understanding payload.",
                            "content": json_response_ref,
                        },
                        "404": error_response,
                    },
                }
            },
            "/api/v1/components/{refdes}/pins": {
                "get": {
                    "tags": ["Components", "Nets"],
                    "operationId": "listComponentPins",
                    "summary": "List all pins for one component.",
                    "description": "Returns component pins with connectivity state, net id, display name, technical name, and sorting metadata.",
                    "parameters": [
                        {"$ref": "#/components/parameters/refdes"},
                        {"$ref": "#/components/parameters/include_schematic_pin_name"},
                    ],
                    "responses": {
                        "200": {
                            "description": "Pin list for one component.",
                            "content": json_response_ref,
                        },
                        "404": error_response,
                    },
                }
            },
            "/api/v1/components/{refdes}/pins/{pin_number}": {
                "get": {
                    "tags": ["Components", "Nets", "Understanding"],
                    "operationId": "getComponentPin",
                    "summary": "Return one pin, its net, same-net connections, photo positions, and pin understanding.",
                    "description": (
                        "Best endpoint for targeted reasoning about one schematic pin. For connected pins, "
                        "the response contains the pin row, full net row, and every other participant on the net. "
                        "For no-connect pins, net is null and connections is empty. The response also includes "
                        "derived photo positions for that exact package pin where reviewed photo geometry is available."
                    ),
                    "parameters": [
                        {"$ref": "#/components/parameters/refdes"},
                        {"$ref": "#/components/parameters/pin_number"},
                        {"$ref": "#/components/parameters/include_schematic_pin_name"},
                        {"$ref": "#/components/parameters/include_drafts"},
                    ],
                    "responses": {
                        "200": {"description": "Pin detail payload.", "content": json_response_ref},
                        "404": error_response,
                    },
                }
            },
            "/api/v1/components/{refdes}/pins/{pin_number}/photo-positions": {
                "get": {
                    "tags": ["Components", "Visual Targets"],
                    "operationId": "getComponentPinPhotoPositions",
                    "summary": "Return derived photo coordinates for one component pin.",
                    "description": (
                        "Returns normalized and pixel photo coordinates for one package pin on every reviewed photo "
                        "where the component has Pin 1 plus reference-pin geometry. Coordinates are derived from "
                        "human reference clicks, Pin 1 photo positions, and oriented footprint pad coordinates."
                    ),
                    "parameters": [
                        {"$ref": "#/components/parameters/refdes"},
                        {"$ref": "#/components/parameters/pin_number"},
                    ],
                    "responses": {
                        "200": {
                            "description": "Pin photo-position payload.",
                            "content": json_response_ref,
                        },
                        "404": error_response,
                    },
                }
            },
            "/api/v1/photo-pin-calibrations": {
                "get": {
                    "tags": ["Visual Targets"],
                    "operationId": "listPhotoPinCalibrations",
                    "summary": "List reviewed photo-pin calibration anchors.",
                    "description": (
                        "Returns body boxes, Pin 1 anchors, opposite-center reference pins, and package geometry "
                        "used to project precise per-pin photo highlights. Useful when auditing PLCC and socket "
                        "pin positioning instead of relying on a coarse component center marker."
                    ),
                    "parameters": [
                        {"$ref": "#/components/parameters/visual_component"},
                        {
                            "name": "photo_id",
                            "in": "query",
                            "required": False,
                            "description": "Optional board photo id filter.",
                            "schema": {"type": "integer"},
                        },
                        {
                            "name": "footprint_view",
                            "in": "query",
                            "required": False,
                            "description": "Optional footprint view filter, component_side or solder_side.",
                            "schema": {"type": "string", "enum": ["component_side", "solder_side"]},
                        },
                    ],
                    "responses": {
                        "200": {
                            "description": "Photo-pin calibration payload.",
                            "content": json_response_ref,
                        },
                    },
                }
            },
            "/api/v1/components/{refdes}/pins/{pin_number}/understanding": {
                "get": {
                    "tags": ["Components", "Understanding"],
                    "operationId": "getPinUnderstanding",
                    "summary": "Return understanding rows for one component pin.",
                    "description": "Returns pin/gate-level interpretation rows and evidence for important component pins.",
                    "parameters": [
                        {"$ref": "#/components/parameters/refdes"},
                        {"$ref": "#/components/parameters/pin_number"},
                        {"$ref": "#/components/parameters/include_drafts"},
                    ],
                    "responses": {
                        "200": {
                            "description": "Pin understanding payload.",
                            "content": json_response_ref,
                        },
                        "404": error_response,
                    },
                }
            },
            "/api/v1/swapability": {
                "get": {
                    "tags": ["Swapability", "Components"],
                    "operationId": "listSwapability",
                    "summary": "Rank components by replacement/swap difficulty.",
                    "description": (
                        "Returns active components enriched with socket status, replacement candidates, "
                        "cautions, and a conservative swapability rank. Use easy_only=1 to list parts "
                        "that are confirmed easy to remove without desoldering."
                    ),
                    "parameters": [
                        {"$ref": "#/components/parameters/swapability_refdes"},
                        {"$ref": "#/components/parameters/swapability_easy_only"},
                    ],
                    "responses": {
                        "200": {
                            "description": "Swapability ranking payload.",
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/SwapabilityPayload"},
                                }
                            },
                        },
                    },
                }
            },
            "/api/v1/nets": {
                "get": {
                    "tags": ["Nets", "Understanding"],
                    "operationId": "listNets",
                    "summary": "List all nets with participants.",
                    "description": "Returns sorted net rows from v_web_nets enriched with display labels, participant rows, and compact confirmed understanding rows.",
                    "parameters": [{"$ref": "#/components/parameters/include_drafts"}],
                    "responses": {
                        "200": {"description": "Net list.", "content": json_response_ref}
                    },
                }
            },
            "/api/v1/nets/{net_id_or_name}": {
                "get": {
                    "tags": ["Nets", "Understanding"],
                    "operationId": "getNet",
                    "summary": "Return one net by id, display name, explicit name, generated name, or technical name.",
                    "description": (
                        "Useful for named signals such as DS1, ROM_D7, or generated internal net names. "
                        "+5V/GND names and their VCC/VDD/VSS aliases return the aggregate power_rail "
                        "payload because the schematic importer preserves separate local rail-tied net fragments."
                    ),
                    "parameters": [
                        {"$ref": "#/components/parameters/net_id_or_name"},
                        {"$ref": "#/components/parameters/include_drafts"},
                    ],
                    "responses": {
                        "200": {"description": "Net detail payload.", "content": json_response_ref},
                        "404": error_response,
                    },
                }
            },
            "/api/v1/power-rails": {
                "get": {
                    "tags": ["Nets"],
                    "operationId": "listPowerRails",
                    "summary": "List the +5V and GND rail aggregates and all connected pins.",
                    "description": (
                        "Aggregates the local schematic net fragments whose promoted rail_ties metadata "
                        "identifies +5V or GND. Each rail includes every connected pin plus its local net context."
                    ),
                    "responses": {
                        "200": {"description": "Power rail list.", "content": json_response_ref}
                    },
                }
            },
            "/api/v1/power-rails/{rail_name_or_alias}": {
                "get": {
                    "tags": ["Nets"],
                    "operationId": "getPowerRail",
                    "summary": "Return every pin connected to +5V or GND.",
                    "description": (
                        "Accepts +5V, GND, 5V, VCC, VDD, VSS, SLOT_+5V, or SLOT_GND. "
                        "The response includes participant_rows, a compact pins list, and member_nets."
                    ),
                    "parameters": [{"$ref": "#/components/parameters/rail_name_or_alias"}],
                    "responses": {
                        "200": {"description": "Power rail detail.", "content": json_response_ref},
                        "404": error_response,
                    },
                }
            },
            "/api/v1/nets/{net_id_or_name}/understanding": {
                "get": {
                    "tags": ["Nets", "Understanding"],
                    "operationId": "getNetUnderstanding",
                    "summary": "Return understanding rows for one net.",
                    "description": "Returns net-level interpretation rows and evidence for one electrical net.",
                    "parameters": [
                        {"$ref": "#/components/parameters/net_id_or_name"},
                        {"$ref": "#/components/parameters/include_drafts"},
                    ],
                    "responses": {
                        "200": {
                            "description": "Net understanding payload.",
                            "content": json_response_ref,
                        },
                        "404": error_response,
                    },
                }
            },
            "/api/v1/visual-targets": {
                "get": {
                    "tags": ["Visual Targets"],
                    "operationId": "getVisualTargets",
                    "summary": "Return deterministic workbench visual targets for components, pins, and nets.",
                    "description": (
                        "Read-only endpoint for agents and future MCP tools. Query with repeated component, "
                        "pin, or net parameters. Component targets include schematic/photo/Pin 1 positions. "
                        "Pin targets include the pin detail, same-net context, and the component's visual target. "
                        "Net targets include the net row and unique component visual targets for its participants. "
                        "The endpoint only translates existing SSOT positions into links and target payloads; it "
                        "does not infer or store new coordinates."
                    ),
                    "parameters": [
                        {"$ref": "#/components/parameters/visual_component"},
                        {"$ref": "#/components/parameters/visual_pin"},
                        {"$ref": "#/components/parameters/visual_net"},
                    ],
                    "responses": {
                        "200": {
                            "description": "Visual target payload.",
                            "content": json_response_ref,
                        },
                        "404": error_response,
                    },
                }
            },
            "/api/v1/downloads": {
                "get": {
                    "tags": ["Downloads"],
                    "operationId": "listDownloads",
                    "summary": "List source artifacts and component-specific downloadable files.",
                    "description": (
                        "Returns source_artifacts, manuals and component-specific "
                        "ROM/GAL files. Manuals link to the PDF at ReActiveMicro. ROM and GAL files link "
                        "to the folder in the ReActiveMicro archive, and filename names the file in it. "
                        "They are only meant for restoring original TransWarp GS cards."
                    ),
                    "responses": {
                        "200": {
                            "description": "Download/source artifact index.",
                            "content": json_response_ref,
                        }
                    },
                }
            },
        },
        "components": {
            "parameters": {
                "refdes": {
                    "name": "refdes",
                    "in": "path",
                    "required": True,
                    "description": "Component reference designator as written in the schematic/workbench, e.g. U20, U28, ROM, J1, R5.",
                    "schema": {"type": "string"},
                },
                "pin_number": {
                    "name": "pin_number",
                    "in": "path",
                    "required": True,
                    "description": "Pin number or pin identifier string. Examples: 13, A, C.",
                    "schema": {"type": "string"},
                },
                "net_id_or_name": {
                    "name": "net_id_or_name",
                    "in": "path",
                    "required": True,
                    "description": "Net id or net name. Examples: 1, DS1, +5V, GND, N$U3_9__U20_1.",
                    "schema": {"type": "string"},
                },
                "rail_name_or_alias": {
                    "name": "rail_name_or_alias",
                    "in": "path",
                    "required": True,
                    "description": "Power rail or recognized alias: +5V, GND, 5V, VCC, VDD, VSS, SLOT_+5V, or SLOT_GND.",
                    "schema": {"type": "string"},
                },
                "include_schematic_pin_name": {
                    "name": "include_schematic_pin_name",
                    "in": "query",
                    "required": False,
                    "description": (
                        "When false, omit the explicit pin_name_schematic/schematic_pin_label aliases. "
                        "The legacy pin_label field remains for compatibility."
                    ),
                    "schema": {"type": "boolean", "default": True},
                },
                "include_drafts": {
                    "name": "include_drafts",
                    "in": "query",
                    "required": False,
                    "description": "When true, include AI draft understanding rows in addition to human-confirmed rows.",
                    "schema": {"type": "boolean", "default": False},
                },
                "understanding_target_kind": {
                    "name": "target_kind",
                    "in": "query",
                    "required": False,
                    "description": "Understanding target kind: board, subsystem, component, net, or pin.",
                    "schema": {
                        "type": "string",
                        "enum": ["board", "subsystem", "component", "net", "pin"],
                    },
                },
                "understanding_identifier": {
                    "name": "identifier",
                    "in": "query",
                    "required": False,
                    "description": (
                        "Target identifier matching target_kind. Examples: twgs, cpu_phase_control, U29, "
                        "TWGS_PH2, U29.18. The target query parameter may also use kind:value form."
                    ),
                    "schema": {"type": "string"},
                },
                "visual_component": {
                    "name": "component",
                    "in": "query",
                    "required": False,
                    "description": "Component reference designator to highlight. Repeatable. Example: U29.",
                    "schema": {"type": "string"},
                },
                "visual_pin": {
                    "name": "pin",
                    "in": "query",
                    "required": False,
                    "description": "Pin target in REFDES.PIN_NUMBER form. Repeatable. Example: U29.18.",
                    "schema": {"type": "string"},
                },
                "visual_net": {
                    "name": "net",
                    "in": "query",
                    "required": False,
                    "description": "Net id or net name to highlight. Repeatable. Example: TWGS_PH2.",
                    "schema": {"type": "string"},
                },
                "swapability_refdes": {
                    "name": "refdes",
                    "in": "query",
                    "required": False,
                    "description": "Component reference designator to rank. Repeatable. Example: U29.",
                    "schema": {"type": "string"},
                },
                "swapability_easy_only": {
                    "name": "easy_only",
                    "in": "query",
                    "required": False,
                    "description": "When true, return only confirmed easy-to-swap socketed parts.",
                    "schema": {"type": "boolean", "default": False},
                },
            },
            "schemas": {
                "Error": {
                    "type": "object",
                    "required": ["error"],
                    "properties": {
                        "error": {"type": "string"},
                    },
                    "additionalProperties": True,
                },
                "Component": {
                    "type": "object",
                    "description": "Component row from v_web_components.",
                    "properties": {
                        "component_id": {"type": "integer"},
                        "refdes": {"type": "string"},
                        "category": {"type": "string"},
                        "family_or_type": {"type": "string"},
                        "value_text": {"type": "string"},
                        "package_name": {"type": "string"},
                        "pin_count": {"type": "integer"},
                        "knowledge_state": {"type": "string"},
                        "understanding": {
                            "type": "array",
                            "items": {"$ref": "#/components/schemas/UnderstandingItem"},
                        },
                    },
                    "additionalProperties": True,
                },
                "ComponentSpecs": {
                    "type": "object",
                    "description": "Normalized component specs derived from workbench component, package, datasheet, and socketing data.",
                    "additionalProperties": True,
                },
                "SwapabilityComponent": {
                    "type": "object",
                    "description": "Component replacement/swapability row.",
                    "properties": {
                        "refdes": {"type": "string"},
                        "swapability": {
                            "type": "string",
                            "enum": [
                                "socketed",
                                "through_hole_desolder",
                                "smd_desolder",
                                "unknown",
                                "non_replaceable_marker",
                            ],
                        },
                        "swapability_rank": {"type": "integer"},
                        "easy_to_swap": {"type": "boolean"},
                        "reason": {"type": "string"},
                        "socket": {"type": "object", "additionalProperties": True},
                        "replacement_candidates": {
                            "type": "array",
                            "items": {"type": "object", "additionalProperties": True},
                        },
                        "cautions": {"type": "array", "items": {"type": "string"}},
                    },
                    "additionalProperties": True,
                },
                "SwapabilityPayload": {
                    "type": "object",
                    "description": "Component replacement/swapability ranking response.",
                    "properties": {
                        "schema": {"const": "twgs-workbench-swapability-v1"},
                        "query": {"type": "object", "additionalProperties": True},
                        "counts": {"type": "object", "additionalProperties": {"type": "integer"}},
                        "components": {
                            "type": "array",
                            "items": {"$ref": "#/components/schemas/SwapabilityComponent"},
                        },
                    },
                    "additionalProperties": True,
                },
                "ComponentFootprint": {
                    "type": "object",
                    "description": "Oriented footprint SVG views for a component. Through-hole/socketed components include component-side and solder-side views.",
                    "properties": {
                        "schema": {"const": "twgs-component-footprint-v1"},
                        "refdes": {"type": "string"},
                        "source": {
                            "type": "object",
                            "additionalProperties": True,
                            "description": "Component-side KiCad source footprint metadata or generated fallback marker.",
                        },
                        "sources": {
                            "type": "object",
                            "additionalProperties": True,
                            "description": "Per-view source metadata keyed by component_side and solder_side.",
                        },
                        "orientation": {
                            "type": "object",
                            "additionalProperties": True,
                            "description": "Pin 1 anchor and rotation applied to align the vector footprint to the reviewed photo orientation.",
                        },
                        "pads": {
                            "type": "array",
                            "items": {"type": "object", "additionalProperties": True},
                        },
                        "views": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "view": {
                                        "type": "string",
                                        "enum": ["component_side", "solder_side"],
                                    },
                                    "title": {"type": "string"},
                                    "mirrored": {"type": "boolean"},
                                    "pin1_anchor": {"type": "string"},
                                    "source": {
                                        "type": "object",
                                        "additionalProperties": True,
                                        "description": "KiCad source footprint metadata for this rendered view.",
                                    },
                                    "pads": {
                                        "type": "array",
                                        "items": {"type": "object", "additionalProperties": True},
                                    },
                                    "transformed_pads": {
                                        "type": "array",
                                        "items": {"type": "object", "additionalProperties": True},
                                        "description": "Pad coordinates after the same rotation/mirroring used for this rendered view.",
                                    },
                                    "svg": {
                                        "type": "string",
                                        "description": "Inline SVG markup for this oriented footprint view.",
                                    },
                                },
                                "additionalProperties": True,
                            },
                        },
                    },
                    "additionalProperties": True,
                },
                "Download": {
                    "type": "object",
                    "description": "Reference file on the publisher's website.",
                    "properties": {
                        "title": {"type": "string"},
                        "detail": {"type": "string"},
                        "path": {"type": "string"},
                        "asset_url": {"type": "string"},
                        "source_url": {"type": "string"},
                        "download_url": {"type": ["string", "null"]},
                        "filename": {"type": "string"},
                    },
                    "additionalProperties": True,
                },
                "Pin": {
                    "type": "object",
                    "description": "Component pin with current connectivity state and net labels.",
                    "properties": {
                        "refdes": {"type": "string"},
                        "component_pin_id": {"type": "integer"},
                        "pin_number": {"type": "string"},
                        "pin_label": {
                            "type": "string",
                            "description": "Legacy schematic/component-instance pin label.",
                        },
                        "schematic_pin_label": {"type": "string"},
                        "pin_name_schematic": {"type": "string"},
                        "type_function_name": {"type": "string"},
                        "pin_function_spec": {"type": "string"},
                        "type_direction": {"type": "string"},
                        "type_active_low": {"type": ["integer", "null"]},
                        "type_pin_evidence_status": {"type": "string"},
                        "type_pin_source_detail": {"type": "string"},
                        "pin_label_audit_status": {
                            "type": "string",
                            "description": "Type pin comparison status, e.g. label_match, label_alias_match, or label_mismatch.",
                        },
                        "net_id": {"type": ["integer", "null"]},
                        "connectivity_state": {
                            "type": ["string", "null"],
                            "enum": ["connected", "no_connect", None],
                        },
                        "net_display_name": {"type": "string"},
                        "net_technical_name": {"type": ["string", "null"]},
                        "power_rail": {"type": "string"},
                        "power_rails": {
                            "type": "array",
                            "items": {"type": "string", "enum": ["+5V", "GND"]},
                        },
                        "connected_to_5v": {"type": "boolean"},
                        "connected_to_gnd": {"type": "boolean"},
                        "understanding": {
                            "type": "array",
                            "items": {"$ref": "#/components/schemas/UnderstandingItem"},
                        },
                    },
                    "additionalProperties": True,
                },
                "Net": {
                    "type": "object",
                    "description": "Electrical net with display labels and participant rows.",
                    "properties": {
                        "net_id": {"type": "integer"},
                        "display_name": {"type": "string"},
                        "technical_name": {"type": "string"},
                        "participant_count": {"type": "integer"},
                        "participant_rows": {
                            "type": "array",
                            "items": {"$ref": "#/components/schemas/NetParticipant"},
                        },
                        "understanding": {
                            "type": "array",
                            "items": {"$ref": "#/components/schemas/UnderstandingItem"},
                        },
                    },
                    "additionalProperties": True,
                },
                "PowerRail": {
                    "type": "object",
                    "description": "Aggregate of local schematic net fragments tied to +5V or GND.",
                    "properties": {
                        "schema": {"const": "twgs-workbench-power-rail-v1"},
                        "rail": {"type": "string", "enum": ["+5V", "GND"]},
                        "aliases": {"type": "array", "items": {"type": "string"}},
                        "member_net_count": {"type": "integer"},
                        "participant_count": {"type": "integer"},
                        "pins": {"type": "array", "items": {"type": "string"}},
                        "participant_rows": {
                            "type": "array",
                            "items": {"$ref": "#/components/schemas/NetParticipant"},
                        },
                        "member_nets": {
                            "type": "array",
                            "items": {"type": "object", "additionalProperties": True},
                        },
                    },
                    "additionalProperties": True,
                },
                "NetParticipant": {
                    "type": "object",
                    "description": "One component pin participating in a net.",
                    "properties": {
                        "refdes": {"type": "string"},
                        "pin_number": {"type": "string"},
                        "pin_label": {
                            "type": "string",
                            "description": "Legacy schematic/component-instance pin label.",
                        },
                        "schematic_pin_label": {"type": "string"},
                        "pin_name_schematic": {"type": "string"},
                        "type_function_name": {"type": "string"},
                        "pin_function_spec": {"type": "string"},
                        "type_direction": {"type": "string"},
                        "type_active_low": {"type": ["integer", "null"]},
                        "type_pin_evidence_status": {"type": "string"},
                        "type_pin_source_detail": {"type": "string"},
                        "pin_label_audit_status": {
                            "type": "string",
                            "description": "Type pin comparison status, e.g. label_match, label_alias_match, or label_mismatch.",
                        },
                        "component_id": {"type": "integer"},
                        "component_pin_id": {"type": "integer"},
                    },
                    "additionalProperties": True,
                },
                "ComponentPhotoPinPosition": {
                    "type": "object",
                    "description": "Derived photo coordinate for one component package pin.",
                    "properties": {
                        "refdes": {"type": "string"},
                        "pin_number": {"type": "string"},
                        "photo_id": {"type": "integer"},
                        "view_name": {"type": "string"},
                        "x": {
                            "type": "number",
                            "description": "Normalized horizontal photo coordinate.",
                        },
                        "y": {
                            "type": "number",
                            "description": "Normalized vertical photo coordinate.",
                        },
                        "x_px": {
                            "type": "number",
                            "description": "Pixel horizontal photo coordinate.",
                        },
                        "y_px": {
                            "type": "number",
                            "description": "Pixel vertical photo coordinate.",
                        },
                        "source_kind": {"type": "string"},
                        "confidence": {"type": "string"},
                        "derivation_method": {"type": "string"},
                        "reference_pin_number": {"type": "string"},
                    },
                    "additionalProperties": True,
                },
                "PhotoPinCalibration": {
                    "type": "object",
                    "description": "Reviewed package-photo geometry used to project precise per-pin photo highlights.",
                    "properties": {
                        "refdes": {"type": "string"},
                        "photo_id": {"type": "integer"},
                        "view_name": {"type": "string"},
                        "footprint_view": {"type": "string"},
                        "package_family": {"type": "string"},
                        "package_footprint": {"type": "string"},
                        "projection_method": {"type": "string"},
                        "reference_pin_number": {"type": "string"},
                        "pin1": {"type": "object", "additionalProperties": True},
                        "reference_pin": {"type": "object", "additionalProperties": True},
                        "body_box": {"type": "object", "additionalProperties": True},
                        "pin_ring_box": {"type": "object", "additionalProperties": True},
                        "side_pin_counts": {"type": "object", "additionalProperties": True},
                        "pad_geometry": {"type": "object", "additionalProperties": True},
                        "confidence": {"type": "string"},
                        "source_kind": {"type": "string"},
                    },
                    "additionalProperties": True,
                },
                "Netlist": {
                    "type": "object",
                    "description": "Compact board netlist for generators.",
                    "properties": {
                        "schema": {"const": "twgs-workbench-netlist-v1"},
                        "components": {
                            "type": "array",
                            "items": {"$ref": "#/components/schemas/Component"},
                        },
                        "pins": {"type": "array", "items": {"$ref": "#/components/schemas/Pin"}},
                        "nets": {"type": "array", "items": {"$ref": "#/components/schemas/Net"}},
                        "buses": {"type": "array", "items": {"$ref": "#/components/schemas/Bus"}},
                        "no_connects": {
                            "type": "array",
                            "items": {"$ref": "#/components/schemas/Pin"},
                        },
                    },
                    "additionalProperties": True,
                },
                "Bus": {
                    "type": "object",
                    "description": "Named bus group with member nets and natural-language aliases.",
                    "properties": {
                        "bus_id": {"type": "integer"},
                        "canonical_name": {"type": "string"},
                        "bus_type": {"type": "string"},
                        "domain": {"type": "string"},
                        "width": {"type": "integer"},
                        "aliases": {"type": "array", "items": {"type": "string"}},
                        "net_identifiers": {"type": "array", "items": {"type": "string"}},
                        "members": {
                            "type": "array",
                            "items": {"type": "object", "additionalProperties": True},
                        },
                    },
                    "additionalProperties": True,
                },
                "SourceArtifact": {
                    "type": "object",
                    "description": "Source/provenance row for local or upstream reference material.",
                    "properties": {
                        "local_path": {"type": ["string", "null"]},
                        "artifact_type": {"type": "string"},
                        "title": {"type": "string"},
                        "upstream_owner": {"type": "string"},
                        "source_url": {"type": "string"},
                        "provenance_status": {"type": "string"},
                        "local_download_url": {"type": ["string", "null"]},
                    },
                    "additionalProperties": True,
                },
                "UnderstandingItem": {
                    "type": "object",
                    "description": "Reviewed interpretation row for a board, subsystem, component, net, or pin target.",
                    "properties": {
                        "understanding_id": {"type": "integer"},
                        "target_kind": {"type": "string"},
                        "target_label": {"type": "string"},
                        "target_ref": {"type": "string"},
                        "target": {"type": "object", "additionalProperties": True},
                        "title": {"type": "string"},
                        "summary": {"type": "string"},
                        "details": {"type": "string"},
                        "functional_block": {"type": "string"},
                        "status": {
                            "type": "string",
                            "enum": ["ai_draft", "human_confirmed", "rejected", "superseded"],
                        },
                        "confidence": {
                            "type": "string",
                            "enum": ["low", "medium", "high", "confirmed", "unknown"],
                        },
                        "source_kind": {"type": "string"},
                        "detail": {"type": "object", "additionalProperties": True},
                        "evidence": {
                            "type": "array",
                            "items": {"$ref": "#/components/schemas/UnderstandingEvidence"},
                        },
                    },
                    "additionalProperties": True,
                },
                "UnderstandingEvidence": {
                    "type": "object",
                    "description": "Evidence row linked to an understanding item.",
                    "properties": {
                        "evidence_id": {"type": "integer"},
                        "understanding_id": {"type": "integer"},
                        "evidence_kind": {"type": "string"},
                        "source_ref": {"type": "string"},
                        "entity_kind": {"type": "string"},
                        "entity_id": {"type": "string"},
                        "summary": {"type": "string"},
                        "support_level": {"type": "string"},
                    },
                    "additionalProperties": True,
                },
                "UnderstandingPayload": {
                    "type": "object",
                    "description": "Understanding endpoint response.",
                    "properties": {
                        "schema": {"const": "twgs-understanding-v1"},
                        "query": {"type": "object", "additionalProperties": True},
                        "target": {"type": ["object", "null"], "additionalProperties": True},
                        "understanding": {
                            "type": "array",
                            "items": {"$ref": "#/components/schemas/UnderstandingItem"},
                        },
                    },
                    "additionalProperties": True,
                },
                "VisualTargets": {
                    "type": "object",
                    "description": "Read-only visual targets and workbench deep links for components, pins, and nets.",
                    "properties": {
                        "schema": {"const": "twgs-workbench-visual-targets-v1"},
                        "targets": {
                            "type": "array",
                            "items": {"type": "object", "additionalProperties": True},
                        },
                        "missing": {
                            "type": "array",
                            "items": {"type": "object", "additionalProperties": True},
                        },
                    },
                    "additionalProperties": True,
                },
            },
        },
    }


def api_v1_payload(db_path: Path, path: str) -> tuple[dict[str, object], int]:
    parsed = urlparse(path)
    query_params = parse_qs(parsed.query)
    include_drafts = include_understanding_drafts(query_params)
    parts = [unquote(part) for part in parsed.path.strip("/").split("/") if part]

    def finish(
        payload: dict[str, object], status: int = HTTPStatus.OK
    ) -> tuple[dict[str, object], int]:
        return apply_pin_payload_options(payload, query_params), status

    if parts == ["api", "v1"]:
        return finish(
            {
                "name": "TWGS Workbench REST API",
                "version": 1,
                "help": "/api/v1/help",
                "openapi": "/api/v1/openapi",
                "endpoints": [
                    "/api/v1/help",
                    "/api/v1/openapi",
                    "/api/v1/board",
                    "/api/v1/board/understanding",
                    "/api/v1/understanding",
                    "/api/v1/buses",
                    "/api/v1/buses/{bus_name_or_alias}",
                    "/api/v1/components",
                    "/api/v1/components/{refdes}",
                    "/api/v1/components/{refdes}/footprint",
                    "/api/v1/components/{refdes}/understanding",
                    "/api/v1/components/{refdes}/pins",
                    "/api/v1/components/{refdes}/pins/{pin_number}",
                    "/api/v1/components/{refdes}/pins/{pin_number}/photo-positions",
                    "/api/v1/components/{refdes}/pins/{pin_number}/understanding",
                    "/api/v1/swapability",
                    "/api/v1/nets",
                    "/api/v1/nets/{net_id_or_name}",
                    "/api/v1/nets/{net_id_or_name}/understanding",
                    "/api/v1/power-rails",
                    "/api/v1/power-rails/{rail_name_or_alias}",
                    "/api/v1/photo-pin-calibrations",
                    "/api/v1/visual-targets",
                    "/api/v1/netlist",
                    "/api/v1/downloads",
                ],
            }
        )
    if parts in (["api", "v1", "help"], ["api", "v1", "openapi"]):
        return finish(api_v1_openapi_spec())
    if parts == ["api", "v1", "understanding"]:
        payload, status = understanding_payload(db_path, query_params)
        return finish(payload, status)
    if parts == ["api", "v1", "swapability"]:
        return finish(swapability_payload(db_path, query_params))
    if parts == ["api", "v1", "board", "understanding"]:
        payload, status = understanding_payload(
            db_path,
            {**query_params, "target_kind": ["board"], "identifier": ["twgs"]},
        )
        return finish(payload, status)
    if parts == ["api", "v1", "components"]:
        rows = component_rows(db_path, include_drafts=include_drafts)
        return finish(
            {
                "components": [
                    {
                        **row,
                        "specs": component_specs_payload(row),
                        "downloads": component_reference_downloads(row),
                    }
                    for row in rows
                ]
            }
        )
    if len(parts) >= 4 and parts[:3] == ["api", "v1", "components"]:
        refdes = parts[3]
        if len(parts) == 4:
            payload = component_detail_payload(db_path, refdes, include_drafts=include_drafts)
            if payload is None:
                return finish(
                    {"error": "component not found", "refdes": refdes}, HTTPStatus.NOT_FOUND
                )
            return finish(payload)
        if len(parts) == 5 and parts[4] == "footprint":
            payload = component_footprint_payload(db_path, refdes)
            if payload is None:
                return finish(
                    {"error": "component not found", "refdes": refdes}, HTTPStatus.NOT_FOUND
                )
            return finish(payload)
        if len(parts) == 5 and parts[4] == "understanding":
            payload, status = understanding_payload(
                db_path,
                {**query_params, "target_kind": ["component"], "identifier": [refdes]},
            )
            return finish(payload, status)
        if len(parts) == 5 and parts[4] == "pins":
            if component_by_refdes(db_path, refdes) is None:
                return finish(
                    {"error": "component not found", "refdes": refdes}, HTTPStatus.NOT_FOUND
                )
            return finish({"pins": component_pin_rows(db_path, refdes)})
        if len(parts) == 6 and parts[4] == "pins":
            payload = pin_detail_payload(db_path, refdes, parts[5], include_drafts=include_drafts)
            if payload is None:
                return finish(
                    {
                        "error": "pin not found",
                        "refdes": refdes,
                        "pin_number": parts[5],
                    },
                    HTTPStatus.NOT_FOUND,
                )
            return finish(payload)
        if len(parts) == 7 and parts[4] == "pins" and parts[6] == "photo-positions":
            if pin_detail_payload(db_path, refdes, parts[5], include_drafts=False) is None:
                return finish(
                    {
                        "error": "pin not found",
                        "refdes": refdes,
                        "pin_number": parts[5],
                    },
                    HTTPStatus.NOT_FOUND,
                )
            positions = component_photo_pin_position_rows(db_path, refdes, parts[5])
            calibration_photo_ids = sorted(
                {
                    int(position["photo_id"])
                    for position in positions
                    if position.get("photo_id") is not None
                }
            )
            return finish(
                {
                    "schema": "twgs-component-photo-pin-positions-v1",
                    "refdes": refdes,
                    "pin_number": parts[5],
                    "positions": positions,
                    "calibrations": [
                        calibration
                        for photo_id in calibration_photo_ids
                        for calibration in component_photo_pin_calibration_rows(
                            db_path,
                            refdes=refdes,
                            photo_id=photo_id,
                        )
                    ],
                }
            )
        if len(parts) == 7 and parts[4] == "pins" and parts[6] == "understanding":
            payload, status = understanding_payload(
                db_path,
                {**query_params, "target_kind": ["pin"], "identifier": [f"{refdes}.{parts[5]}"]},
            )
            return finish(payload, status)
    if parts == ["api", "v1", "buses"]:
        return finish({"schema": "twgs-workbench-buses-v1", "buses": bus_rows(db_path)})
    if len(parts) == 4 and parts[:3] == ["api", "v1", "buses"]:
        bus = find_bus(db_path, parts[3])
        if bus is None:
            return finish({"error": "bus not found", "bus": parts[3]}, HTTPStatus.NOT_FOUND)
        return finish({"schema": "twgs-workbench-bus-v1", "bus": bus})
    if parts == ["api", "v1", "nets"]:
        return finish(
            {
                "nets": net_rows_with_participants(db_path, include_drafts=include_drafts),
                "power_rails": power_rail_rows(db_path),
            }
        )
    if len(parts) == 4 and parts[:3] == ["api", "v1", "nets"]:
        power_rail = find_power_rail(db_path, parts[3])
        if power_rail is not None:
            return finish({"power_rail": power_rail})
        net = find_net(
            db_path,
            parts[3],
            include_drafts=include_drafts,
            include_evidence=True,
        )
        if net is None:
            return finish({"error": "net not found", "net": parts[3]}, HTTPStatus.NOT_FOUND)
        return finish({"net": net})
    if parts == ["api", "v1", "power-rails"]:
        return finish(
            {
                "schema": "twgs-workbench-power-rails-v1",
                "power_rails": power_rail_rows(db_path),
            }
        )
    if len(parts) == 4 and parts[:3] == ["api", "v1", "power-rails"]:
        power_rail = find_power_rail(db_path, parts[3])
        if power_rail is None:
            return finish(
                {"error": "power rail not found", "power_rail": parts[3]},
                HTTPStatus.NOT_FOUND,
            )
        return finish({"power_rail": power_rail})
    if len(parts) == 5 and parts[:3] == ["api", "v1", "nets"] and parts[4] == "understanding":
        payload, status = understanding_payload(
            db_path,
            {**query_params, "target_kind": ["net"], "identifier": [parts[3]]},
        )
        return finish(payload, status)
    if parts == ["api", "v1", "photo-pin-calibrations"]:
        refdes = query_param(query_params, "component", "refdes") or None
        photo_value = query_param(query_params, "photo_id", "photo")
        photo_id = int(number_value(photo_value, 0)) if photo_value else None
        footprint_view = query_param(query_params, "footprint_view", "view") or None
        return finish(
            {
                "schema": "twgs-photo-pin-calibrations-v1",
                "query": {
                    "refdes": refdes,
                    "photo_id": photo_id,
                    "footprint_view": footprint_view,
                },
                "calibrations": component_photo_pin_calibration_rows(
                    db_path,
                    refdes=refdes,
                    photo_id=photo_id,
                    footprint_view=footprint_view,
                ),
            }
        )
    if parts == ["api", "v1", "visual-targets"]:
        payload = visual_targets_payload(db_path, query_params)
        requested_count = (
            len(payload["query"]["components"])
            + len(payload["query"]["pins"])
            + len(payload["query"]["nets"])
        )
        if requested_count and not payload["targets"]:
            return finish(payload, HTTPStatus.NOT_FOUND)
        return finish(payload)
    if parts == ["api", "v1", "netlist"]:
        return finish(
            {
                "schema": "twgs-workbench-netlist-v1",
                "status": status_payload(db_path),
                "components": component_rows(db_path, include_understanding=False),
                "pins": component_pin_rows(db_path),
                "nets": net_rows_with_participants(db_path, include_understanding=False),
                "buses": bus_rows(db_path),
                "no_connects": [
                    pin
                    for pin in component_pin_rows(db_path)
                    if pin.get("connectivity_state") == "no_connect"
                ],
            }
        )
    if parts == ["api", "v1", "downloads"]:
        return finish(
            {
                "source_artifacts": source_artifact_rows(db_path),
                "manuals": [reference_download_payload(file) for file in REFERENCE_FILES["manuals"]],
                "component_downloads": [
                    {"refdes": row["refdes"], "downloads": component_reference_downloads(row)}
                    for row in component_rows(db_path)
                    if component_reference_downloads(row)
                ],
            }
        )
    if parts == ["api", "v1", "board"]:
        return finish(
            {
                "schema": "twgs-workbench-board-v1",
                "status": status_payload(db_path),
                "board": board_instance(db_path),
                "understanding": understanding_rows(
                    db_path,
                    include_drafts=include_drafts,
                    include_evidence=True,
                ),
                "components": [
                    {
                        **row,
                        "specs": component_specs_payload(row),
                        "downloads": component_reference_downloads(row),
                    }
                    for row in component_rows(db_path, include_drafts=include_drafts)
                ],
                "pins": component_pin_rows(db_path),
                "nets": net_rows_with_participants(db_path, include_drafts=include_drafts),
                "buses": bus_rows(db_path),
                "downloads": source_artifact_rows(db_path),
            }
        )
    return finish({"error": "not found"}, HTTPStatus.NOT_FOUND)


class InProcessWorkbenchClient:
    """REST-compatible client for in-process MCP tool calls."""

    def __init__(self, db_path: Path, base_url: str) -> None:
        self.db_path = db_path
        self.base_url = base_url.rstrip("/")

    def get_json(self, path: str, params: dict[str, Any] | None = None) -> dict[str, object]:
        request_path = path
        if params:
            request_path = f"{path}?{urlencode(params, doseq=True)}"
        if request_path == "/api/status":
            return app_status_payload(self.db_path)
        if request_path == "/api/repair-guide":
            return repair_guide_payload()
        if request_path == "/api/v1" or request_path.startswith("/api/v1/"):
            payload, status = api_v1_payload(self.db_path, request_path)
            if status >= HTTPStatus.BAD_REQUEST:
                raise RuntimeError(json.dumps(payload, ensure_ascii=False))
            return payload
        raise RuntimeError(f"Unsupported workbench API path for MCP tool: {request_path}")


def mcp_allowed_origins() -> set[str]:
    return {
        origin.strip()
        for origin in os.environ.get("TWGS_MCP_ALLOW_ORIGINS", "").split(",")
        if origin.strip()
    }


def mcp_origin_allowed(handler: BaseHTTPRequestHandler) -> bool:
    origin = handler.headers.get("Origin")
    if not origin:
        return True
    if origin in mcp_allowed_origins():
        return True
    parsed = urlparse(origin)
    if parsed.hostname in {"127.0.0.1", "localhost"}:
        return True
    return parsed.netloc == handler.headers.get("Host")


def mcp_post_response(handler: BaseHTTPRequestHandler, db_path: Path) -> None:
    if not mcp_origin_allowed(handler):
        mcp_json_response(handler, {"error": "origin not allowed"}, status=HTTPStatus.FORBIDDEN)
        return
    try:
        length = int(handler.headers.get("Content-Length") or "0")
    except ValueError:
        mcp_json_response(
            handler,
            twgs_mcp_server.jsonrpc_error(None, -32600, "Invalid Content-Length"),
            status=HTTPStatus.BAD_REQUEST,
        )
        return
    if length > MAX_MCP_BODY_BYTES:
        mcp_json_response(
            handler,
            twgs_mcp_server.jsonrpc_error(None, -32600, "Request body too large"),
            status=HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
        )
        return
    try:
        message = json.loads(handler.rfile.read(max(length, 0)).decode("utf-8"))
    except (ValueError, RecursionError):  # invalid UTF-8, invalid JSON or endless nesting
        mcp_json_response(
            handler,
            twgs_mcp_server.jsonrpc_error(None, -32700, "Parse error"),
            status=HTTPStatus.BAD_REQUEST,
        )
        return
    if not isinstance(message, dict):
        mcp_json_response(
            handler,
            twgs_mcp_server.jsonrpc_error(None, -32600, "Invalid request"),
            status=HTTPStatus.BAD_REQUEST,
        )
        return
    trace = mcp_trace_enabled()
    if trace:
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        method = message.get("method")
        fields: dict[str, object] = {
            "method": method,
            "id": message.get("id", ""),
            "path": urlparse(handler.path).path,
            "origin": handler.headers.get("Origin", ""),
            "host": handler.headers.get("Host", ""),
        }
        if method == "tools/call":
            fields["tool"] = params.get("name", "")
        if method == "resources/read":
            fields["resource"] = params.get("uri", "")
        log_event("mcp request", **fields)
    public_base_url = os.environ.get("TWGS_PUBLIC_BASE_URL", "").strip().rstrip("/")
    forwarded_proto = (
        handler.headers.get("X-Forwarded-Proto", "http").split(",", 1)[0].strip() or "http"
    )
    base_url = public_base_url or f"{forwarded_proto}://{handler.headers.get('Host', '127.0.0.1')}"
    mcp_client_name = str(handler.headers.get("X-MCP-Client") or "")
    response = twgs_mcp_server.handle_mcp_message(
        InProcessWorkbenchClient(db_path, base_url), message, mcp_client_name
    )
    if response is None:
        if trace:
            log_event(
                "mcp response",
                method=message.get("method"),
                status=HTTPStatus.ACCEPTED,
                response="none",
            )
        handler.send_response(HTTPStatus.ACCEPTED)
        send_no_cache_headers(handler)
        send_cross_origin_mcp_headers(handler)
        handler.send_header("Content-Length", "0")
        handler.end_headers()
        return
    if trace:
        response_summary: dict[str, object] = {
            "method": message.get("method"),
            "status": HTTPStatus.OK,
            "has_error": "error" in response,
        }
        result = response.get("result") if isinstance(response, dict) else None
        if isinstance(result, dict):
            if "tools" in result and isinstance(result["tools"], list):
                response_summary["tools"] = len(result["tools"])
            if "resources" in result and isinstance(result["resources"], list):
                response_summary["resources"] = len(result["resources"])
            if "contents" in result and isinstance(result["contents"], list):
                response_summary["contents"] = len(result["contents"])
            if "structuredContent" in result and isinstance(result["structuredContent"], dict):
                structured = result["structuredContent"]
                response_summary["targets"] = (
                    len(structured.get("targets", []))
                    if isinstance(structured.get("targets"), list)
                    else ""
                )
            if "content" in result and isinstance(result["content"], list):
                content_types = [str(c.get("type", "?")) for c in result["content"]]
                response_summary["content_types"] = ",".join(content_types)
        response_summary["mcp_client"] = mcp_client_name or "(none)"
        log_event("mcp response", **response_summary)
    mcp_json_response(handler, response)


def schematic_net_dry_run_cache_file_key(
    db_path: Path, source: Path, config_path: Path | None = None
) -> str:
    source_stat = source.stat()
    app_source = Path(__file__).resolve()
    app_stat = app_source.stat()
    extractor_source = PROJECT_ROOT / "tools" / "dry_run_extract_schematic_nets.py"
    extractor_stat = extractor_source.stat()
    db_cache_key = "no-db"
    if db_path.is_file():
        db_stat = db_path.stat()
        db_cache_key = f"{db_path}:{db_stat.st_mtime_ns}:{db_stat.st_size}"
    config_cache_key = "no-config"
    if config_path is not None and config_path.is_file():
        config_stat = config_path.stat()
        config_cache_key = f"{config_path}:{config_stat.st_mtime_ns}:{config_stat.st_size}"
    fingerprint = "|".join(
        (
            f"source:{source}:{source_stat.st_mtime_ns}:{source_stat.st_size}",
            f"db:{db_cache_key}",
            f"config:{config_cache_key}",
            f"app:{app_source}:{app_stat.st_mtime_ns}:{app_stat.st_size}",
            f"extractor:{extractor_source}:{extractor_stat.st_mtime_ns}:{extractor_stat.st_size}",
        )
    )
    return hashlib.sha256(fingerprint.encode()).hexdigest()


def load_schematic_net_dry_run_disk_cache(cache_key: str) -> dict[str, object] | None:
    cache_path = schematic_net_dry_run_disk_cache_path()
    try:
        cached = json.loads(cache_path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return None
    if not isinstance(cached, dict) or cached.get("cache_key") != cache_key:
        return None
    payload = cached.get("payload")
    if not isinstance(payload, dict):
        return None
    log_event(
        "schematic net dry-run disk cache hit",
        path=display_path(cache_path),
        bytes=cache_path.stat().st_size,
    )
    return payload


def store_schematic_net_dry_run_disk_cache(cache_key: str, payload: dict[str, object]) -> None:
    cache_path = schematic_net_dry_run_disk_cache_path()
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = cache_path.with_suffix(".tmp")
        tmp_path.write_text(
            json.dumps(
                {"cache_key": cache_key, "payload": payload},
                ensure_ascii=False,
                separators=(",", ":"),
            ),
            encoding="utf-8",
        )
        tmp_path.replace(cache_path)
        log_event(
            "schematic net dry-run disk cache stored",
            path=display_path(cache_path),
            bytes=cache_path.stat().st_size,
        )
    except OSError as exc:
        log_event("schematic net dry-run disk cache store failed", error=safe_log_value(exc))


def schematic_component_symbol_shapes(
    components: list[dict[str, object]],
    vector_symbol_boxes: list[dict[str, object]],
    red_symbol_segments: list[object],
) -> list[dict[str, object]]:
    box_by_id = {
        str(box.get("vector_symbol_box_id") or ""): box
        for box in vector_symbol_boxes
        if str(box.get("vector_symbol_box_id") or "")
    }

    def normalized_bbox(values: object) -> tuple[float, float, float, float] | None:
        if not isinstance(values, (list, tuple)) or len(values) != 4:
            return None
        numbers = [float(value) for value in values]
        return (
            min(numbers[0], numbers[2]),
            min(numbers[1], numbers[3]),
            max(numbers[0], numbers[2]),
            max(numbers[1], numbers[3]),
        )

    def union(
        first: tuple[float, float, float, float] | None,
        second: tuple[float, float, float, float],
    ) -> tuple[float, float, float, float]:
        if first is None:
            return second
        return (
            min(first[0], second[0]),
            min(first[1], second[1]),
            max(first[2], second[2]),
            max(first[3], second[3]),
        )

    rows_by_key: dict[
        tuple[str, str, str, tuple[float, float, float, float]], dict[str, object]
    ] = {}
    for component in components:
        source = str(component.get("component_source") or "")
        if not source.startswith("reproduced_svg_"):
            continue
        refdes = str(component.get("refdes") or "").strip().upper()
        if not refdes:
            continue
        vector_ids = [
            str(vector_id)
            for vector_id in component.get("vector_symbol_box_ids", [])
            if str(vector_id)
        ]
        body_boxes: list[tuple[float, float, float, float]] = []
        segment_indices: set[int] = set()
        for vector_id in vector_ids:
            box = box_by_id.get(vector_id)
            if not box:
                continue
            bbox = normalized_bbox(box.get("body_bbox"))
            if bbox:
                body_boxes.append(bbox)
            for index in box.get("segment_indices", []):
                try:
                    segment_indices.add(int(index))
                except (TypeError, ValueError):
                    continue
        if not body_boxes:
            bbox = normalized_bbox(component.get("bbox"))
            if bbox:
                body_boxes.append(bbox)
        body_bbox: tuple[float, float, float, float] | None = None
        for bbox in body_boxes:
            body_bbox = union(body_bbox, bbox)
        if body_bbox is None:
            continue
        x1, y1, x2, y2 = body_bbox
        if x2 - x1 < 2.0 or y2 - y1 < 2.0:
            continue
        segments = []
        for index in sorted(segment_indices):
            if index < 0 or index >= len(red_symbol_segments):
                continue
            segment = red_symbol_segments[index]
            segments.append(
                {
                    "x1": round(float(segment.x1), 3),
                    "y1": round(float(segment.y1), 3),
                    "x2": round(float(segment.x2), 3),
                    "y2": round(float(segment.y2), 3),
                    "stroke_width": round(float(getattr(segment, "stroke_width", 1.0)), 3),
                }
            )
        key_bbox = tuple(round(value, 3) for value in body_bbox)
        key = (
            refdes,
            str(component.get("unit") or ""),
            str(component.get("symbol_label") or refdes),
            key_bbox,
        )
        row = {
            "refdes": refdes,
            "unit": component.get("unit") or "",
            "symbol_label": component.get("symbol_label") or refdes,
            "x": round((x1 + x2) / 2.0, 3),
            "y": round((y1 + y2) / 2.0, 3),
            "body_bbox": [round(value, 3) for value in body_bbox],
            "body_boxes": [[round(value, 3) for value in bbox] for bbox in body_boxes],
            "segments": segments,
            "segment_count": len(segments),
            "vector_symbol_box_ids": vector_ids,
            "source_kind": source,
            "confidence": "derived",
            "geometry_source": "red_component_geometry_spatial_clusters",
        }
        previous = rows_by_key.get(key)
        if previous is None or int(row["segment_count"]) > int(previous.get("segment_count") or 0):
            rows_by_key[key] = row

    rows = sorted(
        rows_by_key.values(),
        key=lambda row: (
            float(row["body_bbox"][1]),  # type: ignore[index]
            float(row["body_bbox"][0]),  # type: ignore[index]
            str(row["refdes"]),
            str(row["symbol_label"]),
        ),
    )
    occurrence_by_refdes: dict[str, int] = {}
    for row in rows:
        refdes = str(row["refdes"])
        occurrence_by_refdes[refdes] = occurrence_by_refdes.get(refdes, 0) + 1
        row["occurrence_index"] = occurrence_by_refdes[refdes]
    return rows


def schematic_net_dry_run_payload(db_path: Path = DEFAULT_DB) -> dict[str, object]:
    """Build the temporary schematic-net graphics payload without DB writes."""
    from tools import dry_run_extract_schematic_nets as net_dry_run

    source = net_dry_run.prepare_extraction_input(net_dry_run.DEFAULT_INPUT, db_path)
    extraction_config = net_dry_run.load_extraction_config(net_dry_run.DEFAULT_EXTRACTION_CONFIG)
    cache_key = schematic_net_dry_run_cache_file_key(
        db_path,
        source,
        Path(extraction_config["path"]),  # type: ignore[arg-type]
    )
    if SCHEMATIC_NET_DRY_RUN_CACHE.get("cache_key") == cache_key:
        log_event("schematic net dry-run memory cache hit")
        return SCHEMATIC_NET_DRY_RUN_CACHE["payload"]  # type: ignore[return-value]
    cached_payload = load_schematic_net_dry_run_disk_cache(cache_key)
    if cached_payload is not None:
        SCHEMATIC_NET_DRY_RUN_CACHE.clear()
        SCHEMATIC_NET_DRY_RUN_CACHE["cache_key"] = cache_key
        SCHEMATIC_NET_DRY_RUN_CACHE["payload"] = cached_payload
        return cached_payload

    from lxml import etree as ET

    build_started = perf_counter()
    log_event("schematic net dry-run build started")
    parser = ET.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    tree = ET.parse(str(source), parser)
    root = tree.getroot()
    segments, markers, layer_summary = net_dry_run.extract_connection_geometry(root)
    texts = net_dry_run.parse_text_nodes(root)
    components = net_dry_run.parse_components(root)
    expected_ic_catalog = net_dry_run.load_expected_ic_pin_catalog(db_path)
    expected_connector_catalog = net_dry_run.load_connector_pin_catalog(db_path)
    red_symbol_segments = net_dry_run.extract_red_symbol_segments(root)
    red_symbol_clusters = net_dry_run.cluster_symbol_segments_spatial(red_symbol_segments)
    vector_symbol_boxes = net_dry_run.vector_symbol_box_records(
        root, symbol_clusters=red_symbol_clusters
    )
    components = net_dry_run.add_reproduced_ic_components(
        root,
        texts,
        components,
        expected_ic_catalog,
        vector_symbol_boxes,
    )
    trace_cut_bridge_records = net_dry_run.trace_cut_connector_bridge_records(
        root,
        segments,
        texts,
        tolerance=1.2,
        components=components,
    )
    trace_cut_bridges = [
        set(int(index) for index in record.get("segment_indices", []))  # type: ignore[arg-type]
        for record in trace_cut_bridge_records
    ]
    cache_card_bridges = net_dry_run.cache_card_trace_cut_bridges(root, segments)
    trace_cut_bridges = [*trace_cut_bridges, *cache_card_bridges]
    dsu, marker_associations, bus_taps, crossings = net_dry_run.cluster_segments(
        segments,
        markers,
        tolerance=1.2,
        bus_corner_tolerance=net_dry_run.DEFAULT_BUS_CORNER_TOLERANCE,
        trace_cut_bridges=trace_cut_bridges,
    )
    groups, segment_to_group, _root_to_group = net_dry_run.make_group_records(
        segments,
        markers,
        dsu,
        marker_associations,
    )
    net_dry_run.enrich_text_roles(texts, components)
    pin_candidates = net_dry_run.build_pin_candidates(
        texts,
        components,
        segments,
        root=root,
        expected_ic_catalog=expected_ic_catalog,
        expected_connector_catalog=expected_connector_catalog,
        static_connector_refdes=extraction_config["connector_refdes"],  # type: ignore[arg-type]
        red_segments=red_symbol_segments,
        red_clusters=red_symbol_clusters,
    )
    net_dry_run.append_trace_cut_pin_candidates(
        pin_candidates, components, segments, trace_cut_bridge_records
    )
    pin_rows, text_rows = net_dry_run.correlate_points(
        groups,
        segments,
        segment_to_group,
        pin_candidates,
        texts,
        pin_distance=8.0,
        label_distance=14.0,
    )
    net_dry_run.mark_r5_symbol_body_groups(groups)
    net_dry_run.mark_explicit_scissors_trace_cut_groups(groups, segments, segment_to_group, texts)
    net_dry_run.apply_power_symbol_labels_from_geometry(
        root, texts, segments, segment_to_group, groups
    )
    static_connector_mates = [
        *net_dry_run.build_static_connector_mates(
            components,
            pin_rows,
            pin_candidates,
            connector_pairs=extraction_config["connector_mates"],  # type: ignore[arg-type]
        ),
        *net_dry_run.build_static_explicit_pin_mates(
            components,
            pin_rows,
            pin_candidates,
            explicit_mates=extraction_config["explicit_pin_mates"],  # type: ignore[arg-type]
        ),
    ]
    net_dry_run.attach_static_connector_mates_to_groups(groups, static_connector_mates)
    net_dry_run.apply_bus_tap_group_ids(bus_taps, segment_to_group)
    net_dry_run.augment_bus_tap_candidates(
        bus_taps, groups, texts, expected_ic_catalog=expected_ic_catalog
    )
    group_by_id = {str(group["group_id"]): group for group in groups}
    net_dry_run.apply_static_ic_pin_net_labels(
        bus_taps,
        group_by_id,
        direct_labels=extraction_config["static_ic_pin_net_labels"],  # type: ignore[arg-type]
        rules=extraction_config["static_equivalent_ic_pin_nets"],  # type: ignore[arg-type]
    )
    net_dry_run.attach_bus_tap_summaries_to_groups(bus_taps, groups)
    logical_nets = net_dry_run.build_logical_net_records(groups, static_connector_mates, bus_taps)
    schematic_symbols = [
        *net_dry_run.build_schematic_symbols(
            components,
            texts,
            segments,
            segment_to_group,
            trace_cut_bridges,
        ),
        *net_dry_run.cache_card_schematic_symbol_records(root, segments, segment_to_group),
    ]
    component_symbol_shapes = schematic_component_symbol_shapes(
        components,
        vector_symbol_boxes,
        red_symbol_segments,
    )

    segment_rows = []
    for row in net_dry_run.segments_json(segments):
        segment_id = int(row["segment_id"])
        row["group_id"] = segment_to_group.get(segment_id, "")
        segment_rows.append(row)
    component_rows = [
        {
            **component,
            "bbox": [round(value, 3) for value in component["bbox"]],  # type: ignore[index]
        }
        for component in components
    ]
    bus_tap_status_counts: dict[str, int] = {}
    for tap in bus_taps:
        status = str(tap.get("bus_tap_status") or "unknown")
        bus_tap_status_counts[status] = bus_tap_status_counts.get(status, 0) + 1
    payload = {
        "source": str(display_path(source)),
        "parameters": {
            "connect_tolerance": 1.2,
            "bus_corner_tolerance": net_dry_run.DEFAULT_BUS_CORNER_TOLERANCE,
            "pin_distance": 8.0,
            "label_distance": 14.0,
            "extraction_config": str(display_path(Path(extraction_config["path"]))),
            "static_connector_mate_pairs": [
                f"{left}-{right}"
                for left, right in extraction_config["connector_mates"]  # type: ignore[union-attr]
            ],
            "static_explicit_pin_mates": [
                f"{mate['from_refdes']}.{mate['from_pin_number']}-{mate['to_refdes']}.{mate['to_pin_number']}"
                for mate in extraction_config["explicit_pin_mates"]  # type: ignore[union-attr]
            ],
            "bus_merge_policy": "bus_graphics_endpoint_overlap_or_chamfer_gap",
            "db_pinout_catalog_read": db_path.is_file(),
            "db_connector_catalog_refdes": sorted(expected_connector_catalog),
            "db_net_truth_read": False,
            "reproduced_ic_geometry_components": sum(
                1
                for component in components
                if component.get("component_source") == "reproduced_svg_ic_geometry"
            ),
            "reproduced_unit_geometry_components": sum(
                1
                for component in components
                if component.get("component_source") == "reproduced_svg_unit_geometry"
            ),
            "system_slot_connector": net_dry_run.SYSTEM_SLOT_REF_DES,
        },
        "summary": {
            "connection_paths": sum(layer_summary.get("stroke_counts", {}).values()),
            "raw_line_segment_count": layer_summary.get("raw_line_segment_count"),
            "line_segment_count": layer_summary.get("line_segment_count"),
            "ignored_schematic_area_segment_count": layer_summary.get(
                "ignored_schematic_area_segment_count"
            ),
            "ignored_schematic_area_marker_count": layer_summary.get(
                "ignored_schematic_area_marker_count"
            ),
            "schematic_ignore_areas": layer_summary.get("schematic_ignore_areas"),
            "ignored_dotted_green_segment_count": layer_summary.get(
                "ignored_dotted_green_segment_count"
            ),
            "wire_link_dotted_green_segment_count": layer_summary.get(
                "wire_link_dotted_green_segment_count"
            ),
            "wire_link_synthetic_segment_count": layer_summary.get(
                "wire_link_synthetic_segment_count"
            ),
            "marker_count": layer_summary.get("marker_count"),
            "wire_group_count": sum(1 for group in groups if group["kind"] == "wire"),
            "bus_group_count": sum(1 for group in groups if group["kind"] == "bus_graphic"),
            "pin_candidate_count": len(pin_candidates),
            "pin_net_candidate_count": len(pin_rows),
            "text_net_candidate_count": len(text_rows),
            "bus_tap_candidate_count": len(bus_taps),
            "bus_tap_labeled_count": sum(
                1 for tap in bus_taps if str(tap.get("inferred_signal_label") or "")
            ),
            "static_connector_mate_count": len(static_connector_mates),
            "logical_net_count": len(logical_nets),
            "logical_net_multi_group_count": sum(
                1 for net in logical_nets if int(net.get("group_count") or 0) > 1
            ),
            "logical_net_le_one_pin_count": sum(
                1 for net in logical_nets if int(net.get("pin_count") or 0) <= 1
            ),
            "schematic_symbol_count": len(schematic_symbols),
            "component_symbol_shape_count": len(component_symbol_shapes),
            "trace_cut_symbol_count": sum(
                1 for symbol in schematic_symbols if symbol.get("symbol_type") == "trace_cut"
            ),
            "capacitor_symbol_count": sum(
                1 for symbol in schematic_symbols if symbol.get("symbol_type") == "capacitor"
            ),
            "trace_cut_closed_count": sum(
                1
                for symbol in schematic_symbols
                if symbol.get("symbol_type") == "trace_cut" and symbol.get("state") == "closed"
            ),
            "cache_board_capacitor_symbol_count": sum(
                1
                for symbol in schematic_symbols
                if symbol.get("detection_source") == "cache_board_vector_symbol"
                and symbol.get("symbol_type") == "capacitor"
            ),
            "cache_board_trace_cut_symbol_count": sum(
                1
                for symbol in schematic_symbols
                if symbol.get("detection_source") == "cache_board_vector_symbol"
                and symbol.get("symbol_type") == "trace_cut"
            ),
            "cache_board_trace_cut_closed_count": sum(
                1
                for symbol in schematic_symbols
                if symbol.get("detection_source") == "cache_board_vector_symbol"
                and symbol.get("symbol_type") == "trace_cut"
                and symbol.get("state") == "closed"
            ),
            "cache_board_trace_cut_open_count": sum(
                1
                for symbol in schematic_symbols
                if symbol.get("detection_source") == "cache_board_vector_symbol"
                and symbol.get("symbol_type") == "trace_cut"
                and symbol.get("state") == "open"
            ),
            "bus_tap_status_counts": bus_tap_status_counts,
            "crossing_candidate_count": len(crossings),
        },
        "groups": groups,
        "segments": segment_rows,
        "components": component_rows,
        "component_symbol_shapes": component_symbol_shapes,
        "schematic_symbols": schematic_symbols,
        "bus_tap_candidates": bus_taps,
        "static_connector_mates": static_connector_mates,
        "logical_nets": logical_nets,
        "generated_from": "tools/dry_run_extract_schematic_nets.py",
    }
    SCHEMATIC_NET_DRY_RUN_CACHE.clear()
    SCHEMATIC_NET_DRY_RUN_CACHE["cache_key"] = cache_key
    SCHEMATIC_NET_DRY_RUN_CACHE["payload"] = payload
    log_event(
        "schematic net dry-run build finished",
        elapsed_ms=round((perf_counter() - build_started) * 1000, 2),
        groups=len(groups),
        segments=len(segment_rows),
        logical_nets=len(logical_nets),
    )
    store_schematic_net_dry_run_disk_cache(cache_key, payload)
    return payload


def workbench_api_payload(db_path: Path, path: str) -> tuple[dict[str, object], int]:
    """Build read responses through the same routes at startup and on demand."""
    parsed = urlparse(path)
    if parsed.path == "/api/repair-guide":
        return repair_guide_payload(), HTTPStatus.OK
    if parsed.path == "/api/v1" or parsed.path.startswith("/api/v1/"):
        return api_v1_payload(db_path, path)
    if parsed.path == "/api/components":
        query_params = parse_qs(parsed.query)
        return {
            "components": component_rows(
                db_path,
                include_understanding=include_understanding_payload(query_params),
                include_drafts=include_understanding_drafts(query_params),
            )
        }, HTTPStatus.OK
    if parsed.path == "/api/component-pins":
        return {"component_pins": component_pin_rows(db_path)}, HTTPStatus.OK
    if parsed.path == "/api/board-photos":
        return {
            "board_photos": query_rows(
                db_path, "SELECT * FROM v_board_photos ORDER BY photo_id"
            )
        }, HTTPStatus.OK
    if parsed.path == "/api/component-photo-assignments":
        return {
            "assignments": query_rows(
                db_path,
                """
                SELECT
                  c.refdes,
                  cpa.photo_id,
                  bp.view_name,
                  cpa.confidence,
                  cpa.source_kind,
                  cpa.status
                FROM component_photo_assignments AS cpa
                INNER JOIN components AS c ON cpa.component_id = c.component_id
                INNER JOIN v_component_refdes_sort AS crs ON c.component_id = crs.component_id
                INNER JOIN board_photos AS bp ON cpa.photo_id = bp.photo_id
                WHERE cpa.status = 'active'
                ORDER BY
                  bp.photo_id,
                  crs.refdes_sort_prefix,
                  crs.refdes_sort_has_number,
                  crs.refdes_sort_number,
                  c.refdes
                """,
            )
        }, HTTPStatus.OK
    if parsed.path == "/api/component-photo-positions":
        return {
            "positions": query_rows(
                db_path,
                """
                SELECT
                  refdes,
                  category,
                  family_or_type,
                  photo_id,
                  view_name,
                  local_path,
                  width_px,
                  height_px,
                  x,
                  y,
                  bbox_x1,
                  bbox_y1,
                  bbox_x2,
                  bbox_y2,
                  bbox_x1_px,
                  bbox_y1_px,
                  bbox_x2_px,
                  bbox_y2_px,
                  confidence,
                  source_kind,
                  visual_geometry_source,
                  photo_pin_count,
                  calibration_count
                FROM v_component_photo_visual_positions
                ORDER BY
                  refdes_sort_prefix,
                  refdes_sort_has_number,
                  refdes_sort_number,
                  refdes,
                  photo_id
                """,
            )
        }, HTTPStatus.OK
    if parsed.path == "/api/component-photo-pin1-positions":
        return {
            "positions": query_rows(
                db_path,
                """
                SELECT
                  cppp.refdes,
                  cppp.category,
                  cppp.photo_id,
                  cppp.view_name,
                  cppp.x,
                  cppp.y,
                  cppp.anchor,
                  cppp.body_width_px,
                  cppp.body_height_px,
                  cppp.confidence,
                  cppp.source_kind,
                  cppp.derivation_method
                FROM v_component_photo_pin1_positions AS cppp
                INNER JOIN components AS c ON cppp.refdes = c.refdes
                INNER JOIN v_component_refdes_sort AS crs ON c.component_id = crs.component_id
                ORDER BY
                  crs.refdes_sort_prefix,
                  crs.refdes_sort_has_number,
                  crs.refdes_sort_number,
                  cppp.refdes,
                  cppp.photo_id
                """,
            )
        }, HTTPStatus.OK
    if parsed.path == "/api/component-photo-pin-positions":
        query_params = parse_qs(parsed.query)
        refdes = query_param(query_params, "refdes", "component") or None
        pin_number = query_param(query_params, "pin_number", "pin") or None
        photo_value = query_param(query_params, "photo_id", "photo")
        photo_id = int(number_value(photo_value, 0)) if photo_value else None
        return {
            "schema": "twgs-component-photo-pin-positions-v1",
            "positions": component_photo_pin_position_rows(
                db_path,
                refdes=refdes,
                pin_number=pin_number,
                photo_id=photo_id,
            ),
        }, HTTPStatus.OK
    if parsed.path == "/api/component-pin1-orientations":
        return {
            "orientations": query_rows(
                db_path,
                """
                SELECT
                  c.refdes,
                  cpo.reference_photo_id,
                  cpo.horizontal_position,
                  cpo.vertical_position,
                  cpo.numbering_direction,
                  cpo.confidence,
                  cpo.source_kind
                FROM component_pin1_orientation AS cpo
                INNER JOIN components AS c ON cpo.component_id = c.component_id
                INNER JOIN v_component_refdes_sort AS crs ON c.component_id = crs.component_id
                ORDER BY
                  crs.refdes_sort_prefix,
                  crs.refdes_sort_has_number,
                  crs.refdes_sort_number,
                  c.refdes
                """,
            )
        }, HTTPStatus.OK
    if parsed.path == "/api/component-schematic-positions":
        return {
            "positions": query_rows(
                db_path,
                """
                SELECT
                  c.refdes,
                  c.component_id,
                  csp.schematic_page_id,
                  csp.occurrence_index,
                  csp.x,
                  csp.y,
                  csp.bbox_x1,
                  csp.bbox_y1,
                  csp.bbox_x2,
                  csp.bbox_y2,
                  csp.source_kind,
                  csp.confidence,
                  csp.notes
                FROM component_schematic_positions AS csp
                INNER JOIN components AS c ON csp.component_id = c.component_id
                INNER JOIN v_component_refdes_sort AS crs ON c.component_id = crs.component_id
                ORDER BY
                  crs.refdes_sort_prefix,
                  crs.refdes_sort_has_number,
                  crs.refdes_sort_number,
                  c.refdes,
                  csp.occurrence_index
                """,
            )
        }, HTTPStatus.OK
    if parsed.path == "/api/nets":
        query_params = parse_qs(parsed.query)
        return {
            "nets": net_rows_with_participants(
                db_path,
                include_understanding=include_understanding_payload(query_params),
                include_drafts=include_understanding_drafts(query_params),
            )
        }, HTTPStatus.OK
    if parsed.path == "/api/schematic-net-dry-run":
        return schematic_net_dry_run_payload(db_path), HTTPStatus.OK
    return {"error": "not found"}, HTTPStatus.NOT_FOUND


# Only these exact requests from load() and the schematic viewer are shared.
# Status, filtered queries, developer tools and MCP always run live.
STARTUP_PATHS = (
    "/api/components?include_understanding=0",
    "/api/component-pins",
    "/api/board-photos",
    "/api/component-photo-assignments",
    "/api/component-photo-positions",
    "/api/component-photo-pin1-positions",
    "/api/component-photo-pin-positions",
    "/api/component-pin1-orientations",
    "/api/component-schematic-positions",
    "/api/nets?include_understanding=0",
    "/api/v1/understanding?include_drafts=1",
    "/api/repair-guide",
    "/api/v1/help",
    "/api/schematic-net-dry-run",
)


def file_version(path: Path) -> tuple[int, int, int] | None:
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return stat.st_ino, stat.st_mtime_ns, stat.st_size


class StartupResponses:
    """Keep immutable JSON bytes in this server process until an input changes."""

    def __init__(self, db_path: Path) -> None:
        from tools import dry_run_extract_schematic_nets as net_dry_run

        inputs = (
            db_path,
            Path(f"{db_path}-wal"),
            REPAIR_GUIDE_JSON,
            net_dry_run.DEFAULT_INPUT,
            net_dry_run.DEFAULT_DERIVED_LAYERED_INPUT,
            net_dry_run.DEFAULT_EXTRACTION_CONFIG,
        )
        self.versions = {path: file_version(path) for path in inputs}
        self.bodies: dict[str, PreparedBody] = {}

    def get(self, path: str) -> PreparedBody | None:
        body = self.bodies.get(path)
        if body is not None and any(
            file_version(source) != version for source, version in self.versions.items()
        ):
            return None
        return body


def prewarm_runtime_caches(db_path: Path = DEFAULT_DB) -> StartupResponses:
    """Prepare the first page and schematic before the HTTP server accepts traffic."""
    started = perf_counter()
    log_event("runtime cache prewarm started", cache_dir=display_path(runtime_cache_dir()))
    responses = StartupResponses(db_path)
    if load_footprint_artifact() is not None:
        file_sha256(db_path)
    for path in STARTUP_PATHS:
        request_started = perf_counter()
        payload, status = workbench_api_payload(db_path, path)
        if status != HTTPStatus.OK:
            raise RuntimeError(f"Startup request {path} returned HTTP {status}")
        responses.bodies[path] = PreparedBody.of(json_bytes(payload, compact=True))
        if truthy(os.environ.get("TWGS_REQUEST_TIMING", "0")):
            log_event(
                "api response prepared",
                path=path,
                elapsed_ms=round((perf_counter() - request_started) * 1000, 2),
                size_bytes=responses.bodies[path].size,
            )
    log_event(
        "runtime cache prewarm finished",
        elapsed_ms=round((perf_counter() - started) * 1000, 2),
        responses=len(responses.bodies),
        size_bytes=sum(body.size for body in responses.bodies.values()),
        compressed_bytes=sum(len(body.compressed) for body in responses.bodies.values()),
    )
    return responses


class WorkbenchHandler(BaseHTTPRequestHandler):
    db_path = DEFAULT_DB
    # Browsers reuse a connection, and Chromium its stored copies, only with HTTP/1.1.
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True
    timeout = 60

    def end_headers(self) -> None:
        # Some POST requests are refused without reading their body. What is left of it must not
        # be taken for the next request.
        if self.command == "POST":
            self.send_header("Connection", "close")
        super().end_headers()

    def log_message(self, fmt: str, *args: object) -> None:
        if not getattr(self.server, "quiet", False):
            super().log_message(fmt, *args)

    def request_timing_path(self, path: str) -> str:
        if not path.startswith("/api/") and path != "/api/v1":
            return ""
        if not getattr(self.server, "request_timing", False):
            return ""
        seen = getattr(self.server, "timed_api_paths", set())
        if path in seen:
            return ""
        seen.add(path)
        self.server.timed_api_paths = seen  # type: ignore[attr-defined]
        return path

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if database_readonly() and parsed.path.startswith(
            ("/api/dev/", "/photo-clicker", "/pin-clicker", "/plcc-clicker")
        ):
            json_response(self, {"error": "not found"}, status=HTTPStatus.NOT_FOUND)
            return
        request_started = perf_counter()
        timing_path = self.request_timing_path(parsed.path)
        if timing_path:
            log_event("api request started", path=timing_path)
        try:
            if parsed.path == "/":
                html_response(self, INDEX_HTML)
                return
            if parsed.path == "/robots.txt":
                text_response(
                    self,
                    ROBOTS_TXT,
                    content_type="text/plain; charset=utf-8",
                )
                return
            if parsed.path == "/pin-clicker" or parsed.path.startswith("/pin-clicker/"):
                if not PIN_CLICKER_HTML:
                    json_response(
                        self,
                        {"error": "pin clicker page is not installed"},
                        status=HTTPStatus.NOT_FOUND,
                    )
                    return
                html_response(self, PIN_CLICKER_HTML)
                return
            if parsed.path == "/photo-clicker" or parsed.path.startswith("/photo-clicker/"):
                if not PHOTO_CLICKER_HTML:
                    json_response(
                        self,
                        {"error": "photo clicker page is not installed"},
                        status=HTTPStatus.NOT_FOUND,
                    )
                    return
                html_response(self, PHOTO_CLICKER_HTML)
                return
            if parsed.path == "/plcc-clicker" or parsed.path.startswith("/plcc-clicker/"):
                if not PLCC_CLICKER_HTML:
                    json_response(
                        self,
                        {"error": "PLCC clicker page is not installed"},
                        status=HTTPStatus.NOT_FOUND,
                    )
                    return
                html_response(self, PLCC_CLICKER_HTML)
                return
            if parsed.path == "/debug/widget":
                query_params = parse_qs(parsed.query)
                has_explicit_visual_target = any(
                    key in query_params for key in ("component", "pin", "net")
                )
                default_visual_query = (
                    {"component": ["U29"], "pin": ["U29.18"], "net": ["TWGS_PH2"]}
                    if not has_explicit_visual_target
                    else {"component": [], "pin": [], "net": []}
                )
                visual_query = {
                    "component": query_params.get("component") or default_visual_query["component"],
                    "pin": query_params.get("pin") or default_visual_query["pin"],
                    "net": query_params.get("net") or default_visual_query["net"],
                }
                visual_path = f"/api/v1/visual-targets?{urlencode(visual_query, doseq=True)}"
                payload, status = api_v1_payload(self.db_path, visual_path)
                if status >= HTTPStatus.BAD_REQUEST:
                    json_response(self, payload, status=status)
                    return
                public_base_url = os.environ.get("TWGS_PUBLIC_BASE_URL", "").strip().rstrip("/")
                forwarded_proto = (
                    self.headers.get("X-Forwarded-Proto", "http").split(",", 1)[0].strip() or "http"
                )
                base_url = (
                    public_base_url
                    or f"{forwarded_proto}://{self.headers.get('Host', '127.0.0.1')}"
                )
                if isinstance(payload, dict):
                    payload["summary"] = "Browser debug widget"
                    payload["workbench_url"] = base_url
                    payload["widget_uri"] = twgs_mcp_server.WIDGET_URI
                    payload["widget_version"] = twgs_mcp_server.WIDGET_DISPLAY_VERSION
                    view = (query_params.get("view") or [""])[-1].strip().lower()
                    if view in {"components", "nets", "schematic", "photo"}:
                        payload["initial_view"] = view
                    twgs_mcp_server.add_accessible_measurement_targets(payload)
                    twgs_mcp_server.add_widget_workbench_route(payload)
                html_response(self, twgs_mcp_server.widget_debug_html(payload))
                return
            if parsed.path.startswith("/assets/"):
                asset_response(self, parsed.path)
                return
            if parsed.path in MCP_PATHS:
                self.send_response(HTTPStatus.METHOD_NOT_ALLOWED)
                send_no_cache_headers(self)
                self.send_header("Allow", "POST")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if parsed.path == "/api/status":
                json_response(self, app_status_payload(self.db_path))
                return
            if parsed.path == "/api/dev/photo-pin-clicker/queue":
                query_params = parse_qs(parsed.query)
                photo_id = int(number_value((query_params.get("photo_id") or ["1"])[0], 1))
                refdes = str((query_params.get("refdes") or [""])[0])
                json_response(self, photo_pin_clicker_queue_payload(self.db_path, photo_id, refdes))
                return
            if parsed.path == "/api/dev/photo-pin-clicker/clicks":
                json_response(self, photo_pin_clicker_clicks_response())
                return
            if parsed.path == "/api/dev/photo-component-clicker/queue":
                query_params = parse_qs(parsed.query)
                photo_id = int(number_value((query_params.get("photo_id") or ["5"])[0], 5))
                json_response(self, photo_component_clicker_queue_payload(self.db_path, photo_id))
                return
            if parsed.path == "/api/dev/photo-component-clicker/clicks":
                json_response(self, photo_component_clicker_clicks_response())
                return
            if parsed.path == "/api/dev/plcc-clicker/queue":
                query_params = parse_qs(parsed.query)
                photo_id = int(number_value((query_params.get("photo_id") or ["1"])[0], 1))
                json_response(self, plcc_edge_clicker_queue_payload(self.db_path, photo_id))
                return
            if parsed.path == "/api/dev/plcc-clicker/clicks":
                json_response(self, plcc_edge_clicker_clicks_response())
                return
            startup = getattr(self.server, "startup_responses", None)
            body = startup.get(self.path) if startup is not None else None
            if body is not None:
                send_json_bytes(self, body)
                return
            payload, status = workbench_api_payload(self.db_path, self.path)
            json_response(
                self,
                payload,
                status=status,
                compact=self.path in STARTUP_PATHS or parsed.path == "/api/schematic-net-dry-run",
            )
        except (
            BrokenPipeError,
            ConnectionResetError,
        ):  # pragma: no cover - client closed connection
            return
        except Exception as exc:  # pragma: no cover - HTTP safety net
            self.close_connection = True
            json_response(self, {"error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
        finally:
            if timing_path:
                log_event(
                    "api request finished",
                    path=timing_path,
                    elapsed_ms=round((perf_counter() - request_started) * 1000, 2),
                )

    def do_HEAD(self) -> None:
        parsed = urlparse(self.path)
        try:
            if parsed.path == "/":
                head_response(self, "text/html; charset=utf-8", len(INDEX_HTML.encode("utf-8")))
                return
            if parsed.path == "/robots.txt":
                robots = ROBOTS_TXT.encode("utf-8")
                head_response(self, "text/plain; charset=utf-8", len(robots))
                return
            if parsed.path.startswith("/assets/"):
                relative = unquote(parsed.path.removeprefix("/assets/"))
                if relative == HEAVY_SCHEMATIC_ASSET and is_chatgpt_widget_request(self):
                    location = f"/assets/{WIDGET_SCHEMATIC_PREVIEW}?v={twgs_mcp_server.WIDGET_ASSET_VERSION}"
                    self.send_response(HTTPStatus.FOUND)
                    send_no_cache_headers(self)
                    send_cross_origin_asset_headers(self)
                    self.send_header("Location", location)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                asset_path = safe_asset_path(relative)
                if asset_path is None:
                    head_response(self, "application/json; charset=utf-8", 0, HTTPStatus.NOT_FOUND)
                    return
                content_type = asset_content_type(asset_path)
                body = asset_body(asset_path, content_type)
                etag = body.etag if isinstance(body, PreparedBody) else body_etag(body)
                self.send_response(HTTPStatus.OK)
                send_revalidate_headers(self, etag)
                send_cross_origin_asset_headers(self)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(asset_path.stat().st_size))
                self.end_headers()
                return
            if parsed.path == "/api/status":
                payload = json.dumps(
                    app_status_payload(self.db_path), ensure_ascii=False, indent=2
                ).encode("utf-8")
                head_response(self, "application/json; charset=utf-8", len(payload))
                return
            head_response(self, "application/json; charset=utf-8", 0, HTTPStatus.NOT_FOUND)
        except Exception as exc:  # pragma: no cover - HTTP safety net
            payload = json.dumps({"error": str(exc)}, ensure_ascii=False, indent=2).encode("utf-8")
            head_response(
                self,
                "application/json; charset=utf-8",
                len(payload),
                HTTPStatus.INTERNAL_SERVER_ERROR,
            )

    def do_OPTIONS(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path.startswith("/assets/"):
            self.send_response(HTTPStatus.NO_CONTENT)
            send_no_cache_headers(self)
            send_cross_origin_asset_headers(self)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if parsed.path == "/api/v1/widget-log":
            self.send_response(HTTPStatus.NO_CONTENT)
            send_no_cache_headers(self)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if parsed.path in MCP_PATHS:
            self.send_response(HTTPStatus.NO_CONTENT)
            send_no_cache_headers(self)
            send_cross_origin_mcp_headers(self)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if parsed.path.startswith("/api/"):
            self.send_response(HTTPStatus.NO_CONTENT)
            send_no_cache_headers(self)
            send_cross_origin_api_headers(self)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(HTTPStatus.METHOD_NOT_ALLOWED)
        send_no_cache_headers(self)
        self.send_header("Allow", "GET, HEAD, POST")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if database_readonly() and parsed.path.startswith("/api/dev/"):
            json_response(self, {"error": "not found"}, status=HTTPStatus.NOT_FOUND)
            return
        if parsed.path == "/api/v1/widget-log":
            widget_log_response(self)
            return
        if parsed.path in MCP_PATHS:
            mcp_post_response(self, self.db_path)
            return
        store_click = {
            "/api/dev/photo-pin-clicker/click": photo_pin_clicker_store_click,
            "/api/dev/photo-component-clicker/click": photo_component_clicker_store_click,
            "/api/dev/plcc-clicker/click": plcc_edge_clicker_store_click,
        }.get(parsed.path)
        if store_click is not None:
            # Another website open in the same browser must not change the positions.
            if not mcp_origin_allowed(self):
                json_response(
                    self, {"error": "origin not allowed"}, status=HTTPStatus.FORBIDDEN
                )
                return
            try:
                length = min(
                    max(int(self.headers.get("Content-Length") or "0"), 0), 16384
                )
                payload = (
                    json.loads(self.rfile.read(length).decode("utf-8"))
                    if length
                    else {}
                )
                if not isinstance(payload, dict):
                    raise ValueError("JSON object required")
                click = store_click(self.db_path, payload)
            except ValueError as error:  # also covers invalid JSON and invalid UTF-8
                json_response(
                    self, {"error": str(error)}, status=HTTPStatus.BAD_REQUEST
                )
                return
            json_response(self, {"ok": True, "click": click})
            return
        json_response(
            self,
            {"error": "TWGS Workbench web UI is read-only; database mutations are disabled"},
            status=HTTPStatus.METHOD_NOT_ALLOWED,
        )


def check_db(db_path: Path) -> int:
    payload = status_payload(db_path)
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0 if payload["foreign_key_ok"] else 1


def run_server(host: str, port: int, db_path: Path, quiet: bool) -> int:
    log_event(
        "app process started", db_path=db_path, readonly=int(database_readonly()), quiet=int(quiet)
    )
    db_started = perf_counter()
    log_event("database startup check started", db_path=db_path)
    payload = status_payload(db_path)
    log_event(
        "database startup check finished",
        elapsed_ms=round((perf_counter() - db_started) * 1000, 2),
        schema=payload.get("schema", {}).get("version")
        if isinstance(payload.get("schema"), dict)
        else "",
        foreign_key_ok=payload["foreign_key_ok"],
        components=payload.get("counts", {}).get("components")
        if isinstance(payload.get("counts"), dict)
        else "",
        nets=payload.get("counts", {}).get("nets")
        if isinstance(payload.get("counts"), dict)
        else "",
    )
    if not payload["foreign_key_ok"]:
        raise RuntimeError(f"Database foreign key check failed for {db_path}")
    warn_if_kicad_footprints_missing()
    startup_responses = None
    if truthy(os.environ.get("TWGS_PREWARM_CACHES", "1")):
        startup_responses = prewarm_runtime_caches(db_path)
    else:
        log_event("runtime cache prewarm skipped", reason="TWGS_PREWARM_CACHES")
    WorkbenchHandler.db_path = db_path
    server = ThreadingHTTPServer((host, port), WorkbenchHandler)
    server.startup_responses = startup_responses  # type: ignore[attr-defined]
    server.quiet = quiet  # type: ignore[attr-defined]
    server.request_timing = truthy(os.environ.get("TWGS_REQUEST_TIMING", "0"))  # type: ignore[attr-defined]
    server.timed_api_paths = set()  # type: ignore[attr-defined]
    log_event(
        "http server listening",
        url=f"http://{host}:{server.server_port}",
        db_path=db_path,
        request_timing=int(server.request_timing),  # type: ignore[attr-defined]
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log_event("stopping workbench app")
    finally:
        server.server_close()
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the SQLite-first TWGS workbench.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="SQLite database path")
    parser.add_argument("--host", default="127.0.0.1", help="HTTP bind host")
    parser.add_argument("--port", type=int, default=8080, help="HTTP bind port")
    parser.add_argument(
        "--check-db", action="store_true", help="check the database and print status JSON"
    )
    parser.add_argument("--quiet", action="store_true", help="suppress request logging")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    db_path = args.db if args.db.is_absolute() else (Path.cwd() / args.db)
    if not db_path.is_file():
        raise SystemExit("Workbench database missing. Run python tools/build_workbench.py first.")
    if args.check_db:
        return check_db(db_path)
    return run_server(args.host, args.port, db_path, args.quiet)


if __name__ == "__main__":
    raise SystemExit(main())
