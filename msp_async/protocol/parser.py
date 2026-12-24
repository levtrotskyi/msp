"""Persistent incremental parser for MSP v1 and native MSP v2."""

from dataclasses import dataclass
from enum import Enum, auto

from .checksum import crc8_dvb_s2, xor_checksum
from .models import MSPDirection, MSPFrame, MSPVersion

DEFAULT_MAX_PAYLOAD_SIZE = 4096


class _State(Enum):
    WAIT_DOLLAR = auto()
    WAIT_PROTOCOL = auto()
    WAIT_DIRECTION = auto()
    READ_V1_LENGTH = auto()
    READ_V1_COMMAND = auto()
    READ_V1_PAYLOAD = auto()
    READ_V1_CHECKSUM = auto()
    READ_V2_FLAGS = auto()
    READ_V2_COMMAND_LOW = auto()
    READ_V2_COMMAND_HIGH = auto()
    READ_V2_LENGTH_LOW = auto()
    READ_V2_LENGTH_HIGH = auto()
    READ_V2_PAYLOAD = auto()
    READ_V2_CHECKSUM = auto()


@dataclass(frozen=True, slots=True)
class ParserStatistics:
    """Cumulative rejected-frame counters for diagnostics."""

    malformed_headers: int
    oversized_frames: int
    checksum_failures: int


class MSPParser:
    """Parse arbitrary chunks of an MSP byte stream.

    Invalid candidates are silently discarded so corruption cannot prevent
    valid frames later in the same chunk from being returned. ``statistics``
    exposes rejection counts when a caller needs observability.
    """

    def __init__(self, max_payload_size: int = DEFAULT_MAX_PAYLOAD_SIZE) -> None:
        if not isinstance(max_payload_size, int) or isinstance(max_payload_size, bool) or max_payload_size < 0:
            raise ValueError("max_payload_size must be a non-negative integer")
        self.max_payload_size = max_payload_size
        self._malformed_headers = 0
        self._oversized_frames = 0
        self._checksum_failures = 0
        self._state = _State.WAIT_DOLLAR
        self._clear_candidate()

    @property
    def statistics(self) -> ParserStatistics:
        return ParserStatistics(
            self._malformed_headers,
            self._oversized_frames,
            self._checksum_failures,
        )

    def reset(self, *, reset_statistics: bool = False) -> None:
        """Discard an incomplete candidate and optionally clear diagnostics."""

        self._state = _State.WAIT_DOLLAR
        self._clear_candidate()
        if reset_statistics:
            self._malformed_headers = 0
            self._oversized_frames = 0
            self._checksum_failures = 0

    def feed(self, data: bytes | bytearray | memoryview) -> list[MSPFrame]:
        """Consume a chunk and return every complete valid frame it contains."""

        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise TypeError("data must be a bytes-like object")
        frames: list[MSPFrame] = []
        for value in memoryview(data).cast("B"):
            self._consume(value, frames)
        return frames

    def _clear_candidate(self) -> None:
        self._version: MSPVersion | None = None
        self._direction: MSPDirection | None = None
        self._flags = 0
        self._command = 0
        self._length = 0
        self._payload = bytearray()

    def _resynchronize(self, value: int | None = None) -> None:
        self._clear_candidate()
        self._state = _State.WAIT_PROTOCOL if value == ord("$") else _State.WAIT_DOLLAR

    def _consume(self, value: int, frames: list[MSPFrame]) -> None:
        state = self._state

        if state is _State.WAIT_DOLLAR:
            if value == ord("$"):
                self._state = _State.WAIT_PROTOCOL
            return

        if state is _State.WAIT_PROTOCOL:
            if value == ord("M"):
                self._version = MSPVersion.V1
                self._state = _State.WAIT_DIRECTION
            elif value == ord("X"):
                self._version = MSPVersion.V2
                self._state = _State.WAIT_DIRECTION
            else:
                self._malformed_headers += 1
                self._resynchronize(value)
            return

        if state is _State.WAIT_DIRECTION:
            try:
                self._direction = MSPDirection(chr(value))
            except ValueError:
                self._malformed_headers += 1
                self._resynchronize(value)
                return
            self._state = (
                _State.READ_V1_LENGTH
                if self._version is MSPVersion.V1
                else _State.READ_V2_FLAGS
            )
            return

        if state is _State.READ_V1_LENGTH:
            self._length = value
            if self._length > self.max_payload_size:
                self._oversized_frames += 1
                self._resynchronize()
            else:
                self._state = _State.READ_V1_COMMAND
            return

        if state is _State.READ_V1_COMMAND:
            self._command = value
            self._state = _State.READ_V1_PAYLOAD if self._length else _State.READ_V1_CHECKSUM
            return

        if state is _State.READ_V1_PAYLOAD:
            self._payload.append(value)
            if len(self._payload) == self._length:
                self._state = _State.READ_V1_CHECKSUM
            return

        if state is _State.READ_V1_CHECKSUM:
            body = bytes((self._length, self._command)) + self._payload
            if value == xor_checksum(body):
                frames.append(self._make_frame())
                self._resynchronize()
            else:
                self._checksum_failures += 1
                self._resynchronize(value)
            return

        if state is _State.READ_V2_FLAGS:
            self._flags = value
            self._state = _State.READ_V2_COMMAND_LOW
            return

        if state is _State.READ_V2_COMMAND_LOW:
            self._command = value
            self._state = _State.READ_V2_COMMAND_HIGH
            return

        if state is _State.READ_V2_COMMAND_HIGH:
            self._command |= value << 8
            self._state = _State.READ_V2_LENGTH_LOW
            return

        if state is _State.READ_V2_LENGTH_LOW:
            self._length = value
            self._state = _State.READ_V2_LENGTH_HIGH
            return

        if state is _State.READ_V2_LENGTH_HIGH:
            self._length |= value << 8
            if self._length > self.max_payload_size:
                self._oversized_frames += 1
                self._resynchronize(value)
            else:
                self._state = _State.READ_V2_PAYLOAD if self._length else _State.READ_V2_CHECKSUM
            return

        if state is _State.READ_V2_PAYLOAD:
            self._payload.append(value)
            if len(self._payload) == self._length:
                self._state = _State.READ_V2_CHECKSUM
            return

        if state is _State.READ_V2_CHECKSUM:
            body = bytes((self._flags,)) + self._command.to_bytes(2, "little")
            body += self._length.to_bytes(2, "little") + self._payload
            if value == crc8_dvb_s2(body):
                frames.append(self._make_frame())
                self._resynchronize()
            else:
                self._checksum_failures += 1
                self._resynchronize(value)

    def _make_frame(self) -> MSPFrame:
        assert self._version is not None
        assert self._direction is not None
        return MSPFrame(
            version=self._version,
            direction=self._direction,
            command=self._command,
            payload=bytes(self._payload),
            flags=self._flags,
        )

