import pytest

from msp_async.protocol import (
    MSPDirection,
    MSPFrame,
    MSPParser,
    MSPVersion,
    encode_frame,
)


V1 = MSPFrame(MSPVersion.V1, MSPDirection.REQUEST, 42, b"one$two")
V2 = MSPFrame(MSPVersion.V2, MSPDirection.REPLY, 0x1234, b"\x00$\xff", 7)
ERROR = MSPFrame(MSPVersion.V2, MSPDirection.ERROR, 0x1001, b"")


@pytest.mark.parametrize("frame", [V1, V2, ERROR])
def test_round_trip(frame: MSPFrame) -> None:
    assert MSPParser().feed(encode_frame(frame)) == [frame]


def test_preserves_partial_frame_between_reads() -> None:
    parser = MSPParser()
    encoded = encode_frame(V2)
    assert parser.feed(encoded[:2]) == []
    assert parser.feed(encoded[2:7]) == []
    assert parser.feed(encoded[7:]) == [V2]


def test_accepts_byte_by_byte_input() -> None:
    parser = MSPParser()
    output = []
    for value in encode_frame(V1):
        output.extend(parser.feed(bytes((value,))))
    assert output == [V1]


def test_returns_multiple_back_to_back_frames() -> None:
    assert MSPParser().feed(encode_frame(V1) + encode_frame(V2) + encode_frame(ERROR)) == [
        V1,
        V2,
        ERROR,
    ]


def test_skips_garbage_and_malformed_header_candidates() -> None:
    parser = MSPParser()
    data = b"noise$Q<$M?$Xx$$Q" + encode_frame(V1)
    assert parser.feed(data) == [V1]
    assert parser.statistics.malformed_headers == 5


@pytest.mark.parametrize("frame", [V1, V2])
def test_discards_bad_checksum_then_parses_next_frame(frame: MSPFrame) -> None:
    damaged = bytearray(encode_frame(frame))
    damaged[-1] ^= 1
    parser = MSPParser()
    assert parser.feed(damaged + encode_frame(ERROR)) == [ERROR]
    assert parser.statistics.checksum_failures == 1


def test_checksum_dollar_can_be_start_of_next_header() -> None:
    # The v1 candidate is truncated exactly where its checksum should be. The
    # parser reuses the '$' it sees there as the next header's first byte.
    truncated = encode_frame(MSPFrame(MSPVersion.V1, MSPDirection.REPLY, 1, b""))[:-1]
    parser = MSPParser()
    assert parser.feed(truncated + encode_frame(V2)) == [V2]
    assert parser.statistics.checksum_failures == 1


@pytest.mark.parametrize(
    "prefix",
    [
        b"$M<\x03",  # v1 length exceeds maximum
        b"$X<\x00\x01\x00\x03\x00",  # v2 length exceeds maximum
    ],
)
def test_rejects_length_before_buffering_payload_and_recovers(prefix: bytes) -> None:
    parser = MSPParser(max_payload_size=2)
    assert parser.feed(prefix + encode_frame(ERROR)) == [ERROR]
    assert parser.statistics.oversized_frames == 1


def test_zero_payload_limit_accepts_empty_frame() -> None:
    frame = MSPFrame(MSPVersion.V1, MSPDirection.REPLY, 1, b"")
    assert MSPParser(max_payload_size=0).feed(encode_frame(frame)) == [frame]


def test_reset_discards_incomplete_frame_and_can_clear_statistics() -> None:
    parser = MSPParser()
    parser.feed(b"$Z")
    parser.feed(encode_frame(V1)[:5])
    parser.reset(reset_statistics=True)
    assert parser.statistics.malformed_headers == 0
    assert parser.feed(encode_frame(V2)) == [V2]


def test_rejects_invalid_configuration_and_input_types() -> None:
    with pytest.raises(ValueError):
        MSPParser(-1)
    with pytest.raises(TypeError):
        MSPParser().feed("$M<")  # type: ignore[arg-type]
