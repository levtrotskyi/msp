import pytest

from msp_async.protocol import (
    MSPDirection,
    MSPEncoder,
    MSPEncodingError,
    MSPFrame,
    MSPVersion,
    crc8_dvb_s2,
    encode_frame,
)


@pytest.mark.parametrize("direction", list(MSPDirection))
def test_encodes_v1_directions(direction: MSPDirection) -> None:
    frame = MSPFrame(MSPVersion.V1, direction, 42, b"\x01$\x03")
    assert encode_frame(frame) == b"$M" + direction.value.encode() + b"\x03*\x01$\x03\x0f"


def test_encodes_native_v2_little_endian_fields() -> None:
    body = b"\xa5\x34\x12\x03\x00abc"
    frame = MSPFrame(MSPVersion.V2, MSPDirection.REPLY, 0x1234, b"abc", 0xA5)
    assert encode_frame(frame) == b"$X>" + body + bytes((crc8_dvb_s2(body),))


@pytest.mark.parametrize(
    "frame, message",
    [
        (MSPFrame(MSPVersion.V1, MSPDirection.REQUEST, 256, b""), "command"),
        (MSPFrame(MSPVersion.V1, MSPDirection.REQUEST, 1, b"", 1), "flags"),
        (MSPFrame(MSPVersion.V1, MSPDirection.REQUEST, 1, bytes(256)), "255"),
        (MSPFrame(MSPVersion.V2, MSPDirection.REQUEST, 65536, b""), "command"),
        (MSPFrame(MSPVersion.V2, MSPDirection.REQUEST, 1, b"", 256), "flags"),
    ],
)
def test_rejects_unrepresentable_frames(frame: MSPFrame, message: str) -> None:
    with pytest.raises(MSPEncodingError, match=message):
        encode_frame(frame)


def test_rejects_configured_payload_limit() -> None:
    encoder = MSPEncoder(max_payload_size=2)
    with pytest.raises(MSPEncodingError, match="configured maximum"):
        encoder.encode(MSPFrame(MSPVersion.V2, MSPDirection.REQUEST, 1, b"123"))


def test_rejects_invalid_encoder_limit_at_construction() -> None:
    with pytest.raises(ValueError, match="non-negative"):
        MSPEncoder(max_payload_size=-1)
