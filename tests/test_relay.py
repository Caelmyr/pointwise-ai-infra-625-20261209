import hashlib
import io
import json
import unittest

from prefixrelay.relay.registry import CallRegistry
from prefixrelay.relay.service import Relay, run
from prefixrelay.wire.commands import Address, Command, Operation


def command(n, op, session='work', call='edit', data=b'', points=()):
    return Command(n, Operation(op), Address(session, call), points, data)


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def framed(operation, session='work', call='edit', **fields):
    obj = {'op': operation, 'session': session, 'call': call, **fields}
    return json.dumps(obj).encode() + b'\n'


class TestRegistry(unittest.TestCase):
    def test_duplicate_does_not_displace_slot(self):
        registry = CallRegistry(1)
        address = Address('east', '1')
        original = registry.open(address, (1,))
        with self.assertRaisesRegex(ValueError, 'already_open'):
            registry.open(address, (0,))
        with self.assertRaisesRegex(ValueError, 'capacity'):
            registry.open(Address('west', '1'), ())
        self.assertIs(registry.close(address), original)
        self.assertIsNone(registry.find(address))
        self.assertIsNot(registry.open(address, ()), original)

    def test_drain_uses_live_open_order(self):
        registry = CallRegistry()
        first = Address('east', '1')
        second = Address('west', '1')
        registry.open(first, ())
        registry.open(second, ())
        registry.close(first)
        registry.open(first, ())
        self.assertEqual([item.address for item in registry.drain()], [second, first])
        self.assertEqual(registry.drain(), [])


class TestRelay(unittest.TestCase):
    def setUp(self):
        self.rows = []
        self.relay = Relay(lambda item: self.rows.append(item.fields()))

    def test_distinct_addresses_and_reuse(self):  # TRAP-57
        self.relay.accept(command(1, 'open', session='east', points=(1,)))
        self.relay.accept(command(2, 'open', session='west', points=(1,)))
        self.relay.accept(command(3, 'delta', session='east', data=b'"a'))
        self.relay.accept(command(4, 'delta', session='west', data=b'"b"'))
        self.relay.accept(command(5, 'delta', session='east', data=b'"'))
        self.relay.accept(command(6, 'end', session='east'))
        self.relay.accept(command(7, 'end', session='west'))
        completed = [(row['session'], row['sha256']) for row in self.rows if row['event'] == 'complete']
        self.assertEqual(completed, [('east', digest('a')), ('west', digest('b'))])
        self.rows.clear()
        self.relay.accept(command(8, 'open', session='east', points=(0,)))
        self.relay.accept(command(9, 'cancel', session='east'))
        self.assertEqual(self.rows[0]['sha256'], digest(''))
        self.assertEqual((self.rows[1]['reason'], self.rows[1]['offset']), ('cancelled', 0))

    def test_cancel_closes_and_uses_raw_bytes(self):
        self.relay.accept(command(1, 'open'))
        self.relay.accept(command(2, 'delta', data=b'"bad\\'))
        self.relay.accept(command(3, 'cancel'))
        self.relay.accept(command(4, 'end'))
        self.assertEqual(self.rows, [
            {'event': 'failed', 'session': 'work', 'call': 'edit', 'reason': 'cancelled', 'offset': 5},
            {'event': 'frame_error', 'session': 'work', 'call': 'edit', 'reason': 'not_open', 'line': 4},
        ])

    def test_stream_eof_does_not_complete_string(self):
        self.relay.accept(command(1, 'open', call='ready'))
        self.relay.accept(command(2, 'delta', call='ready', data=b'"x"'))
        self.relay.accept(command(3, 'open', call='waiting'))
        self.relay.accept(command(4, 'delta', call='waiting', data=b'"\\u'))
        self.relay.finish_stream()
        self.relay.finish_stream()
        self.assertEqual([(row['call'], row['reason'], row['offset']) for row in self.rows],
                         [('ready', 'eof', 3), ('waiting', 'eof', 3)])

    def test_trailing_whitespace_permitted_before_end(self):
        self.relay.accept(command(1, 'open', points=(0, 1, 3)))
        self.relay.accept(command(2, 'delta', data=b'\t"a"'))
        self.relay.accept(command(3, 'delta', data=b' \t\r\n'))
        self.assertFalse(any(row['event'] == 'complete' for row in self.rows))
        self.relay.accept(command(4, 'end'))
        self.assertEqual([(r['event'], r['chars']) for r in self.rows],
                         [('checkpoint', 0), ('checkpoint', 1), ('complete', 1)])

    def test_unknown_control_does_not_close_other_call(self):
        self.relay.accept(command(1, 'open', call='one'))
        self.relay.accept(command(2, 'cancel', call='two'))
        self.relay.accept(command(3, 'delta', call='one', data=b'"text"'))
        self.relay.accept(command(4, 'end', call='one'))
        self.assertEqual([(r['event'], r['call']) for r in self.rows],
                         [('frame_error', 'two'), ('complete', 'one')])

    def test_byte_stream_recovers_bad_frames(self):
        wire = (framed('open', checkpoints=[]) + b'broken\n' + framed('delta', hex='224f4b22')
                + framed('end').rstrip(b'\n'))
        run(io.BytesIO(wire), lambda item: self.rows.append(item.fields()), 1)
        self.assertEqual(self.rows[0], {'event': 'frame_error', 'line': 2, 'reason': 'frame'})
        self.assertEqual(self.rows[1]['event'], 'complete')
        self.assertEqual(self.rows[1]['sha256'], digest('OK'))

    def test_limit_rejection_leaves_room_after_cancellation(self):
        rows = []
        relay = Relay(lambda item: rows.append(item.fields()), capacity=2)
        relay.accept(command(1, 'open', session='x'))
        relay.accept(command(2, 'open', session='y'))
        relay.accept(command(3, 'open', session='z'))
        relay.accept(command(4, 'open', session='x'))
        relay.accept(command(5, 'cancel', session='x'))
        relay.accept(command(6, 'open', session='z', points=(0,)))
        relay.finish_stream()
        self.assertEqual([(r['session'], r.get('reason')) for r in rows],
                         [('z', 'capacity'), ('x', 'already_open'), ('x', 'cancelled'),
                          ('z', None), ('y', 'eof'), ('z', 'eof')])
        self.assertEqual(rows[3]['sha256'], digest(''))

    def test_cancel_and_failed_end_each_allow_address_reuse(self):
        wire = (framed('open', checkpoints=[]) + framed('delta', hex='22') + framed('end')
                + framed('open', checkpoints=[]) + framed('cancel')
                + framed('open', checkpoints=[]) + framed('delta', hex='2222') + framed('end'))
        run(io.BytesIO(wire), lambda item: self.rows.append(item.fields()), 4096)
        self.assertEqual([(row['event'], row.get('reason')) for row in self.rows],
                         [('failed', 'incomplete'), ('failed', 'cancelled'), ('complete', None)])
        self.assertEqual(self.rows[0]['offset'], 1)
        self.assertEqual(self.rows[1]['offset'], 0)
        self.assertEqual(self.rows[2]['sha256'], digest(''))

    def test_line_number_accounts_for_skipped_lines(self):
        wire = b'\n\t \r\n' + framed('end') + framed('open', checkpoints=[]) + b'bad\n'
        run(io.BytesIO(wire), lambda item: self.rows.append(item.fields()), 8)
        self.assertEqual([(row.get('line'), row['reason']) for row in self.rows],
                         [(3, 'not_open'), (5, 'frame'), (None, 'eof')])

    def test_repeated_same_commands_in_fresh_runs(self):
        wire = framed('open', checkpoints=[0, 1]) + framed('delta', hex='224122') + framed('end')
        one, two = [], []
        run(io.BytesIO(wire), lambda row: one.append(row.fields()), 512)
        run(io.BytesIO(wire), lambda row: two.append(row.fields()), 2)
        self.assertEqual(one, two)
        self.assertEqual([row['chars'] for row in one], [0, 1, 1])
