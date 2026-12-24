"""Checksum algorithms used by MSP framing."""

from collections.abc import Iterable


def xor_checksum(data: Iterable[int]) -> int:
    """Return the 8-bit XOR checksum used by MSP v1."""

    checksum = 0
    for value in data:
        checksum ^= value
    return checksum


def crc8_dvb_s2(data: Iterable[int], *, initial: int = 0) -> int:
    """Return CRC-8/DVB-S2 (polynomial 0xD5), as used by MSP v2."""

    crc = initial
    for value in data:
        crc ^= value
        for _ in range(8):
            crc = ((crc << 1) ^ 0xD5) & 0xFF if crc & 0x80 else crc << 1
    return crc

