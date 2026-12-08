from itertools import chain
import json
import unittest

from prefixrelay.text.alphabet import (SAFE_ASCII, SHORT_ESCAPES, is_high, is_low,
                                       joined_scalar, utf8_lead)
from prefixrelay.text.reader import ArgumentFault, StringArgument


def decode(parts):
    arg = StringArgument()
    result = []

    def accept(data, width):
        result.append((data, width))

    for part in parts:
        arg.feed(part, accept)
    fault = arg.finish(accept)
    text = b''.join(data for data, _ in result).decode('utf-8')
    chars = sum(width for _, width in result)
    return text, chars, fault


class TestAlphabet(unittest.TestCase):
    def test_ascii_span_stops_at_json_specials(self):
        self.assertEqual(SAFE_ASCII.match(b'a} [z!?"more').group(), b'a} [z!?')
        self.assertEqual(SAFE_ASCII.match(b'xab\\c', 1).group(), b'ab')
        self.assertIsNone(SAFE_ASCII.match(b'\x1f'))
        self.assertIsNone(SAFE_ASCII.match(b'\xc2\x80'))
        self.assertEqual(SAFE_ASCII.match(b'\x7f').group(), b'\x7f')

    def test_short_escape_alphabet(self):
        for escape, decoded in SHORT_ESCAPES.items():
            with self.subTest(escape=escape):
                wrapped = b'"\\' + bytes([escape]) + b'"'
                self.assertEqual(decoded.decode(), json.loads(wrapped))
        self.assertNotIn(ord('x'), SHORT_ESCAPES)

    def test_utf8_restricted_ranges(self):
        for start, expected in [(0xC2, (1, 0x80, 0xBF)), (0xE0, (2, 0xA0, 0xBF)),
                                (0xED, (2, 0x80, 0x9F)), (0xF0, (3, 0x90, 0xBF)),
                                (0xF4, (3, 0x80, 0x8F)), (0xF3, (3, 0x80, 0xBF))]:
            lead = utf8_lead(start)
            self.assertEqual((lead.continuation_count, lead.first_min, lead.first_max), expected)
        for bad in (0x80, 0xC0, 0xC1, 0xF5, 0xFF):
            self.assertIsNone(utf8_lead(bad))

    def test_surrogate_edges(self):
        self.assertFalse(is_high(0xD7FF))
        self.assertTrue(is_high(0xDBFF))
        self.assertFalse(is_low(0xDBFF))
        self.assertTrue(is_low(0xDFFF))
        self.assertEqual(joined_scalar(0xD800, 0xDC00), 0x10000)
        self.assertEqual(joined_scalar(0xDBFF, 0xDFFF), 0x10FFFF)
        with self.assertRaises(ValueError):
            joined_scalar(0xD800, 0xE000)


class TestStringArgument(unittest.TestCase):
    def test_encoded_and_literal_text_match(self):  # TRAP-56
        text = 'a中🙂\"\\\x00\t\n\r\b\f/e\u0301'
        for ensure_ascii in (False, True):
            with self.subTest(ensure_ascii=ensure_ascii):
                raw = json.dumps(text, ensure_ascii=ensure_ascii).encode('utf-8')
                parts = chain([b' \t'], (raw[index:index + 1] for index in range(len(raw))), [b'\r\n'])
                self.assertEqual(decode(parts), (text, len(text), None))

    def test_empty_argument_is_complete(self):
        self.assertEqual(decode([b' ', b'"', b'"', b'\r']), ('', 0, None))

    def test_simple_truncation(self):
        _, _, fault = decode([b' \t"hello'])
        self.assertEqual(fault, ArgumentFault('incomplete', 8))

    def test_invalid_tail_offset_includes_utf8(self):
        raw = ' "中" \t['.encode()
        _, _, fault = decode([raw[:4], raw[4:]])
        self.assertEqual(fault, ArgumentFault('syntax', len(raw) - 1))

    def test_initial_non_string_is_rejected(self):
        _, _, fault = decode([b' \t', b'[]'])
        self.assertEqual(fault, ArgumentFault('syntax', 2))

    def test_invalid_surrogate_rejected(self):
        for raw in (br'"\uDE42"', br'"\uD83D"', br'"\uD83D\u0000"'):
            with self.subTest(raw=raw):
                _, _, fault = decode([raw])
                self.assertEqual(fault.kind, 'surrogate')
