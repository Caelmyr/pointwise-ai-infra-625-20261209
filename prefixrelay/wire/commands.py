"""Validation and typed representation for the control channel."""
import json
import re
from dataclasses import dataclass
from enum import Enum

from .framing import Frame

MAX_DELTA_BYTES = 8192
MAX_CHECKPOINTS = 16
MAX_POSITION = (1 << 31) - 1
IDENTIFIER = re.compile(r'[A-Za-z0-9_.:-]{1,64}\Z')
HEX = re.compile(r'[0-9a-fA-F]*\Z')


class Operation(str, Enum):
    OPEN = 'open'
    DELTA = 'delta'
    END = 'end'
    CANCEL = 'cancel'


@dataclass(frozen=True, slots=True)
class Address:
    session: str
    call: str


@dataclass(frozen=True, slots=True)
class Command:
    line: int
    operation: Operation
    address: Address
    checkpoints: tuple[int, ...] = ()
    data: bytes = b''


class FrameError(ValueError):
    def __init__(self, line: int, reason: str):
        super().__init__(reason)
        self.line = line
        self.reason = reason


def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate field')
        result[key] = value
    return result


def _check_positions(value: object) -> tuple[int, ...]:
    if not isinstance(value, list) or len(value) > MAX_CHECKPOINTS:
        raise ValueError('checkpoints')
    previous = -1
    for index in value:
        if type(index) is not int or not previous < index <= MAX_POSITION:
            raise ValueError('checkpoint order or range')
        previous = index
    return tuple(value)


def _check_delta(value: object) -> bytes:
    if not isinstance(value, str):
        raise ValueError('hex must be a string')
    if len(value) % 2 or len(value) > 2 * MAX_DELTA_BYTES or not HEX.fullmatch(value):
        raise ValueError('invalid hex payload')
    return bytes.fromhex(value)


def parse_command(frame: Frame) -> Command | None:
    payload = frame.content
    if payload is None:
        raise FrameError(frame.number, 'frame_limit')
    if not payload.strip(b' \t\r'):
        return None
    try:
        raw = json.loads(payload.decode('utf-8'), object_pairs_hook=unique_object)
        if not isinstance(raw, dict):
            raise ValueError('expected an object')
        operation = Operation(raw.get('op'))
        expected = {'op', 'session', 'call'}
        if operation == Operation.OPEN:
            expected.add('checkpoints')
        if operation == Operation.DELTA:
            expected.add('hex')
        if raw.keys() != expected:
            raise ValueError('field set')
        for name in ('session', 'call'):
            if not isinstance(raw[name], str) or not IDENTIFIER.fullmatch(raw[name]):
                raise ValueError('identifier')
        checkpoints = _check_positions(raw['checkpoints']) if operation == Operation.OPEN else ()
        data = _check_delta(raw['hex']) if operation == Operation.DELTA else b''
    except (ValueError, RecursionError) as exc:
        raise FrameError(frame.number, 'frame') from exc
    return Command(frame.number, operation, Address(raw['session'], raw['call']), checkpoints, data)
