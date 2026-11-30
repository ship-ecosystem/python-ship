"""Shared terminal styling for Ship's help and setup workflow."""

from collections.abc import Sequence
import os
import sys

from rich import box
from rich.console import Console
from rich.table import Table
from rich.text import Text
import typer


def use_color() -> bool:
    return sys.stdout.isatty() and os.environ.get("TERM") != "dumb" and "NO_COLOR" not in os.environ


def command_name(name: str) -> str:
    return typer.style(name, fg=typer.colors.CYAN, bold=True) if use_color() else name


def heading(title: str) -> None:
    typer.secho(f"\n{title}", fg=typer.colors.CYAN, bold=True, color=use_color())


def note(message: str, *, err: bool = False) -> None:
    typer.secho(message, fg=typer.colors.BRIGHT_BLUE, color=use_color(), err=err)


def warning(message: str) -> None:
    typer.secho(f"ship: warning: {message}", fg=typer.colors.YELLOW, err=True, color=use_color())


def success(message: str) -> None:
    typer.secho(message, fg=typer.colors.GREEN, bold=True, color=use_color())


def table(title: str, headers: tuple[str, ...], rows: Sequence[tuple[str, ...]]) -> None:
    heading(title)
    if not rows:
        typer.echo("No settings.")
        return
    terminal = sys.stdout.isatty() and os.environ.get("TERM") != "dumb"
    console = Console(file=sys.stdout, width=None if terminal else 110, no_color=not use_color(), highlight=False)
    grid = Table(box=box.SIMPLE_HEAD if terminal else box.ASCII, header_style="bold cyan", border_style="dim", padding=(0, 1))
    for header in headers:
        grid.add_column(header)
    statuses = {"Added": "green", "Updated": "yellow", "Removed": "red", "Unchanged": "dim"}
    for row in rows:
        cells: list[Text] = []
        for index, value in enumerate(row):
            style = statuses.get(value, "default") if headers[index] == "Status" else "bold" if index == 0 else "default"
            cells.append(Text(value, style=style))
        grid.add_row(*cells)
    console.print(grid)
