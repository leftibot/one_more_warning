"""The terminal interface's app (see `one_more_warning.tui`), which needs textual: imported only when it is
installed."""

from __future__ import annotations

from collections.abc import Sequence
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

from one_more_warning.build import Build, BuildError
from one_more_warning.compilers import CompilerError
from one_more_warning.ladder import Ladder, Rung
from one_more_warning.progress import Progress
from one_more_warning.report import count, ladder_summary, place
from one_more_warning.state import StateError
from one_more_warning.tui import (
    MOST_PLACES,
    Load,
    excerpt,
    files_of,
    heading,
    help_page,
    ladder_label,
    markup,
    overview,
    places,
    rung_label,
)

# The exit status when the ladders cannot be read, as the command line gives it.
NO_ANSWER = 2
LEXERS = {"c": "c", "c++": "cpp"}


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


class Browser(App[int]):
    """Reads the ladders in a worker, saying what is being done, then shows them.

    A node of the tree holds what its page is of: a ladder, a rung of one with the file whose places to show (None:
    all of them), or nothing for the report.
    """

    CSS = """
    Loading { height: 1fr; border: round $accent; padding: 1 2; }
    #main { height: 1fr; }
    NavTree { width: 44; border-right: solid $panel; }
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
        # Why the ladders could not be read, when they could not.
        self.failed = ""

    def compose(self) -> ComposeResult:
        yield Header()
        yield Loading(f"[bold]Reading[/] {markup(self.project)}")
        with Horizontal(id="main"):
            yield NavTree(markup(self.project.name))
            with VerticalScroll():
                yield Pane()
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#main").display = False
        self.run_worker(self._read, thread=True)

    def _read(self) -> None:
        try:
            found = self.load(Progress(lambda text: self.call_from_thread(self._doing, text)))
        except (BuildError, CompilerError, StateError) as error:
            self.call_from_thread(self._fail, str(error))
        else:
            self.call_from_thread(self._show, found)

    def _fail(self, why: str) -> None:
        self.failed = why
        self.exit(NO_ANSWER)

    def _doing(self, text: str) -> None:
        self.query_one(Loading).update(f"[bold]Reading[/] {markup(self.project)}\n\n{markup(text)}")

    def _show(self, found: Sequence[Ladder]) -> None:
        self.ladders = found
        rungs = sum(len(ladder.rungs) for ladder in found)
        self.sub_title = f"{count(rungs, 'warning')} to climb"
        self.query_one(Loading).display = False
        self.query_one("#main").display = True
        tree = self.query_one(NavTree)
        tree.root.add_leaf("Overview")
        for ladder in found:
            branch = tree.root.add(ladder_label(ladder), data=ladder, expand=True)
            costly = branch.add(f"Next rungs [dim]{len(ladder.costly)}[/]", data=ladder, expand=True)
            for rung in ladder.costly:
                node = costly.add(rung_label(rung), data=(ladder, rung, None))
                for file, label in files_of(rung, self.project):
                    node.add_leaf(label, data=(ladder, rung, file))
            free = branch.add(f"Free rungs [dim]{len(ladder.free)}[/]", data=ladder)
            for rung in ladder.free:
                free.add_leaf(rung_label(rung), data=(ladder, rung, None))
        tree.root.expand()
        tree.focus()
        self._page(None)

    def _page(self, of: Ladder | tuple[Ladder, Rung, Path | None] | None) -> None:
        if self.ladders is None:
            return
        pane = self.query_one(Pane)
        if isinstance(of, tuple):
            pane.update(self._rung(*of))
        elif of is not None:
            pane.update(markup(ladder_summary(of)))
        else:
            pane.update(overview(self.ladders, self.build))

    def _rung(self, ladder: Ladder, rung: Rung, file: Path | None) -> RenderableType:
        """A rung's page: what it is and how to climb it, then each place with its code."""
        parts: list[RenderableType] = [Text.from_markup(heading(ladder, rung, self.project, file))]
        for hit in places(rung, file)[:MOST_PLACES]:
            found = excerpt(hit)
            parts += [Text(""), Text(place(hit, self.project).strip(), style="bold")]
            if found.code:
                lexer = LEXERS[ladder.files.language]
                parts.append(
                    Syntax(found.code, lexer, line_numbers=True, start_line=found.first, highlight_lines={hit.line})
                )
        return Group(*parts)

    def on_tree_node_highlighted(self, event: Tree.NodeHighlighted[Any]) -> None:
        """The page follows the cursor: nothing needs choosing twice."""
        self._page(event.node.data)

    def action_help(self) -> None:
        self.push_screen(HelpScreen())
