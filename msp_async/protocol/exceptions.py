"""Wire-protocol exception types."""

from msp_async.exceptions import MSPError


class MSPProtocolError(MSPError):
    """Base exception for MSP wire-protocol operations."""


class MSPEncodingError(MSPProtocolError, ValueError):
    """Raised when a logical frame cannot be represented on the wire."""
