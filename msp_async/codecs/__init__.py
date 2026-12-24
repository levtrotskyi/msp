"""Typed MSP payload codecs, registry, and client adapters."""

from .base import PayloadCodec, PayloadReader, PayloadWriter
from .bft import (
    DictionaryReplyCodec,
    MSP2_RESPONSE_PARSERS,
    MSP_RESPONSE_PARSERS,
    create_bft_compatibility_registry,
    decode_bft_reply,
    register_bft_compatibility_codecs,
)
from .client import MSPPeerInfo, TypedMSPClient
from .common import (
    ApiVersion,
    ApiVersionCodec,
    FCVariant,
    FCVariantCodec,
    FCVersion,
    FCVersionCodec,
    RCChannels,
    SetRawRCCodec,
    Status,
    StatusCodec,
    create_default_registry,
)
from .exceptions import (
    CodecAmbiguityError,
    CodecNotFoundError,
    CodecRegistrationError,
    MSPCodecError,
    PayloadDecodeError,
    PayloadEncodeError,
    UnsupportedCodecOperationError,
)
from .registry import CodecContext, CodecKey, CodecRegistry

__all__ = [
    "ApiVersion",
    "ApiVersionCodec",
    "CodecAmbiguityError",
    "CodecContext",
    "CodecKey",
    "CodecNotFoundError",
    "CodecRegistrationError",
    "CodecRegistry",
    "DictionaryReplyCodec",
    "FCVariant",
    "FCVariantCodec",
    "FCVersion",
    "FCVersionCodec",
    "MSPCodecError",
    "MSP2_RESPONSE_PARSERS",
    "MSP_RESPONSE_PARSERS",
    "MSPPeerInfo",
    "PayloadCodec",
    "PayloadDecodeError",
    "PayloadEncodeError",
    "PayloadReader",
    "PayloadWriter",
    "RCChannels",
    "SetRawRCCodec",
    "Status",
    "StatusCodec",
    "TypedMSPClient",
    "UnsupportedCodecOperationError",
    "create_default_registry",
    "create_bft_compatibility_registry",
    "decode_bft_reply",
    "register_bft_compatibility_codecs",
]
