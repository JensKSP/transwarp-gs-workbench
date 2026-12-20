"""Serve the Workbench to a current browser as Chrome 49 or Firefox 52 would receive it.

The proxy takes away the functions and drops the styles that the old browser does not know, and
makes the modern script unreadable. What remains has to work with the converted files alone. A
simulation cannot show engine bugs, so check large changes in the real browsers too.
"""

from __future__ import annotations

import re
import sys
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

OLD_BROWSERS = ("chrome49", "firefox52")
SCRIPT_TAG = '<script id="workbenchScript">'

REMOVE_FUNCTIONS = """<script>
(function (isChrome) {
  function drop(target, names) {
    names.forEach(function (name) { if (target) delete target[name]; });
  }
  // The simulated browser has no pointer events, so the real ones must not arrive either.
  ["down", "move", "up", "cancel", "over", "out", "enter", "leave"].forEach(function (name) {
    window.addEventListener("pointer" + name, function (event) {
      if (event.isTrusted) event.stopImmediatePropagation();
    }, true);
  });
  drop(Array.prototype, ["flat", "flatMap", "at", "findLast", "findLastIndex", "toSorted", "toReversed", "with"]);
  drop(Object, ["fromEntries", "hasOwn", "groupBy"]);
  drop(String.prototype, ["replaceAll", "matchAll", "at", "trimStart", "trimEnd"]);
  drop(Promise, ["allSettled", "any", "withResolvers"]);
  drop(Promise.prototype, ["finally"]);
  drop(Element.prototype, ["replaceChildren", "toggleAttribute", "setPointerCapture",
    "releasePointerCapture", "hasPointerCapture", "checkVisibility"]);
  [Document, DocumentFragment].forEach(function (Parent) { drop(Parent.prototype, ["replaceChildren"]); });
  Object.defineProperty(navigator, "clipboard", { value: undefined });
  var supports = CSS.supports;
  CSS.supports = function (name) {
    return name !== "scroll-margin-top" && supports.apply(CSS, arguments);
  };
  var scrollIntoView = Element.prototype.scrollIntoView;
  Element.prototype.scrollIntoView = function (options) {
    if (!isChrome && options && /center|nearest/.test(options.block)) throw new TypeError("Unknown block");
    scrollIntoView.call(this, isChrome ? Boolean(options) : options);
  };
  if (isChrome) {
    drop(Object, ["entries", "values", "getOwnPropertyDescriptors"]);
    drop(String.prototype, ["padStart", "padEnd"]);
    [NodeList, HTMLCollection, DOMTokenList].forEach(function (List) {
      drop(List.prototype, [Symbol.iterator, "forEach", "entries", "keys", "values"]);
    });
    [Element, Document, DocumentFragment].forEach(function (Parent) {
      drop(Parent.prototype, ["append", "prepend"]);
    });
    drop(SVGElement.prototype, ["dataset"]);
    drop(KeyboardEvent.prototype, ["key"]);
  } else {
    drop(HTMLDialogElement.prototype, ["showModal", "show", "close", "open"]);
    drop(window, ["HTMLDialogElement"]);
  }
  drop(window, ["PointerEvent", "ResizeObserver", "structuredClone", "requestIdleCallback", "globalThis"]);
})(%s);
</script>"""


# Firefox 52 answers each of these the other way round.
CHROME_SUPPORTS = {
    "@supports (zoom: 1.2)": True,
    "@supports (display: grid)": False,
    "@supports not (display: grid)": True,
    "@supports not (position: sticky)": True,
}


def blocks(css: str) -> Iterator[tuple[str, str]]:
    """Yield (prelude, body) for each top-level rule."""
    start = 0
    while (opening := css.find("{", start)) >= 0:
        depth, end = 1, opening + 1
        while depth:
            depth += {"{": 1, "}": -1}.get(css[end], 0)
            end += 1
        yield " ".join(css[start:opening].split()), css[opening + 1 : end - 1]
        start = end


def understood_styles(css: str, browser: str) -> str:
    """Keep only the rules and declarations that the old browser would accept."""
    is_chrome = browser == "chrome49"
    unknown_value = re.compile(
        r"\b(?:min|max|clamp)\(|\d(?:cq[wh]|[dsl]v[hw])\b|\banywhere\b"
        + (r"|\bgrid\b|\bsticky\b" if is_chrome else "")
    )
    unknown_names = {
        "gap", "row-gap", "column-gap", "inset", "aspect-ratio", "place-items", "scroll-margin-top",
    }
    kept = []
    for prelude, body in blocks(re.sub(r"/\*.*?\*/", "", css, flags=re.S)):
        if prelude.startswith(("@container", "@layer")):
            continue
        if prelude.startswith("@supports"):
            if prelude not in CHROME_SUPPORTS:
                raise ValueError(f"Teach the simulation about {prelude}")
            if is_chrome == CHROME_SUPPORTS[prelude]:
                kept.append(understood_styles(body, browser))
        elif prelude.startswith("@media"):
            kept.append(f"{prelude} {{\n{understood_styles(body, browser)}\n}}")
        elif prelude.startswith("@"):
            kept.append(f"{prelude} {{{body}}}")
        elif not re.search(r":focus-visible|:is\(|:where\(|:has\(", prelude):
            declarations = []
            for declaration in body.split(";"):
                name, _, value = (part.strip() for part in declaration.partition(":"))
                if (
                    value
                    and name not in unknown_names
                    and not (is_chrome and name.startswith("grid"))
                    and (name.startswith("--") or not unknown_value.search(value))
                ):
                    declarations.append(f"{name}: {value}")
            kept.append(f"{prelude} {{ {'; '.join(declarations)} }}")
    return "\n".join(kept)


def understood_page(html: str, browser: str) -> str:
    if SCRIPT_TAG not in html:
        raise ValueError("The page has no workbench script to make unreadable")
    html = html.replace(SCRIPT_TAG, SCRIPT_TAG + "this browser cannot read ?. ;", 1)
    html = re.sub(
        r"<style>(.*?)</style>",
        lambda style: f"<style>{understood_styles(style[1], browser)}</style>",
        html,
        flags=re.S,
    )
    functions = REMOVE_FUNCTIONS % ("true" if browser == "chrome49" else "false")
    return html.replace("<head>", "<head>" + functions, 1)


class OldBrowserProxy:
    """Use as a context manager. The value is the address to open."""

    def __init__(self, app_url: str, browser: str) -> None:
        if browser not in OLD_BROWSERS:
            raise ValueError(f"Choose one of {', '.join(OLD_BROWSERS)}")

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args: object) -> None:
                pass

            def forward(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                request = urllib.request.Request(
                    app_url + self.path,
                    data=self.rfile.read(length) if length else None,
                    method=self.command,
                    headers={
                        name: value
                        for name, value in self.headers.items()
                        if name in {"Content-Type", "Accept", "MCP-Protocol-Version"}
                    },
                )
                try:
                    response = urllib.request.urlopen(request, timeout=60)
                except urllib.error.HTTPError as error:
                    response = error
                with response:
                    body, kind = response.read(), response.headers.get("Content-Type", "")
                    if kind.startswith("text/html"):
                        body = understood_page(body.decode(), browser).encode()
                    elif kind.startswith("text/css"):
                        body = understood_styles(body.decode(), browser).encode()
                    self.send_response(response.status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = do_HEAD = forward  # noqa: N815 - names set by the base class

        self.errors: list[ValueError] = []
        errors = self.errors

        class Server(ThreadingHTTPServer):
            def handle_error(self, *_args: object) -> None:
                # A page without its styles can still pass, so __exit__ reports what went wrong.
                if isinstance(error := sys.exception(), ValueError):
                    errors.append(error)

        self.server = Server(("127.0.0.1", 0), Handler)

    def __enter__(self) -> str:
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{self.server.server_port}"

    def __exit__(self, *_error: object) -> None:
        self.server.shutdown()
        self.server.server_close()
        if self.errors:
            raise self.errors[0]
