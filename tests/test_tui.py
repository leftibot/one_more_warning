"""The terminal interface: what it shows, and the app driven by its keys."""

from __future__ import annotations

import contextlib
import io
import subprocess
import sys
import tempfile
import threading
import unittest
from collections.abc import AsyncIterator, Iterable, Sequence
from pathlib import Path
from typing import Any
from unittest import mock

from rich.console import Console
from textual.widgets import Static
from textual.widgets.tree import TreeNode
from textual.worker import WorkerCancelled

from one_more_warning import tui
from one_more_warning.build import Build, Unit
from one_more_warning.compilers import Compiler, CompilerError, Policy, Warnings
from one_more_warning.ladder import Files, Ladder, Rung
from one_more_warning.progress import Progress
from one_more_warning.report import ladders
from one_more_warning.trial import Hit, Trial, workers
from one_more_warning.tui_app import Browser, HelpScreen, Loading, NavTree, Pane
from tests.support import GXX
from tests.test_report import SHADOW, CommandTestCase

CODE = "".join(f"int line{number};\n" for number in range(1, 10))


class Project(unittest.TestCase):
    """A ladder made by hand, over two files that exist: the one later by name has the more hits."""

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
        self.five = Hit(self.b, 5, 3, "-Wa[x]", "five [bold]")
        self.one, self.nine = Hit(self.a, 1, 1, "-Wa[x]", "one"), Hit(self.a, 9, 2, "-Wb", "nine\\")
        self.costly = Rung("-Wa[x]", (self.five, self.one, self.nine), ("-Wb",))
        self.free = Rung("-Wfree", ())
        self.ladder = Ladder(files, Trial({}, 0, ()), (self.free, self.costly), {}, (), ())

    def load(self, _progress: Progress) -> Sequence[Ladder]:
        return [self.ladder]


class PagesTest(Project):
    def test_the_tree_s_labels(self) -> None:
        self.assertEqual(tui.rung_label(self.costly), ("-Wa[x]", "3"))
        self.assertEqual(tui.rung_label(Rung("-Wbig", (self.one,) * 1234)), ("-Wbig", "1,234"))
        self.assertEqual(tui.rung_label(self.free), ("-Wfree", ""))
        self.assertEqual(tui.ladder_label(self.ladder), "g++, C++")
        self.assertEqual(tui.file_label(self.a, (self.one, self.nine), self.root), ("a.cpp", "src/ 2"))
        self.assertEqual(tui.file_label(self.b, (self.one,) * 1234, self.root), ("b.cpp", "1,234"))
        self.assertEqual(tui.hit_label(self.five), ("5:3", "five [bold]"))

    def test_a_rung_s_files_are_listed_with_the_most_hits_first_and_then_by_name(self) -> None:
        self.assertEqual(tui.files_of(self.costly), [(self.a, (self.one, self.nine)), (self.b, (self.five,))])
        even = Rung("-Wa", (self.five, self.one))
        self.assertEqual([file for file, _ in tui.files_of(even)], [self.b, self.a])

    def test_an_excerpt_is_the_line_with_two_lines_each_side_as_far_as_the_file_goes(self) -> None:
        around = "\n".join(f"int line{number};" for number in range(3, 8))
        self.assertEqual(tui.excerpt(self.five), tui.Excerpt(self.five, 3, around))
        self.assertEqual(tui.excerpt(self.one), tui.Excerpt(self.one, 1, "int line1;\nint line2;\nint line3;"))
        self.assertEqual(tui.excerpt(self.nine), tui.Excerpt(self.nine, 7, "int line7;\nint line8;\nint line9;"))

    def test_a_hit_on_the_whole_file_or_in_one_that_cannot_be_read_has_no_code(self) -> None:
        whole = Hit(self.a, 0, 0, "-Wa", "")
        self.assertEqual(tui.excerpt(whole), tui.Excerpt(whole, 1, ""))
        gone = Hit(self.root / "gone.cpp", 4, 1, "-Wa", "")
        self.assertEqual(tui.excerpt(gone), tui.Excerpt(gone, 2, ""))

    def test_a_file_is_read_once_and_what_is_not_text_is_still_shown(self) -> None:
        self.a.write_bytes(b"int \xff;\n")
        self.assertEqual(tui.excerpt(self.one).code, "int �;")
        self.a.write_text("changed\n", encoding="utf-8")
        self.assertEqual(tui.excerpt(self.one).code, "int �;")

    def test_the_heading_of_a_rung_says_what_it_is_and_how_to_climb_it(self) -> None:
        self.assertEqual(
            tui.heading(self.ladder, self.costly, self.costly.hits),
            [
                "-Wa[x] (3 fixes in 2 files)",
                "On: g++ 1.2, C++",
                "It also turns on: -Wb",
                "",
                "Enable it with -Werror=a[x], then record it in .one-more-warning.toml:",
                "",
                "  [[climbed]]",
                '  warning = "-Wa[x]"',
                '  compiler = "gcc"',
            ],
        )

    def test_the_heading_says_when_not_every_place_is_shown(self) -> None:
        with mock.patch.object(tui, "MOST_PLACES", 2):
            said = tui.heading(self.ladder, self.costly, self.costly.hits)
            self.assertEqual(said[9:], ["", "The first 2 of 3 places are shown: choose one for its own."])
            self.assertEqual(len(tui.heading(self.ladder, self.costly, self.costly.hits[:2])), 9)

    def test_the_help_lists_the_keys(self) -> None:
        said = tui.help_page().splitlines()
        self.assertEqual(said[:3], ["[bold]Keys[/]", "", "  [bold]up, down   [/]  move in the tree"])
        self.assertEqual(said[-1], "  [bold]q          [/]  quit")
        self.assertEqual(len(said), 2 + len(tui.KEYS))

    def test_without_textual_it_says_how_to_get_it_and_does_not_start(self) -> None:
        self.assertTrue(tui.available())
        with (
            mock.patch.object(tui, "available", return_value=False),
            mock.patch.object(Browser, "run", return_value=None) as ran,
            self.assertRaisesRegex(tui.TuiError, r"^--tui needs textual: pip install textual$"),
        ):
            tui.run(self.load, self.build, self.root)
        ran.assert_not_called()
        with mock.patch("importlib.util.find_spec", return_value=None) as find:
            self.assertFalse(tui.available())
        find.assert_called_once_with("textual")

    def test_the_rest_of_the_command_needs_neither_textual_nor_rich(self) -> None:
        blocked = "import sys; sys.modules.update(textual=None, rich=None); "
        ran = "from one_more_warning.cli import main; from one_more_warning import tui; print(main(['--version']))"
        found = subprocess.run([sys.executable, "-c", blocked + ran], capture_output=True, text=True, check=False)
        self.assertEqual((found.returncode, found.stderr), (0, ""))
        self.assertTrue(found.stdout.startswith("one-more-warning "))


def _text(widget: Any) -> str:
    """What a widget was given to show, as plain text."""
    console = io.StringIO()
    Console(file=console, width=200, color_system=None).print(widget.content)
    return "".join(f"{line.rstrip()}\n" for line in console.getvalue().splitlines())


def _labels(nodes: Iterable[TreeNode[Any]]) -> list[str]:
    return [str(node.label) for node in nodes]


class AppTestCase(Project, unittest.IsolatedAsyncioTestCase):
    @contextlib.asynccontextmanager
    async def shown(self) -> AsyncIterator[tuple[Browser, Any]]:
        """The app and its pilot, once the ladders are read."""
        app = Browser(self.load, self.build, self.root)
        async with app.run_test(size=(120, 40)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()
            yield app, pilot

    @staticmethod
    async def go(pilot: Any, node: TreeNode[Any]) -> None:
        """Move the cursor to `node`, opening the branches it is under."""
        above = node.parent
        while above is not None:
            above.expand()
            above = above.parent
        await pilot.pause()
        node.tree.move_cursor(node)
        await pilot.pause()


class TreeTest(AppTestCase):
    async def test_it_opens_on_the_report_with_each_ladder_s_rungs_in_the_tree(self) -> None:
        async with self.shown() as (app, _pilot):
            self.assertEqual((app.title, app.sub_title), ("one-more-warning", "2 warnings to climb"))
            self.assertFalse(app.query_one(Loading).display)
            self.assertTrue(app.query_one("#main").display)
            self.assertIsNone(app.error)
            tree = app.query_one(NavTree)
            self.assertIs(app.focused, tree)
            self.assertEqual(str(tree.root.label), self.root.name)
            overview, ladder = tree.root.children
            self.assertEqual(_labels([overview, ladder]), ["Overview", "g++, C++"])
            costly, free = ladder.children
            self.assertEqual(_labels([costly, free]), ["Next rungs 1", "Free rungs 1"])
            self.assertEqual((ladder.is_expanded, costly.is_expanded, free.is_expanded), (True, True, False))
            self.assertEqual(_text(app.query_one(Pane)), ladders([self.ladder], self.build) + "\n")

    async def test_a_rung_has_its_files_under_it_and_each_file_its_hits(self) -> None:
        async with self.shown() as (app, _pilot):
            costly, free = app.query_one(NavTree).root.children[1].children
            [rung] = costly.children
            self.assertEqual(_labels([rung]), ["-Wa[x] 3"])
            self.assertEqual(_labels(rung.children), ["a.cpp src/ 2", "b.cpp 1"])
            self.assertEqual(_labels(rung.children[0].children), ["1:1 one", "9:2 nine\\"])
            self.assertEqual(_labels(rung.children[1].children), ["5:3 five [bold]"])
            label: Any = rung.label
            self.assertEqual((str(label.spans[0].style), label.spans[0].start, label.spans[0].end), ("dim", 7, 8))
            self.assertFalse(any(hit.allow_expand for hit in rung.children[0].children))
            self.assertEqual([(str(each.label), each.allow_expand) for each in free.children], [("-Wfree", False)])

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
            self.assertIn("move in the tree", str(app.screen.query_one("#help", Static).content))
            await pilot.press("question_mark")
            self.assertNotIsInstance(app.screen, HelpScreen)
            await pilot.press("question_mark", "escape")
            self.assertNotIsInstance(app.screen, HelpScreen)
            await pilot.press("q")
        self.assertEqual(app.return_code, 0)


class PageTest(AppTestCase):
    async def test_the_page_follows_the_cursor_to_a_rung_a_file_and_one_hit(self) -> None:
        async with self.shown() as (app, pilot):
            pane = app.query_one(Pane)
            await pilot.press("down", "down", "down", "down")
            said = _text(pane)
            self.assertTrue(said.startswith("-Wa[x] (3 fixes in 2 files)\nOn: g++ 1.2, C++\n"))
            self.assertIn('\n  compiler = "gcc"\n\nb.cpp:5:3: five [bold] [-Wa[x]]\n', said)
            self.assertIn("❱ 5 int line5;", said)
            self.assertIn("  3 int line3;", said)
            self.assertLess(said.index("b.cpp:5:3"), said.index("src/a.cpp:1:1: one"))
            await pilot.press("right", "down")
            said = _text(pane)
            self.assertIn("src/a.cpp:1:1: one", said)
            self.assertIn("src/a.cpp:9:2: nine\\ [-Wb]\n", said)
            self.assertNotIn("b.cpp:5:3", said)
            await pilot.press("right", "down", "down")
            said = _text(pane)
            self.assertIn("❱ 9 int line9;", said)
            self.assertNotIn("src/a.cpp:1:1", said)

    async def test_the_branches_and_the_ladder_show_the_ladder_and_the_rest_the_whole_report(self) -> None:
        async with self.shown() as (app, pilot):
            pane, tree = app.query_one(Pane), app.query_one(NavTree)
            overview, ladder = tree.root.children
            costly, free = ladder.children
            summary = "g++ 1.2, C++: 1 file, 1 warning on in all of them"
            for node, expected, too_low in (
                (costly.children[0], "-Wa[x] (3 fixes in 2 files)", False),
                (costly, summary, False),
                (ladder, summary, False),
                (overview, summary, True),
                (free, summary, False),
                (free.children[0], "-Wfree (nothing to fix)", False),
                (tree.root, summary, True),
            ):
                await self.go(pilot, node)
                said = _text(pane)
                self.assertTrue(said.startswith(expected), (str(node.label), said[:60]))
                self.assertEqual("The counts are too low" in said, too_low, str(node.label))

    async def test_a_place_is_in_bold_over_its_code_in_the_file_s_language(self) -> None:
        async with self.shown() as (app, pilot):
            await pilot.press("down", "down", "down", "down")
            page: Any = app.query_one(Pane).content
            first, how, blank, place, code, *rest = page.renderables
            self.assertEqual((first.plain, first.style), ("-Wa[x] (3 fixes in 2 files)", "bold"))
            self.assertEqual((how.plain.splitlines()[0], how.style, blank.plain), ("On: g++ 1.2, C++", "", ""))
            self.assertEqual((place.plain, place.style), ("b.cpp:5:3: five [bold] [-Wa[x]]", "bold"))
            self.assertEqual((code.lexer.name, code.line_numbers, code.start_line), ("C++", True, 3))
            self.assertEqual((code.highlight_lines, code.word_wrap), ({5}, True))
            self.assertEqual(len(rest), 6)

    async def test_no_more_places_than_the_most_are_shown_and_a_hit_without_code_is_only_named(self) -> None:
        self.a.unlink()
        tui._lines.cache_clear()
        async with self.shown() as (app, pilot):
            with mock.patch("one_more_warning.tui_app.MOST_PLACES", 2):
                await pilot.press("down", "down", "down", "down")
                said = _text(app.query_one(Pane))
            self.assertIn("src/a.cpp:1:1: one", said)
            self.assertNotIn("src/a.cpp:9:2", said)
            self.assertNotIn("int line1;", said)


class ReadingTest(AppTestCase):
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
            reading: Any = app.query_one(Loading).content
        start = f"Reading {self.root}\n"
        self.assertEqual(said, [(start, False), (f"{start}\ng++: compiling [x]: 1 of 1\n", True)])
        self.assertEqual((str(reading.spans[0].style), reading.spans[0].end), ("bold", 7))

    async def test_a_page_asked_for_before_the_ladders_are_read_is_not_shown(self) -> None:
        app = Browser(self.load, self.build, self.root)
        with mock.patch.object(app, "query_one") as query:
            app._page(None)
        query.assert_not_called()

    async def test_ladders_that_cannot_be_read_end_it_with_the_reason(self) -> None:
        failed = CompilerError("cannot run g++")

        def load(_progress: Progress) -> Sequence[Ladder]:
            raise failed

        app = Browser(load, self.build, self.root)
        async with app.run_test(size=(120, 40)):
            with contextlib.suppress(WorkerCancelled):
                await app.workers.wait_for_complete()
        self.assertIs(app.error, failed)

    async def test_leaving_stops_the_reading_at_its_next_step(self) -> None:
        reading, left, steps = threading.Event(), threading.Event(), []

        def load(progress: Progress) -> Sequence[Ladder]:
            for step in progress.each("compiling", iter("abc"), 3):
                steps.append(step)
                reading.set()
                left.wait(10)
            return [self.ladder]

        app = Browser(load, self.build, self.root)
        async with app.run_test(size=(120, 40)) as pilot:
            while not reading.is_set():
                await pilot.pause(0.01)
            await pilot.press("q")
        left.set()
        for thread in threading.enumerate():
            if thread is not threading.current_thread():
                thread.join(10)
        self.assertEqual((steps, app.ladders, app.error), (["a"], None, None))

    async def test_what_is_read_after_it_is_left_is_told_to_no_one(self) -> None:
        for load in (self.load, mock.Mock(side_effect=CompilerError("late"))):
            app = Browser(load, self.build, self.root)
            app.on_unmount()
            with mock.patch.object(app, "call_from_thread") as told:
                app._read()
            told.assert_not_called()


class PoolTest(unittest.TestCase):
    def test_work_given_up_is_not_started(self) -> None:
        started: list[int] = []
        first, done = threading.Event(), threading.Event()

        def work(number: int) -> int:
            started.append(number)
            first.set()
            done.wait(10)
            return number

        with self.assertRaisesRegex(RuntimeError, "given up"), workers(1) as pool:
            pool.map(work, range(5))
            first.wait(10)
            # The one that runs ends a moment after the rest are given up.
            threading.Timer(0.2, done.set).start()
            raise RuntimeError("given up")
        self.assertEqual(started, [0])
        with workers(2) as pool:
            self.assertEqual(list(pool.map(work, range(5))), [0, 1, 2, 3, 4])


class CommandTest(CommandTestCase):
    def test_report_tui_runs_the_interface_on_the_project_s_ladders(self) -> None:
        self.write({"src/a.cpp": SHADOW})
        self.commands([GXX, "-Wall", "../src/a.cpp"])
        ran: list[Browser] = []

        def run(app: Browser) -> None:
            ran.append(app)

        with mock.patch.object(Browser, "run", run):
            self.assertEqual(self.run_it("report", "--tui"), (0, "", ""))
        [app] = ran
        self.assertEqual((app.project, app.build.path), (self.root, self.root / "build" / "compile_commands.json"))
        said: list[str] = []
        [ladder] = app.load(Progress(said.append))
        self.assertIn("-Wshadow", [rung.warning for rung in ladder.rungs])
        self.assertIn(f"{GXX}: compiling: 1 of 1", said)

    def test_what_the_interface_could_not_do_is_said_as_the_command_says_it(self) -> None:
        self.write({"src/a.cpp": SHADOW})
        self.commands([GXX, "-Wall", "../src/a.cpp"])

        def fail(app: Browser) -> None:
            app.error = CompilerError("cannot run g++")

        with mock.patch.object(Browser, "run", fail):
            self.assertEqual(self.run_it("report", "--tui"), (2, "", "one-more-warning: cannot run g++\n"))
        with mock.patch.object(tui, "available", return_value=False):
            needs = "one-more-warning: --tui needs textual: pip install textual\n"
            self.assertEqual(self.run_it("report", "--tui"), (2, "", needs))

    def test_a_crash_in_the_interface_is_its_exit_status(self) -> None:
        self.write({"src/a.cpp": SHADOW})
        self.commands([GXX, "-Wall", "../src/a.cpp"])
        with (
            mock.patch.object(Browser, "run", return_value=None),
            mock.patch.object(Browser, "return_code", new_callable=mock.PropertyMock, return_value=1),
        ):
            self.assertEqual(self.run_it("report", "--tui")[0], 1)
