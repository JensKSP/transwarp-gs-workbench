from __future__ import annotations

import unittest

from webapp import app


class FakeHandler:
    def __init__(self, headers: dict[str, str]) -> None:
        self.headers = headers


class StaticAssetHeaderTest(unittest.TestCase):
    def test_chatgpt_opened_workbench_tab_is_not_widget_request(self) -> None:
        self.assertFalse(
            app.is_chatgpt_widget_request(
                FakeHandler(
                    {
                        "Referer": "https://chatgpt.com/c/example",
                        "User-Agent": "Mozilla/5.0",
                    }
                )
            )
        )

    def test_sandboxed_widget_request_is_widget_request(self) -> None:
        self.assertTrue(
            app.is_chatgpt_widget_request(
                FakeHandler(
                    {
                        "Origin": "https://web-sandbox.oaiusercontent.com",
                        "Referer": "https://web-sandbox.oaiusercontent.com/",
                        "User-Agent": "Mozilla/5.0",
                    }
                )
            )
        )


if __name__ == "__main__":
    unittest.main()
