from msp_async import MSP2Cmd, MSPCmd


def test_complete_msp_command_set_and_required_prefixes() -> None:
    assert len(MSPCmd.__members__) == 170
    assert all(name.startswith("MSP_") for name in MSPCmd.__members__)
    assert MSPCmd.MSP_PROTOCOL_VERSION == 0
    assert MSPCmd.MSP_STATUS == 101
    assert MSPCmd.MSP_RAW_RC is MSPCmd.MSP_RC
    assert MSPCmd.MSP_V2_FRAME == 255


def test_complete_msp2_command_set_and_required_prefixes() -> None:
    assert len(MSP2Cmd.__members__) == 23
    assert all(name.startswith("MSP2_") for name in MSP2Cmd.__members__)
    assert MSP2Cmd.MSP2_COMMON_SERIAL_CONFIG == 0x1009
    assert MSP2Cmd.MSP2_SENSOR_GPS == 0x1F03
    assert MSP2Cmd.MSP2_CLI_SETTING_INFO == 0x3011
