import pytest

from msp_async.codecs import (
    ApiVersionCodec,
    CodecContext,
    CodecKey,
    CodecNotFoundError,
    CodecRegistry,
    FCVersionCodec,
)


def test_missing_codec_raises() -> None:
    with pytest.raises(CodecNotFoundError, match="command 999"):
        CodecRegistry().get(999)


def test_api_version_specific_codec_beats_generic_codec() -> None:
    registry = CodecRegistry()
    generic = ApiVersionCodec()
    specific = FCVersionCodec()
    registry.register(CodecKey(10), generic)
    registry.register(
        CodecKey(10, api_major=1, api_minor_min=40, api_minor_max=50), specific
    )
    assert registry.get(10, CodecContext(api_major=1, api_minor=45)) is specific
    assert registry.get(10, CodecContext(api_major=1, api_minor=20)) is generic
    assert registry.get(10) is generic


def test_registry_is_explicit_per_instance() -> None:
    first = CodecRegistry()
    second = CodecRegistry()
    first.register(1, ApiVersionCodec())
    assert len(first) == 1
    assert len(second) == 0

