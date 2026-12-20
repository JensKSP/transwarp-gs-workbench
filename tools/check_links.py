#!/usr/bin/env python3
"""Open every outside link of the Workbench once and list those that no longer work.

Some sites turn automated requests away. Those links are only listed as unclear, because they can
still work in a browser.
"""

from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
import socket
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
SOURCES = (
    "*.md",
    "docs/*.md",
    "third-party/README.md",
    "third-party/reactivemicro/*.md",
    "webapp/index.html",
    "webapp/assets/reference/**/Index.md",
    "webapp/data/repair_guide.json",
    "webapp/data/catalog/*.csv",
)
LINK = re.compile(r"""https?://[^\s"'<>|;,`\\]+""")
# Addresses in examples or on the reader's own network, names of data formats and pages that need a login.
SKIP = re.compile(
    r"https?://(127\.0\.0\.1|192\.168\.|localhost|example\.|www\.w3\.org/(1999|2000)/|github\.com/[^/]+/[^/]+/security/)"
)


def find_links(root: Path = ROOT) -> dict[str, str]:
    """Every outside address and the first file that holds it."""
    links: dict[str, str] = {}
    for pattern in SOURCES:
        for path in sorted(root.glob(pattern)):
            for match in LINK.findall(path.read_text(encoding="utf-8")):
                url = match.rstrip(".:*_")
                while url.endswith(")") and url.count(")") > url.count("("):
                    url = url[:-1].rstrip(".")
                if "$" not in url and "{" not in url and not SKIP.match(url):
                    links.setdefault(url.split("#")[0], path.relative_to(root).as_posix())
    return links


def check(url: str) -> tuple[str, str]:
    """"ok", "broken" or "unclear", and the reason."""
    address = quote(url, safe=":/?&=%+,;@()~!*'$[]")
    request = Request(address, headers={"User-Agent": "Mozilla/5.0 (compatible; link check)", "Range": "bytes=0-99"})
    for _ in range(2):
        try:
            with urlopen(request, timeout=30) as response:
                response.read(1)
                return "ok", str(response.status)
        except HTTPError as error:
            return ("broken" if error.code in (404, 410) else "unclear"), f"HTTP {error.code}"
        except URLError as error:
            reason = str(error.reason)
            if isinstance(error.reason, socket.gaierror):
                result = "broken", f"{urlsplit(url).hostname} has no address"
            else:
                result = "unclear", reason
        except (OSError, ValueError) as error:
            result = "unclear", str(error)
    return result


def main() -> int:
    links = find_links()
    with ThreadPoolExecutor(8) as pool:
        results = dict(zip(links, pool.map(check, links)))
    for url, (state, reason) in results.items():
        if state == "broken":
            print(f"broken: {url} ({reason}) in {links[url]}")
    unclear = Counter((urlsplit(url).hostname, reason) for url, (state, reason) in results.items() if state == "unclear")
    for (host, reason), count in unclear.items():
        print(f"unclear: {count} at {host} ({reason})")
    broken = sum(state == "broken" for state, _ in results.values())
    print(f"{len(links)} links, {broken} broken, {unclear.total()} unclear")
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main())
