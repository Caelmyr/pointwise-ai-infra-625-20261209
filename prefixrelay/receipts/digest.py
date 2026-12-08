"""Hash text in arrival order and report requested prefix positions."""
import hashlib
from collections.abc import Iterator

from .events import Prefix


class PrefixLedger:
    def __init__(self, positions: tuple[int, ...]):
        if any(position < 0 for position in positions):
            raise ValueError('negative checkpoint')
        if any(before >= after for before, after in zip(positions, positions[1:])):
            raise ValueError('checkpoints out of order')
        self._digest = hashlib.sha256()
        self._next = iter(positions)
        self._wanted = next(self._next, None)
        self.chars = 0
        self.utf8_bytes = 0

    def snapshot(self) -> Prefix:
        return Prefix(self.chars, self.utf8_bytes, self._digest.hexdigest())

    def due(self) -> Iterator[Prefix]:
        if self._wanted == self.chars:
            self._wanted = next(self._next, None)
            yield self.snapshot()

    def _add(self, data: memoryview, chars: int) -> None:
        self._digest.update(data)
        self.chars += chars
        self.utf8_bytes += len(data)

    def append(self, segment: bytes, chars: int) -> Iterator[Prefix]:
        end_chars = self.chars + chars
        whole_view = memoryview(segment)
        yield from self.due()
        if self._wanted is None or self._wanted >= end_chars:
            self._add(whole_view, chars)
            yield from self.due()
            return
        ascii_segment = len(segment) == chars
        text = None if ascii_segment else segment.decode('utf-8')
        start_byte = start_char = 0
        first_char = self.chars
        while self._wanted is not None and self._wanted <= end_chars:
            next_char = self._wanted - first_char
            width = next_char - start_char
            if ascii_segment:
                next_byte = next_char
            else:
                next_byte = start_byte + len(text[start_char:next_char].encode('utf-8'))
            self._add(whole_view[start_byte:next_byte], width)
            start_byte, start_char = next_byte, next_char
            yield from self.due()
        if start_char < chars:
            self._add(whole_view[start_byte:], chars - start_char)
