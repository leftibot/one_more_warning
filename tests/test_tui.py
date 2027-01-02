"""The terminal interface: what it shows, and the app driven by its keys."""

from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any
from unittest import mock

from rich.console import Console
from rich.text import Text
from textual.widgets import Static
from textual.worker import WorkerCancelled

from one_more_warning import tui
from one_more_warning.build import Build, Unit
from one_more_warning.cli import main
from one_more_warning.compilers import Compiler, CompilerError, Policy, Warnings
from one_more_warning.ladder import Files, Ladder, Rung
from one_more_warning.progress import Progress
from one_more_warning.trial import Hit, Trial
from one_more_warning.tui_app import Browser, HelpScreen, Loading, NavTree, Pane
from tests.support import GXX
from tests.test_report import SHADOW, CommandTestCase

CODE = "".join(f"int line{number};\n" for number in range(1, 10))


class Project(unittest.TestCase):
    """A ladder made by hand, over two files that exist."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.a, self.b = self.root / "src" / "a.cpp", self.root / "b.cpp"
        self.a.parent.mkdir()
        self.a.write_text(CODE, encoding="utf-8")
        self.b.write_text(CODE, encoding="utf-8")
        tui._lines.cache_clear()
        unit = Unit(self.a, self.root, "/usr/bin/g++", (), "c++")
        compiler = Compiler("/usr/bin/g++", "gcc", "g++ 1.2", Policy({}, {}, ()))
        self.build = Build(self.root / "compile_commands.json", (unit,), (("gone.cpp", "no such file"),))
        files = Files(compiler, "c++", ((unit, Warnings(frozenset({"-Won"}), frozenset(), frozenset())),))
        self.costly = Rung(
            "-Wa[x]",
            (
                Hit(self.b, 5, 3, "-Wa[x]", "five"),
                Hit(self.a, 1, 1, "-Wa[x]", "one"),
                Hit(self.a, 9, 2, "-Wb", "nine"),
            ),
            ("-Wb",),
        )
        self.free = Rung("-Wfree", ())
        self.ladder = Ladder(files, Trial({}, 0, ()), (self.free, self.costly), {}, (), ())

    def load(self, _progress: Progress) -> Sequence[Ladder]:
        return [self.ladder]


class PagesTest(Project):
    def test_the_tree_s_labels(self) -> None:
        self.assertEqual(tui.rung_label(self.costly), "[dim]    3[/] -Wa\\[x]")
        self.assertEqual(tui.rung_label(Rung("-Wbig", (Hit(self.a, 1, 1, "-Wbig", ""),) * 1234)), "[dim]1,234[/] -Wbig")
        self.assertEqual(tui.ladder_label(self.ladder), "g++, C++")
        self.assertEqual(tui.markup("a[b] [c]"), "a\\[b] \\[c]")

    def test_a_rung_s_files_are_listed_with_the_most_hits_first_and_then_by_name(self) -> None:
        self.assertEqual(
            tui.files_of(self.costly, self.root),
            [(self.a, "[dim]    2[/] src/a.cpp"), (self.b, "[dim]    1[/] b.cpp")],
        )
        even = Rung("-Wa", (Hit(self.b, 1, 1, "-Wa", ""), Hit(self.a, 1, 1, "-Wa", "")))
        self.assertEqual([file for file, _ in tui.files_of(even, self.root)], [self.b, self.a])
        bracketed = Rung("-Wz", (Hit(self.root / "x[1].c", 1, 1, "", ""),))
        self.assertEqual(tui.files_of(bracketed, self.root), [(self.root / "x[1].c", "[dim]    1[/] x\\[1].c")])

    def test_a_rung_s_places_are_all_of_them_or_those_of_one_file(self) -> None:
        self.assertEqual(tui.places(self.costly, None), self.costly.hits)
        self.assertEqual(tui.places(self.costly, self.a), self.costly.hits[1:])

    def test_an_excerpt_is_the_line_with_two_lines_each_side_as_far_as_the_file_goes(self) -> None:
        middle, top, end = self.costly.hits
        self.assertEqual(
            tui.excerpt(middle), tui.Excerpt(middle, 3, "".join(f"int line{n};\n" for n in range(3, 8))[:-1])
        )
        self.assertEqual(tui.excerpt(top), tui.Excerpt(top, 1, "int line1;\nint line2;\nint line3;"))
        self.assertEqual(tui.excerpt(end), tui.Excerpt(end, 7, "int line7;\nint line8;\nint line9;"))

    def test_a_hit_on_the_whole_file_or_in_one_that_cannot_be_read_has_no_code(self) -> None:
        whole = Hit(self.a, 0, 0, "-Wa", "")
        self.assertEqual(tui.excerpt(whole), tui.Excerpt(whole, 1, ""))
        gone = Hit(self.root / "gone.cpp", 4, 1, "-Wa", "")
        self.assertEqual(tui.excerpt(gone), tui.Excerpt(gone, 2, ""))

    def test_a_file_is_read_once_and_what_is_not_text_is_still_shown(self) -> None:
        self.a.write_bytes(b"int \xff;\n")
        hit = Hit(self.a, 1, 1, "-Wa", "")
        self.assertEqual(tui.excerpt(hit).code, "int �;")
        self.a.write_text("changed\n", encoding="utf-8")
        self.assertEqual(tui.excerpt(hit).code, "int �;")

    def test_the_heading_of_a_rung_says_what_it_is_and_how_to_climb_it(self) -> None:
        self.assertEqual(
            tui.heading(self.ladder, self.costly, self.root, None).splitlines(),
            [
                "[bold]-Wa\\[x] (3 fixes in 2 files)[/]",
                "On: g++ 1.2, C++",
                "It also turns on: -Wb",
                "",
                "Enable it with -Werror=a\\[x], then record it in .one-more-warning.toml:",
                "",
                "  \\[\\[climbed]]",
                '  warning = "-Wa\\[x]"',
                '  compiler = "gcc"',
            ],
        )

    def test_the_heading_of_a_file_names_it_and_counts_its_places(self) -> None:
        said = tui.heading(self.ladder, self.costly, self.root, self.a).splitlines()
        self.assertEqual(said[9:], ["", "[bold]src/a.cpp[/]: 2 places"])
        said = tui.heading(self.ladder, self.costly, self.root, self.b).splitlines()
        self.assertEqual(said[-1], "[bold]b.cpp[/]: 1 place")

    def test_the_heading_says_when_not_every_place_is_shown(self) -> None:
        with mock.patch.object(tui, "MOST_PLACES", 2):
            said = tui.heading(self.ladder, self.costly, self.root, None).splitlines()
            self.assertEqual(said[9:], ["", "The first 2 of 3 places are shown: choose a file for its own."])
            self.assertEqual(len(tui.heading(self.ladder, self.costly, self.root, self.a).splitlines()), 11)

    def test_the_overview_is_the_report_and_the_help_lists_the_keys(self) -> None:
        self.assertIn("g++ 1.2, C++: 1 file, 1 warning on in all of them", tui.overview([self.ladder], self.build))
        self.assertIn("  -Wa\\[x]", tui.overview([self.ladder], self.build))
        said = tui.help_page().splitlines()
        self.assertEqual(said[:3], ["[bold]Keys[/]", "", "  [bold]up, down   [/]  move in the tree"])
        self.assertEqual(said[-1], "  [bold]q          [/]  quit")
        self.assertEqual(len(said), 2 + len(tui.KEYS))

    def test_without_textual_it_says_how_to_get_it(self) -> None:
        self.assertTrue(tui.available())
        errors = io.StringIO()
        with (
            mock.patch.object(tui, "available", return_value=False),
            mock.patch.object(Browser, "run", return_value=0) as ran,
            contextlib.redirect_stderr(errors),
        ):
            self.assertEqual(tui.run(self.load, self.build, self.root), 2)
        ran.assert_not_called()
        self.assertEqual(
            errors.getvalue(), "one-more-warning: --tui needs textual: pip install one-more-warning[tui]\n"
        )
        with mock.patch("importlib.util.find_spec", return_value=None) as find:
            self.assertFalse(tui.available())
        find.assert_called_once_with("textual")


def _text(widget: Any) -> str:
    """What a widget was given to show, as plain text."""
    console = io.StringIO()
    content = widget.content
    shown = Text.from_markup(content) if isinstance(content, str) else content
    Console(file=console, width=200, color_system=None).print(shown)
    return console.getvalue()


class AppTest(Project, unittest.IsolatedAsyncioTestCase):
    @contextlib.asynccontextmanager
    async def shown(self) -> AsyncIterator[tuple[Browser, Any]]:
        """The app and its pilot, once the ladders are read."""
        app = Browser(self.load, self.build, self.root)
        async with app.run_test(size=(120, 40)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()
            yield app, pilot

    async def test_it_opens_on_the_report_with_each_ladder_s_rungs_in_the_tree(self) -> None:
        async with self.shown() as (app, _pilot):
            self.assertEqual((app.title, app.sub_title), ("one-more-warning", "2 warnings to climb"))
            self.assertFalse(app.query_one(Loading).display)
            self.assertEqual(app.failed, "")
            self.assertTrue(app.query_one("#main").display)
            tree = app.query_one(NavTree)
            self.assertIs(app.focused, tree)
            self.assertEqual(str(tree.root.label), self.root.name)
            overview, ladder = tree.root.children
            self.assertEqual((str(overview.label), str(ladder.label)), ("Overview", "g++, C++"))
            costly, free = ladder.children
            self.assertEqual((str(costly.label), str(free.label)), ("Next rungs 1", "Free rungs 1"))
            self.assertEqual((ladder.is_expanded, costly.is_expanded, free.is_expanded), (True, True, False))
            [rung] = costly.children
            self.assertEqual(str(rung.label), "    3 -Wa[x]")
            self.assertEqual([str(file.label) for file in rung.children], ["    2 src/a.cpp", "    1 b.cpp"])
            self.assertEqual(
                [(str(each.label), each.allow_expand) for each in free.children], [("    0 -Wfree", False)]
            )
            self.assertIn("The counts are too low: 1 file could not be checked", _text(app.query_one(Pane)))

    async def test_the_page_follows_the_cursor_to_a_ladder_a_rung_and_a_file(self) -> None:
        async with self.shown() as (app, pilot):
            pane = app.query_one(Pane)
            summary = "g++ 1.2, C++: 1 file, 1 warning on in all of them"
            await pilot.press("down", "down", "down", "down")
            said = _text(pane)
            self.assertTrue(said.startswith("-Wa[x] (3 fixes in 2 files)"))
            self.assertIn("\n\nb.cpp:5:3: five [-Wa[x]]\n", said)
            self.assertIn("❱ 5 int line5;", said)
            self.assertIn("  3 int line3;", said)
            self.assertLess(said.index("b.cpp:5:3"), said.index("src/a.cpp:1:1: one"))
            await pilot.press("right", "down")
            said = _text(pane)
            self.assertIn("src/a.cpp: 2 places", said)
            self.assertIn("❱ 9 int line9;", said)
            self.assertNotIn("b.cpp:5:3", said)
            # Back up the tree: the rungs' branch and the ladder show the ladder, and the rest the whole report.
            for keys, expected, too_low in (
                (("up", "up"), summary, False),
                (("up",), summary, False),
                (("up",), summary, True),
                (("up",), summary, True),
                (("end",), summary, False),
                (("right", "right"), "-Wfree (nothing to fix)", False),
            ):
                await pilot.press(*keys)
                said = _text(pane)
                self.assertTrue(said.startswith(expected), (keys, said[:60]))
                self.assertEqual("The counts are too low" in said, too_low, keys)

    async def test_a_place_is_in_bold_over_its_code_in_the_file_s_language(self) -> None:
        async with self.shown() as (app, pilot):
            await pilot.press("down", "down", "down", "down")
            page: Any = app.query_one(Pane).content
            heading, blank, place, code, *rest = page.renderables
            self.assertEqual((heading.plain.splitlines()[0], blank.plain), ("-Wa[x] (3 fixes in 2 files)", ""))
            self.assertEqual((place.plain, place.style), ("b.cpp:5:3: five [-Wa[x]]", "bold"))
            self.assertEqual((code.lexer.name, code.line_numbers, code.start_line), ("C++", True, 3))
            self.assertEqual((code.highlight_lines, code.word_wrap), ({5}, False))
            self.assertEqual(len(rest), 6)

    async def test_no_more_places_than_the_most_are_shown_and_a_hit_without_code_is_only_named(self) -> None:
        self.b.unlink()
        tui._lines.cache_clear()
        async with self.shown() as (app, pilot):
            with mock.patch("one_more_warning.tui_app.MOST_PLACES", 2):
                await pilot.press("down", "down", "down", "down")
                said = _text(app.query_one(Pane))
            self.assertIn("src/a.cpp:1:1: one", said)
            self.assertNotIn("src/a.cpp:9:2", said)
            self.assertNotIn("int line5;", said)

    async def test_right_and_left_open_enter_close_and_leave_a_branch(self) -> None:
        async with self.shown() as (app, pilot):
            tree = app.query_one(NavTree)
            free = tree.root.children[1].children[1]
            tree.move_cursor(free)
            await pilot.press("right")
            self.assertTrue(free.is_expanded)
            await pilot.press("right")
            self.assertIs(tree.cursor_node, free.children[0])
            await pilot.press("right")
            self.assertIs(tree.cursor_node, free.children[0])
            await pilot.press("left")
            self.assertIs(tree.cursor_node, free)
            await pilot.press("left")
            self.assertFalse(free.is_expanded)
            tree.move_cursor(tree.root)
            await pilot.press("left", "left")
            self.assertIs(tree.cursor_node, tree.root)
            for action in (tree.action_open_or_enter, tree.action_close_or_leave):
                with mock.patch.object(NavTree, "cursor_node", None):
                    action()

    async def test_the_help_opens_over_the_app_and_closes(self) -> None:
        async with self.shown() as (app, pilot):
            await pilot.press("question_mark")
            self.assertIsInstance(app.screen, HelpScreen)
            self.assertIn("move in the tree", _text(app.screen.query_one("#help", Static)))
            await pilot.press("question_mark")
            self.assertNotIsInstance(app.screen, HelpScreen)
            await pilot.press("question_mark", "escape")
            self.assertNotIsInstance(app.screen, HelpScreen)
            await pilot.press("q")
        self.assertEqual(app.return_code, 0)

    async def test_while_it_reads_it_says_what_is_being_done(self) -> None:
        said: list[tuple[str, bool]] = []

        def load(progress: Progress) -> Sequence[Ladder]:
            said.append((_text(app.query_one(Loading)), app.query_one("#main").display))
            for _ in progress.each("g++: compiling [x]", iter("a"), 1):
                said.append((_text(app.query_one(Loading)), app.query_one(Loading).display))
            return [self.ladder]

        app = Browser(load, self.build, self.root)
        async with app.run_test(size=(120, 40)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()
        reading = f"Reading {self.root}\n"
        self.assertEqual(said, [(reading, False), (f"{reading}\ng++: compiling [x]: 1 of 1\n", True)])

    async def test_a_page_asked_for_before_the_ladders_are_read_is_not_shown(self) -> None:
        app = Browser(self.load, self.build, self.root)
        with mock.patch.object(app, "query_one") as query:
            app._page(None)
        query.assert_not_called()

    async def test_ladders_that_cannot_be_read_end_it_with_the_reason(self) -> None:
        def load(_progress: Progress) -> Sequence[Ladder]:
            raise CompilerError("cannot run g++")

        app = Browser(load, self.build, self.root)
        async with app.run_test(size=(120, 40)):
            with contextlib.suppress(WorkerCancelled):
                await app.workers.wait_for_complete()
        self.assertEqual(app.return_value, 2)
        self.assertEqual(app.failed, "cannot run g++")


class CommandTest(CommandTestCase):
    def test_report_tui_runs_the_interface_on_the_project_s_ladders(self) -> None:
        self.write({"src/a.cpp": SHADOW})
        self.commands([GXX, "-Wall", "../src/a.cpp"])
        ran: list[Browser] = []

        def run(app: Browser) -> int:
            ran.append(app)
            return 0

        with mock.patch.object(Browser, "run", run):
            self.assertEqual(self.run_it("report", "--tui"), (0, "", ""))
        [app] = ran
        self.assertEqual((app.project, app.build.path), (self.root, self.root / "build" / "compile_commands.json"))
        said: list[str] = []
        [ladder] = app.load(Progress(said.append))
        self.assertIn("-Wshadow", [rung.warning for rung in ladder.rungs])
        self.assertIn(f"{GXX}: compiling: 1 of 1", said)
        with mock.patch.object(Browser, "run", return_value=None):
            self.assertEqual(main(["report", str(self.root), "--tui"]), 0)

        def fail(app: Browser) -> int:
            app.failed = "cannot run g++"
            return 2

        with mock.patch.object(Browser, "run", fail):
            self.assertEqual(self.run_it("report", "--tui"), (2, "", "one-more-warning: cannot run g++\n"))
