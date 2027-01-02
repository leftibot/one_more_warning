"""The terminal interface's app (see `one_more_warning.tui`), which needs textual: imported only when it is
installed."""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, ClassVar

from rich.console import Group, RenderableType
from rich.syntax import Syntax
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Footer, Header, Static, Tree
from textual.widgets.tree import TreeNode

from one_more_warning.build import Build, BuildError
from one_more_warning.compilers import CompilerError
from one_more_warning.ladder import Ladder, Rung
from one_more_warning.progress import Progress
from one_more_warning.report import count, ladder_summary, ladders, place
from one_more_warning.state import StateError
from one_more_warning.trial import Hit
from one_more_warning.tui import (
    MOST_PLACES,
    Label,
    Load,
    excerpt,
    file_label,
    files_of,
    heading,
    help_page,
    hit_label,
    ladder_label,
    rung_label,
)

LEXERS = {"c": "c", "c++": "cpp"}


class _Left(Exception):
    """The interface was left while the ladders were read: the reading stops."""


def _labelled(label: Label) -> Text:
    """A label of the tree: what it is, then the rest of it, dim, as emptyproof's tree counts. Nothing of it is
    markup."""
    return Text.assemble(label[0], *((" ", (label[1], "dim")) if label[1] else ()))


class NavTree(Tree[Any]):
    """The navigation tree with the usual arrow keys: Right opens a branch or enters it, Left closes it or moves to
    its parent."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("right", "open_or_enter", "Open", show=False),
        Binding("left", "close_or_leave", "Close", show=False),
    ]

    def action_open_or_enter(self) -> None:
        node = self.cursor_node
        if node is None:
            return
        if node.is_expanded and node.children:
            self.move_cursor(node.children[0])
        elif node.allow_expand:
            node.expand()

    def action_close_or_leave(self) -> None:
        node = self.cursor_node
        if node is None:
            return
        if node.is_expanded:
            node.collapse()
        elif node.parent is not None:
            self.move_cursor(node.parent)


class Pane(Static):
    """The page shown beside the tree: the app's one, so a query by its type finds it."""


class Loading(Static):
    """What is being done while the ladders are read: the app's one."""


class HelpScreen(ModalScreen[None]):
    """The key help (`?`), over the app until Escape closes it."""

    CSS = """
    HelpScreen { align: center middle; }
    #help { width: auto; height: auto; border: round $accent; padding: 1 2; background: $surface; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "dismiss", "Close the help"),
        Binding("question_mark", "dismiss", "Close the help", show=False),
    ]

    def compose(self) -> ComposeResult:
        yield Static(help_page(), id="help")


class Browser(App[None]):
    """Reads the ladders in a worker, saying what is being done, then shows them.

    A node of the tree holds what its page is of: a ladder, a rung of one with the hits to show (all of its own, a
    file's, or one), or nothing for the report.
    """

    CSS = """
    Loading { height: 1fr; border: round $accent; padding: 1 2; }
    #main { height: 1fr; }
    NavTree { width: 44; border-right: solid $panel; overflow-x: hidden; }
    Pane { padding: 1 2; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("q", "quit", "Quit"),
        Binding("question_mark", "help", "Help"),
    ]
    TITLE = "one-more-warning"

    def __init__(self, load: Load, build: Build, project: Path) -> None:
        super().__init__()
        self.load, self.build, self.project = load, build, project
        self.ladders: Sequence[Ladder] | None = None
        # What reading the ladders raised, when it raised what the command answers for.
        self.error: Exception | None = None
        self._left = threading.Event()

    def compose(self) -> ComposeResult:
        yield Header()
        yield Loading(self._reading())
        with Horizontal(id="main"):
            yield NavTree(Text(self.project.name))
            with VerticalScroll():
                yield Pane()
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#main").display = False
        self.run_worker(self._read, thread=True)

    def on_unmount(self) -> None:
        self._left.set()

    def _read(self) -> None:
        try:
            found = self.load(Progress(self._say))
        except _Left:
            return
        except (BuildError, CompilerError, StateError) as error:
            self._tell(self._fail, error)
        else:
            self._tell(self._show, found)

    def _tell[T](self, what: Callable[[T], None], of: T) -> None:
        """From the worker, have the app do `what`: unless it was left meanwhile, when no one is there to."""
        if not self._left.is_set():
            self.call_from_thread(what, of)

    def _say(self, text: str) -> None:
        """Progress, from the worker: once the interface is left, it stops the reading."""
        if self._left.is_set():
            raise _Left
        self.call_from_thread(self._doing, text)

    def _fail(self, error: Exception) -> None:
        self.error = error
        self.exit()

    def _reading(self, text: str = "") -> Text:
        return Text.assemble(("Reading", "bold"), f" {self.project}", *([f"\n\n{text}"] * bool(text)))

    def _doing(self, text: str) -> None:
        self.query_one(Loading).update(self._reading(text))

    def _show(self, found: Sequence[Ladder]) -> None:
        self.ladders = found
        rungs = sum(len(ladder.rungs) for ladder in found)
        self.sub_title = f"{count(rungs, 'warning')} to climb"
        self.query_one(Loading).display = False
        self.query_one("#main").display = True
        tree = self.query_one(NavTree)
        tree.root.add_leaf("Overview")
        for ladder in found:
            branch = tree.root.add(Text(ladder_label(ladder)), data=ladder, expand=True)
            costly = branch.add(f"Next rungs [dim]{len(ladder.costly)}[/]", data=ladder, expand=True)
            for rung in ladder.costly:
                self._add_rung(costly, ladder, rung)
            free = branch.add(f"Free rungs [dim]{len(ladder.free)}[/]", data=ladder)
            for rung in ladder.free:
                free.add_leaf(_labelled(rung_label(rung)), data=(ladder, rung, ()))
        tree.root.expand()
        tree.focus()
        self._page(None)

    def _add_rung(self, branch: TreeNode[Any], ladder: Ladder, rung: Rung) -> None:
        """A rung that has hits, with its files under it and each file's hits under the file."""
        node = branch.add(_labelled(rung_label(rung)), data=(ladder, rung, rung.hits))
        for file, hits in files_of(rung):
            within = node.add(_labelled(file_label(file, hits, self.project)), data=(ladder, rung, hits))
            for hit in hits:
                within.add_leaf(_labelled(hit_label(hit)), data=(ladder, rung, (hit,)))

    def _page(self, of: Ladder | tuple[Ladder, Rung, tuple[Hit, ...]] | None) -> None:
        if self.ladders is None:
            return
        pane = self.query_one(Pane)
        if isinstance(of, tuple):
            pane.update(self._rung(*of))
        elif of is not None:
            pane.update(Text(ladder_summary(of)))
        else:
            pane.update(Text(ladders(self.ladders, self.build)))

    def _rung(self, ladder: Ladder, rung: Rung, hits: tuple[Hit, ...]) -> RenderableType:
        """A rung's page: what it is and how to climb it, then each of `hits` with its code."""
        first, *rest = heading(ladder, rung, hits)
        parts: list[RenderableType] = [Text(first, style="bold"), Text("\n".join(rest))]
        for hit in hits[:MOST_PLACES]:
            found = excerpt(hit)
            parts += [Text(""), Text(place(hit, self.project).strip(), style="bold")]
            if found.code:
                lexer = LEXERS[ladder.files.language]
                parts.append(
                    Syntax(
                        found.code,
                        lexer,
                        line_numbers=True,
                        start_line=found.first,
                        highlight_lines={hit.line},
                        # A long line is wrapped: the place in it is never cut off.
                        word_wrap=True,
                    )
                )
        return Group(*parts)

    def on_tree_node_highlighted(self, event: Tree.NodeHighlighted[Any]) -> None:
        """The page follows the cursor: nothing needs choosing twice."""
        self._page(event.node.data)

    def action_help(self) -> None:
        self.push_screen(HelpScreen())
