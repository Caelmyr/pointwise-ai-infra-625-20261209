"""Decode a JSON string argument from message fragments."""
import json
from dataclasses import dataclass
from typing import Callable

from .alphabet import JSON_SPACE, is_high, is_low


@dataclass(frozen=True, slots=True)
class ArgumentFault:
    kind: str
    offset: int


TextSink = Callable[[bytes, int], None]


def _byte_position(text: str, position: int) -> int:
    return len(text[:position].encode('utf-8'))


def _surrogate_end(raw: str, start: int, stop: int) -> int | None:
    """Locate the end of an unmatched code unit in an otherwise valid token."""
    index = start + 1
    high_at = None
    while index < stop - 1:
        if raw[index] != '\\':
            if high_at is not None:
                return high_at
            index += 1
            continue
        if raw[index + 1] != 'u':
            if high_at is not None:
                return high_at
            index += 2
            continue
        unit = int(raw[index + 2:index + 6], 16)
        if high_at is not None:
            if not is_low(unit):
                return high_at
            high_at = None
        elif is_high(unit):
            high_at = index + 5
        elif is_low(unit):
            return index + 5
        index += 6
    return high_at


class StringArgument:
    def __init__(self):
        self.offset = 0
        self.fault: ArgumentFault | None = None
        self._payload = bytearray()

    def feed(self, data: bytes, emit: TextSink) -> None:
        self.offset += len(data)
        self._payload.extend(data)

    def finish(self, emit: TextSink) -> ArgumentFault | None:
        if self.fault is not None:
            return self.fault
        try:
            text = self._payload.decode('utf-8')
        except UnicodeDecodeError as exc:
            kind = 'incomplete' if exc.reason == 'unexpected end of data' else 'utf8'
            self.fault = ArgumentFault(kind, self.offset if kind == 'incomplete' else exc.start)
            return self.fault
        whitespace = JSON_SPACE.decode('ascii')
        start = len(text) - len(text.lstrip(whitespace))
        if start == len(text):
            self.fault = ArgumentFault('incomplete', self.offset)
        elif text[start] != '"':
            self.fault = ArgumentFault('syntax', _byte_position(text, start))
        else:
            try:
                value, stop = json.JSONDecoder().raw_decode(text, start)
            except json.JSONDecodeError as exc:
                kind = 'incomplete' if exc.msg.startswith('Unterminated') else 'syntax'
                position = self.offset if kind == 'incomplete' else _byte_position(text, exc.pos)
                self.fault = ArgumentFault(kind, position)
            else:
                tail = text[stop:]
                if tail.strip(whitespace):
                    illegal = len(tail) - len(tail.lstrip(whitespace))
                    self.fault = ArgumentFault('syntax', _byte_position(text, stop + illegal))
                else:
                    try:
                        decoded = value.encode('utf-8')
                    except UnicodeEncodeError:
                        end = _surrogate_end(text, start, stop)
                        self.fault = ArgumentFault('surrogate', _byte_position(text, end))
                    else:
                        emit(decoded, len(value))
        self._payload.clear()
        return self.fault
