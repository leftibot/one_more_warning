"""The terminal interface (`report --tui`, with textual): browse the warnings that are off, and the code each one
reports.

This module is what the interface shows, as text; `one_more_warning.tui_app` is the app, imported only when textual is
installed. What comes from the project (names, paths, messages) is never markup: the app shows it as it is.
"""

from __future__ import annotations

import importlib.util
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path, PurePath

from one_more_warning.build import Build
from one_more_warning.compilers import LANGUAGE_NAMES
from one_more_warning.ladder import Ladder, Rung
from one_more_warning.progress import Progress
from one_more_warning.report import count, shown, step_head, step_how
from one_more_warning.trial import Hit

# The places of a rung or a file shown with their code; each is reached by choosing it.
MOST_PLACES = 40
# The lines of code shown above and below a place.
AROUND = 2
NEEDS_TEXTUAL = "--tui needs textual: pip install textual"
KEYS = (
    ("up, down", "move in the tree"),
    ("right, left", "open or close a branch"),
    ("tab", "move between the tree and the page, which scrolls"),
    ("?", "this help"),
    ("esc", "close the help"),
    ("q", "quit"),
)

# What the ladders are read from: called with where to say what is being done.
type Load = Callable[[Progress], Sequence[Ladder]]
# A node of the tree as it is labelled: what it is, then a count or the rest of it, shown dim.
type Label = tuple[str, str]


class TuiError(Exception):
    """The interface cannot run; the message says what to do."""


def available() -> bool:
    return importlib.util.find_spec("textual") is not None


def rung_label(rung: Rung) -> Label:
    """A rung in the tree: its warning, then how many hits it has; a free one has none to count."""
    return rung.warning, f"{len(rung.hits):,}" if rung.hits else ""


def ladder_label(ladder: Ladder) -> str:
    """A ladder in the tree: the compiler as it is called, and the language."""
    return f"{ladder.files.compiler.name}, {LANGUAGE_NAMES[ladder.files.language]}"


def files_of(rung: Rung) -> list[tuple[Path, tuple[Hit, ...]]]:
    """Each file a rung reports in, with its hits: the one with the most first, then by name."""
    files: dict[Path, list[Hit]] = {}
    for hit in rung.hits:
        files.setdefault(hit.file, []).append(hit)
    by_name = sorted((file, tuple(hits)) for file, hits in files.items())
    return sorted(by_name, key=lambda each: -len(each[1]))


def file_label(file: Path, hits: Sequence[Hit], project: Path) -> Label:
    """A file in the tree: its name, then how many hits it has and the folder it is in. The folder comes last: the
    tree is narrow, and cuts it first."""
    name = PurePath(shown(file, project))
    folder = "" if name.parent == PurePath() else f" {name.parent.as_posix()}/"
    return name.name, f"{len(hits):,}{folder}"


def hit_label(hit: Hit) -> Label:
    """A hit in the tree, under its file: its line and column, then what the compiler says."""
    return f"{hit.line}:{hit.column}", hit.text


@dataclass(frozen=True, slots=True)
class Excerpt:
    """The code around a hit: its lines, and the number of the first; no lines when the file cannot be read."""

    hit: Hit
    first: int
    code: str


@cache
def _lines(file: Path) -> tuple[str, ...]:
    try:
        return tuple(file.read_text(encoding="utf-8", errors="replace").splitlines())
    except OSError:
        return ()


def excerpt(hit: Hit) -> Excerpt:
    """The line a hit is on with `AROUND` lines each side; a hit on the whole file (line 0) has no code."""
    first = max(hit.line - AROUND, 1)
    code = _lines(hit.file)[first - 1 : hit.line + AROUND] if hit.line else ()
    return Excerpt(hit, first, "\n".join(code))


def heading(ladder: Ladder, rung: Rung, places: Sequence[Hit]) -> list[str]:
    """What is above the places of a rung: the rung, how to climb it, and how many of the places follow when not all
    of them do."""
    lines = [*step_head(ladder, rung), "", *step_how(ladder, rung)]
    if len(places) > MOST_PLACES:
        lines += ["", f"The first {MOST_PLACES} of {count(len(places), 'place')} are shown: choose one for its own."]
    return lines


def help_page() -> str:
    width = max(len(keys) for keys, _ in KEYS)
    return "\n".join(["[bold]Keys[/]", "", *(f"  [bold]{keys:<{width}}[/]  {does}" for keys, does in KEYS)])


def run(load: Load, build: Build, project: Path) -> int:
    """Run the interface, and give its exit status: 0, or what a crash left. `TuiError` without textual; what `load`
    raised is raised here."""
    if not available():
        raise TuiError(NEEDS_TEXTUAL)
    from one_more_warning.tui_app import Browser

    app = Browser(load, build, project)
    app.run()
    if app.error is not None:
        raise app.error
    return app.return_code or 0


__all__ = [
    "AROUND",
    "KEYS",
    "MOST_PLACES",
    "NEEDS_TEXTUAL",
    "Excerpt",
    "Label",
    "Load",
    "TuiError",
    "available",
    "excerpt",
    "file_label",
    "files_of",
    "heading",
    "help_page",
    "hit_label",
    "ladder_label",
    "run",
    "rung_label",
]
