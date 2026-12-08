"""Incremental decoding of the UTF-8 JSON string argument.

The raw argument bytes travel in ``delta`` frames as ASCII hex and may be
cut at arbitrary positions (even one byte at a time).  This decoder keeps
only the tiny state needed to finish a token that is split across fragments
(a partial UTF-8 sequence or a partial JSON escape / surrogate pair).

Every complete Unicode scalar value is handed to ``emit`` as its canonical
UTF-8 encoding together with a scalar count as soon as the bytes that form
it have arrived.  Prefix ledgers therefore emit subscribed checkpoints
without waiting for the explicit ``end`` frame, and per-call memory stays
bounded regardless of the script length.

Terminal faults use the offsets defined in ``docs/SPEC.md``: offsets are
counted from raw argument byte zero inside the call.  A fault is latched at
the first offending byte but is only reported when the call reaches its
terminal frame; ``cancel``/transport EOF take precedence in the service
layer.
"""
import re
from dataclasses import dataclass
from typing import Callable

from .alphabet import (
    HEX_DIGITS,
    JSON_SPACE,
    SAFE_ASCII,
    SHORT_ESCAPES,
    is_high,
    is_low,
    joined_scalar,
    utf8_lead,
)

# Four hex digits of a \u escape, matched in C on the hot path.
HEX4 = re.compile(rb'[0-9a-fA-F]{4}')

# Long runs of ordinary literal ASCII content (everything except the quote,
# backslash, control bytes and non-ASCII lead bytes) are consumed in C.
TextSink = Callable[[bytes, int], None]

# Parser phases.  The sub-token state (partial UTF-8 / \u digits / pending
# high surrogate) is carried in dedicated attributes so fragments can split
# at any byte boundary.
_WS = 'ws'        # before the opening quote, consuming JSON whitespace
_STR = 'str'      # inside the string, between atomic tokens
_ESC = 'esc'      # a backslash was just consumed, awaiting the escape selector
_U = 'u'          # reading the four hex digits of a \u escape
_TAIL = 'tail'    # after the closing quote, consuming trailing JSON whitespace

_JSON_WS = frozenset(JSON_SPACE)


@dataclass(frozen=True, slots=True)
class ArgumentFault:
    kind: str
    offset: int


class StringArgument:
    """Streaming JSON-string argument decoder.

    ``feed`` accepts the next raw byte fragment and emits zero or more
    ``(utf8_bytes, scalar_count)`` chunks through ``emit``.  ``finish``
    validates the completed token at the explicit ``end`` frame and returns
    the first :class:`ArgumentFault`, or ``None`` when the argument is a
    complete legal JSON string.
    """

    def __init__(self) -> None:
        self.offset = 0
        self.fault: ArgumentFault | None = None
        self._mode = _WS
        # Partial raw UTF-8 sequence:
        # [lead_offset, continuation_count, first_cont_min, first_cont_max, buf]
        self._u8: list | None = None
        # True when the partial UTF-8 sequence is junk outside the quoted
        # string (leading/trailing region); a valid one is a syntax error.
        self._u8_junk = False
        # Active \u escape: [backslash_offset, u_offset, [(digit_offset, value), ...]]
        self._u: list | None = None
        # Offset of the backslash waiting for its escape selector.
        self._esc_at = -1
        # Complete high surrogate awaiting its low partner: [value, fourth_digit_offset]
        self._high: list | None = None
        # Decoded scalars accumulated from the current feed fragment.
        self._out = bytearray()
        self._out_chars = 0

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #
    def feed(self, data: bytes, emit: TextSink) -> None:
        self.offset += len(data)
        if self.fault is not None:
            return
        start = self.offset - len(data)
        i = 0
        size = len(data)
        while i < size:
            # Hot path: a complete \uXXXX escape (or the first half of a
            # surrogate pair) sits entirely inside this fragment.  A pending
            # raw UTF-8 sequence must be resolved first by the byte machine.
            if (self._mode == _STR and self._u8 is None
                    and data[i] == 0x5C and i + 6 <= size):
                advanced = self._bulk_u_escape(data, i, start, emit)
                if advanced is not None:
                    if advanced == 0:
                        return  # a terminal fault was latched
                    i += advanced
                    continue
            if self._mode == _STR and self._u8 is None and self._high is None:
                run = SAFE_ASCII.match(data, i)
                if run is not None and run.end() > i:
                    chunk = data[i:run.end()]
                    self._out.extend(chunk)
                    self._out_chars += len(chunk)
                    i = run.end()
                    continue
            pos = start + i
            if not self._step(data, i, pos, emit):
                return
            i += 1
        self._flush(emit)

    def finish(self, emit: TextSink) -> ArgumentFault | None:
        self._flush(emit)
        if self.fault is not None:
            return self.fault
        if self._mode == _U or self._mode == _ESC or self._u8 is not None:
            # A split escape or multibyte sequence never finished.
            return self._latch('incomplete', self.offset)
        if self._high is not None:
            # A complete high surrogate was never paired with a low one and
            # no closing quote / continuation arrived.
            return self._latch('surrogate', self._high[1])
        if self._mode == _TAIL:
            # Closing quote seen and every following byte was JSON whitespace.
            return None
        if self._mode == _WS:
            # No opening quote at all: empty or whitespace-only argument.
            return self._latch('incomplete', self.offset)
        # Inside the string with no closing quote.
        return self._latch('incomplete', self.offset)

    # ------------------------------------------------------------------ #
    # Internal helpers
    # ------------------------------------------------------------------ #
    def _latch(self, kind: str, offset: int) -> ArgumentFault:
        if self.fault is None:
            self.fault = ArgumentFault(kind, offset)
        return self.fault

    def _fail(self, kind: str, offset: int, emit: TextSink) -> None:
        # Scalars decoded before the first error stay delivered.
        self._flush(emit)
        self._latch(kind, offset)

    def _flush(self, emit: TextSink) -> None:
        if self._out_chars:
            chunk = bytes(self._out)
            count = self._out_chars
            self._out.clear()
            self._out_chars = 0
            emit(chunk, count)

    def _emit_scalar(self, raw: bytes) -> None:
        self._out.extend(raw)
        self._out_chars += 1

    def _step(self, data: bytes, i: int, pos: int, emit: TextSink) -> bool:
        """Process one byte. Return False once a terminal fault is latched."""
        byte = data[i]

        if self._mode == _WS:
            return self._step_ws(byte, pos, emit)
        if self._mode == _TAIL:
            return self._step_tail(byte, pos, emit)
        if self._mode == _ESC:
            return self._step_esc(byte, pos, emit)
        if self._mode == _U:
            return self._step_u(byte, pos, emit)
        return self._step_str(byte, pos, emit)

    def _step_ws(self, byte: int, pos: int, emit: TextSink) -> bool:
        if self._u8 is not None:
            return self._step_utf8_cont(byte, pos, emit)
        if byte in _JSON_WS:
            return True
        if byte == 0x22:  # opening quote
            self._mode = _STR
            return True
        if byte < 0x80:
            self._fail('syntax', pos, emit)
            return False
        return self._start_junk_utf8(byte, pos, emit)

    def _step_tail(self, byte: int, pos: int, emit: TextSink) -> bool:
        if self._u8 is not None:
            return self._step_utf8_cont(byte, pos, emit)
        if byte in _JSON_WS:
            return True
        if byte < 0x80:
            self._fail('syntax', pos, emit)
            return False
        return self._start_junk_utf8(byte, pos, emit)

    def _step_esc(self, byte: int, pos: int, emit: TextSink) -> bool:
        back = self._esc_at
        decoded = SHORT_ESCAPES.get(byte)
        if decoded is not None:
            if self._high is not None:
                # A short escape cannot complete a high/low surrogate pair.
                self._fail('surrogate', self._high[1], emit)
                return False
            self._emit_scalar(decoded)
            self._mode = _STR
            self._esc_at = -1
            return True
        if byte == ord('u'):
            self._mode = _U
            self._u = [back, pos, []]
            self._esc_at = -1
            return True
        # Unknown escape selector: the invalid escape starts at the backslash,
        # matching the control-frame protocol's syntax offset.
        self._fail('syntax', back, emit)
        return False

    def _bulk_u_escape(self, data: bytes, i: int, start: int, emit: TextSink) -> int | None:
        """Fast path for a complete ``\\uXXXX`` escape starting at ``data[i]``.

        Returns the number of bytes consumed (6), ``0`` when a terminal
        fault was latched (the caller must stop), or ``None`` when the bytes
        do not form a complete well-formed escape so the byte-wise machine
        should handle them (including fragments cut mid-escape).
        """
        if data[i + 1] != ord('u'):
            return None
        match = HEX4.match(data, i + 2)
        if match is None or match.end() != i + 6:
            return None
        unit = int(data[i + 2:i + 6], 16)
        fourth_offset = start + i + 5
        if not self._complete_u_unit(unit, fourth_offset, emit):
            return 0
        return 6

    def _step_u(self, byte: int, pos: int, emit: TextSink) -> bool:
        state = self._u
        assert state is not None
        digit = HEX_DIGITS.get(byte)
        if digit is None:
            # A byte that is not a hex digit where one was required.
            self._fail('syntax', pos, emit)
            return False
        digits = state[2]
        digits.append((pos, digit))
        if len(digits) < 4:
            return True
        unit = (digits[0][1] << 12) | (digits[1][1] << 8) | (digits[2][1] << 4) | digits[3][1]
        fourth_offset = digits[3][0]
        self._u = None
        return self._complete_u_unit(unit, fourth_offset, emit)

    def _complete_u_unit(self, unit: int, fourth_offset: int, emit: TextSink) -> bool:
        """Apply the protocol semantics of a fully read ``\\uXXXX`` value."""
        if self._high is not None:
            high_value = self._high[0]
            if is_low(unit):
                self._emit_scalar(chr(joined_scalar(high_value, unit)).encode('utf-8'))
                self._high = None
                self._mode = _STR
                return True
            # The continuation after a high surrogate must be a low surrogate.
            self._fail('surrogate', self._high[1], emit)
            return False
        if is_high(unit):
            self._high = [unit, fourth_offset]
            self._mode = _STR
            return True
        if is_low(unit):
            # Lone low surrogate: the illegal value is known at the fourth digit.
            self._fail('surrogate', fourth_offset, emit)
            return False
        self._emit_scalar(chr(unit).encode('utf-8'))
        self._mode = _STR
        return True

    def _step_str(self, byte: int, pos: int, emit: TextSink) -> bool:
        if self._u8 is not None:
            return self._step_utf8_cont(byte, pos, emit)
        if byte == 0x22:  # closing quote
            if self._high is not None:
                self._fail('surrogate', self._high[1], emit)
                return False
            self._mode = _TAIL
            return True
        if byte == 0x5C:  # backslash introduces an escape
            self._mode = _ESC
            self._esc_at = pos
            return True
        if self._high is not None:
            # A literal byte or raw UTF-8 sequence cannot be the required
            # low-surrogate \u continuation of a pending high surrogate.
            self._fail('surrogate', self._high[1], emit)
            return False
        if byte < 0x20:
            # Raw JSON control characters must use an escape.
            self._fail('syntax', pos, emit)
            return False
        if byte < 0x80:
            # Plain literal ASCII (the regex fast path handles long runs;
            # this covers a single byte reached after a state transition).
            self._emit_scalar(bytes((byte,)))
            return True
        return self._start_utf8(byte, pos, emit)

    def _start_utf8(self, byte: int, pos: int, emit: TextSink) -> bool:
        return self._begin_utf8(byte, pos, junk=False, emit=emit)

    def _start_junk_utf8(self, byte: int, pos: int, emit: TextSink) -> bool:
        return self._begin_utf8(byte, pos, junk=True, emit=emit)

    def _begin_utf8(self, byte: int, pos: int, junk: bool, emit: TextSink) -> bool:
        lead = utf8_lead(byte)
        if lead is None:
            # Stray continuation, overlong lead (C0/C1), or out-of-range (F5+).
            self._fail('utf8', pos, emit)
            return False
        self._u8_junk = junk
        self._u8 = [pos, lead.continuation_count, lead.first_min, lead.first_max,
                    bytearray((byte,))]
        return True

    def _step_utf8_cont(self, byte: int, pos: int, emit: TextSink) -> bool:
        state = self._u8
        assert state is not None
        lead_offset, need, first_min, first_max, buf = state
        if 0x80 <= byte <= 0xBF:
            if len(buf) == 1 and not (first_min <= byte <= first_max):
                # Restricted first continuation rejects overlong encodings,
                # UTF-8-encoded surrogates and out-of-range values.
                self._fail('utf8', lead_offset, emit)
                return False
            buf.append(byte)
            if len(buf) == need + 1:
                self._u8 = None
                junk = self._u8_junk
                self._u8_junk = False
                if junk:
                    # A valid multibyte byte outside the string is still a
                    # structural syntax error at its lead byte.
                    self._fail('syntax', lead_offset, emit)
                    return False
                self._emit_scalar(bytes(buf))
            return True
        # A non-continuation byte terminates the multibyte sequence early;
        # the malformed sequence starts at its lead byte.
        self._fail('utf8', lead_offset, emit)
        return False
