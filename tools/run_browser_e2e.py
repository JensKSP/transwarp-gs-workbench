#!/usr/bin/env python3
"""Run browser UI E2E tests against a disposable local workbench server."""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from shutil import which


REPO_ROOT = Path(__file__).resolve().parents[1]
BROWSER_CANDIDATES = (
    "chromium",
    "chromium-browser",
    "google-chrome",
    "google-chrome-stable",
    "brave-browser",
    "microsoft-edge",
)


def choose_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def coverage_executable() -> str:
    candidate = Path(sys.executable).parent / "coverage"
    return str(candidate) if candidate.exists() else "coverage"


def wait_for_status(url: str, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"{url}/api/status", timeout=1.0) as response:
                if response.status == 200:
                    return
        except (OSError, urllib.error.URLError) as exc:
            last_error = exc
        time.sleep(0.2)
    raise TimeoutError(f"Timed out waiting for {url}/api/status: {last_error}")


def server_start_timeout() -> float:
    try:
        return float(os.environ.get("TWGS_E2E_SERVER_TIMEOUT", "60"))
    except ValueError:
        return 60.0


def browser_executable() -> Path | None:
    configured = os.environ.get("TWGS_BROWSER_EXE")
    if configured:
        path = Path(configured)
        return path if path.exists() else None
    for candidate in BROWSER_CANDIDATES:
        resolved = which(candidate)
        if resolved:
            return Path(resolved)
    return None


def truthy_env(name: str, default: str = "1") -> bool:
    return os.environ.get(name, default).strip().lower() not in {"0", "false", "no", "off"}


def main() -> int:
    app_port = choose_port()
    app_url = f"http://127.0.0.1:{app_port}"
    collect_server_coverage = truthy_env("TWGS_COVERAGE_SERVER", "0")
    external_cdp_base = os.environ.get("TWGS_CDP_BASE", "").strip()
    cdp_port = choose_port()
    cdp_base = external_cdp_base or f"http://127.0.0.1:{cdp_port}"
    browser = browser_executable() if not external_cdp_base else None
    if not external_cdp_base and not browser:
        print(
            "No Chromium-family browser found for UI E2E.\n"
            "Install one with `sudo apt install chromium`, set `TWGS_BROWSER_EXE=/path/to/browser`, "
            "or point `TWGS_CDP_BASE` at an already-running Chrome DevTools endpoint.",
            file=sys.stderr,
        )
        return 127

    log_path = REPO_ROOT / ".tmp" / "browser-e2e-workbench.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    server_command = [
        sys.executable,
        "webapp/app.py",
        "--host",
        "127.0.0.1",
        "--port",
        str(app_port),
        "--quiet",
    ]
    if collect_server_coverage:
        server_command = [
            coverage_executable(),
            "run",
            "--parallel-mode",
            "webapp/app.py",
            "--host",
            "127.0.0.1",
            "--port",
            str(app_port),
            "--quiet",
        ]
    with (
        log_path.open("wb") as log,
        tempfile.TemporaryDirectory(
            prefix="browser-e2e-profile-", dir=REPO_ROOT / ".tmp"
        ) as profile,
    ):
        server = subprocess.Popen(
            server_command,
            cwd=REPO_ROOT,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            wait_for_status(app_url, timeout=server_start_timeout())
            command = [
                sys.executable,
                "webapp/tests/e2e_browser_schematic_search.py",
                "--app-url",
                app_url,
                "--cdp-base",
                cdp_base,
            ]
            if browser:
                command.extend(
                    [
                        "--launch-browser",
                        "--browser-exe",
                        str(browser),
                        "--browser-user-data-dir",
                        profile,
                    ]
                )
                if truthy_env("TWGS_BROWSER_HEADLESS"):
                    command.append("--headless")
            subprocess.run(command, cwd=REPO_ROOT, check=True)
        finally:
            if collect_server_coverage:
                server.send_signal(signal.SIGINT)
            else:
                server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
