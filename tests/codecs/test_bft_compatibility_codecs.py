import pytest

from msp_async.codecs import (
    ApiVersion,
    MSP2_RESPONSE_PARSERS,
    MSP_RESPONSE_PARSERS,
    DictionaryReplyCodec,
    PayloadDecodeError,
    create_bft_compatibility_registry,
    create_default_registry,
    decode_bft_reply,
)
from msp_async.commands import MSP2Cmd, MSPCmd


def test_all_extracted_parser_entries_are_registered_and_bounds_safe() -> None:
    assert len(MSP_RESPONSE_PARSERS) == 83
    assert len(MSP2_RESPONSE_PARSERS) == 23
    registry = create_bft_compatibility_registry()
    assert len(registry) == 106

    regression_payload = bytes(420)
    for command in (*MSP_RESPONSE_PARSERS, *MSP2_RESPONSE_PARSERS):
        assert isinstance(decode_bft_reply(command, regression_payload), dict)


def test_default_registry_prefers_core_typed_codecs_and_adds_broad_coverage() -> None:
    registry = create_default_registry()
    assert len(registry) == 107
    assert registry.get(MSPCmd.MSP_API_VERSION).decode_reply(b"\x00\x01\x46") == ApiVersion(
        0, 1, 70
    )
    assert isinstance(registry.get(MSPCmd.MSP_MOTOR), DictionaryReplyCodec)
    assert registry.get(MSPCmd.MSP_MOTOR).decode_reply(b"\xe8\x03\xdc\x05") == {
        "motors": [1000, 1500]
    }


def test_dynamic_status_and_msp2_vtx_payloads() -> None:
    status_payload = (
        bytes(15)
        + b"\x02\xaa\xbb"
        + b"\x01"
        + (7).to_bytes(4, "little")
        + b"\x01\x2a\x00\x02\x03\x04"
    )
    status = decode_bft_reply(MSPCmd.MSP_STATUS, status_payload)
    assert status["flight_mode_flags_extra"] == b"\xaa\xbb"
    assert status["arming_disable_flags"] == 7
    assert status["cpu_temp_celsius"] == 42
    assert status["battery_profile"] == 4

    vtx_payload = (
        bytes([3, 1, 1, 2, 4, 1, 3, 1])
        + (5800).to_bytes(2, "little")
        + bytes([1])
        + (3).to_bytes(4, "little")
        + bytes([2])
        + (1).to_bytes(2, "little")
        + (25).to_bytes(2, "little")
        + (2).to_bytes(2, "little")
        + (200).to_bytes(2, "little")
        + bytes([5, 2, 0x11])
        + (5300).to_bytes(2, "little")
        + bytes([1])
    )
    vtx = decode_bft_reply(MSP2Cmd.MSP2_GET_VTX_DEVICE_STATUS, vtx_payload)
    assert vtx["frequency_mhz"] == 5800
    assert vtx["power_levels"] == [{"level": 1, "power": 25}, {"level": 2, "power": 200}]
    assert vtx["custom_status"]["pit_frequency_mhz"] == 5300


def test_truncated_and_unknown_payloads_raise_codec_errors() -> None:
    with pytest.raises(PayloadDecodeError, match="only 1 remain"):
        decode_bft_reply(MSPCmd.MSP_ATTITUDE, b"\x00")
    with pytest.raises(PayloadDecodeError, match="multiple of record size"):
        decode_bft_reply(MSPCmd.MSP_MOTOR, b"\x00")
    with pytest.raises(PayloadDecodeError, match="no compatibility codec"):
        decode_bft_reply(190, b"")
    assert decode_bft_reply(0xFFFF, b"raw") == {"payload": b"raw"}
