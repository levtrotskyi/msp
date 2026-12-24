"""Asynchronous request/reply and full-duplex MSP session APIs."""

from .client import MSPClient, PollingPolicy, PollingRequest, TXPriority
from .dispatcher import FrameDispatcher, MSPHandlerResult, UnknownRequestPolicy
from .exceptions import (
    DuplicatePendingRequestError,
    HandlerRegistrationError,
    MSPConnectionError,
    MSPNotConnectedError,
    MSPRequestTimeoutError,
    MSPRemoteError,
    MSPSessionError,
    RequestQuarantinedError,
    TXQueueFullError,
)
from .pending import PendingRequests, RequestKey
from .transport import MSPTransport, SerialStreamTransport, open_serial_transport

__all__ = [
    "DuplicatePendingRequestError",
    "FrameDispatcher",
    "HandlerRegistrationError",
    "MSPClient",
    "MSPConnectionError",
    "MSPHandlerResult",
    "MSPNotConnectedError",
    "MSPRequestTimeoutError",
    "MSPRemoteError",
    "MSPSessionError",
    "MSPTransport",
    "PendingRequests",
    "PollingPolicy",
    "PollingRequest",
    "RequestKey",
    "RequestQuarantinedError",
    "SerialStreamTransport",
    "TXPriority",
    "TXQueueFullError",
    "UnknownRequestPolicy",
    "open_serial_transport",
]
