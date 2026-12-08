import io
import json
import unittest

from prefixrelay.wire.commands import (Address, FrameError, MAX_CHECKPOINTS,
                                       MAX_DELTA_BYTES, Operation, parse_command)
from prefixrelay.wire.framing import Frame, LineFramer, read_frames


def command(op, **values):
    row = {'op': op, 'session': 'edit', 'call': 'primary'}
    row.update(values)
    return json.dumps(row).encode()


class TestFraming(unittest.TestCase):
    def test_all_one_cut_positions(self):  # TRAP-55
        wire = b'one\n\n\rtwo\nthree'
        expected = [Frame(1, b'one'), Frame(2, b''), Frame(3, b'\rtwo'), Frame(4, b'three')]
        for split in range(len(wire) + 1):
            with self.subTest(split=split):
                framer = LineFramer()
                actual = [*framer.feed(wire[:split]), *framer.feed(wire[split:]), *framer.end()]
                self.assertEqual(actual, expected)

    def test_oversize_line_releases_and_recovers(self):  # TRAP-58
        framer = LineFramer(limit=4)
        self.assertEqual(list(framer.feed(b'apple')), [])
        self.assertEqual(framer.pending, bytearray())
        self.assertEqual(list(framer.feed(b'pie\npear\nend')), [Frame(1, None), Frame(2, b'pear')])
        self.assertEqual(list(framer.end()), [Frame(3, b'end')])
        self.assertEqual(list(framer.end()), [])

    def test_eof_overlong_line_reports_once(self):
        framer = LineFramer(limit=1)
        self.assertEqual(list(framer.feed(b'ab')), [])
        self.assertEqual(list(framer.end()), [Frame(1, None)])
        self.assertEqual(list(framer.end()), [])

    def test_binary_source_uses_short_reads(self):
        source = io.BufferedReader(io.BytesIO(b'first\nsecond\n'))
        self.assertEqual(list(read_frames(source, 1)), [Frame(1, b'first'), Frame(2, b'second')])

    def test_invalid_size_before_any_io(self):
        for size in (0, -1, 65537):
            with self.subTest(size=size), self.assertRaises(ValueError):
                list(read_frames(io.BytesIO(), size))


class TestCommand(unittest.TestCase):
    def test_open_checks_order_and_types(self):
        parsed = parse_command(Frame(3, command('open', checkpoints=[0, 17, 2147483647])))
        self.assertEqual(parsed.line, 3)
        self.assertEqual(parsed.operation, Operation.OPEN)
        self.assertEqual(parsed.address, Address('edit', 'primary'))
        self.assertEqual(parsed.checkpoints, (0, 17, 2147483647))
        for points in ([True], [-1], [1, 1], [2, 1], [2147483648], ['1'], [2.0], None,
                       list(range(MAX_CHECKPOINTS + 1))):
            with self.subTest(points=points), self.assertRaises(FrameError):
                parse_command(Frame(4, command('open', checkpoints=points)))

    def test_hex_checks_exact_wire_contract(self):
        self.assertEqual(parse_command(Frame(1, command('delta', hex='aB00'))).data, b'\xab\0')
        self.assertEqual(parse_command(Frame(2, command('delta', hex=''))).data, b'')
        self.assertEqual(len(parse_command(Frame(3, command('delta', hex='00' * MAX_DELTA_BYTES))).data),
                         MAX_DELTA_BYTES)
        for value in ('a', 'a ', 'aG', ['ab'], '01' * (MAX_DELTA_BYTES + 1), 'ＦＦ'):
            with self.subTest(hex=value), self.assertRaises(FrameError):
                parse_command(Frame(4, command('delta', hex=value)))

    def test_field_set_and_identifiers(self):
        self.assertEqual(parse_command(Frame(1, command('cancel', call='a.B-_0:'))).address.call,
                         'a.B-_0:')
        for broken in (command('unknown'), command('end', hex=''), command('open'),
                       command('end', session=''), command('end', call='e' * 65),
                       command('end', call='å'), b'[]', b'null'):
            with self.subTest(payload=broken), self.assertRaises(FrameError):
                parse_command(Frame(25, broken))

    def test_frames_error_line_and_reason(self):
        cases = [(Frame(2, None), 'frame_limit'), (Frame(4, b'\xff'), 'frame'),
                 (Frame(5, b'{"op":"open","op":"end"}'), 'frame')]
        for frame, reason in cases:
            with self.subTest(frame=frame), self.assertRaises(FrameError) as caught:
                parse_command(frame)
            self.assertEqual((caught.exception.line, caught.exception.reason), (frame.number, reason))
        self.assertIsNone(parse_command(Frame(7, b'\r\t ')))
