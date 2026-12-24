"""Asynchronous MultiWii Serial Protocol support."""

from .codecs import (
    ApiVersion,
    CodecContext,
    CodecRegistry,
    MSPCodecError,
    MSPPeerInfo,
    PayloadDecodeError,
    TypedMSPClient,
)
from .commands import MSP2Cmd, MSPCmd
from .exceptions import MSPError
from .protocol import (
    MSPDirection,
    MSPEncoder,
    MSPFrame,
    MSPParser,
    MSPVersion,
    crc8_dvb_s2,
    encode_frame,
    xor_checksum,
)
from .session import (
    DuplicatePendingRequestError,
    MSPClient as RawMSPClient,
    MSPConnectionError,
    MSPHandlerResult,
    MSPNotConnectedError,
    MSPRequestTimeoutError,
    MSPRemoteError,
    PollingPolicy,
    PollingRequest,
    RequestQuarantinedError,
    TXPriority,
    TXQueueFullError,
    UnknownRequestPolicy,
)

MSPClient = TypedMSPClient

__all__ = [
    "ApiVersion",
    "CodecContext",
    "CodecRegistry",
    "DuplicatePendingRequestError",
    "MSPClient",
    "MSPCodecError",
    "MSPConnectionError",
    "MSPDirection",
    "MSPEncoder",
    "MSPError",
    "MSPFrame",
    "MSPHandlerResult",
    "MSPNotConnectedError",
    "MSPParser",
    "MSPPeerInfo",
    "MSPRequestTimeoutError",
    "MSPRemoteError",
    "MSPVersion",
    "MSP2Cmd",
    "MSPCmd",
    "PayloadDecodeError",
    "PollingPolicy",
    "PollingRequest",
    "RawMSPClient",
    "RequestQuarantinedError",
    "TXPriority",
    "TXQueueFullError",
    "TypedMSPClient",
    "UnknownRequestPolicy",
    "crc8_dvb_s2",
    "encode_frame",
    "xor_checksum",
]
