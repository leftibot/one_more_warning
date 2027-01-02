"""The terminal interface (`report --tui`, with textual: `pip install one-more-warning[tui]`): browse the warnings that
are off, and the code each one reports.

This module is what the interface shows, as text; `one_more_warning.tui_app` is the app, imported only when textual is
installed.
"""

from __future__ import annotations

import importlib.util
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from one_more_warning.build import Build
from one_more_warning.compilers import LANGUAGE_NAMES
from one_more_warning.ladder import Ladder, Rung
from one_more_warning.progress import Progress
from one_more_warning.report import count, ladders, shown, step_head, step_how
from one_more_warning.trial import Hit

# The places of a rung or a file shown with their code; the rest are reached by choosing a file.
MOST_PLACES = 40
# The lines of code shown above and below a place.
AROUND = 2
NEEDS_TEXTUAL = "one-more-warning: --tui needs textual: pip install one-more-warning[tui]"
KEYS = (
    ("up, down", "move in the tree"),
    ("right, left", "open or close a branch"),
    ("enter", "show what is selected"),
    ("tab", "move between the tree and the page, which scrolls"),
    ("?", "this help"),
    ("q", "quit"),
)

# What the ladders are read from: called with where to say what is being done.
Load = Callable[[Progress], Sequence[Ladder]]


def available() -> bool:
    return importlib.util.find_spec("textual") is not None


def markup(text: object) -> str:
    """`text` safe in textual's markup."""
    return str(text).replace("[", "\\[")


def rung_label(rung: Rung) -> str:
    """A rung in the tree: how many hits it has, then its warning."""
    return f"[dim]{len(rung.hits):>5,}[/] {markup(rung.warning)}"


def ladder_label(ladder: Ladder) -> str:
    """A ladder in the tree: the compiler as it is called, and the language."""
    return markup(f"{ladder.files.compiler.name}, {LANGUAGE_NAMES[ladder.files.language]}")


def files_of(rung: Rung, project: Path) -> list[tuple[Path, str]]:
    """Each file a rung reports in, with its label: the one with the most hits first."""
    hits = Counter(hit.file for hit in rung.hits)
    ordered = sorted(hits, key=lambda file: (-hits[file], file))
    return [(file, f"[dim]{hits[file]:>5,}[/] {markup(shown(file, project))}") for file in ordered]


def places(rung: Rung, file: Path | None) -> tuple[Hit, ...]:
    """The hits of a rung: all of them, or those in `file`."""
    return tuple(hit for hit in rung.hits if file in (None, hit.file))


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


def heading(ladder: Ladder, rung: Rung, project: Path, file: Path | None) -> str:
    """What is above the places of a rung: the rung, how to climb it, and how many places follow."""
    found = places(rung, file)
    lines = [
        f"[bold]{markup(line)}[/]" if not index else markup(line) for index, line in enumerate(step_head(ladder, rung))
    ]
    lines += ["", *map(markup, step_how(ladder, rung))]
    if file is not None:
        lines += ["", f"[bold]{markup(shown(file, project))}[/]: {count(len(found), 'place')}"]
    if len(found) > MOST_PLACES:
        lines += ["", f"The first {MOST_PLACES} of {count(len(found), 'place')} are shown: choose a file for its own."]
    return "\n".join(lines)


def overview(found: Sequence[Ladder], build: Build) -> str:
    """The report, as `one-more-warning report` prints it."""
    return markup(ladders(found, build))


def help_page() -> str:
    width = max(len(keys) for keys, _ in KEYS)
    return "\n".join(["[bold]Keys[/]", "", *(f"  [bold]{keys:<{width}}[/]  {does}" for keys, does in KEYS)])


def run(load: Load, build: Build, project: Path) -> int:
    """Run the interface; its exit status is 0, or 2 when textual is missing or the ladders cannot be read."""
    if not available():
        print(NEEDS_TEXTUAL, file=sys.stderr)
        return 2
    from one_more_warning.tui_app import Browser

    app = Browser(load, build, project)
    status = app.run() or 0
    if app.failed:
        print(f"one-more-warning: {app.failed}", file=sys.stderr)
    return status


__all__ = [
    "AROUND",
    "KEYS",
    "MOST_PLACES",
    "NEEDS_TEXTUAL",
    "Excerpt",
    "Load",
    "available",
    "excerpt",
    "files_of",
    "heading",
    "help_page",
    "ladder_label",
    "markup",
    "overview",
    "places",
    "run",
    "rung_label",
]
