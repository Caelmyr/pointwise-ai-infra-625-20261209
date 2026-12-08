"""Receipt kinds and their JSON representation."""
from dataclasses import dataclass
from typing import TypedDict

Digest = str


class SummaryFields(TypedDict):
    chars: int
    utf8_bytes: int
    sha256: Digest


@dataclass(frozen=True, slots=True)
class Prefix:
    chars: int
    utf8_bytes: int
    sha256: Digest

    def fields(self) -> SummaryFields:
        return {'chars': self.chars, 'utf8_bytes': self.utf8_bytes, 'sha256': self.sha256}


@dataclass(frozen=True, slots=True)
class Receipt:
    session: str
    call: str
    event: str
    prefix: Prefix | None = None
    reason: str | None = None
    offset: int | None = None

    def fields(self) -> dict:
        row = {'event': self.event, 'session': self.session, 'call': self.call}
        if self.prefix is not None:
            row.update(self.prefix.fields())
        if self.reason is not None:
            row['reason'] = self.reason
        if self.offset is not None:
            row['offset'] = self.offset
        return row


@dataclass(frozen=True, slots=True)
class RejectedFrame:
    line: int
    reason: str
    session: str | None = None
    call: str | None = None

    def fields(self) -> dict:
        row = {'event': 'frame_error', 'line': self.line, 'reason': self.reason}
        if self.session is not None:
            row['session'] = self.session
            row['call'] = self.call
        return row
