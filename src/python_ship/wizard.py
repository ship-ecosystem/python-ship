"""Stateful terminal prompts with back navigation and a plain numbered fallback."""
from contextvars import ContextVar
import os
import sys
from textwrap import fill
from typing import Any

import typer

from . import terminal


class Back(Exception):
    pass


class Wizard:
    def __init__(self, rich: bool):
        self.rich = rich
        self.answers: list[tuple[str, str, Any]] = []
        self.cursor = 0
        self.defaults: dict[tuple[str, str], Any] = {}
        self.stages: set[str] = set()

    def rewind(self) -> None:
        self.restart_from(max(0, self.cursor - 1))
        self.cursor = 0

    def restart_from(self, step: int) -> None:
        """Discard answers from a particular step and ask them again."""
        self.answers = self.answers[:step]
        self.cursor = step

    def ask(self, kind: str, label: str, default: Any = None, choices: dict[str, str] | None = None) -> Any:
        if self.cursor < len(self.answers):
            old_kind, old_label, value = self.answers[self.cursor]
            if (old_kind, old_label) == (kind, label) and (choices is None or (all(key in choices for key in value) if kind == "checkbox" else value in choices)):
                self.cursor += 1
                return value
            self.answers = self.answers[:self.cursor]
        if self.rich:
            from prompt_toolkit.application import get_app
            from prompt_toolkit.filters import IsDone
            from prompt_toolkit.key_binding import KeyBindings, merge_key_bindings
            from prompt_toolkit.layout import ConditionalContainer, FormattedTextControl, HSplit, Window
            from prompt_toolkit.layout.containers import WindowAlign
            from prompt_toolkit.styles import Style
            import questionary
            bindings = KeyBindings()
            @bindings.add("c-u", eager=True)
            def back(event):
                event.app.exit(exception=Back())
            colors = terminal.use_color()
            accent = "fg:ansicyan " if colors else ""
            green = "fg:ansigreen " if colors else ""
            style = Style.from_dict({
                "qmark": f"noinherit {accent}bold", "question": "noinherit bold", "answer": f"noinherit {green}bold",
                "pointer": f"noinherit {accent}bold", "highlighted": f"noinherit {accent}bold",
                "selected": f"noinherit {green}", "shortcut-guide": "noinherit dim",
            })
            back_hint = " · Ctrl+U Back" if self.cursor else ""
            if kind == "select":
                question = questionary.select(label, choices=[questionary.Choice(text, value=key) for key, text in (choices or {}).items()],
                                              default=default, style=style, qmark="◆", pointer="›", instruction=" ")
                guide = "↑↓ Move · Enter Choose"
            elif kind == "confirm":
                question = questionary.confirm(label, default=bool(default), style=style, qmark="◆", instruction="")
                guide = "Y / N · Enter Yes" if default else "Y / N · Enter No"
            elif kind == "checkbox":
                question = questionary.checkbox(
                    label, choices=[questionary.Choice(text, value=key, checked=key in default) for key, text in (choices or {}).items()],
                    style=style, qmark="◆", pointer="›", instruction="",
                )
                guide = "↑↓ Move · Space Toggle · Enter Continue"
            else:
                question = questionary.text(label, default=str(default or ""), style=style, qmark="◆")
                guide = "Enter Continue"
            def shortcut_text() -> str:
                return fill(guide + back_hint, width=max(1, get_app().output.get_size().columns))

            footer = Window(FormattedTextControl(shortcut_text), align=WindowAlign.CENTER,
                            style="class:shortcut-guide", wrap_lines=True, dont_extend_height=True)
            layout = question.application.layout
            layout.container = HSplit([layout.container, ConditionalContainer(footer, filter=~IsDone())])
            question.application.key_bindings = merge_key_bindings([item for item in [question.application.key_bindings, bindings] if item is not None])
            value = question.unsafe_ask()
        elif kind == "confirm":
            value = typer.confirm(label, default=bool(default))
        else:
            if choices:
                for index, (key, text) in enumerate(choices.items(), 1):
                    typer.echo(f"  [{index}] {text} ({key})")
            value = typer.prompt(label + " (:back returns to the previous question)", default=default or "")
            if value == ":back":
                raise Back()
        self.defaults[(kind, label)] = value
        self.answers.append((kind, label, value))
        self.cursor += 1
        return value


active: ContextVar[Wizard | None] = ContextVar("ship_wizard", default=None)


def prompt(label: str, **kwargs: Any) -> Any:
    wizard = active.get()
    return wizard.ask("text", label, kwargs.get("default", "")) if wizard else typer.prompt(label, **kwargs)


def confirm(label: str, **kwargs: Any) -> bool:
    wizard = active.get()
    return bool(wizard.ask("confirm", label, kwargs.get("default", False))) if wizard else typer.confirm(label, **kwargs)


def terminal_wizard() -> Wizard:
    return Wizard(sys.stdin.isatty() and sys.stdout.isatty() and os.environ.get("TERM") != "dumb")


def stage(label: str) -> None:
    session = active.get()
    if session and label not in session.stages:
        terminal.heading(label)
        session.stages.add(label)
