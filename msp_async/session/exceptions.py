"""Exceptions raised by the asynchronous MSP session layer."""

from msp_async.exceptions import MSPError
from msp_async.protocol.models import MSPFrame


class MSPSessionError(MSPError):
    """Base exception for session-level failures."""


class MSPNotConnectedError(MSPSessionError):
    """Raised when an operation requires an active connection."""


class MSPConnectionError(MSPSessionError):
    """Raised when the byte-stream transport fails or closes unexpectedly."""


class MSPRequestTimeoutError(MSPSessionError, TimeoutError):
    """Raised when no correlated reply arrives before the request deadline."""


class MSPRemoteError(MSPSessionError):
    """Raised when the peer returns a correlated MSP error frame."""

    def __init__(self, frame: MSPFrame) -> None:
        self.frame = frame
        super().__init__(f"remote returned an MSP error for command {frame.command}")


class DuplicatePendingRequestError(MSPSessionError):
    """Raised when a request would have an ambiguous correlation key."""


class RequestQuarantinedError(MSPSessionError):
    """Raised while a key is protected from a possible late reply."""


class TXQueueFullError(MSPSessionError):
    """Raised by non-blocking sends when the bounded TX queue is full."""


class HandlerRegistrationError(MSPSessionError):
    """Raised for an invalid or duplicate request-handler registration."""
