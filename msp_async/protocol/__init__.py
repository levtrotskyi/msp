"""Generic MSP wire framing without command-specific knowledge."""

from .backend import MSPProtocolBackend, PurePythonMSPBackend
from .checksum import crc8_dvb_s2, xor_checksum
from .encoder import MSPEncoder, encode_frame
from .exceptions import MSPEncodingError, MSPProtocolError
from .models import MSPDirection, MSPFrame, MSPVersion
from .parser import DEFAULT_MAX_PAYLOAD_SIZE, MSPParser, ParserStatistics

__all__ = [
    "DEFAULT_MAX_PAYLOAD_SIZE",
    "MSPDirection",
    "MSPEncoder",
    "MSPEncodingError",
    "MSPFrame",
    "MSPParser",
    "MSPProtocolError",
    "MSPProtocolBackend",
    "MSPVersion",
    "ParserStatistics",
    "PurePythonMSPBackend",
    "crc8_dvb_s2",
    "encode_frame",
    "xor_checksum",
]
