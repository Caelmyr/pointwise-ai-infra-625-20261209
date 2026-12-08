"""Live call slots and receipt operations for one call."""
from collections.abc import Callable
from dataclasses import dataclass

from prefixrelay.receipts import Prefix, PrefixLedger, Receipt
from prefixrelay.text import StringArgument
from prefixrelay.wire import Address

MAX_OPEN = 32
ReceiptSink = Callable[[Receipt], None]


@dataclass(slots=True)
class Call:
    address: Address
    argument: StringArgument
    ledger: PrefixLedger

    @classmethod
    def start(cls, address: Address, positions: tuple[int, ...]) -> 'Call':
        return cls(address, StringArgument(), PrefixLedger(positions))

    def receipt(self, event: str, prefix: Prefix | None = None,
                reason: str | None = None, offset: int | None = None) -> Receipt:
        return Receipt(self.address.session, self.address.call, event, prefix, reason, offset)

    def initial(self, sink: ReceiptSink) -> None:
        for prefix in self.ledger.due():
            sink(self.receipt('checkpoint', prefix))

    def _accept(self, data: bytes, chars: int, sink: ReceiptSink) -> None:
        for prefix in self.ledger.append(data, chars):
            sink(self.receipt('checkpoint', prefix))

    def feed(self, data: bytes, sink: ReceiptSink) -> None:
        self.argument.feed(data, lambda decoded, chars: self._accept(decoded, chars, sink))

    def finish(self, sink: ReceiptSink) -> None:
        fault = self.argument.finish(lambda decoded, chars: self._accept(decoded, chars, sink))
        if fault is None:
            sink(self.receipt('complete', self.ledger.snapshot()))
        else:
            sink(self.receipt('failed', reason=fault.kind, offset=fault.offset))

    def abandon(self, reason: str) -> Receipt:
        return self.receipt('failed', reason=reason, offset=self.argument.offset)


class CallRegistry:
    def __init__(self, capacity: int = MAX_OPEN):
        if not 1 <= capacity <= MAX_OPEN:
            raise ValueError('invalid call capacity')
        self.capacity = capacity
        self._calls: dict[Address, Call] = {}

    def open(self, address: Address, positions: tuple[int, ...]) -> Call:
        if address in self._calls:
            raise ValueError('already_open')
        if len(self._calls) == self.capacity:
            raise ValueError('capacity')
        call = Call.start(address, positions)
        self._calls[address] = call
        return call

    def find(self, address: Address) -> Call | None:
        return self._calls.get(address)

    def close(self, address: Address) -> Call:
        return self._calls.pop(address)

    def drain(self) -> list[Call]:
        calls = list(self._calls.values())
        self._calls.clear()
        return calls
