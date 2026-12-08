"""Connect command framing with independent call lifetimes."""
from collections.abc import Callable
from typing import BinaryIO

from prefixrelay.receipts.events import Receipt, RejectedFrame
from prefixrelay.wire import Command, Frame, FrameError, Operation, parse_command, read_frames

from .registry import CallRegistry, MAX_OPEN

Event = Receipt | RejectedFrame
EventSink = Callable[[Event], None]


class Relay:
    def __init__(self, output: EventSink, capacity: int = MAX_OPEN):
        self.output = output
        self.calls = CallRegistry(capacity)

    def _reject(self, command: Command, reason: str) -> None:
        address = command.address
        self.output(RejectedFrame(command.line, reason, address.session, address.call))

    def accept(self, command: Command) -> None:
        address = command.address
        operation = command.operation
        if operation is Operation.OPEN:
            try:
                opened = self.calls.open(address, command.checkpoints)
            except ValueError as exc:
                self._reject(command, str(exc))
            else:
                opened.initial(self.output)
            return
        active = self.calls.find(address)
        if active is None:
            self._reject(command, 'not_open')
            return
        if operation is Operation.DELTA:
            active.feed(command.data, self.output)
            return
        self.calls.close(address)
        if operation is Operation.END:
            active.finish(self.output)
        else:
            self.output(active.abandon('cancelled'))

    def frame(self, frame: Frame) -> None:
        try:
            command = parse_command(frame)
        except FrameError as exc:
            self.output(RejectedFrame(exc.line, exc.reason))
        else:
            if command is not None:
                self.accept(command)

    def finish_stream(self) -> None:
        for call in self.calls.drain():
            self.output(call.abandon('eof'))


def run(source: BinaryIO, output: EventSink, read_size: int) -> None:
    relay = Relay(output)
    for frame in read_frames(source, read_size):
        relay.frame(frame)
    relay.finish_stream()
