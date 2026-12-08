"""UTF-8 and JSON string byte conventions shared by input consumers."""
from dataclasses import dataclass
import re

JSON_SPACE = b' \t\n\r'
SAFE_ASCII = re.compile(rb'[\x20-\x21\x23-\x5b\x5d-\x7f]+')
HEX_DIGITS = {ord(char): number for number, char in enumerate('0123456789abcdef')}
HEX_DIGITS.update({ord(char): number for number, char in enumerate('0123456789ABCDEF')})
SHORT_ESCAPES = {
    ord('"'): b'"', ord('\\'): b'\\', ord('/'): b'/', ord('b'): b'\b',
    ord('f'): b'\f', ord('n'): b'\n', ord('r'): b'\r', ord('t'): b'\t',
}
HIGH_FIRST = 0xD800
HIGH_LAST = 0xDBFF
LOW_FIRST = 0xDC00
LOW_LAST = 0xDFFF


def is_high(value: int) -> bool:
    return HIGH_FIRST <= value <= HIGH_LAST


def is_low(value: int) -> bool:
    return LOW_FIRST <= value <= LOW_LAST


def joined_scalar(high: int, low: int) -> int:
    if not is_high(high) or not is_low(low):
        raise ValueError('invalid surrogate pair')
    return 0x10000 + ((high - HIGH_FIRST) << 10) + low - LOW_FIRST


@dataclass(frozen=True, slots=True)
class Utf8Lead:
    continuation_count: int
    first_min: int = 0x80
    first_max: int = 0xBF


def utf8_lead(byte: int) -> Utf8Lead | None:
    if 0xC2 <= byte <= 0xDF:
        return Utf8Lead(1)
    if byte == 0xE0:
        return Utf8Lead(2, first_min=0xA0)
    if byte == 0xED:
        return Utf8Lead(2, first_max=0x9F)
    if 0xE1 <= byte <= 0xEF:
        return Utf8Lead(2)
    if byte == 0xF0:
        return Utf8Lead(3, first_min=0x90)
    if byte == 0xF4:
        return Utf8Lead(3, first_max=0x8F)
    if 0xF1 <= byte <= 0xF3:
        return Utf8Lead(3)
    return None
