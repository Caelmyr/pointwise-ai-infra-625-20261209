"""Bounded physical JSONL framing for files and live buffered streams."""
from dataclasses import dataclass
from typing import BinaryIO, Iterator

MAX_LINE_BYTES = 32768
READ_SIZES = range(1, 65537)


@dataclass(frozen=True, slots=True)
class Frame:
    number: int
    content: bytes | None


class LineFramer:
    def __init__(self, limit: int = MAX_LINE_BYTES):
        if limit < 1:
            raise ValueError('line limit must be positive')
        self.limit = limit
        self.number = 1
        self.pending = bytearray()
        self.discarding = False

    def _append(self, chunk: bytes, start: int, stop: int) -> None:
        if self.discarding:
            return
        if len(self.pending) + stop - start > self.limit:
            self.pending.clear()
            self.discarding = True
        else:
            self.pending.extend(chunk[start:stop])

    def _line(self) -> Frame:
        content = None if self.discarding else bytes(self.pending)
        frame = Frame(self.number, content)
        self.number += 1
        self.pending.clear()
        self.discarding = False
        return frame

    def feed(self, chunk: bytes) -> Iterator[Frame]:
        start = 0
        while start < len(chunk):
            marker = chunk.find(b'\n', start)
            if marker < 0:
                self._append(chunk, start, len(chunk))
                break
            self._append(chunk, start, marker)
            yield self._line()
            start = marker + 1

    def end(self) -> Iterator[Frame]:
        if self.pending or self.discarding:
            yield self._line()


def read_frames(source: BinaryIO, read_size: int) -> Iterator[Frame]:
    if read_size not in READ_SIZES:
        raise ValueError('read size must be between 1 and 65536')
    framer = LineFramer()
    pull = getattr(source, 'read1', source.read)
    while chunk := pull(read_size):
        yield from framer.feed(chunk)
    yield from framer.end()
