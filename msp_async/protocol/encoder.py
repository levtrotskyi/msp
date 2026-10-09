"""Encoding of command-agnostic MSP frames."""

from dataclasses import dataclass

from .checksum import crc8_dvb_s2, xor_checksum
from .exceptions import MSPEncodingError
from .models import MSPFrame, MSPVersion


def _require_byte(value: object, field: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 0xFF:
        raise MSPEncodingError(f"{field} must be an integer in range 0..255")
    return value


def _payload_bytes(payload: object) -> bytes:
    if not isinstance(payload, bytes):
        raise MSPEncodingError("payload must be bytes")
    return payload


def encode_frame(frame: MSPFrame, *, max_payload_size: int = 0xFFFF) -> bytes:
    """Encode *frame* as MSP v1 or native MSP v2 bytes.

    ``max_payload_size`` provides a caller-selected resource limit in addition
    to the framing format's own length limit.
    """

    if not isinstance(frame, MSPFrame):
        raise TypeError("frame must be an MSPFrame")
    if not isinstance(max_payload_size, int) or isinstance(max_payload_size, bool) or max_payload_size < 0:
        raise ValueError("max_payload_size must be a non-negative integer")

    try:
        direction = frame.direction.value.encode("ascii")
    except (AttributeError, UnicodeEncodeError) as exc:
        raise MSPEncodingError("frame direction is invalid") from exc
    if len(direction) != 1 or direction not in (b"<", b">", b"!"):
        raise MSPEncodingError("frame direction is invalid")

    payload = _payload_bytes(frame.payload)
    if len(payload) > max_payload_size:
        raise MSPEncodingError(
            f"payload length {len(payload)} exceeds configured maximum {max_payload_size}"
        )

    if frame.version is MSPVersion.V1:
        if len(payload) > 0xFF:
            raise MSPEncodingError("MSP v1 payload length exceeds 255 bytes")
        command = _require_byte(frame.command, "MSP v1 command")
        if frame.flags != 0:
            raise MSPEncodingError("MSP v1 cannot encode flags")
        body = bytes((len(payload), command)) + payload
        return b"$M" + direction + body + bytes((xor_checksum(body),))

    if frame.version is MSPVersion.V2:
        if len(payload) > 0xFFFF:
            raise MSPEncodingError("MSP v2 payload length exceeds 65535 bytes")
        flags = _require_byte(frame.flags, "MSP v2 flags")
        command = frame.command
        if not isinstance(command, int) or isinstance(command, bool) or not 0 <= command <= 0xFFFF:
            raise MSPEncodingError("MSP v2 command must be an integer in range 0..65535")
        body = bytes((flags,)) + command.to_bytes(2, "little")
        body += len(payload).to_bytes(2, "little") + payload
        return b"$X" + direction + body + bytes((crc8_dvb_s2(body),))

    raise MSPEncodingError("unsupported MSP version")


@dataclass(frozen=True, slots=True)
class MSPEncoder:
    """Frame encoder with a reusable payload-size policy."""

    max_payload_size: int = 0xFFFF

    def __post_init__(self) -> None:
        if (
            not isinstance(self.max_payload_size, int)
            or isinstance(self.max_payload_size, bool)
            or self.max_payload_size < 0
        ):
            raise ValueError("max_payload_size must be a non-negative integer")

    def encode(self, frame: MSPFrame) -> bytes:
        return encode_frame(frame, max_payload_size=self.max_payload_size)
