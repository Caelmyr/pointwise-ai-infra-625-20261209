import hashlib
import io
import json
import unittest

from prefixrelay.receipts.digest import PrefixLedger
from prefixrelay.receipts.events import Prefix, Receipt, RejectedFrame
from prefixrelay.receipts import Inbox, ReceiptMismatch, Transcript


def snapshot(text):
    raw = text.encode('utf-8')
    return Prefix(len(text), len(raw), hashlib.sha256(raw).hexdigest())


def record(event, text=None, **fields):
    if text is not None:
        fields.update(snapshot(text).fields())
    return {'session': 'aa', 'call': 'b', 'event': event, **fields}


class TestPrefixLedger(unittest.TestCase):
    def test_zero_fires_once(self):
        ledger = PrefixLedger((0, 1))
        self.assertEqual(list(ledger.due()), [snapshot('')])
        self.assertEqual(list(ledger.due()), [])
        self.assertEqual(list(ledger.append(b'', 0)), [])
        self.assertEqual(list(ledger.append(b'a', 1)), [snapshot('a')])

    def test_ascii_multiple_checkpoints_in_one_input(self):
        ledger = PrefixLedger((1, 2, 4, 5, 8))
        self.assertEqual(list(ledger.append(b'abcd', 4)), [snapshot('a'), snapshot('ab'), snapshot('abcd')])
        self.assertEqual(list(ledger.append(b'e', 1)), [snapshot('abcde')])
        self.assertEqual(list(ledger.append(b'fg', 2)), [])
        self.assertEqual(ledger.snapshot(), snapshot('abcdefg'))

    def test_mixed_segment_checkpoints_use_scalar_counts(self):
        text = 'é中🙂𐀀a'
        ledger = PrefixLedger((1, 2, 3, 4, 6))
        self.assertEqual(list(ledger.append(text.encode(), len(text))),
                         [snapshot(text[:index]) for index in range(1, 5)])
        self.assertEqual(ledger.snapshot(), snapshot(text))

    def test_no_normalization(self):
        one, two = PrefixLedger((1,)), PrefixLedger((2,))
        self.assertEqual(list(one.append('é'.encode(), 1)), [snapshot('é')])
        self.assertEqual(list(two.append('e\u0301'.encode(), 2)), [snapshot('e\u0301')])
        self.assertNotEqual(one.snapshot().sha256, two.snapshot().sha256)

    def test_accepts_no_positions(self):
        ledger = PrefixLedger(())
        for _ in range(3):
            self.assertEqual(list(ledger.append(b'hi', 2)), [])
        self.assertEqual(ledger.snapshot(), snapshot('hihihi'))

    def test_failure_includes_zero_offset_without_prefix(self):
        self.assertEqual(Receipt('aa', 'b', 'failed', reason='eof', offset=0).fields(),
                         record('failed', reason='eof', offset=0))
        self.assertEqual(RejectedFrame(4, 'frame').fields(),
                         {'event': 'frame_error', 'line': 4, 'reason': 'frame'})


class TestTranscript(unittest.TestCase):
    def test_accepts_valid_history(self):
        audit = Transcript('aa', 'b', '你 and I', (0, 2, 300))
        audit.accept(record('checkpoint', ''))
        audit.accept(record('checkpoint', '你 '))
        audit.accept(record('complete', '你 and I'))
        self.assertEqual(audit.finalized().prefix, snapshot('你 and I'))
        self.assertIsNone(audit.finalized().failure)

    def test_wrong_digest_does_not_advance_audit(self):
        audit = Transcript('aa', 'b', 'aó', (1, 2))
        with self.assertRaises(ReceiptMismatch):
            audit.accept(record('checkpoint', 'b'))
        audit.accept(record('checkpoint', 'a'))
        audit.accept(record('checkpoint', 'aó'))
        audit.accept(record('complete', 'aó'))

    def test_missing_checkpoints_and_terminal_are_detected(self):
        audit = Transcript('aa', 'b', 'aó', (1, 2))
        with self.assertRaisesRegex(ReceiptMismatch, 'checkpoint missing'):
            audit.accept(record('complete', 'aó'))
        with self.assertRaisesRegex(ReceiptMismatch, 'missing terminal'):
            audit.finalized()

    def test_failure_retains_audit_of_previous_prefix(self):
        audit = Transcript('aa', 'b', 'aó', (1, 2))
        audit.accept(record('checkpoint', 'a'))
        audit.accept(record('failed', reason='incomplete', offset=3))
        self.assertEqual(audit.finalized().offset, 3)
        self.assertEqual(audit.finalized().failure, 'incomplete')
        with self.assertRaisesRegex(ReceiptMismatch, 'after terminal'):
            audit.accept(record('checkpoint', 'aó'))

    def test_wrong_address_and_failure_fields(self):
        audit = Transcript('aa', 'b', 'aó', (1, 2))
        for damaged in (record('checkpoint', 'a', call='wrong'), record('failed', reason='syntax', offset=True),
                        record('failed', reason='bogus', offset=5)):
            with self.subTest(row=damaged), self.assertRaises(ReceiptMismatch):
                audit.accept(damaged)
        audit.accept(record('failed', reason='cancelled', offset=0))


class TestInbox(unittest.TestCase):
    def setUp(self):
        self.inbox = Inbox()

    def test_interleaved_completion_is_routed_by_full_address(self):
        self.inbox.expect('aa', 'b', 'left', (1,))
        self.inbox.expect('cc', 'b', 'right', (1,))
        self.assertEqual(self.inbox.pending, (('aa', 'b'), ('cc', 'b')))
        messages = [record('checkpoint', 'l'), record('checkpoint', 'r', session='cc'),
                    record('complete', 'right', session='cc'), record('complete', 'left')]
        source = io.BytesIO(b''.join(json.dumps(row).encode() + b'\n' for row in messages))
        terminal = list(self.inbox.read(source))
        self.assertEqual([(item.session, item.call, item.result.prefix) for item in terminal],
                         [('cc', 'b', snapshot('right')), ('aa', 'b', snapshot('left'))])
        self.assertEqual(self.inbox.pending, ())

    def test_failed_call_can_be_followed_again(self):
        self.inbox.expect('aa', 'b', 'old', ())
        with self.assertRaisesRegex(ReceiptMismatch, 'already following'):
            self.inbox.expect('aa', 'b', 'again', ())
        result = self.inbox.accept(record('failed', reason='eof', offset=5))
        self.assertEqual(result.result.failure, 'eof')
        self.inbox.expect('aa', 'b', 'again', ())
        self.assertEqual(self.inbox.accept(record('complete', 'again')).result.prefix, snapshot('again'))
        with self.assertRaisesRegex(ReceiptMismatch, 'unexpected call'):
            self.inbox.accept(record('complete', 'again'))

    def test_recognized_frame_failure_leaves_waiter_open(self):
        self.inbox.expect('aa', 'b', 'left', ())
        self.assertIsNone(self.inbox.accept({'event': 'frame_error', 'line': 1, 'reason': 'frame'}))
        self.assertIsNone(self.inbox.accept(record('frame_error', line=2, reason='already_open')))
        self.assertEqual(self.inbox.pending, (('aa', 'b'),))
        with self.assertRaisesRegex(ReceiptMismatch, 'pending calls'):
            list(self.inbox.read(io.BytesIO()))

    def test_frame_failure_contract_validation(self):
        for payload in [{'line': 0, 'reason': 'frame'}, {'line': 1, 'reason': 'bad'},
                        {'line': 1, 'reason': 'frame', 'session': 'orphan'},
                        {'line': 1, 'reason': 'not_open'},
                        {'line': 1, 'reason': 'not_open', 'session': 'orphan'}]:
            with self.subTest(payload=payload), self.assertRaises(ReceiptMismatch):
                self.inbox.accept({'event': 'frame_error', **payload})
        with self.assertRaisesRegex(ReceiptMismatch, 'missing receipt address'):
            self.inbox.accept({'event': 'complete', 'session': ['ambiguous']})

    def test_bad_output_lines_are_rejected(self):
        cases = [(b'[]\n', 'object'), (b'{\xff}\n', 'malformed'), (b'{\n', 'malformed'),
                 (b'{"event":1,"event":2}\n', 'duplicate'), (b' ' * 2049, 'line limit')]
        for payload, reason in cases:
            with self.subTest(reason=reason), self.assertRaisesRegex(ReceiptMismatch, reason):
                list(self.inbox.read(io.BytesIO(payload)))
