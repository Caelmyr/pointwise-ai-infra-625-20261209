import json
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]


class TestIntegration(unittest.TestCase):
    def execute(self, stdin, *options):
        return subprocess.run([sys.executable, '-B', '-m', 'prefixrelay', *options], cwd=ROOT,
                              input=stdin, capture_output=True, timeout=5)

    def test_documented_sample_runs_from_entrypoint(self):
        sample = (ROOT / 'sample_data' / 'one.jsonl').read_bytes()
        batch = self.execute(sample)
        self.assertEqual((batch.returncode, batch.stderr), (0, b''))
        bytewise = self.execute(sample, '--read-size', '1')
        self.assertEqual((bytewise.returncode, bytewise.stdout), (0, batch.stdout))
        events = [json.loads(line) for line in batch.stdout.splitlines()]
        self.assertEqual([(e['event'], e['chars']) for e in events],
                         [('checkpoint', 0), ('checkpoint', 1), ('complete', 2)])

    def test_invalid_flag_has_usage_and_status(self):
        for read_size in ('0', '65537', 'foo'):
            with self.subTest(size=read_size):
                result = self.execute(b'', '--read-size', read_size)
                self.assertEqual(result.returncode, 2)
                self.assertIn(b'--read-size', result.stderr)
                self.assertEqual(result.stdout, b'')

    def test_blank_stream_yields_no_receipts(self):
        result = self.execute(b'\r\n\n \t\n')
        self.assertEqual((result.stdout, result.stderr, result.returncode), (b'', b'', 0))

    def test_frame_rejections_leave_process_successful(self):
        invalid = b'{"op": "end", "session": "unopened", "call": "edit"}\n{broken\n'
        valid = (ROOT / 'sample_data' / 'one.jsonl').read_bytes()
        result = self.execute(invalid + valid, '--read-size', '17')
        self.assertEqual((result.returncode, result.stderr), (0, b''))
        rows = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(rows[0], {'event': 'frame_error', 'session': 'unopened', 'call': 'edit',
                                   'line': 1, 'reason': 'not_open'})
        self.assertEqual(rows[1], {'event': 'frame_error', 'line': 2, 'reason': 'frame'})
        self.assertEqual(rows[-1]['event'], 'complete')
        self.assertEqual(rows[-1]['chars'], 2)
        self.assertEqual(len(rows), 5)

    def test_wire_compact_json_ends_each_receipt_with_lf(self):
        result = self.execute((ROOT / 'sample_data' / 'one.jsonl').read_bytes())
        self.assertTrue(result.stdout.endswith(b'\n'))
        self.assertEqual(result.stdout.count(b'\n'), 3)
        self.assertFalse(result.stdout.endswith(b'\n\n'))
