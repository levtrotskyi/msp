"""Replaceable backend contract for generic MSP framing."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from .encoder import MSPEncoder
from .models import MSPFrame
from .parser import DEFAULT_MAX_PAYLOAD_SIZE, MSPParser


@runtime_checkable
class MSPProtocolBackend(Protocol):
    """Contract a pure-Python or future native framing backend must satisfy."""

    def feed(self, data: bytes | bytearray | memoryview) -> list[MSPFrame]: ...

    def encode(self, frame: MSPFrame) -> bytes: ...


class PurePythonMSPBackend:
    """Default backend composed from the incremental parser and encoder."""

    def __init__(self, max_payload_size: int = DEFAULT_MAX_PAYLOAD_SIZE) -> None:
        self.parser = MSPParser(max_payload_size)
        self.encoder = MSPEncoder(max_payload_size)

    def feed(self, data: bytes | bytearray | memoryview) -> list[MSPFrame]:
        return self.parser.feed(data)

    def encode(self, frame: MSPFrame) -> bytes:
        return self.encoder.encode(frame)

    def reset(self) -> None:
        self.parser.reset()
