"""Check an archived receipt against text already known to the consumer."""
import hashlib
from collections import deque
from dataclasses import dataclass

from .events import Prefix


class ReceiptMismatch(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class CallResult:
    prefix: Prefix | None
    failure: str | None
    offset: int | None


class Transcript:
    def __init__(self, session: str, call: str, text: str, checkpoints: tuple[int, ...]):
        self.session = session
        self.call = call
        self._text = text
        self._pending = deque(index for index in checkpoints if index <= len(text))
        if any(index < 0 for index in checkpoints) or any(
            first >= second for first, second in zip(checkpoints, checkpoints[1:])
        ):
            raise ValueError('checkpoint positions must be strictly increasing')
        self._digest = hashlib.sha256()
        self._position = 0
        self._bytes = 0
        self.result: CallResult | None = None

    def _compare(self, row: dict, position: int) -> Prefix:
        data = self._text[self._position:position].encode('utf-8')
        candidate = self._digest.copy()
        candidate.update(data)
        expected = Prefix(position, self._bytes + len(data), candidate.hexdigest())
        actual = {key: row.get(key) for key in expected.fields()}
        if type(actual['chars']) is not int or type(actual['utf8_bytes']) is not int:
            raise ReceiptMismatch('invalid counts')
        if actual != expected.fields():
            raise ReceiptMismatch('receipt does not match the expected prefix')
        self._digest = candidate
        self._position = position
        self._bytes = expected.utf8_bytes
        return expected

    def accept(self, row: dict) -> None:
        if self.result is not None:
            raise ReceiptMismatch('receipt after terminal event')
        if row.get('session') != self.session or row.get('call') != self.call:
            raise ReceiptMismatch('receipt belongs to a different call')
        event = row.get('event')
        if event == 'checkpoint':
            if not self._pending:
                raise ReceiptMismatch('unexpected checkpoint')
            self._compare(row, self._pending[0])
            self._pending.popleft()
        elif event == 'complete':
            if self._pending:
                raise ReceiptMismatch('checkpoint missing before completion')
            self.result = CallResult(self._compare(row, len(self._text)), None, None)
        elif event == 'failed':
            self.result = self._failure(row)
        else:
            raise ReceiptMismatch('unexpected event')

    @staticmethod
    def _failure(row: dict) -> CallResult:
        kind = row.get('reason')
        if kind not in ('syntax', 'utf8', 'surrogate', 'incomplete', 'cancelled', 'eof'):
            raise ReceiptMismatch('unknown failure reason')
        offset = row.get('offset')
        if type(offset) is not int or offset < 0:
            raise ReceiptMismatch('invalid failure offset')
        return CallResult(None, kind, offset)

    def finalized(self) -> CallResult:
        if self.result is None:
            raise ReceiptMismatch('missing terminal event')
        return self.result
