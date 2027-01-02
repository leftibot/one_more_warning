"""The line that says what is being done, on a terminal."""

from __future__ import annotations

import contextlib
import io
import os
import re
import shutil
import unittest
from collections.abc import Iterator
from unittest import mock

from one_more_warning.cli import main
from one_more_warning.progress import QUIET, Progress
from tests.support import GXX
from tests.test_report import CAST, SHADOW, CommandTestCase

_CLEAR = "\r\x1b[K"


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True

    shown = ""

    def flush(self) -> None:
        self.shown = self.getvalue()

    def lines(self) -> list[str]:
        """Each thing the line said, in turn, as far as it was flushed; "" where it was cleared."""
        return self.shown.split(_CLEAR)[1:]


class ProgressTest(unittest.TestCase):
    def test_a_terminal_is_told_what_is_done_and_how_far_and_the_line_is_cleared_at_the_end(self) -> None:
        terminal = Terminal()
        seen = []
        for result in Progress.on(terminal).each("compiling", iter("ab"), 2):
            seen.append((result, terminal.lines()[-1]))
        self.assertEqual(seen, [("a", "compiling: 1 of 2"), ("b", "compiling: 2 of 2")])
        self.assertEqual(terminal.lines(), ["compiling: 0 of 2", "compiling: 1 of 2", "compiling: 2 of 2", ""])
        self.assertTrue(terminal.getvalue().startswith(_CLEAR))
        self.assertEqual(terminal.shown, terminal.getvalue())

    def test_work_of_no_known_length_is_counted_over_every_call_and_says_so_while_it_runs(self) -> None:
        terminal = Terminal()
        tally = Progress.on(terminal).tally("tracing")
        seen = [
            (result, terminal.lines()[-1])
            for results in ("ab", "", "c")
            for result in tally.each("x", iter(results), 9)
        ]
        self.assertEqual(seen, [("a", "tracing: 1"), ("b", "tracing: 2"), ("c", "tracing: 3")])
        said = ["tracing: 0", "tracing: 1", "tracing: 2", "", "tracing: 2", "", "tracing: 2", "tracing: 3", ""]
        self.assertEqual(terminal.lines(), said)
        self.assertEqual(list(QUIET.tally("tracing").each("x", iter("a"), 1)), ["a"])

    def test_progress_can_be_said_to_anyone(self) -> None:
        said: list[str] = []
        progress = Progress(said.append)
        list(progress.each("compiling", iter("a"), 1))
        list(progress.tally("tracing").each("x", iter("a"), 1))
        self.assertEqual(said, ["compiling: 0 of 1", "compiling: 1 of 1", "", "tracing: 0", "tracing: 1", ""])
        self.assertEqual(list(Progress.on(None).each("compiling", iter("a"), 1)), ["a"])

    def test_no_work_says_nothing(self) -> None:
        terminal = Terminal()
        self.assertEqual(list(Progress.on(terminal).each("compiling", iter(()), 0)), [])
        self.assertEqual(terminal.getvalue(), "")

    def test_the_line_is_cut_to_fit_the_terminal_so_that_it_never_wraps(self) -> None:
        terminal = Terminal()
        with mock.patch("shutil.get_terminal_size", return_value=os.terminal_size((12, 24))):
            list(Progress.on(terminal).each("compiling", iter("a"), 1))
        self.assertEqual(terminal.lines(), ["compiling: ", "compiling: ", ""])

    def test_the_line_is_cleared_when_the_work_fails(self) -> None:
        def work() -> Iterator[str]:
            yield "a"
            raise ValueError("no")

        terminal = Terminal()
        with self.assertRaises(ValueError):
            list(Progress.on(terminal).each("compiling", work(), 2))
        self.assertEqual(terminal.lines()[-1], "")

    def test_nothing_is_written_where_no_one_watches(self) -> None:
        for progress, stream in ((Progress.on(plain := io.StringIO()), plain), (QUIET, None)):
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
        path = shutil.which(GXX) or ""
        self.commands([path, "-Wall", "../src/a.cpp"], [path, "-Wall", "../src/b.cpp"])
        terminal = Terminal()
        watched = self.run_on(terminal, "report")
        self.assertEqual(watched, self.run_on(plain := io.StringIO(), "report"))
        self.assertEqual(plain.getvalue(), "")
        said = terminal.lines()
        self.assertEqual(said[:4], [f"{GXX}: reading what is on: {done} of 2" for done in range(3)] + [""])
        doing = list(dict.fromkeys(re.sub(r": \d+ of \d+$", "", line) for line in said if line))
        doing = [re.sub(r": \d+$", "", step) for step in dict.fromkeys(re.sub(r": \d+$", "", step) for step in doing)]
        steps = (
            "reading what is on",
            "reading what each warning turns on",
            "compiling",
            "finding the warning of each hit",
        )
        self.assertEqual(doing, [f"{GXX}: {step}" for step in steps])
        self.assertIn(f"{GXX}: compiling: 2 of 2", said)
        self.assertEqual(said.count(f"{GXX}: compiling: 0 of 2"), 1)
        tallied = [int(line.rpartition(" ")[2]) for line in said if "finding" in line]
        self.assertEqual(tallied, sorted(tallied))
        self.assertGreater(tallied[-1], 2)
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
