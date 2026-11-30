"""Shared terminal styling for Ship's command output."""

from collections.abc import Sequence
import os
import sys

from rich import box
from rich.console import Console
from rich.table import Table
from rich.text import Text
import typer

_STATUS_STYLE = {
    "Added": "green", "Updated": "yellow", "Removed": "red", "Unchanged": "dim",
    "running": "green", "healthy": "green", "missing": "red", "exited": "red", "dead": "red", "unhealthy": "red",
    "starting": "yellow", "created": "yellow", "paused": "yellow", "restarting": "yellow", "removing": "yellow",
    "—": "dim",
}


def use_color(*, err: bool = False) -> bool:
    stream = sys.stderr if err else sys.stdout
    return stream.isatty() and os.environ.get("TERM") != "dumb" and "NO_COLOR" not in os.environ


def command_name(name: str) -> str:
    return typer.style(name, fg=typer.colors.CYAN, bold=True) if use_color() else name


def heading(title: str) -> None:
    typer.secho(f"\n{title}", fg=typer.colors.CYAN, bold=True, color=use_color())


def note(message: str, *, err: bool = False) -> None:
    typer.secho(message, fg=typer.colors.BRIGHT_BLUE, color=use_color(err=err), err=err)


def warning(message: str) -> None:
    typer.secho(f"ship: warning: {message}", fg=typer.colors.YELLOW, err=True, color=use_color(err=True))


def error(message: str) -> None:
    typer.secho(f"ship: {message}", fg=typer.colors.RED, bold=True, err=True, color=use_color(err=True))


def success(message: str) -> None:
    typer.secho(f"[OK] {message}", fg=typer.colors.GREEN, bold=True, color=use_color())


def diagnostics(title: str, messages: Sequence[str], *, color: str = typer.colors.RED) -> None:
    if messages:
        typer.secho(f"\n{title}", fg=color, bold=True, err=True, color=use_color(err=True))
        for message in messages:
            typer.echo(f"  - {message}", err=True)


def table(title: str, headers: tuple[str, ...], rows: Sequence[tuple[str, ...]]) -> None:
    heading(title)
    if not rows:
        typer.echo("No settings.")
        return
    terminal = sys.stdout.isatty() and os.environ.get("TERM") != "dumb"
    console = Console(file=sys.stdout, width=None if terminal else 110,
                      color_system="auto" if use_color() else None, highlight=False)
    grid = Table(box=box.SIMPLE_HEAD if terminal else box.ASCII, header_style="bold cyan", border_style="dim", padding=(0, 1))
    for header in headers:
        grid.add_column(header, overflow="fold")
    for row in rows:
        cells: list[Text] = []
        for index, (header, value) in enumerate(zip(headers, row, strict=True)):
            if header in {"Status", "State", "Health"}:
                style = _STATUS_STYLE.get(value, "default")
            else:
                style = "bold" if index == 0 else "default"
            cells.append(Text(value, style=style))
        grid.add_row(*cells)
    console.print(grid)
