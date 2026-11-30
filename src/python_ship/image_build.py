"""Run a Compose build with progress, keeping its log for failures."""

from collections.abc import Iterator, Mapping
from contextlib import ExitStack, contextmanager
from itertools import cycle
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
from typing import BinaryIO, TextIO

from rich.console import Console, Group
from rich.live import Live
from rich.text import Text
import typer

from .config import ConfigError


def build_images(
    command: list[str], project: Path, message: str, *, verbose: bool = False, env: Mapping[str, str] | None = None,
) -> int:
    if verbose:
        print(message, flush=True)
        code = subprocess.run(command, cwd=project, env=env, stdin=subprocess.DEVNULL, check=False).returncode
        return 128 - code if code < 0 else code

    with TemporaryDirectory(prefix="ship-build-") as directory:
        path = Path(directory) / "build.log"
        with path.open("w+t", encoding="utf-8", errors="replace") as log:
            code = _with_progress(command, project, message, env, log, path)
            if code:
                log.seek(0)
                shutil.copyfileobj(log, sys.stderr)
                sys.stderr.flush()
    return 128 - code if code < 0 else code


def _with_progress(
    command: list[str], project: Path, message: str, env: Mapping[str, str] | None, log: TextIO, path: Path,
) -> int:
    animate = sys.stdin.isatty() and sys.stdout.isatty() and "CI" not in os.environ and os.environ.get("TERM") != "dumb"
    with _build_display(message, path, animate=animate):
        return subprocess.run(command, cwd=project, env=env, stdin=subprocess.DEVNULL,
                              stdout=log, stderr=subprocess.STDOUT, check=False).returncode


@contextmanager
def _build_display(message: str, path: Path, *, animate: bool) -> Iterator[None]:
    if not animate:
        print(message, flush=True)
        yield
        return

    done = Event()
    frames = cycle("⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏")
    console = Console(file=sys.stdout, highlight=False, force_terminal=True)
    with ExitStack() as display:
        display.callback(print, message, flush=True)
        reader = display.enter_context(path.open("rb"))
        live = display.enter_context(Live(console=console, auto_refresh=False, transient=True,
                                          redirect_stdout=False, redirect_stderr=False))

        def render_frame(activity: str) -> None:
            live.update(Group(
                Text(f"{next(frames)} {message}", no_wrap=True, overflow="ellipsis"),
                Text(f"  {activity}" if activity else "", style="dim", no_wrap=True, overflow="ellipsis"),
            ), refresh=True)

        def spin() -> None:
            activity = ""
            while not done.wait(0.08):
                activity = _recent_activity(reader) or activity
                render_frame(activity)

        render_frame("")
        spinner = Thread(target=spin, daemon=True)
        spinner.start()
        display.callback(spinner.join)
        display.callback(done.set)
        yield


def _recent_activity(reader: BinaryIO) -> str:
    """Read a bounded tail without disturbing the file descriptor Docker writes to."""
    end = os.fstat(reader.fileno()).st_size
    if end == reader.tell():
        return ""
    start = max(0, end - 8192)
    reader.seek(start)
    tail = reader.read(end - start).decode("utf-8", errors="replace")
    for line in reversed(tail.splitlines()):
        plain = Text.from_ansi(line).plain
        activity = re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", plain).strip()
        if activity:
            return activity
    return ""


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
