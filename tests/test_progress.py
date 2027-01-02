"""The line that says what is being done, on a terminal."""

from __future__ import annotations

import contextlib
import io
import re
import unittest
from collections.abc import Iterator

from one_more_warning.cli import main
from one_more_warning.progress import QUIET, Progress
from tests.support import GXX
from tests.test_report import CAST, SHADOW, CommandTestCase

_CLEAR = "\r\x1b[K"


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True

    def lines(self) -> list[str]:
        """Each thing the line said, in turn; "" where it was cleared."""
        return self.getvalue().split(_CLEAR)[1:]


class ProgressTest(unittest.TestCase):
    def test_a_terminal_is_told_what_is_done_and_how_far_and_the_line_is_cleared_at_the_end(self) -> None:
        terminal = Terminal()
        seen = []
        for result in Progress(terminal).each("compiling", iter("ab"), 2):
            seen.append((result, terminal.lines()[-1]))
        self.assertEqual(seen, [("a", "compiling: 1 of 2"), ("b", "compiling: 2 of 2")])
        self.assertEqual(terminal.lines(), ["compiling: 0 of 2", "compiling: 1 of 2", "compiling: 2 of 2", ""])
        self.assertTrue(terminal.getvalue().startswith(_CLEAR))

    def test_the_line_is_cleared_when_the_work_fails(self) -> None:
        def work() -> Iterator[str]:
            yield "a"
            raise ValueError("no")

        terminal = Terminal()
        with self.assertRaises(ValueError):
            list(Progress(terminal).each("compiling", work(), 2))
        self.assertEqual(terminal.lines()[-1], "")

    def test_nothing_is_written_where_no_one_watches(self) -> None:
        for progress, stream in ((Progress(plain := io.StringIO()), plain), (QUIET, None)):
            self.assertEqual(list(progress.each("compiling", iter("ab"), 2)), ["a", "b"])
            self.assertEqual(stream.getvalue() if stream else "", "")


class CommandProgressTest(CommandTestCase):
    def run_on(self, stderr: io.StringIO, command: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(stderr):
            status = main([command, str(self.root)])
        return status, out.getvalue()

    def test_report_says_each_thing_it_does_on_a_terminal_and_reports_the_same(self) -> None:
        self.write({"src/a.cpp": SHADOW + CAST, "src/b.cpp": CAST})
        self.commands([GXX, "-Wall", "../src/a.cpp"], [GXX, "-Wall", "../src/b.cpp"])
        terminal = Terminal()
        watched = self.run_on(terminal, "report")
        self.assertEqual(watched, self.run_on(plain := io.StringIO(), "report"))
        self.assertEqual(plain.getvalue(), "")
        said = terminal.lines()
        self.assertEqual(said[:4], [f"{GXX}: reading what is on: {done} of 2" for done in range(3)] + [""])
        doing = list(dict.fromkeys(re.sub(r": \d+ of \d+$", "", line) for line in said if line))
        reading, turning, compiling = (
            f"{GXX}: {what}" for what in ("reading what is on", "reading what each warning turns on", "compiling")
        )
        self.assertEqual(doing, [reading, turning, compiling])
        self.assertIn(f"{GXX}: compiling: 2 of 2", said)
        self.assertEqual(said[-1], "")

    def test_check_says_it_reads_what_is_on(self) -> None:
        self.write(
            {"src/a.cpp": CAST, ".one-more-warning.toml": '[[climbed]]\nwarning = "-Wshadow"\ncompiler = "gcc"\n'}
        )
        self.commands([GXX, "-Werror=shadow", "../src/a.cpp"])
        terminal = Terminal()
        self.run_on(terminal, "check")
        self.assertEqual(
            terminal.lines(), [f"{GXX}: reading what is on: 0 of 1", f"{GXX}: reading what is on: 1 of 1", ""]
        )
