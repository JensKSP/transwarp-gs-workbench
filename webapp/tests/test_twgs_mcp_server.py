from __future__ import annotations

import argparse
import inspect
import io
import json
import unittest
from unittest import mock
from urllib.request import Request

from tools import twgs_mcp_server
from webapp import __version__


class FakeResponse:
    def __init__(self, payload: dict[str, object]) -> None:
        self.payload = payload

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def read(self) -> bytes:
        return json.dumps(self.payload).encode("utf-8")


class FakeFetcher:
    def __init__(self) -> None:
        self.urls: list[str] = []

    def __call__(self, request: Request, _timeout: float) -> FakeResponse:
        url = request.full_url
        self.urls.append(url)
        if url.endswith("/api/status"):
            return FakeResponse({"foreign_key_ok": True})
        if url.endswith("/api/v1"):
            return FakeResponse(
                {
                    "name": "TWGS Workbench REST API",
                    "version": 1,
                    "endpoints": [
                        "/api/v1/visual-targets",
                        "/api/v1/understanding",
                        "/api/v1/swapability",
                    ],
                }
            )
        if url.endswith("/api/v1/help"):
            return FakeResponse({"openapi": "3.1.0"})
        if "/api/v1/swapability" in url:
            return FakeResponse(
                {
                    "schema": "twgs-workbench-swapability-v1",
                    "components": [{"refdes": "U29", "swapability": "socketed"}],
                }
            )
        if "/api/v1/understanding" in url:
            return FakeResponse(
                {
                    "schema": "twgs-understanding-v1",
                    "understanding": [{"target_kind": "component", "title": "GAL2 timing role"}],
                }
            )
        if "/api/v1/components/U29/pins/18" in url:
            return FakeResponse({"pin": {"refdes": "U29", "pin_number": "18"}})
        if url.endswith("/api/v1/components/U29"):
            return FakeResponse({"component": {"refdes": "U29"}})
        if url.endswith("/api/v1/nets/TWGS_PH2"):
            return FakeResponse({"net": {"display_name": "TWGS_PH2"}})
        if url.endswith("/api/v1/power-rails/GND"):
            return FakeResponse({"power_rail": {"rail": "GND", "pins": ["J1.40", "U2.8"]}})
        if url.endswith("/api/v1/buses"):
            return FakeResponse({"buses": []})
        if url.endswith("/api/v1/nets"):
            return FakeResponse({"nets": []})
        if "/api/v1/visual-targets" in url:
            refdes = "U59" if "component=U59" in url else "U29"
            return FakeResponse(
                {
                    "targets": [
                        {
                            "kind": "component",
                            "refdes": refdes,
                            "deep_links": {
                                "primary": f"/#tab=schematic&schematic={refdes}",
                                "component": f"/#tab=tables&table=components&component={refdes}",
                                "photo": f"/#tab=photos&photo=1&component={refdes}",
                                "schematic": f"/#tab=schematic&schematic={refdes}",
                            },
                        }
                    ]
                }
            )
        return FakeResponse({"url": url})


class TwgsMcpServerTest(unittest.TestCase):
    def client(self) -> tuple[twgs_mcp_server.WorkbenchClient, FakeFetcher]:
        fetcher = FakeFetcher()
        return (
            twgs_mcp_server.WorkbenchClient(
                "http://workbench.example",
                timeout=1.0,
                fetcher=fetcher,
            ),
            fetcher,
        )

    def test_tool_manifest_is_read_only_and_lists_expected_tools(self) -> None:
        payload = twgs_mcp_server.list_tools_payload()

        self.assertEqual(payload["schema"], "twgs-connector-tools-v1")
        self.assertEqual(payload["mode"], "read-only")
        tools = {tool["name"]: tool for tool in payload["tools"]}
        self.assertEqual(payload["tools"][0]["name"], "show_twgs_workbench")
        self.assertEqual(
            set(tools),
            {
                "show_twgs_workbench",
                "get_api_help",
                "get_component",
                "get_swappable_parts",
                "get_pin",
                "get_net",
                "get_power_rail",
                "get_understanding",
                "get_visual_targets",
                "open_workbench_widget",
                "open_workbench_widget_v21_natural",
                "open_workbench_widget_v22_vector",
                "open_workbench_widget_v23_overview",
                "open_workbench_widget_v24_light",
                "open_workbench_widget_v25_workbench",
                "open_workbench_widget_v26_native",
                "open_workbench_widget_v27_shared_markers",
            },
        )
        self.assertTrue(all(tool["read_only"] for tool in tools.values()))
        self.assertIn("refdes", tools["get_component"]["input_schema"]["required"])
        self.assertIn("easy_only", tools["get_swappable_parts"]["input_schema"]["properties"])
        self.assertIn("rail", tools["get_power_rail"]["input_schema"]["required"])
        self.assertEqual(
            tools["show_twgs_workbench"]["_meta"]["openai/outputTemplate"],
            twgs_mcp_server.WIDGET_URI,
        )

    def test_call_tool_uses_documented_rest_paths(self) -> None:
        client, fetcher = self.client()

        self.assertEqual(
            twgs_mcp_server.call_tool(client, "get_component", {"refdes": "U29"}),
            {"component": {"refdes": "U29"}},
        )
        self.assertEqual(
            twgs_mcp_server.call_tool(
                client,
                "get_pin",
                {"refdes": "U29", "pin_number": "18"},
            ),
            {"pin": {"refdes": "U29", "pin_number": "18"}},
        )
        self.assertEqual(
            twgs_mcp_server.call_tool(client, "get_net", {"identifier": "TWGS_PH2"}),
            {"net": {"display_name": "TWGS_PH2"}},
        )
        self.assertEqual(
            twgs_mcp_server.call_tool(client, "get_power_rail", {"rail": "GND"}),
            {"power_rail": {"rail": "GND", "pins": ["J1.40", "U2.8"]}},
        )
        self.assertEqual(
            twgs_mcp_server.call_tool(
                client,
                "get_understanding",
                {"target_kind": "component", "identifier": "U29"},
            ),
            {
                "schema": "twgs-understanding-v1",
                "understanding": [{"target_kind": "component", "title": "GAL2 timing role"}],
            },
        )
        self.assertEqual(
            twgs_mcp_server.call_tool(
                client,
                "get_swappable_parts",
                {"refdes": "U29", "easy_only": True},
            ),
            {
                "schema": "twgs-workbench-swapability-v1",
                "components": [{"refdes": "U29", "swapability": "socketed"}],
            },
        )

        self.assertIn("http://workbench.example/api/v1/components/U29", fetcher.urls)
        self.assertIn("http://workbench.example/api/v1/components/U29/pins/18", fetcher.urls)
        self.assertIn("http://workbench.example/api/v1/nets/TWGS_PH2", fetcher.urls)
        self.assertIn("http://workbench.example/api/v1/power-rails/GND", fetcher.urls)
        self.assertIn(
            "http://workbench.example/api/v1/understanding?target_kind=component&identifier=U29",
            fetcher.urls,
        )
        self.assertIn(
            "http://workbench.example/api/v1/swapability?refdes=U29&easy_only=1",
            fetcher.urls,
        )

    def test_visual_target_tool_accepts_repeated_target_lists(self) -> None:
        client, fetcher = self.client()

        payload = twgs_mcp_server.call_tool(
            client,
            "get_visual_targets",
            {
                "component": ["U29", "U31"],
                "pin": "U29.18",
                "net": ["TWGS_PH2", "CPU_PH2"],
            },
        )

        self.assertEqual(payload["targets"][0]["kind"], "component")
        self.assertIn(
            "http://workbench.example/api/v1/visual-targets?component=U29&component=U31&pin=U29.18&net=TWGS_PH2&net=CPU_PH2",
            fetcher.urls,
        )

    def test_check_payload_reports_visual_target_support(self) -> None:
        client, _fetcher = self.client()

        payload = twgs_mcp_server.check_payload(client)

        self.assertEqual(payload["schema"], "twgs-connector-check-v1")
        self.assertEqual(payload["mode"], "read-only")
        self.assertTrue(payload["api_root"]["has_visual_targets"])
        self.assertTrue(payload["api_root"]["has_understanding"])
        self.assertTrue(payload["visual_targets_ok"])
        self.assertTrue(payload["understanding_ok"])

    def test_missing_required_tool_argument_is_an_error(self) -> None:
        client, _fetcher = self.client()

        with self.assertRaisesRegex(ValueError, "missing required argument: refdes"):
            twgs_mcp_server.call_tool(client, "get_component", {})

    def test_mcp_initialize_declares_read_only_tool_capability(self) -> None:
        client, _fetcher = self.client()

        response = twgs_mcp_server.handle_mcp_message(
            client,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "1"},
                },
            },
        )

        self.assertEqual(response["jsonrpc"], "2.0")
        self.assertEqual(response["id"], 1)
        self.assertEqual(response["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(response["result"]["serverInfo"]["version"], __version__)
        self.assertIn("tools", response["result"]["capabilities"])
        self.assertIn("resources", response["result"]["capabilities"])
        self.assertIn("Read-only", response["result"]["instructions"])
        self.assertIn("VISUAL REQUESTS", response["result"]["instructions"])
        self.assertIn("call show_twgs_workbench ONCE", response["result"]["instructions"])
        self.assertIn(
            "do NOT call get_component, get_pin, get_net", response["result"]["instructions"]
        )
        self.assertIn(
            "Do NOT build HTML artifacts, SVG diagrams, interactive widgets",
            response["result"]["instructions"],
        )
        self.assertIn("Use get_swappable_parts", response["result"]["instructions"])
        self.assertIn(
            "Main board - component side, cache installed",
            response["result"]["instructions"],
        )
        self.assertIn("Main board - solder side", response["result"]["instructions"])
        self.assertIn("how many usable scope channels", response["result"]["instructions"])
        self.assertIn("explain the diagnostic plan", response["result"]["instructions"])
        self.assertIn("exactly one measurement at a time", response["result"]["instructions"])
        self.assertIn("NO REPEAT MEASUREMENTS", response["result"]["instructions"])
        self.assertIn("baseline facts", response["result"]["instructions"])
        self.assertIn("state that reason explicitly", response["result"]["instructions"])

    def test_mcp_tools_list_uses_mcp_schema_names(self) -> None:
        client, _fetcher = self.client()

        response = twgs_mcp_server.handle_mcp_message(
            client,
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        )

        self.assertEqual(response["result"]["tools"][0]["name"], "show_twgs_workbench")
        tool = {row["name"]: row for row in response["result"]["tools"]}["get_visual_targets"]
        self.assertIn("inputSchema", tool)
        self.assertNotIn("input_schema", tool)
        self.assertTrue(tool["annotations"]["readOnlyHint"])

        widget_tool = {row["name"]: row for row in response["result"]["tools"]}[
            "show_twgs_workbench"
        ]
        self.assertEqual(widget_tool["_meta"]["ui"]["resourceUri"], twgs_mcp_server.WIDGET_URI)
        self.assertEqual(widget_tool["_meta"]["openai/outputTemplate"], twgs_mcp_server.WIDGET_URI)
        self.assertIn("accessible_measurement_targets", tool["description"])
        self.assertIn("cache-removed-main-board", tool["description"])
        self.assertIn("Do not ask the user to repeat", tool["description"])

    def test_mcp_tools_call_returns_structured_content_and_text_fallback(self) -> None:
        client, _fetcher = self.client()

        response = twgs_mcp_server.handle_mcp_message(
            client,
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "get_visual_targets",
                    "arguments": {"component": "U29"},
                },
            },
        )

        result = response["result"]
        self.assertFalse(result["isError"])
        self.assertEqual(result["structuredContent"]["targets"][0]["refdes"], "U29")
        rules = result["structuredContent"]["diagnostic_measurement_rules"]
        self.assertEqual(rules["allowed_physical_views"][0]["view_name"], "front")
        self.assertEqual(rules["allowed_physical_views"][1]["view_name"], "back")
        self.assertIn("first_measurement_equipment_gate", rules)
        self.assertIn("no_repeat_measurements", rules)
        self.assertIn("baseline facts", rules["no_repeat_measurements"])
        self.assertIn("state the reason explicitly", rules["no_repeat_measurements"])
        self.assertIn("step_by_step_workflow", rules)
        self.assertIn("exactly one measurement", rules["step_by_step_workflow"])
        self.assertEqual(result["content"][0]["type"], "text")
        self.assertIn('"targets"', result["content"][0]["text"])
        self.assertIn('"diagnostic_measurement_rules"', result["content"][0]["text"])

    def test_measurement_targets_prefer_front_and_suppress_disallowed_photos(self) -> None:
        payload = {
            "targets": [
                {
                    "kind": "component",
                    "refdes": "U29",
                    "positions": {
                        "photos": [
                            {
                                "view_name": "front_exposed",
                                "photo_id": 2,
                                "deep_link": "/front-open",
                            },
                            {"view_name": "back", "photo_id": 3, "deep_link": "/back"},
                            {"view_name": "front", "photo_id": 1, "deep_link": "/front"},
                        ],
                        "pin1": [
                            {"view_name": "front_exposed", "photo_id": 2},
                            {"view_name": "back", "photo_id": 3},
                            {"view_name": "front", "photo_id": 1},
                        ],
                    },
                    "deep_links": {"photo": "/front-open"},
                }
            ]
        }

        result = twgs_mcp_server.tool_result_payload(payload)
        structured = result["structuredContent"]

        self.assertEqual(
            structured["accessible_measurement_targets"][0]["selected_view_name"], "front"
        )
        self.assertEqual(structured["targets"][0]["deep_links"]["photo"], "/front")
        self.assertEqual(
            [row["view_name"] for row in structured["targets"][0]["positions"]["photos"]],
            ["front", "back"],
        )
        self.assertEqual(
            [row["view_name"] for row in structured["targets"][0]["positions"]["pin1"]],
            ["front", "back"],
        )

    def test_phrases_name_whole_nets_only(self) -> None:
        nets = [
            {"display_name": name}
            for name in ("A1", "A10", "GS_PH2", "TWGS_PH2", "~TWGS_PH2", "GS_PH2_EARLY", "U61-6_U63-4")
        ]
        for phrase, expected in {
            "show A10": ["A10"],
            "TWGS_PH2 in the schematic": ["TWGS_PH2"],
            "where is twgs ph2?": ["TWGS_PH2"],
            "~TWGS_PH2": ["~TWGS_PH2"],
            "GS_PH2_EARLY": ["GS_PH2_EARLY"],
            "A1 and GS_PH2": ["A1", "GS_PH2"],
            "net U61-6_U63-4": ["U61-6_U63-4"],
            "A100": [],
        }.items():
            with self.subTest(phrase=phrase):
                found = twgs_mcp_server.named_net_identifiers_for_phrase(nets, phrase)
                self.assertEqual(found, expected)
        self.assertEqual(twgs_mcp_server.power_rails_for_phrase("measure VCC, +5V, ground"), ["+5V", "GND"])
        for phrase in ("where is pin 13 of U20", "U20 pin 13", "U20.13"):
            with self.subTest(phrase=phrase):
                found = twgs_mcp_server.resolve_component_and_pin_phrases(phrase)
                self.assertEqual(found, ([], ["U20.13"]))

    def test_hidden_pin_gets_other_places_on_its_net(self) -> None:
        def photos(view: str) -> dict[str, object]:
            return {"photos": [{"view_name": view, "photo_id": 1, "deep_link": f"/{view}"}]}

        class Client:
            def get_json(self, path: str, params: dict[str, list[str]]) -> dict[str, object]:
                assert (path, params) == ("/api/v1/visual-targets", {"net": ["117"]})
                rows = [("U20", "13", "front_exposed"), ("U6", "13", "front"), ("U21", "8", "front_exposed")]
                return {
                    "targets": [
                        {
                            "component_targets": [
                                {"refdes": refdes, "label": refdes, "net_pin": pin, "positions": photos(view)}
                                for refdes, pin, view in rows
                            ]
                        }
                    ]
                }

        payload = {
            "targets": [
                {
                    "kind": "pin",
                    "refdes": "U20",
                    "pin_number": "13",
                    "net": {"net_id": 117},
                    "visual_component": {"refdes": "U20", "positions": photos("front_exposed")},
                }
            ]
        }
        twgs_mcp_server.add_same_net_components(Client(), payload)
        structured = twgs_mcp_server.tool_result_payload(payload)["structuredContent"]
        self.assertEqual(
            [(row["label"], row["direct_target"]) for row in structured["accessible_measurement_targets"]],
            [("U6.13", False)],
        )

    def test_debug_page_cannot_be_ended_by_its_data(self) -> None:
        page = twgs_mcp_server.widget_debug_html({"query": "</script><script>alert(1)"})
        self.assertNotIn("</script><script>alert(1)", page)
        self.assertIn("\\u003c/script>\\u003cscript>alert(1)", page)

    def test_measurement_targets_use_back_when_cache_installed_front_is_hidden(self) -> None:
        payload = {
            "targets": [
                {
                    "kind": "component",
                    "refdes": "J6",
                    "positions": {
                        "photos": [
                            {"view_name": "front_exposed", "photo_id": 2, "deep_link": "/j6-open"},
                            {"view_name": "back", "photo_id": 3, "deep_link": "/j6-back"},
                        ]
                    },
                    "deep_links": {"photo": "/j6-open"},
                }
            ]
        }

        result = twgs_mcp_server.tool_result_payload(payload)
        structured = result["structuredContent"]

        self.assertEqual(
            structured["accessible_measurement_targets"],
            [
                {
                    "label": "J6",
                    "kind": "component",
                    "direct_target": True,
                    "source": "requested_target",
                    "refdes": "J6",
                    "selected_view_name": "back",
                    "selected_photo_id": 3,
                    "deep_link": "/j6-back",
                    "selection_reason": "direct target on main-board solder side",
                }
            ],
        )
        self.assertEqual(structured["targets"][0]["deep_links"]["photo"], "/j6-back")
        self.assertEqual(
            [row["view_name"] for row in structured["targets"][0]["positions"]["photos"]],
            ["back"],
        )

    def test_mcp_widget_tool_returns_visual_targets_and_workbench_url(self) -> None:
        client, _fetcher = self.client()

        response = twgs_mcp_server.handle_mcp_message(
            client,
            {
                "jsonrpc": "2.0",
                "id": 33,
                "method": "tools/call",
                "params": {
                    "name": "show_twgs_workbench",
                    "arguments": {"component": "U29", "summary": "Show U29"},
                },
            },
        )

        result = response["result"]
        self.assertFalse(result["isError"])
        self.assertEqual(result["structuredContent"]["targets"][0]["refdes"], "U29")
        self.assertEqual(result["structuredContent"]["summary"], "Show U29")
        self.assertEqual(result["structuredContent"]["workbench_url"], "http://workbench.example")
        self.assertEqual(result["structuredContent"]["widget_uri"], twgs_mcp_server.WIDGET_URI)
        self.assertEqual(
            result["structuredContent"]["workbench_deep_link"],
            "/#tab=schematic&schematic=U29",
        )
        self.assertEqual(
            result["structuredContent"]["workbench_href"],
            "http://workbench.example/#tab=schematic&schematic=U29",
        )
        self.assertNotIn("footprint_targets", result["structuredContent"])
        self.assertNotIn("pin_photo_targets", result["structuredContent"])

    def test_mcp_widget_tool_sets_initial_view_and_direct_fetch_targets(self) -> None:
        class PinNetFetcher(FakeFetcher):
            def __call__(self, request: Request, _timeout: float) -> FakeResponse:
                url = request.full_url
                self.urls.append(url)
                if "/api/v1/visual-targets" in url:
                    return FakeResponse(
                        {
                            "targets": [
                                {
                                    "kind": "pin",
                                    "refdes": "U21",
                                    "pin_number": "3",
                                    "pin": {"refdes": "U21", "pin_number": "3"},
                                    "net": {"display_name": "DS6"},
                                    "visual_component": {"refdes": "U21"},
                                    "deep_links": {"photo": "/#tab=photos&photo=1&component=U21"},
                                },
                                {
                                    "kind": "net",
                                    "net_id": 86,
                                    "label": "CPU_PH2",
                                    "net": {"display_name": "CPU_PH2", "canonical_name": "CPU_PH2"},
                                    "deep_links": {"schematic_net": "/#tab=schematic&net=86"},
                                },
                            ]
                        }
                    )
                return super().__call__(request, _timeout)

        fetcher = PinNetFetcher()
        client = twgs_mcp_server.WorkbenchClient(
            "http://workbench.example",
            timeout=1.0,
            fetcher=fetcher,
        )

        payload = twgs_mcp_server.call_tool(
            client,
            "open_workbench_widget_v21_natural",
            {"pin": "U21.3", "net": "CPU_PH2", "view": "photo"},
        )

        self.assertEqual(payload["initial_view"], "photo")
        self.assertEqual(payload["workbench_deep_link"], "/#tab=photos&photo=1&component=U21")
        self.assertEqual(
            payload["workbench_href"],
            "http://workbench.example/#tab=photos&photo=1&component=U21",
        )
        self.assertNotIn("pin_photo_targets", payload)
        self.assertNotIn("scope_sample_targets", payload)

    def test_mcp_widget_tool_resolves_natural_component_pin_photo_request(self) -> None:
        class NaturalPinFetcher(FakeFetcher):
            def __call__(self, request: Request, _timeout: float) -> FakeResponse:
                url = request.full_url
                self.urls.append(url)
                if url.endswith("/api/v1/buses"):
                    return FakeResponse({"buses": []})
                if url.endswith("/api/v1/nets"):
                    return FakeResponse({"nets": []})
                if "/api/v1/visual-targets" in url:
                    return FakeResponse(
                        {
                            "targets": [
                                {
                                    "kind": "pin",
                                    "refdes": "U21",
                                    "pin_number": "3",
                                    "pin": {"refdes": "U21", "pin_number": "3"},
                                    "net": {"display_name": "DS6"},
                                    "deep_links": {"photo": "/#tab=photos&photo=1&component=U21"},
                                }
                            ]
                        }
                    )
                return super().__call__(request, _timeout)

        fetcher = NaturalPinFetcher()
        client = twgs_mcp_server.WorkbenchClient(
            "http://workbench.example", timeout=1.0, fetcher=fetcher
        )

        payload = twgs_mcp_server.call_tool(
            client,
            "open_workbench_widget_v21_natural",
            {"target": "Please show me U21 Pin 3 in the photo."},
        )

        self.assertEqual(payload["initial_view"], "photo")
        self.assertEqual(payload["resolved_targets"][0]["kind"], "component_or_pin")
        self.assertEqual(payload["resolved_targets"][0]["pins"], ["U21.3"])
        self.assertIn(
            "http://workbench.example/api/v1/visual-targets?pin=U21.3",
            fetcher.urls,
        )
        self.assertEqual(payload["workbench_deep_link"], "/#tab=photos&photo=1&component=U21")
        self.assertNotIn("pin_photo_targets", payload)

    def test_mcp_widget_tool_resolves_component_information_request_to_overview(self) -> None:
        client, fetcher = self.client()

        payload = twgs_mcp_server.call_tool(
            client,
            "show_twgs_workbench",
            {"target": "Please use TWFS-Workbench Dev to show me information about U59"},
        )

        self.assertEqual(payload["initial_view"], "components")
        self.assertEqual(payload["resolved_targets"][0]["kind"], "component_or_pin")
        self.assertEqual(payload["resolved_targets"][0]["components"], ["U59"])
        self.assertIn(
            "http://workbench.example/api/v1/visual-targets?component=U59",
            fetcher.urls,
        )
        self.assertEqual(
            payload["workbench_deep_link"],
            "/#tab=tables&table=components&component=U59",
        )

    def test_mcp_widget_tool_resolves_natural_address_bus_request(self) -> None:
        class BusFetcher(FakeFetcher):
            def __call__(self, request: Request, _timeout: float) -> FakeResponse:
                url = request.full_url
                self.urls.append(url)
                if url.endswith("/api/v1/buses"):
                    return FakeResponse(
                        {
                            "buses": [
                                {
                                    "canonical_name": "A",
                                    "domain": "address",
                                    "aliases": ["internal address bus", "A0-A15 local address bus"],
                                    "net_identifiers": ["A0", "A1", "A2"],
                                }
                            ]
                        }
                    )
                if url.endswith("/api/v1/nets"):
                    return FakeResponse({"nets": []})
                if "/api/v1/visual-targets" in url:
                    return FakeResponse(
                        {
                            "targets": [
                                {"kind": "net", "label": "A0", "net": {"display_name": "A0"}},
                                {"kind": "net", "label": "A1", "net": {"display_name": "A1"}},
                                {"kind": "net", "label": "A2", "net": {"display_name": "A2"}},
                            ]
                        }
                    )
                return super().__call__(request, _timeout)

        fetcher = BusFetcher()
        client = twgs_mcp_server.WorkbenchClient(
            "http://workbench.example", timeout=1.0, fetcher=fetcher
        )

        payload = twgs_mcp_server.call_tool(
            client,
            "open_workbench_widget_v21_natural",
            {"request": "Please shoo me the internal address bus in the schematics."},
        )

        self.assertEqual(payload["initial_view"], "schematic")
        self.assertEqual(payload["resolved_targets"][0]["kind"], "bus")
        self.assertEqual(payload["resolved_targets"][0]["nets"], ["A0", "A1", "A2"])
        self.assertIn(
            "http://workbench.example/api/v1/visual-targets?net=A0&net=A1&net=A2",
            fetcher.urls,
        )

    def test_mcp_widget_tool_resolves_natural_cpu_clock_net_request(self) -> None:
        class ClockFetcher(FakeFetcher):
            def __call__(self, request: Request, _timeout: float) -> FakeResponse:
                url = request.full_url
                self.urls.append(url)
                if url.endswith("/api/v1/buses"):
                    return FakeResponse({"buses": []})
                if url.endswith("/api/v1/nets"):
                    return FakeResponse(
                        {
                            "nets": [
                                {
                                    "display_name": "CPU_PH2",
                                    "canonical_name": "CPU_PH2",
                                    "net_class": "clock",
                                },
                                {
                                    "display_name": "TWGS_PH2",
                                    "canonical_name": "TWGS_PH2",
                                    "net_class": "clock",
                                },
                            ]
                        }
                    )
                if "/api/v1/visual-targets" in url:
                    return FakeResponse(
                        {
                            "targets": [
                                {
                                    "kind": "net",
                                    "label": "CPU_PH2",
                                    "net": {"display_name": "CPU_PH2", "canonical_name": "CPU_PH2"},
                                }
                            ]
                        }
                    )
                return super().__call__(request, _timeout)

        fetcher = ClockFetcher()
        client = twgs_mcp_server.WorkbenchClient(
            "http://workbench.example", timeout=1.0, fetcher=fetcher
        )

        payload = twgs_mcp_server.call_tool(
            client,
            "open_workbench_widget_v21_natural",
            {"target": "Please show me the internal CPU clock net in the schematics."},
        )

        self.assertEqual(payload["initial_view"], "schematic")
        self.assertEqual(payload["resolved_targets"][0]["kind"], "net")
        self.assertEqual(payload["resolved_targets"][0]["nets"], ["CPU_PH2"])
        self.assertIn(
            "http://workbench.example/api/v1/visual-targets?net=CPU_PH2",
            fetcher.urls,
        )
        self.assertNotIn("scope_sample_targets", payload)

    def test_mcp_lists_and_reads_chatgpt_widget_resource(self) -> None:
        client, _fetcher = self.client()

        listed = twgs_mcp_server.handle_mcp_message(
            client,
            {"jsonrpc": "2.0", "id": 41, "method": "resources/list", "params": {}},
        )
        self.assertEqual(listed["result"]["resources"][0]["uri"], twgs_mcp_server.WIDGET_URI)

        read = twgs_mcp_server.handle_mcp_message(
            client,
            {
                "jsonrpc": "2.0",
                "id": 42,
                "method": "resources/read",
                "params": {"uri": twgs_mcp_server.WIDGET_URI},
            },
        )
        resource = read["result"]["contents"][0]
        self.assertEqual(resource["mimeType"], "text/html;profile=mcp-app")
        self.assertIn("TWGS Workbench", resource["text"])
        self.assertIn('id="widgetVersion">v27</span>', resource["text"])
        self.assertNotIn("v23 overview", resource["text"])
        self.assertNotIn('id="workbenchFrame"', resource["text"])
        self.assertIn("workbench_href", resource["text"])
        self.assertIn("workbench_deep_link", resource["text"])
        self.assertIn("notifyIntrinsicHeight", resource["text"])
        self.assertIn("TWGS_schematic.widget.jpg", resource["text"])
        self.assertNotIn("TWGS_schematic.widget.svg", resource["text"])
        self.assertIn("TwgsPhotoMarkers", resource["text"])
        self.assertIn("photoAssetFromRow", resource["text"])
        self.assertIn("loadBoardPhotos", resource["text"])
        self.assertIn("/api/board-photos", resource["text"])
        self.assertIn("Loading photo", resource["text"])
        self.assertNotIn("photoAssets", resource["text"])
        self.assertNotIn("bboxFromRow", resource["text"])
        self.assertNotIn("markerGroup", resource["text"])
        self.assertNotIn("photoSvg", resource["text"])
        self.assertIn("schematicAsset", resource["text"])
        self.assertIn("component-overview", resource["text"])
        self.assertIn("overview-grid", resource["text"])
        self.assertIn("overview-viewport", resource["text"])
        self.assertIn("title-link", resource["text"])
        self.assertNotIn('addAction(actions, "Component"', resource["text"])
        self.assertIn("schematic-preview", resource["text"])
        self.assertNotIn("schematicLocatorSvg", resource["text"])
        self.assertNotIn("row?.symbol_shape_segments", resource["text"])
        self.assertIn("EXTERNAL_WINDOW_NAME", resource["text"])
        self.assertNotIn('id="loadVector"', resource["text"])
        self.assertNotIn('data-tab="schematic"', resource["text"])
        self.assertNotIn('data-tab="photo"', resource["text"])
        self.assertNotIn('data-tab="components"', resource["text"])
        self.assertNotIn('data-tab="nets"', resource["text"])
        self.assertNotIn('data-tab="signal"', resource["text"])
        self.assertNotIn('id="viewerStage"', resource["text"])
        self.assertNotIn('id="footprintsGrid"', resource["text"])
        self.assertNotIn('id="signalGrid"', resource["text"])
        self.assertNotIn("footprint_targets", resource["text"])
        self.assertNotIn("pin_photo_targets", resource["text"])
        self.assertNotIn("scope_sample_targets", resource["text"])
        self.assertIn("/footprint", resource["text"])
        self.assertNotIn("/photo-positions", resource["text"])
        self.assertNotIn("/scope-samples", resource["text"])
        self.assertNotIn("const INTERACTION_ENABLED", resource["text"])
        self.assertNotIn("askExplain", resource["text"])
        self.assertNotIn("askProtocol", resource["text"])
        self.assertNotIn(">Explain</button>", resource["text"])
        self.assertNotIn(">Protocol</button>", resource["text"])
        self.assertNotIn("sendFollowUpMessage", resource["text"])
        self.assertIn("openExternal", resource["text"])
        self.assertTrue(resource["_meta"]["ui"]["prefersBorder"])
        self.assertIn("openai/widgetCSP", resource["_meta"])
        self.assertIn("resource_domains", resource["_meta"]["openai/widgetCSP"])

    def test_inline_schematic_locator_has_no_circle_fallback(self) -> None:
        source = inspect.getsource(twgs_mcp_server._schematic_locator_png)

        self.assertNotIn("draw.ellipse", source)
        self.assertNotIn("circle", source.lower())
        self.assertIn("rectangle", source)

    def test_mcp_notification_returns_no_response(self) -> None:
        client, _fetcher = self.client()

        self.assertIsNone(
            twgs_mcp_server.handle_mcp_message(
                client,
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
            )
        )

    def test_argument_parsers_reject_bad_json_and_integers(self) -> None:
        self.assertEqual(twgs_mcp_server.parse_json_arg(""), {})
        self.assertEqual(twgs_mcp_server.parse_json_arg('{"refdes": "U29"}'), {"refdes": "U29"})
        with self.assertRaises(argparse.ArgumentTypeError):
            twgs_mcp_server.parse_json_arg("[1, 2]")
        with self.assertRaises(argparse.ArgumentTypeError):
            twgs_mcp_server.parse_json_arg("{bad")
        self.assertEqual(twgs_mcp_server.parse_int_arg("8765"), 8765)
        with self.assertRaises(argparse.ArgumentTypeError):
            twgs_mcp_server.parse_int_arg("not-a-port")

    def test_stdio_loop_handles_parse_errors_invalid_requests_and_responses(self) -> None:
        client, _fetcher = self.client()
        stdin = io.StringIO(
            "\n".join(
                [
                    "not json",
                    "[]",
                    json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}),
                    json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                    "",
                ]
            )
        )
        stdout = io.StringIO()
        with (
            mock.patch.object(twgs_mcp_server.sys, "stdin", stdin),
            mock.patch("sys.stdout", stdout),
        ):
            self.assertEqual(twgs_mcp_server.run_mcp_stdio(client), 0)
        lines = [json.loads(line) for line in stdout.getvalue().splitlines()]
        self.assertEqual(lines[0]["error"]["code"], -32700)
        self.assertEqual(lines[1]["error"]["code"], -32600)
        self.assertTrue(lines[2]["result"]["tools"])

    def test_claude_visual_content_generates_locator_images_and_fallback_text(self) -> None:
        payload = {
            "initial_view": "",
            "targets": [
                {
                    "label": "U29",
                    "component": {"family_or_type": "74F74D"},
                    "positions": {
                        "schematic": [
                            {
                                "x": 100,
                                "y": 200,
                                "bbox_x1": 90,
                                "bbox_y1": 180,
                                "bbox_x2": 130,
                                "bbox_y2": 220,
                                "deep_link": "/#tab=schematic&component=U29",
                            }
                        ],
                        "photos": [
                            {
                                "photo_id": 1,
                                "x": 0.5,
                                "y": 0.5,
                                "deep_link": "/#tab=photos&component=U29",
                            }
                        ],
                    },
                    "deep_links": {"primary": "/#component=U29"},
                }
            ],
        }
        with (
            mock.patch.object(twgs_mcp_server, "_schematic_locator_png", return_value=b"png"),
            mock.patch.object(twgs_mcp_server, "_photo_locator_png", return_value=b"png"),
        ):
            items = twgs_mcp_server._claude_visual_content(payload, "http://workbench.example")
        self.assertGreaterEqual(len(items), 4)
        self.assertTrue(any(item.get("type") == "image" for item in items))
        self.assertTrue(
            all(
                item.get("mimeType") == "image/png" for item in items if item.get("type") == "image"
            )
        )

        fallback = twgs_mcp_server._claude_visual_content(
            {"summary": "Nothing selected", "targets": []}, "http://workbench.example"
        )
        self.assertEqual(fallback[0]["type"], "text")
        self.assertIn("no visual position data", fallback[0]["text"])

    def test_main_dispatches_common_commands_and_errors(self) -> None:
        with mock.patch.object(twgs_mcp_server, "print_json") as print_json:
            self.assertEqual(twgs_mcp_server.main(["list-tools"]), 0)
            self.assertIn("tools", print_json.call_args.args[0])

        with (
            mock.patch.object(twgs_mcp_server, "run_mcp_http", return_value=130) as run_http,
            mock.patch("sys.stderr", new_callable=io.StringIO),
        ):
            self.assertEqual(
                twgs_mcp_server.main(
                    [
                        "--workbench",
                        "http://workbench.example",
                        "serve-http",
                        "--host",
                        "127.0.0.1",
                        "--port",
                        "9999",
                        "--path",
                        "/custom",
                        "--allow-origin",
                        "https://example.test",
                        "--quiet",
                    ]
                ),
                130,
            )
            self.assertEqual(run_http.call_args.args[2], 9999)
            self.assertEqual(run_http.call_args.args[3], "/custom")

        with mock.patch.object(twgs_mcp_server, "call_tool", side_effect=ValueError("bad tool")):
            with mock.patch.object(twgs_mcp_server, "print_json") as print_json:
                self.assertEqual(
                    twgs_mcp_server.main(["call", "get_component", "--args", '{"refdes":"U1"}']),
                    1,
                )
                self.assertEqual(print_json.call_args.args[0], {"error": "bad tool"})


if __name__ == "__main__":
    unittest.main()
