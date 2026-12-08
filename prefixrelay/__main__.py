"""Run Prefix Relay as a stdin/stdout filter."""
import argparse
import json
import os
import sys
from typing import TextIO

from prefixrelay.relay.service import Event, run
from prefixrelay.wire.framing import READ_SIZES


class JsonWriter:
    def __init__(self, stream: TextIO):
        self.stream = stream
        self.encoder = json.JSONEncoder(ensure_ascii=True, separators=(',', ':'))

    def __call__(self, event: Event) -> None:
        self.stream.write(self.encoder.encode(event.fields()) + '\n')
        self.stream.flush()


def read_size(value: str) -> int:
    try:
        size = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError('expected a byte count') from exc
    if size not in READ_SIZES:
        raise argparse.ArgumentTypeError('read size outside 1..65536')
    return size


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog='prefixrelay', description=__doc__)
    parser.add_argument('--read-size', type=read_size, default=4096, metavar='BYTES',
                        help='maximum bytes per stdin read (default 4096)')
    args = parser.parse_args(argv)
    try:
        run(sys.stdin.buffer, JsonWriter(sys.stdout), args.read_size)
    except BrokenPipeError:
        replacement = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(replacement, sys.stdout.fileno())
        finally:
            os.close(replacement)
        return 1
    except OSError as exc:
        print(f'prefixrelay: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
