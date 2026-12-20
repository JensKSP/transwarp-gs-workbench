#!/usr/bin/env python3
"""One-time installer: adds TWGS Workbench to Claude Desktop.

Run once:  python install_twgs_workbench.py
Then restart Claude Desktop.

Requires Python 3.6+, no extra packages.
"""

import json
import os
import platform
import sys
import urllib.request
from pathlib import Path

MCP_URL = "http://127.0.0.1:8080/mcp"
SERVER_NAME = "TWGS Workbench"
PROXY_FILENAME = "twgs_mcp_proxy.py"
PROXY_URL = "http://127.0.0.1:8080/assets/twgs_mcp_proxy.py"


def claude_config_dir() -> Path:
    system = platform.system()
    if system == "Windows":
        # Store (MSIX) install keeps config under LocalAppData\Packages\Claude_*\LocalCache\Roaming\Claude
        localappdata = os.environ.get("LOCALAPPDATA", "")
        if localappdata:
            packages_dir = Path(localappdata) / "Packages"
            candidates = sorted(packages_dir.glob("Claude_*/LocalCache/Roaming/Claude"))
            if candidates:
                return candidates[0]
        # Classic / EXE install uses %APPDATA%\Claude
        appdata = os.environ.get("APPDATA")
        if not appdata:
            print("Error: Neither LOCALAPPDATA nor APPDATA environment variable is set.")
            sys.exit(1)
        return Path(appdata) / "Claude"
    if system == "Darwin":
        return Path.home() / "Library" / "Application Support" / "Claude"
    # Linux / other
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "Claude"


def main() -> None:
    config_dir = claude_config_dir()
    config_file = config_dir / "claude_desktop_config.json"
    proxy_dest = config_dir / PROXY_FILENAME

    print(f"Claude config folder: {config_dir}")

    config_dir.mkdir(parents=True, exist_ok=True)

    # Download proxy script
    print(f"Downloading {PROXY_FILENAME} ...")
    try:
        urllib.request.urlretrieve(PROXY_URL, proxy_dest)
    except Exception as exc:
        print(f"Download failed: {exc}")
        print("Please check your internet connection and try again.")
        sys.exit(1)
    print(f"  Saved to: {proxy_dest}")

    # Read existing config
    config: dict = {}
    if config_file.exists():
        try:
            config = json.loads(config_file.read_text(encoding="utf-8"))
            print(f"Found existing config: {config_file}")
        except json.JSONDecodeError:
            print(f"Warning: {config_file} is not valid JSON — will overwrite.")

    # Merge entry
    python_cmd = "python" if platform.system() == "Windows" else "python3"
    servers: dict = config.setdefault("mcpServers", {})
    servers[SERVER_NAME] = {
        "command": python_cmd,
        "args": [str(proxy_dest), MCP_URL],
    }

    config_file.write_text(
        json.dumps(config, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"  Updated:  {config_file}")
    print()
    print("All done!")
    print(f'Restart Claude Desktop, then ask: "Using {SERVER_NAME}, what is U59?"')


if __name__ == "__main__":
    main()
