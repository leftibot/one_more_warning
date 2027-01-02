"""What is being done, said on a terminal: one line on standard error, rewritten as the work goes and gone when it
ends. Nothing is written where no one watches, so a log or a pipe holds the answer alone."""

from __future__ import annotations

import shutil
from collections.abc import Callable, Iterable, Iterator
from typing import TextIO

# Back to the start of the line, and clear it.
_CLEAR = "\r\x1b[K"


class Progress:
    def __init__(self, stream: TextIO | None) -> None:
        self._stream = stream if stream is not None and stream.isatty() else None

    def each[T](self, what: str, results: Iterable[T], total: int) -> Iterator[T]:
        """`results` as they come; meanwhile the line says `what`, and how many of `total` are done."""
        if not total:
            return
        yield from self._counted(results, lambda done: f"{what}: {done} of {total}")

    def tally(self, what: str) -> Progress:
        """A line for work whose length is not known: it says `what`, and how many results have come in all."""
        return _Tally(self._stream, what)

    def _counted[T](self, results: Iterable[T], line: Callable[[int], str], start: int = 0) -> Iterator[T]:
        try:
            self._say(line(start))
            for done, result in enumerate(results, start + 1):
                self._say(line(done))
                yield result
        finally:
            self._say("")

    def _say(self, text: str) -> None:
        if self._stream is not None:
            # A line that wraps is not cleared: it is cut to what the terminal holds.
            self._stream.write(_CLEAR + text[: shutil.get_terminal_size().columns - 1])
            self._stream.flush()


class _Tally(Progress):
    def __init__(self, stream: TextIO | None, what: str) -> None:
        super().__init__(stream)
        self._what, self._done = what, 0

    def each[T](self, what: str, results: Iterable[T], total: int) -> Iterator[T]:
        for result in self._counted(results, lambda done: f"{self._what}: {done}", self._done):
            self._done += 1
            yield result


QUIET = Progress(None)
