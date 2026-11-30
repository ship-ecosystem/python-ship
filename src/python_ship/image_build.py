"""Run a Compose build with progress, keeping its log for failures."""

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from itertools import cycle
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory, TemporaryFile
from threading import Event, Thread
from typing import TextIO

import typer

from .config import ConfigError


def build_images(
    command: list[str], project: Path, message: str, *, verbose: bool = False, env: Mapping[str, str] | None = None,
) -> int:
    if verbose:
        print(message, flush=True)
        code = subprocess.run(command, cwd=project, env=env, stdin=subprocess.DEVNULL, check=False).returncode
        return 128 - code if code < 0 else code

    with TemporaryFile(mode="w+t", encoding="utf-8", errors="replace") as log:
        code = _with_progress(command, project, message, env, log)
        if code:
            log.seek(0)
            shutil.copyfileobj(log, sys.stderr)
            sys.stderr.flush()
        return 128 - code if code < 0 else code


def _with_progress(
    command: list[str], project: Path, message: str, env: Mapping[str, str] | None, log: TextIO,
) -> int:
    animate = sys.stdin.isatty() and sys.stdout.isatty() and "CI" not in os.environ and os.environ.get("TERM") != "dumb"
    done = Event()
    spinner = None
    if animate:
        frames = cycle("⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏")

        def spin() -> None:
            while not done.is_set():
                print(f"\r\x1b[2K{next(frames)} {message}", end="", flush=True)
                done.wait(0.08)

        spinner = Thread(target=spin, daemon=True)
        spinner.start()
    else:
        print(message, flush=True)

    try:
        return subprocess.run(command, cwd=project, env=env, stdin=subprocess.DEVNULL,
                              stdout=log, stderr=subprocess.STDOUT, check=False).returncode
    finally:
        if spinner is not None:
            done.set()
            spinner.join()
            print(f"\r\x1b[2K{message}", flush=True)


def run_pull_args(prefix: list[str], project: Path, service: str) -> list[str]:
    """Use the built image unless an override replaced its build with a registry image."""
    services = _overridden_services(prefix, project, service)
    return ["--pull", "never"] if services is None or services.get(service, {}).get("build") is not None else []


@contextmanager
def built_stack_prefix(prefix: list[str], project: Path) -> Iterator[list[str]]:
    """Keep Compose's --build policy for locally built tags, including overridden ones."""
    services = _overridden_services(prefix, project) or {}
    policies = {
        name: {"pull_policy": "build"}
        for name, service in services.items()
        if service.get("build") and service.get("image") and service.get("pull_policy") not in ("never", "build")
    }
    if not policies:
        yield prefix
        return
    with TemporaryDirectory(prefix="ship-compose-") as directory:
        overlay = Path(directory) / "built-images.json"
        overlay.write_text(json.dumps({"services": policies}), encoding="utf-8")
        yield [*prefix, "-f", str(overlay)]


def _overridden_services(
    prefix: list[str], project: Path, service: str | None = None,
) -> dict[str, dict[str, object]] | None:
    if prefix.count("-f") < 2:
        return None
    command = [*prefix, "config", "--no-env-resolution", "--format", "json"]
    if service is not None:
        command.append(service)
    result = subprocess.run(command, cwd=project, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, check=False)
    if result.returncode:
        raise typer.Exit(128 - result.returncode if result.returncode < 0 else result.returncode)
    try:
        return json.loads(result.stdout)["services"]
    except (ValueError, KeyError, TypeError) as exc:
        raise ConfigError("Docker Compose did not return the resolved service model.") from exc
