from msp_async.protocol import crc8_dvb_s2, xor_checksum


def test_v1_xor_checksum() -> None:
    assert xor_checksum(bytes((3, 42, 1, 2, 3))) == 41


def test_crc8_dvb_s2_standard_check_value() -> None:
    assert crc8_dvb_s2(b"123456789") == 0xBC


def test_crc_can_be_updated_incrementally() -> None:
    first = crc8_dvb_s2(b"1234")
    assert crc8_dvb_s2(b"56789", initial=first) == 0xBC
