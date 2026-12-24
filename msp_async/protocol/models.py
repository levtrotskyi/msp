"""Typed, command-agnostic MSP frame models."""

from dataclasses import dataclass
from enum import Enum


class MSPVersion(Enum):
    """Logical MSP protocol version."""

    V1 = 1
    V2 = 2


class MSPDirection(str, Enum):
    """Direction/status marker carried in an MSP header."""

    REQUEST = "<"
    REPLY = ">"
    ERROR = "!"


@dataclass(frozen=True, slots=True)
class MSPFrame:
    """A logical MSP frame whose payload has no wire-layer interpretation."""

    version: MSPVersion
    direction: MSPDirection
    command: int
    payload: bytes
    flags: int = 0

