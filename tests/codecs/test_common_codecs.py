import pytest

from msp_async.codecs import (
    ApiVersion,
    ApiVersionCodec,
    FCVariant,
    FCVariantCodec,
    FCVersion,
    FCVersionCodec,
    PayloadDecodeError,
    PayloadEncodeError,
    PayloadCodec,
    RCChannels,
    SetRawRCCodec,
    Status,
    StatusCodec,
    UnsupportedCodecOperationError,
)


def test_decodes_identity_payloads() -> None:
    assert ApiVersionCodec().decode_reply(b"\x00\x01\x2e") == ApiVersion(0, 1, 46)
    assert FCVariantCodec().decode_reply(b"BTFL") == FCVariant("BTFL")
    assert FCVersionCodec().decode_reply(b"\x04\x05\x01") == FCVersion(4, 5, 1)
    assert ApiVersionCodec().encode_reply(ApiVersion(0, 1, 46)) == b"\x00\x01\x2e"
    assert FCVariantCodec().encode_reply(FCVariant("BTFL")) == b"BTFL"
    assert FCVersionCodec().encode_reply(FCVersion(4, 5, 1)) == b"\x04\x05\x01"


def test_decodes_classic_status_little_endian() -> None:
    payload = b"\xe8\x03\x02\x00\x05\x00\x78\x56\x34\x12\x03"
    status = Status(
        cycle_time_us=1000,
        i2c_error_count=2,
        sensor_flags=5,
        flight_mode_flags=0x12345678,
        profile=3,
    )
    codec = StatusCodec()
    assert codec.decode_reply(payload) == status
    assert codec.encode_reply(status) == payload


def test_decodes_extended_status_fields() -> None:
    payload = (
        bytes(11)
        + b"\x34\x12\x02\x01"
        + b"\x02\xaa\xbb"
        + b"\x01"
        + (7).to_bytes(4, "little")
        + b"\x03\x2a\x00\x04\x05\x06"
    )
    status = StatusCodec().decode_reply(payload)
    assert status.system_load == 0x1234
    assert status.gyro_cycle_time_or_profiles == 0x0102
    assert status.flight_mode_flags_extra == b"\xaa\xbb"
    assert status.arming_disable_flags == 7
    assert status.cpu_temp_celsius == 42
    assert status.battery_profile == 6
    assert StatusCodec().encode_reply(status) == payload


@pytest.mark.parametrize("payload", [b"\x00\x01", b"\x00\x01\x02\x03"])
def test_api_version_rejects_truncation_and_extra_bytes(payload: bytes) -> None:
    with pytest.raises(PayloadDecodeError):
        ApiVersionCodec().decode_reply(payload)


def test_query_request_rejects_unexpected_value() -> None:
    with pytest.raises(PayloadEncodeError):
        ApiVersionCodec().encode_request(object())  # type: ignore[arg-type]


def test_set_raw_rc_encodes_and_decodes_request() -> None:
    value = RCChannels((1000, 1100, 1200, 1300, 1400, 1500, 1600, 1700))
    codec = SetRawRCCodec()
    payload = codec.encode_request(value)
    assert payload[:4] == b"\xe8\x03\x4c\x04"
    assert len(payload) == 16
    assert codec.decode_request(payload) == value
    assert codec.decode_reply(b"") is None


def test_unsupported_codec_operations_raise_clearly() -> None:
    with pytest.raises(UnsupportedCodecOperationError, match="request encoding"):
        PayloadCodec().encode_request()
