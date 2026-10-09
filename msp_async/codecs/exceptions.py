"""Payload codec exception hierarchy."""

from msp_async.exceptions import MSPError


class MSPCodecError(MSPError):
    """Base class for typed payload conversion and selection failures."""


class PayloadDecodeError(MSPCodecError, ValueError):
    """Raised when bytes cannot be decoded as the requested payload type."""


class PayloadEncodeError(MSPCodecError, ValueError):
    """Raised when a value cannot be represented as an MSP payload."""


class CodecNotFoundError(MSPCodecError, LookupError):
    """Raised when no registered codec matches a command and context."""


class CodecAmbiguityError(MSPCodecError, LookupError):
    """Raised when equally specific codecs match the same context."""


class CodecRegistrationError(MSPCodecError):
    """Raised for duplicate or inconsistent registry entries."""


class UnsupportedCodecOperationError(MSPCodecError, NotImplementedError):
    """Raised when a codec does not implement an operation."""

