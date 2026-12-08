"""Track interleaved relay receipts against locally available editor text."""
import json
from dataclasses import dataclass
from collections.abc import Iterator
from typing import BinaryIO

from .verify import CallResult, ReceiptMismatch, Transcript

MAX_RECEIPT_LINE = 2048


@dataclass(frozen=True, slots=True)
class ReceivedResult:
    session: str
    call: str
    result: CallResult


def _unique_fields(items: list[tuple[str, object]]) -> dict:
    record = {}
    for key, value in items:
        if key in record:
            raise ReceiptMismatch('duplicate receipt field')
        record[key] = value
    return record


class Inbox:
    def __init__(self):
        self._pending: dict[tuple[str, str], Transcript] = {}

    def expect(self, session: str, call: str, text: str, checkpoints: tuple[int, ...]) -> None:
        key = (session, call)
        if key in self._pending:
            raise ReceiptMismatch('already following this call')
        self._pending[key] = Transcript(session, call, text, checkpoints)

    @property
    def pending(self) -> tuple[tuple[str, str], ...]:
        return tuple(self._pending)

    def accept(self, record: dict) -> ReceivedResult | None:
        if record.get('event') == 'frame_error':
            self._check_rejection(record)
            return None
        session, call = record.get('session'), record.get('call')
        if not isinstance(session, str) or not isinstance(call, str):
            raise ReceiptMismatch('missing receipt address')
        key = (session, call)
        transcript = self._pending.get(key)
        if transcript is None:
            raise ReceiptMismatch('unexpected call address')
        transcript.accept(record)
        if transcript.result is None:
            return None
        del self._pending[key]
        return ReceivedResult(session, call, transcript.result)

    @staticmethod
    def _check_rejection(record: dict) -> None:
        line = record.get('line')
        if type(line) is not int or line < 1:
            raise ReceiptMismatch('invalid rejected line number')
        reason = record.get('reason')
        if reason not in ('frame', 'frame_limit', 'already_open', 'capacity', 'not_open'):
            raise ReceiptMismatch('unknown control frame error')
        has_address = 'session' in record or 'call' in record
        if has_address != (reason not in ('frame', 'frame_limit')):
            raise ReceiptMismatch('unexpected address for control error')
        if has_address and not all(isinstance(record.get(key), str) for key in ('session', 'call')):
            raise ReceiptMismatch('invalid control error address')

    def read(self, stream: BinaryIO) -> Iterator[ReceivedResult]:
        while raw := stream.readline(MAX_RECEIPT_LINE + 1):
            if len(raw) > MAX_RECEIPT_LINE:
                raise ReceiptMismatch('receipt exceeds the line limit')
            try:
                row = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique_fields)
            except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
                raise ReceiptMismatch('malformed receipt JSON') from exc
            if not isinstance(row, dict):
                raise ReceiptMismatch('receipt must be an object')
            result = self.accept(row)
            if result is not None:
                yield result
        if self._pending:
            raise ReceiptMismatch('receipt stream ended with pending calls')
