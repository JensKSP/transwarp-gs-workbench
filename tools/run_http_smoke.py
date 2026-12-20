#!/usr/bin/env python3
"""Run the HTTP smoke test against a disposable local workbench server."""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]


def truthy_env(name: str, default: str = "0") -> bool:
    return os.environ.get(name, default).strip().lower() not in {"0", "false", "no", "off", ""}


def coverage_executable() -> str:
    candidate = Path(sys.executable).parent / "coverage"
    return str(candidate) if candidate.exists() else "coverage"


def choose_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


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


def main() -> int:
    port = choose_port()
    url = f"http://127.0.0.1:{port}"
    collect_server_coverage = truthy_env("TWGS_COVERAGE_SERVER")
    server_command = [
        sys.executable,
        "webapp/app.py",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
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
            str(port),
            "--quiet",
        ]
    log_path = REPO_ROOT / ".tmp" / "http-smoke-workbench.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("wb") as log:
        server = subprocess.Popen(
            server_command,
            cwd=REPO_ROOT,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            wait_for_status(url, timeout=server_start_timeout())
            env = os.environ.copy()
            env["TWGS_WORKBENCH_URL"] = url
            subprocess.run(
                ["npm", "--prefix", "webapp", "run", "test:e2e:http"],
                cwd=REPO_ROOT,
                env=env,
                check=True,
            )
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
