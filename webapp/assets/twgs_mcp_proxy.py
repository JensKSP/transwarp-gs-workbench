#!/usr/bin/env python3
"""MCP stdio-to-HTTP proxy for TWGS Workbench.
Usage: python twgs_mcp_proxy.py <mcp-url>
Requires Python 3.6+, no external packages.
"""

import json
import sys
import urllib.request
import urllib.error


def main() -> None:
    if len(sys.argv) < 2:
        sys.stderr.write("Usage: python twgs_mcp_proxy.py <mcp-url>\n")
        sys.exit(1)
    mcp_url = sys.argv[1]
    client_name = ""
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
            if msg.get("method") == "initialize":
                params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
                info = (
                    params.get("clientInfo") if isinstance(params.get("clientInfo"), dict) else {}
                )
                client_name = str(info.get("name") or "")
        except Exception:
            pass
        try:
            data = line.encode("utf-8")
            headers = {
                "Content-Type": "application/json",
                "Content-Length": str(len(data)),
            }
            if client_name:
                headers["X-MCP-Client"] = client_name
            req = urllib.request.Request(
                mcp_url,
                data=data,
                headers=headers,
            )
            try:
                with urllib.request.urlopen(req) as resp:
                    body = resp.read()
                    if body:
                        compact = json.dumps(
                            json.loads(body.decode("utf-8")), separators=(",", ":")
                        )
                        sys.stdout.write(compact + "\n")
                        sys.stdout.flush()
            except urllib.error.HTTPError as e:
                if e.code == 202:
                    pass  # notification acknowledged, no response
                else:
                    sys.stdout.write(
                        json.dumps(
                            {
                                "jsonrpc": "2.0",
                                "error": {"code": -32603, "message": f"HTTP {e.code}"},
                            }
                        )
                        + "\n"
                    )
                    sys.stdout.flush()
        except Exception as e:
            sys.stderr.write(f"proxy error: {e}\n")
            sys.stderr.flush()


if __name__ == "__main__":
    main()
