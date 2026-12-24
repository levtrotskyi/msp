import pytest

from msp_async.codecs import (
    PayloadDecodeError,
    PayloadEncodeError,
    PayloadReader,
    PayloadWriter,
)


def test_little_endian_and_signed_fields_round_trip() -> None:
    payload = (
        PayloadWriter()
        .write_u8(255)
        .write_i8(-2)
        .write_u16(0x1234)
        .write_i16(-1234)
        .write_u32(0x89ABCDEF)
        .write_i32(-123456)
        .to_bytes()
    )
    reader = PayloadReader(payload)
    assert reader.read_u8() == 255
    assert reader.read_i8() == -2
    assert reader.read_u16() == 0x1234
    assert reader.read_i16() == -1234
    assert reader.read_u32() == 0x89ABCDEF
    assert reader.read_i32() == -123456
    reader.ensure_consumed()


def test_bounds_and_extra_bytes_are_descriptive() -> None:
    with pytest.raises(PayloadDecodeError, match="only 1 remain"):
        PayloadReader(b"\x01").read_u16()
    reader = PayloadReader(b"\x01\x02")
    reader.read_u8()
    with pytest.raises(PayloadDecodeError, match="trailing"):
        reader.ensure_consumed()


def test_ascii_and_remaining_bytes() -> None:
    reader = PayloadReader(b"TESTrest")
    assert reader.read_ascii(4) == "TEST"
    assert reader.read_remaining() == b"rest"
    assert PayloadWriter().write_ascii("A", length=3).to_bytes() == b"A\0\0"


@pytest.mark.parametrize(
    "writer",
    [
        lambda: PayloadWriter().write_u8(256),
        lambda: PayloadWriter().write_i8(-129),
        lambda: PayloadWriter().write_u16(-1),
        lambda: PayloadWriter().write_i32(1 << 31),
    ],
)
def test_writer_rejects_out_of_range_values(writer) -> None:
    with pytest.raises(PayloadEncodeError, match="outside"):
        writer()

