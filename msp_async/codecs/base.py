"""Payload codec contracts and bounds-checked little-endian helpers."""

from __future__ import annotations

from abc import ABC
from typing import Generic, TypeVar

from .exceptions import (
    PayloadDecodeError,
    PayloadEncodeError,
    UnsupportedCodecOperationError,
)

RequestT = TypeVar("RequestT")
ReplyT = TypeVar("ReplyT")


class PayloadCodec(ABC, Generic[RequestT, ReplyT]):
    """Four-way payload codec with explicit unsupported-operation defaults."""

    def encode_request(self, value: RequestT | None = None) -> bytes:
        raise UnsupportedCodecOperationError("request encoding is not supported")

    def decode_reply(self, payload: bytes) -> ReplyT:
        raise UnsupportedCodecOperationError("reply decoding is not supported")

    def decode_request(self, payload: bytes) -> RequestT:
        raise UnsupportedCodecOperationError("request decoding is not supported")

    def encode_reply(self, value: ReplyT) -> bytes:
        raise UnsupportedCodecOperationError("reply encoding is not supported")


class PayloadReader:
    """Bounds-checked reader for little-endian MSP payload fields."""

    def __init__(self, payload: bytes) -> None:
        if not isinstance(payload, bytes):
            raise TypeError("payload must be bytes")
        self._payload = payload
        self._offset = 0

    @property
    def offset(self) -> int:
        return self._offset

    @property
    def remaining_length(self) -> int:
        return len(self._payload) - self._offset

    def read_u8(self) -> int:
        return self._read_integer(1, signed=False)

    def read_i8(self) -> int:
        return self._read_integer(1, signed=True)

    def read_u16(self) -> int:
        return self._read_integer(2, signed=False)

    def read_i16(self) -> int:
        return self._read_integer(2, signed=True)

    def read_u32(self) -> int:
        return self._read_integer(4, signed=False)

    def read_i32(self) -> int:
        return self._read_integer(4, signed=True)

    def read_bytes(self, length: int) -> bytes:
        if not isinstance(length, int) or isinstance(length, bool) or length < 0:
            raise ValueError("length must be a non-negative integer")
        end = self._offset + length
        if end > len(self._payload):
            raise PayloadDecodeError(
                f"need {length} bytes at offset {self._offset}, but only "
                f"{self.remaining_length} remain"
            )
        value = self._payload[self._offset : end]
        self._offset = end
        return value

    def read_remaining(self) -> bytes:
        return self.read_bytes(self.remaining_length)

    def read_ascii(self, length: int, *, strip_nul: bool = False) -> str:
        raw = self.read_bytes(length)
        if strip_nul:
            raw = raw.rstrip(b"\0")
        try:
            return raw.decode("ascii")
        except UnicodeDecodeError as exc:
            raise PayloadDecodeError(
                f"invalid ASCII field at offset {self._offset - length}"
            ) from exc

    def ensure_consumed(self) -> None:
        if self.remaining_length:
            raise PayloadDecodeError(
                f"unexpected {self.remaining_length} trailing payload bytes "
                f"at offset {self._offset}"
            )

    def _read_integer(self, size: int, *, signed: bool) -> int:
        return int.from_bytes(self.read_bytes(size), "little", signed=signed)


class PayloadWriter:
    """Range-checked writer for little-endian MSP payload fields."""

    def __init__(self) -> None:
        self._payload = bytearray()

    def write_u8(self, value: int) -> PayloadWriter:
        return self._write_integer(value, 1, signed=False)

    def write_i8(self, value: int) -> PayloadWriter:
        return self._write_integer(value, 1, signed=True)

    def write_u16(self, value: int) -> PayloadWriter:
        return self._write_integer(value, 2, signed=False)

    def write_i16(self, value: int) -> PayloadWriter:
        return self._write_integer(value, 2, signed=True)

    def write_u32(self, value: int) -> PayloadWriter:
        return self._write_integer(value, 4, signed=False)

    def write_i32(self, value: int) -> PayloadWriter:
        return self._write_integer(value, 4, signed=True)

    def write_bytes(self, value: bytes) -> PayloadWriter:
        if not isinstance(value, bytes):
            raise PayloadEncodeError("value must be bytes")
        self._payload.extend(value)
        return self

    def write_ascii(
        self, value: str, *, length: int | None = None, pad: bytes = b"\0"
    ) -> PayloadWriter:
        if not isinstance(value, str):
            raise PayloadEncodeError("ASCII value must be str")
        try:
            encoded = value.encode("ascii")
        except UnicodeEncodeError as exc:
            raise PayloadEncodeError("value contains non-ASCII characters") from exc
        if length is not None:
            if length < 0:
                raise ValueError("length must be non-negative")
            if len(encoded) > length:
                raise PayloadEncodeError(f"ASCII value exceeds fixed length {length}")
            if not isinstance(pad, bytes) or len(pad) != 1:
                raise ValueError("pad must be exactly one byte")
            encoded += pad * (length - len(encoded))
        self._payload.extend(encoded)
        return self

    def to_bytes(self) -> bytes:
        return bytes(self._payload)

    def _write_integer(self, value: int, size: int, *, signed: bool) -> PayloadWriter:
        if not isinstance(value, int) or isinstance(value, bool):
            raise PayloadEncodeError("integer field value must be an integer")
        bits = size * 8
        minimum = -(1 << (bits - 1)) if signed else 0
        maximum = (1 << (bits - (1 if signed else 0))) - 1
        if not minimum <= value <= maximum:
            raise PayloadEncodeError(
                f"value {value} is outside {minimum}..{maximum} for "
                f"{'i' if signed else 'u'}{bits}"
            )
        self._payload.extend(value.to_bytes(size, "little", signed=signed))
        return self

