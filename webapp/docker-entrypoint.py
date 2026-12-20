#!/usr/bin/env python3
"""Container entrypoint for the TWGS workbench."""

from __future__ import annotations

import os
import shutil
import sys
from datetime import datetime
from pathlib import Path
from time import perf_counter


APP_ROOT = Path(os.environ.get("TWGS_APP_ROOT", "/app"))
DEFAULT_SEED_DB = APP_ROOT / "webapp" / "data" / "TWGS_Workbench.sqlite"
DEFAULT_CACHE_DIR = Path("/tmp/twgs-workbench-cache")


def truthy(value: str | None) -> bool:
    return str(value or "").strip().lower() not in {"", "0", "false", "no", "off"}


def timestamp() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def log_event(message: str, **fields: object) -> None:
    detail = " ".join(f"{key}={value}" for key, value in fields.items())
    print(
        f"[twgs-entrypoint] {timestamp()} {message}{(' ' + detail) if detail else ''}", flush=True
    )


def seed_database(db_path: Path) -> None:
    started = perf_counter()
    seed_setting = os.environ.get("TWGS_SEED_DB", str(DEFAULT_SEED_DB))
    log_event("database seed check started", db_path=db_path, seed=seed_setting or "disabled")
    if db_path.exists() or not seed_setting:
        size = db_path.stat().st_size if db_path.exists() else 0
        log_event(
            "database seed check finished",
            result="existing" if db_path.exists() else "disabled",
            size_bytes=size,
            elapsed_ms=round((perf_counter() - started) * 1000, 2),
        )
        return
    seed_path = Path(seed_setting)
    if not seed_path.is_file():
        log_event(
            "database seed check finished",
            result="missing-seed",
            elapsed_ms=round((perf_counter() - started) * 1000, 2),
        )
        return
    db_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(seed_path, db_path)
    log_event(
        "database seed check finished",
        result="seeded",
        size_bytes=db_path.stat().st_size,
        elapsed_ms=round((perf_counter() - started) * 1000, 2),
    )


def prepare_cache_dir() -> Path:
    cache_dir = Path(os.environ.get("TWGS_CACHE_DIR", str(DEFAULT_CACHE_DIR)))
    cache_dir.mkdir(parents=True, exist_ok=True)
    log_event("runtime cache directory ready", cache_dir=cache_dir)
    return cache_dir


def main(argv: list[str]) -> None:
    if argv and not argv[0].startswith("-"):
        os.execvp(argv[0], argv)

    db_path = Path(os.environ.get("TWGS_DB_PATH", str(DEFAULT_SEED_DB)))
    host = os.environ.get("TWGS_HOST", "0.0.0.0")
    port = os.environ.get("TWGS_PORT", "8080")
    quiet = truthy(os.environ.get("TWGS_QUIET", "1"))

    log_event(
        "container entrypoint started", db_path=db_path, host=host, port=port, quiet=int(quiet)
    )
    seed_database(db_path)
    prepare_cache_dir()

    command = [
        sys.executable,
        "-m",
        "webapp.app",
        "--host",
        host,
        "--port",
        port,
        "--db",
        str(db_path),
    ]
    if quiet:
        command.append("--quiet")
    command.extend(argv)
    log_event("starting workbench app", command=" ".join(command))
    os.chdir(APP_ROOT)
    os.execvp(command[0], command)


if __name__ == "__main__":
    main(sys.argv[1:])
