"""What is being done, said on a terminal: one line on standard error, rewritten as the work goes and gone when it
ends. Nothing is written where no one watches, so a log or a pipe holds the answer alone."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from typing import TextIO

# Back to the start of the line, and clear it.
_CLEAR = "\r\x1b[K"


class Progress:
    def __init__(self, stream: TextIO | None) -> None:
        self._stream = stream if stream is not None and stream.isatty() else None

    def each[T](self, what: str, results: Iterable[T], total: int) -> Iterator[T]:
        """`results` as they come; meanwhile the line says `what`, and how many of `total` are done."""
        try:
            self._say(f"{what}: 0 of {total}")
            for done, result in enumerate(results, 1):
                self._say(f"{what}: {done} of {total}")
                yield result
        finally:
            self._say("")

    def _say(self, text: str) -> None:
        if self._stream is not None:
            self._stream.write(_CLEAR + text)
            self._stream.flush()


QUIET = Progress(None)
