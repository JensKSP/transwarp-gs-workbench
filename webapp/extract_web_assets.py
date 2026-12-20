#!/usr/bin/env python3
"""Extract embedded TWGS workbench HTML/CSS/JS for linters."""

from __future__ import annotations

import argparse
import importlib
import shutil
import sys
from html.parser import HTMLParser
from pathlib import Path
from types import ModuleType


ROOT = Path(__file__).resolve().parents[1]


class InlineAssetParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.scripts: list[str] = []
        self.styles: list[str] = []
        self._active_tag = ""
        self._buffer: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in {"script", "style"}:
            return
        attr_names = {name for name, _value in attrs}
        if tag == "script" and "src" in attr_names:
            return
        self._active_tag = tag
        self._buffer = []

    def handle_data(self, data: str) -> None:
        if self._active_tag:
            self._buffer.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag != self._active_tag:
            return
        text = "".join(self._buffer).strip()
        if text:
            if tag == "script":
                self.scripts.append(text)
            else:
                self.styles.append(text)
        self._active_tag = ""
        self._buffer = []


def load_webapp() -> ModuleType:
    root = str(ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)
    return importlib.import_module("webapp.app")


def write_page(out_dir: Path, name: str, html_text: str) -> tuple[int, int]:
    page_path = out_dir / f"{name}.html"
    page_path.write_text(html_text, encoding="utf-8")

    parser = InlineAssetParser()
    parser.feed(html_text)

    for index, script in enumerate(parser.scripts, start=1):
        (out_dir / f"{name}.{index}.js").write_text(script + "\n", encoding="utf-8")
    for index, style in enumerate(parser.styles, start=1):
        (out_dir / f"{name}.{index}.css").write_text(style + "\n", encoding="utf-8")
    return len(parser.scripts), len(parser.styles)


def generated_pages(app: ModuleType) -> dict[str, str]:
    return {
        "workbench": app.INDEX_HTML,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=".lint/web", help="output directory")
    args = parser.parse_args()

    out_dir = (ROOT / args.out).resolve()
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    app = load_webapp()
    script_count = 0
    style_count = 0
    pages = generated_pages(app)
    for name, html_text in pages.items():
        scripts, styles = write_page(out_dir, name, html_text)
        script_count += scripts
        style_count += styles

    print(
        f"Extracted {len(pages)} HTML pages, {script_count} scripts, "
        f"and {style_count} stylesheets to {out_dir.relative_to(ROOT)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
