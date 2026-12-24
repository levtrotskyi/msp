"""Broad payload decoders ported from the local BFT diagnostics package.

These compatibility codecs return dictionaries because many MSP payloads are
version-extensible. They are standalone: this module does not import ``bft`` or
Betaflight source code. Core commands with stable typed models override these
entries in :func:`msp_async.codecs.common.create_default_registry`.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from msp_async.commands import MSP2Cmd, MSPCmd

from .base import PayloadCodec, PayloadReader
from .exceptions import PayloadDecodeError, PayloadEncodeError
from .registry import CodecRegistry

DecodedPayload = dict[str, Any]
Parser = Callable[[bytes], DecodedPayload]
Fields = tuple[tuple[str, str], ...]

BAUDRATES = (
    0, 9600, 19200, 38400, 57600, 115200, 230400, 250000, 400000,
    460800, 500000, 921600, 1000000, 1500000, 2000000, 2470000,
)
_FIELD_SIZES = {"u8": 1, "i8": 1, "u16": 2, "i16": 2, "u32": 4, "i32": 4}


class DictionaryReplyCodec(PayloadCodec[None, DecodedPayload]):
    """Query codec adapting one BFT-compatible parser to the codec API."""

    def __init__(self, parser: Parser) -> None:
        self._parser = parser

    def encode_request(self, value: None = None) -> bytes:
        if value is not None:
            raise PayloadEncodeError("this response codec accepts only an empty request")
        return b""

    def decode_reply(self, payload: bytes) -> DecodedPayload:
        try:
            return self._parser(payload)
        except PayloadDecodeError:
            raise
        except (IndexError, UnicodeError, ValueError) as exc:
            raise PayloadDecodeError(f"invalid compatibility payload: {exc}") from exc


class _Reader:
    def __init__(self, payload: bytes) -> None:
        self._reader = PayloadReader(payload)
        self.length = len(payload)

    @property
    def offset(self) -> int:
        return self._reader.offset

    @property
    def remaining(self) -> int:
        return self._reader.remaining_length

    def u8(self) -> int: return self._reader.read_u8()
    def i8(self) -> int: return self._reader.read_i8()
    def u16(self) -> int: return self._reader.read_u16()
    def i16(self) -> int: return self._reader.read_i16()
    def u32(self) -> int: return self._reader.read_u32()
    def i32(self) -> int: return self._reader.read_i32()
    def data(self, size: int) -> bytes: return self._reader.read_bytes(size)
    def rest(self) -> bytes: return self._reader.read_remaining()

    def text(self, size: int | None = None) -> str:
        raw = self.data(self.remaining if size is None else size)
        return raw.rstrip(b"\0").decode("ascii", "replace")

    def pstring(self) -> str:
        return self.text(self.u8())


def _read(r: _Reader, kind: str) -> int:
    return getattr(r, kind)()


def _fixed(fields: Fields) -> Parser:
    def parser(payload: bytes) -> DecodedPayload:
        r = _Reader(payload)
        return {name: _read(r, kind) for name, kind in fields}
    return parser


def _with_rest(fields: Fields, rest_name: str = "extra") -> Parser:
    def parser(payload: bytes) -> DecodedPayload:
        r = _Reader(payload)
        result = {name: _read(r, kind) for name, kind in fields}
        if r.remaining:
            result[rest_name] = r.rest()
        return result
    return parser


def _available(fields: Fields, rest_name: str = "extra") -> Parser:
    def parser(payload: bytes) -> DecodedPayload:
        r = _Reader(payload)
        result: DecodedPayload = {}
        for name, kind in fields:
            if r.remaining < _FIELD_SIZES[kind]:
                break
            result[name] = _read(r, kind)
        if r.remaining:
            result[rest_name] = r.rest()
        return result
    return parser


def _chunks(payload: bytes, fields: Fields) -> list[DecodedPayload]:
    size = sum(_FIELD_SIZES[kind] for _, kind in fields)
    if size == 0 or len(payload) % size:
        raise PayloadDecodeError(
            f"payload length {len(payload)} is not a multiple of record size {size}"
        )
    r = _Reader(payload)
    return [
        {name: _read(r, kind) for name, kind in fields}
        for _ in range(len(payload) // size)
    ]


def _chunked(name: str, fields: Fields) -> Parser:
    return lambda payload: {name: _chunks(payload, fields)}


def _integer_list(name: str, kind: str) -> Parser:
    return lambda payload: {name: [row["value"] for row in _chunks(payload, (("value", kind),))]}


def _bytes_list(name: str) -> Parser:
    return lambda payload: {name: list(payload)}


def _text(name: str) -> Parser:
    return lambda payload: {name: payload.rstrip(b"\0").decode("ascii", "replace")}


def _raw(payload: bytes) -> DecodedPayload:
    return {"payload": payload}


def _ack(payload: bytes) -> DecodedPayload:
    return {"payload": payload} if payload else {}


def _baudrate(index: int) -> int:
    try:
        return BAUDRATES[index]
    except IndexError as exc:
        raise PayloadDecodeError(f"unknown baud-rate index {index}") from exc


def _board_info(payload: bytes) -> DecodedPayload:
    r = _Reader(payload)
    result: DecodedPayload = {
        "board_identifier": r.text(4),
        "hardware_revision": r.u16(),
        "board_type": r.u8(),
        "target_capabilities": r.u8(),
        "target_name": r.pstring(),
        "board_name": r.pstring(),
        "manufacturer_id": r.pstring(),
    }
    if r.remaining >= 32:
        result["signature"] = r.data(32)
    for name, kind in (
        ("mcu_type_id", "u8"), ("configuration_state", "u8"),
        ("gyro_sample_rate_hz", "u16"), ("configuration_problems", "u32"),
        ("spi_device_count", "u8"), ("i2c_device_count", "u8"),
    ):
        if r.remaining < _FIELD_SIZES[kind]:
            break
        result[name] = _read(r, kind)
    return result


def _build_info(payload: bytes) -> DecodedPayload:
    r = _Reader(payload)
    result: DecodedPayload = {
        "date": r.text(11), "time": r.text(8), "git_revision": r.text(7)
    }
    if r.remaining:
        result["flags"] = r.rest()
    return result


def _fc_version(payload: bytes) -> DecodedPayload:
    r = _Reader(payload)
    result: DecodedPayload = {"year": r.u8(), "month": r.u8(), "patch": r.u8()}
    if r.remaining:
        result["version_string"] = r.pstring()
    return result


def _meter_config(payload: bytes) -> DecodedPayload:
    r = _Reader(payload)
    count = r.u8() if r.remaining else 0
    meters = []
    for _ in range(count):
        size = r.u8()
        if size < 2 or size > r.remaining:
            raise PayloadDecodeError(f"invalid meter record size {size}")
        identifier, meter_type = r.u8(), r.u8()
        meters.append({"id": identifier, "type": meter_type, "data": r.data(size - 2)})
    return {"count": count, "meters": meters}


def _serial_config(payload: bytes) -> DecodedPayload:
    ports = _chunks(payload, (("identifier", "u8"), ("function_mask", "u16"),
        ("msp", "u8"), ("gps", "u8"), ("telemetry", "u8"), ("blackbox", "u8")))
    return {"ports": [{
        "identifier": p["identifier"], "function_mask": hex(p["function_mask"]),
        "msp_baudrate": _baudrate(p["msp"]), "gps_baudrate": _baudrate(p["gps"]),
        "telemetry_baudrate": _baudrate(p["telemetry"]),
        "blackbox_baudrate": _baudrate(p["blackbox"]),
    } for p in ports]}


def _serial_config_v2(payload: bytes) -> DecodedPayload:
    if not payload:
        return {"count": 0, "ports": []}
    r = _Reader(payload)
    count = r.u8()
    ports = []
    for _ in range(count):
        p = {"identifier": r.u8(), "function_mask": r.u32()}
        p.update({
            "msp_baudrate": _baudrate(r.u8()), "gps_baudrate": _baudrate(r.u8()),
            "telemetry_baudrate": _baudrate(r.u8()),
            "blackbox_baudrate": _baudrate(r.u8()),
        })
        ports.append(p)
    return {"count": count, "ports": ports}


def _status(payload: bytes) -> DecodedPayload:
    r = _Reader(payload)
    result: DecodedPayload = {
        "cycle_time_us": r.u16(), "i2c_error_count": r.u16(), "sensors": r.u16(),
        "flight_mode_flags": r.u32(), "pid_profile": r.u8(), "system_load": r.u16(),
        "gyro_cycle_time_or_profiles": r.u16(),
    }
    if r.remaining:
        extra_len = r.u8() & 0x0F
        result["flight_mode_flags_extra"] = r.data(min(extra_len, r.remaining))
    if r.remaining >= 5:
        result["arming_disable_flags_count"] = r.u8()
        result["arming_disable_flags"] = r.u32()
    for name, kind in (
        ("config_state_flags", "u8"), ("cpu_temp_celsius", "u16"),
        ("control_rate_profile_count", "u8"), ("battery_profile_count", "u8"),
        ("battery_profile", "u8"),
    ):
        if r.remaining >= _FIELD_SIZES[kind]:
            result[name] = _read(r, kind)
    return result


def _status_ex(payload: bytes) -> DecodedPayload:
    result = _status(payload)
    profiles = result.pop("gyro_cycle_time_or_profiles")
    result["pid_profile_count"] = profiles & 0xFF
    result["rate_profile"] = profiles >> 8
    return result


def _dataflash_read(payload: bytes) -> DecodedPayload:
    if len(payload) < 4:
        return {"payload": payload}
    r = _Reader(payload)
    result: DecodedPayload = {"address": r.u32()}
    if r.remaining >= 3:
        result["read_length"] = r.u16()
        result["compression"] = r.u8()
        if result["compression"] and r.remaining >= 2:
            result["uncompressed_length"] = r.u16()
    result["data"] = r.rest()
    return result


def _transponder_config(payload: bytes) -> DecodedPayload:
    r = _Reader(payload)
    count = r.u8() if r.remaining else 0
    requirements = [
        {"provider": r.u8(), "data_length": r.u8()}
        for _ in range(min(count, r.remaining // 2))
    ]
    result: DecodedPayload = {"provider_count": count, "requirements": requirements}
    if r.remaining:
        result["provider"] = r.u8()
        result["data"] = r.rest()
    return result


def _osd_config(payload: bytes) -> DecodedPayload:
    header: Fields = (("flags", "u8"), ("video_system", "u8"), ("units", "u8"),
        ("rssi_alarm", "u8"), ("capacity_alarm_mah", "u16"),
        ("timer_alarm", "u16"), ("altitude_alarm_m", "u16"))
    if not payload:
        return {"supported": False}
    if len(payload) < 10:
        return _available(header)(payload)
    r = _Reader(payload)
    result: DecodedPayload = {name: _read(r, kind) for name, kind in header}
    if not r.remaining:
        return result
    item_count = result["timer_alarm"] & 0xFF
    result["item_count"] = item_count
    result["item_positions"] = [r.u16() for _ in range(min(item_count, r.remaining // 2))]
    if r.remaining:
        count = r.u8()
        result["stat_count"] = count
        result["stats"] = list(r.data(min(count, r.remaining)))
    if r.remaining:
        count = r.u8()
        result["timer_count"] = count
        result["timers"] = [r.u16() for _ in range(min(count, r.remaining // 2))]
    for name, kind in (
        ("enabled_warnings_low", "u16"), ("warning_count", "u8"),
        ("enabled_warnings", "u32"), ("profile_count", "u8"),
        ("profile_index", "u8"), ("overlay_radio_mode", "u8"),
        ("camera_frame_width", "u8"), ("camera_frame_height", "u8"),
        ("link_quality_alarm", "u16"), ("rssi_dbm_alarm", "u16"),
    ):
        if r.remaining >= _FIELD_SIZES[kind]:
            result[name] = _read(r, kind)
    if r.remaining:
        result["extra"] = r.rest()
    return result


def _motor_telemetry(payload: bytes) -> DecodedPayload:
    r = _Reader(payload)
    count = r.u8() if r.remaining else 0
    motors = []
    for _ in range(count):
        motors.append({
            "rpm": r.u32(), "invalid_percent_100": r.u16(),
            "temperature_celsius": r.u8(), "voltage_001v": r.u16(),
            "current_001a": r.u16(), "consumption_mah": r.u16(),
        })
    return {"count": count, "motors": motors}


def _esc_sensor_data(payload: bytes) -> DecodedPayload:
    r = _Reader(payload)
    count = r.u8() if r.remaining else 0
    sensors = []
    for _ in range(count):
        temperature, rpm = r.u8(), r.u16()
        sensors.append({
            "temperature_celsius": temperature,
            "raw_temperature_celsius": temperature,
            "rpm": rpm,
            "valid": not (rpm == 0 and temperature >= 150),
        })
    return {"count": count, "sensors": sensors}


def _vtxtable_band(payload: bytes) -> DecodedPayload:
    if len(payload) < 2:
        return {"payload": payload}
    r = _Reader(payload)
    band, name_length = r.u8(), r.u8()
    result: DecodedPayload = {
        "band": band, "name_length": name_length,
        "name": r.text(min(name_length, r.remaining)),
    }
    if r.remaining: result["letter"] = chr(r.u8())
    if r.remaining: result["is_factory_band"] = r.u8()
    if r.remaining:
        count = r.u8()
        result["channel_count"] = count
        result["frequencies_mhz"] = [r.u16() for _ in range(min(count, r.remaining // 2))]
    if r.remaining: result["extra"] = r.rest()
    return result


def _vtxtable_powerlevel(payload: bytes) -> DecodedPayload:
    if len(payload) < 4:
        return {"payload": payload}
    r = _Reader(payload)
    level, value, label_length = r.u8(), r.u16(), r.u8()
    result: DecodedPayload = {
        "power_level": level, "power_value": value, "label_length": label_length,
        "label": r.text(min(label_length, r.remaining)),
    }
    if r.remaining: result["extra"] = r.rest()
    return result


def _msp2_motor_output_reordering(payload: bytes) -> DecodedPayload:
    r = _Reader(payload)
    count = r.u8() if r.remaining else 0
    return {"count": count, "outputs": list(r.data(min(count, r.remaining)))}


def _msp2_vtx_device_status(payload: bytes) -> DecodedPayload:
    if not payload:
        return {"available": False}
    r = _Reader(payload)
    result: DecodedPayload = {
        "available": True, "type": r.u8(), "ready": bool(r.u8()),
        "band_channel_available": bool(r.u8()), "band": r.u8(), "channel": r.u8(),
        "power_index_available": bool(r.u8()), "power_index": r.u8(),
        "frequency_available": bool(r.u8()), "frequency_mhz": r.u16(),
        "status_available": bool(r.u8()), "status": r.u32(),
    }
    if r.remaining:
        count = r.u8()
        result["power_level_count"] = count
        result["power_levels"] = [
            {"level": r.u16(), "power": r.u16()}
            for _ in range(min(count, r.remaining // 4))
        ]
    if r.remaining:
        size = r.u8()
        result["custom_status_size"] = size
        if size == 5 and r.remaining >= 5:
            result["custom_status"] = {
                "version": r.u8(), "mode": r.u8(), "pit_frequency_mhz": r.u16(),
                "will_boot_into_pit_mode": bool(r.u8()),
            }
        else:
            result["custom_status"] = r.data(min(size, r.remaining))
    if r.remaining: result["extra"] = r.rest()
    return result


def _length_prefixed_text(payload: bytes, type_name: str, text_name: str) -> DecodedPayload:
    if not payload:
        return {type_name: 0, text_name: ""}
    r = _Reader(payload)
    return {type_name: r.u8(), text_name: r.pstring() if r.remaining else ""}


def _msp2_cli_setting_info(payload: bytes) -> DecodedPayload:
    if len(payload) < 2:
        return {"total_size": 0, "payload": payload}
    r = _Reader(payload)
    return {"total_size": r.u16(), "payload": r.rest()}


_RC_TUNING: Fields = (
    ("roll_rc_rate", "u8"), ("roll_rc_expo", "u8"), ("roll_rate", "u8"),
    ("pitch_rate", "u8"), ("yaw_rate", "u8"), ("tpa_rate", "u8"),
    ("throttle_mid", "u8"), ("throttle_expo", "u8"), ("tpa_breakpoint", "u16"),
    ("yaw_rc_expo", "u8"), ("yaw_rc_rate", "u8"), ("pitch_rc_rate", "u8"),
    ("pitch_rc_expo", "u8"), ("throttle_limit_type", "u8"),
    ("throttle_limit_percent", "u8"), ("roll_rate_limit", "u16"),
    ("pitch_rate_limit", "u16"), ("yaw_rate_limit", "u16"),
    ("rates_type", "u8"), ("throttle_hover", "u8"),
)
_GPS_RESCUE: Fields = (
    ("max_angle", "u16"), ("return_altitude_m", "u16"),
    ("descent_distance_m", "u16"), ("ground_speed_cm_s", "u16"),
    ("throttle_min", "u16"), ("throttle_max", "u16"), ("hover_throttle", "u16"),
    ("sanity_checks", "u8"), ("min_sats", "u8"), ("ascend_rate", "u16"),
    ("descend_rate", "u16"), ("allow_arming_without_fix", "u8"),
    ("altitude_mode", "u8"), ("min_start_distance_m", "u16"),
    ("initial_climb_m", "u16"),
)
_FILTER_CONFIG: Fields = (
    ("gyro_lowpass_hz", "u8"), ("dterm_lowpass_hz", "u16"),
    ("yaw_lowpass_hz", "u16"), ("gyro_notch_hz_1", "u16"),
    ("gyro_notch_cutoff_1", "u16"), ("dterm_notch_hz", "u16"),
    ("dterm_notch_cutoff", "u16"), ("gyro_notch_hz_2", "u16"),
    ("gyro_notch_cutoff_2", "u16"), ("dterm_lpf1_type", "u8"),
    ("gyro_hardware_lpf", "u8"), ("gyro_32khz_hardware_lpf", "u8"),
    ("gyro_lpf1_static_hz", "u16"), ("gyro_lpf2_static_hz", "u16"),
    ("gyro_lpf1_type", "u8"), ("gyro_lpf2_type", "u8"),
    ("dterm_lpf2_static_hz", "u16"), ("dterm_lpf2_type", "u8"),
    ("gyro_lpf1_dyn_min_hz", "u16"), ("gyro_lpf1_dyn_max_hz", "u16"),
    ("dterm_lpf1_dyn_min_hz", "u16"), ("dterm_lpf1_dyn_max_hz", "u16"),
    ("dyn_notch_range", "u8"), ("dyn_notch_width_percent", "u8"),
    ("dyn_notch_q", "u16"), ("dyn_notch_min_hz", "u16"),
    ("rpm_filter_harmonics", "u8"), ("rpm_filter_min_hz", "u8"),
    ("dyn_notch_max_hz", "u16"), ("dterm_lpf1_dyn_expo", "u8"),
    ("dyn_notch_count", "u8"), ("rpm_filter_fade_range_hz", "u16"),
    ("rpm_filter_q", "u16"),
)
_PID_ADVANCED: Fields = (
    ("reserved_0", "u16"), ("reserved_1", "u16"), ("yaw_p_limit", "u16"),
    ("reserved_2", "u8"), ("vbat_pid_compensation", "u8"),
    ("feedforward_transition", "u8"), ("dterm_setpoint_weight_low", "u8"),
    ("reserved_3", "u8"), ("reserved_4", "u8"), ("reserved_5", "u8"),
    ("rate_accel_limit", "u16"), ("yaw_rate_accel_limit", "u16"),
    ("angle_limit", "u8"), ("level_sensitivity", "u8"),
    ("iterm_throttle_threshold", "u16"), ("anti_gravity_gain", "u16"),
    ("dterm_setpoint_weight", "u16"), ("iterm_rotation", "u8"),
    ("smart_feedforward", "u8"), ("iterm_relax", "u8"),
    ("iterm_relax_type", "u8"), ("abs_control_gain", "u8"),
    ("throttle_boost", "u8"), ("acro_trainer_angle_limit", "u8"),
    ("roll_feedforward", "u16"), ("pitch_feedforward", "u16"),
    ("yaw_feedforward", "u16"), ("anti_gravity_mode", "u8"),
    ("roll_d_max", "u8"), ("pitch_d_max", "u8"), ("yaw_d_max", "u8"),
    ("d_max_gain", "u8"), ("d_max_advance", "u8"),
    ("use_integrated_yaw", "u8"), ("integrated_yaw_relax", "u8"),
    ("iterm_relax_cutoff", "u8"), ("motor_output_limit", "u8"),
    ("auto_profile_cell_count", "u8"), ("dyn_idle_min_rpm", "u8"),
    ("feedforward_averaging", "u8"), ("feedforward_smooth_factor", "u8"),
    ("feedforward_boost", "u8"), ("feedforward_max_rate_limit", "u8"),
    ("feedforward_jitter_factor", "u8"), ("vbat_sag_compensation", "u8"),
    ("thrust_linearization", "u8"), ("tpa_mode", "u8"), ("tpa_rate", "u8"),
    ("tpa_breakpoint", "u16"),
)
_SIMPLIFIED_TUNING: Fields = (
    ("simplified_pids_mode", "u8"), ("master_multiplier", "u8"),
    ("roll_pitch_ratio", "u8"), ("i_gain", "u8"), ("d_gain", "u8"),
    ("pi_gain", "u8"), ("d_max_gain", "u8"), ("reserved_0", "u8"),
    ("feedforward_gain", "u8"), ("pitch_pi_gain", "u8"),
    ("reserved_1", "u32"), ("reserved_2", "u32"), ("dterm_filter", "u8"),
    ("dterm_filter_multiplier", "u8"), ("dterm_lpf1_static_hz", "u16"),
    ("dterm_lpf2_static_hz", "u16"), ("dterm_lpf1_dyn_min_hz", "u16"),
    ("dterm_lpf1_dyn_max_hz", "u16"), ("dterm_reserved_0", "u16"),
    ("dterm_reserved_1", "u16"), ("dterm_reserved_2", "u32"),
    ("dterm_reserved_3", "u32"), ("gyro_filter", "u8"),
    ("gyro_filter_multiplier", "u8"), ("gyro_lpf1_static_hz", "u16"),
    ("gyro_lpf2_static_hz", "u16"), ("gyro_lpf1_dyn_min_hz", "u16"),
    ("gyro_lpf1_dyn_max_hz", "u16"), ("gyro_reserved_0", "u16"),
    ("gyro_reserved_1", "u16"), ("gyro_reserved_2", "u32"),
    ("gyro_reserved_3", "u32"),
)
_CALCULATED_FILTER: Fields = (
    ("gyro_filter", "u8"), ("gyro_filter_multiplier", "u8"),
    ("gyro_lpf1_static_hz", "u16"), ("gyro_lpf2_static_hz", "u16"),
    ("gyro_lpf1_dyn_min_hz", "u16"), ("gyro_lpf1_dyn_max_hz", "u16"),
    ("reserved_0", "u16"), ("reserved_1", "u16"),
    ("reserved_2", "u32"), ("reserved_3", "u32"),
)
_CALCULATED_DTERM: Fields = tuple(
    (name.replace("gyro", "dterm"), kind) for name, kind in _CALCULATED_FILTER
)


MSP_RESPONSE_PARSERS: dict[MSPCmd, Parser] = {
    MSPCmd.MSP_API_VERSION: _fixed((("protocol_version", "u8"), ("api_major", "u8"), ("api_minor", "u8"))),
    MSPCmd.MSP_FC_VARIANT: lambda p: {"identifier": p.decode("ascii", "replace")},
    MSPCmd.MSP_FC_VERSION: _fc_version,
    MSPCmd.MSP_BOARD_INFO: _board_info,
    MSPCmd.MSP_BUILD_INFO: _build_info,
    MSPCmd.MSP_NAME: _text("name"),
    MSPCmd.MSP_BATTERY_CONFIG: _with_rest((("min_cell_voltage_01v", "u8"), ("max_cell_voltage_01v", "u8"), ("warning_cell_voltage_01v", "u8"), ("capacity_mah", "u16"), ("voltage_meter_source", "u8"), ("current_meter_source", "u8"), ("min_cell_voltage_mv", "u16"), ("max_cell_voltage_mv", "u16"), ("warning_cell_voltage_mv", "u16"))),
    MSPCmd.MSP_MODE_RANGES: _chunked("ranges", (("box_id", "u8"), ("aux_channel", "u8"), ("start_step", "u8"), ("end_step", "u8"))),
    MSPCmd.MSP_FEATURE_CONFIG: _fixed((("features", "u32"),)),
    MSPCmd.MSP_BOARD_ALIGNMENT_CONFIG: _fixed((("roll_degrees", "i16"), ("pitch_degrees", "i16"), ("yaw_degrees", "i16"))),
    MSPCmd.MSP_CURRENT_METER_CONFIG: _meter_config,
    MSPCmd.MSP_MIXER_CONFIG: _bytes_list("values"),
    MSPCmd.MSP_RX_CONFIG: _available((("serialrx_provider", "u8"), ("maxcheck", "u16"), ("midrc", "u16"), ("mincheck", "u16"), ("spektrum_sat_bind", "u8"), ("rx_min_usec", "u16"), ("rx_max_usec", "u16"), ("rc_interpolation", "u8"), ("rc_interpolation_interval", "u8"), ("airmode_activate_threshold", "u16"), ("rx_spi_protocol", "u8"), ("rx_spi_id", "u32"), ("rx_spi_rf_channel_count", "u8"), ("fpv_cam_angle_degrees", "u8"), ("rc_smoothing_channels", "u8"), ("rc_smoothing_type", "u8"), ("rc_smoothing_setpoint_cutoff", "u8"), ("rc_smoothing_throttle_cutoff", "u8"), ("rc_smoothing_auto_factor_throttle", "u8"), ("rc_smoothing_derivative_type", "u8"), ("usb_hid_type", "u8"), ("rc_smoothing_auto_factor_rpy", "u8"), ("rc_smoothing", "u8")), "expresslrs_uid_and_model"),
    MSPCmd.MSP_LED_COLORS: _chunked("colors", (("hue", "u16"), ("saturation", "u8"), ("value", "u8"))),
    MSPCmd.MSP_LED_STRIP_CONFIG: _integer_list("leds", "u32"),
    MSPCmd.MSP_RSSI_CONFIG: _with_rest((("channel", "u8"),)),
    MSPCmd.MSP_ADJUSTMENT_RANGES: _chunked("ranges", (("adjustment_index", "u8"), ("aux_channel", "u8"), ("start_step", "u8"), ("end_step", "u8"), ("function", "u8"), ("aux_switch_channel", "u8"), ("center", "u16"), ("scale", "u16"))),
    MSPCmd.MSP_CF_SERIAL_CONFIG: _serial_config,
    MSPCmd.MSP_VOLTAGE_METER_CONFIG: _meter_config,
    MSPCmd.MSP_SONAR_ALTITUDE: _fixed((("altitude_cm", "i32"),)),
    MSPCmd.MSP_PID_CONTROLLER: _fixed((("pid_controller", "u8"),)),
    MSPCmd.MSP_ARMING_CONFIG: _with_rest((("auto_disarm_delay", "u8"), ("disarm_kill_switch", "u8"), ("small_angle", "u8"), ("gyro_cal_on_first_arm", "u8"))),
    MSPCmd.MSP_RX_MAP: _bytes_list("map"),
    MSPCmd.MSP_REBOOT: _ack,
    MSPCmd.MSP_DATAFLASH_SUMMARY: _with_rest((("flags", "u8"), ("sector_count", "u32"), ("total_size", "u32"), ("used_size", "u32"))),
    MSPCmd.MSP_DATAFLASH_READ: _dataflash_read,
    MSPCmd.MSP_DATAFLASH_ERASE: _ack,
    MSPCmd.MSP_FAILSAFE_CONFIG: _available((("delay", "u8"), ("landing_time", "u8"), ("throttle", "u16"), ("switch_mode", "u8"), ("throttle_low_delay", "u16"), ("procedure", "u8"))),
    MSPCmd.MSP_RXFAIL_CONFIG: _chunked("channels", (("mode", "u8"), ("value", "u16"))),
    MSPCmd.MSP_SDCARD_SUMMARY: _with_rest((("flags", "u8"), ("state", "u8"), ("last_error", "u8"), ("free_space_kb", "u32"), ("total_space_kb", "u32"))),
    MSPCmd.MSP_BLACKBOX_CONFIG: _available((("supported", "u8"), ("device", "u8"), ("rate_num", "u8"), ("rate_denom", "u8"), ("p_ratio", "u16"), ("sample_rate", "u8"), ("fields_disabled_mask", "u32"))),
    MSPCmd.MSP_TRANSPONDER_CONFIG: _transponder_config,
    MSPCmd.MSP_OSD_CONFIG: _osd_config,
    MSPCmd.MSP_OSD_CHAR_READ: _raw,
    MSPCmd.MSP_OSD_CHAR_WRITE: _ack,
    MSPCmd.MSP_VTX_CONFIG: _available((("type", "u8"), ("band", "u8"), ("channel", "u8"), ("power", "u8"), ("pit_mode", "u8"), ("frequency_mhz", "u16"), ("device_ready", "u8"), ("low_power_disarm", "u8"), ("pit_mode_frequency_mhz", "u16"), ("vtxtable_available", "u8"), ("vtxtable_bands", "u8"), ("vtxtable_channels", "u8"), ("vtxtable_power_levels", "u8"))),
    MSPCmd.MSP_ADVANCED_CONFIG: _with_rest((("gyro_sync_denom", "u8"), ("pid_process_denom", "u8"), ("use_unsynced_pwm", "u8"), ("motor_protocol", "u8"), ("motor_pwm_rate", "u16"), ("motor_idle", "u16"), ("gyro_use_32khz", "u8"), ("motor_inversion", "u8"), ("gyro_to_use", "u8"), ("gyro_high_fsr", "u8"), ("gyro_calibration_threshold", "u8"), ("gyro_calibration_duration", "u16"), ("gyro_offset_yaw", "u16"), ("check_overflow", "u8"), ("debug_mode", "u8"), ("debug_mode_count", "u8"))),
    MSPCmd.MSP_FILTER_CONFIG: _available(_FILTER_CONFIG, "rpm_filter_weights"),
    MSPCmd.MSP_PID_ADVANCED: _available(_PID_ADVANCED),
    MSPCmd.MSP_SENSOR_CONFIG: _bytes_list("sensor_hardware"),
    MSPCmd.MSP_CAMERA_CONTROL: _raw,
    MSPCmd.MSP_STATUS: _status,
    MSPCmd.MSP_RAW_IMU: _fixed((("acc_x", "i16"), ("acc_y", "i16"), ("acc_z", "i16"), ("gyro_x", "i16"), ("gyro_y", "i16"), ("gyro_z", "i16"), ("mag_x", "i16"), ("mag_y", "i16"), ("mag_z", "i16"))),
    MSPCmd.MSP_SERVO: _integer_list("servos", "i16"),
    MSPCmd.MSP_MOTOR: _integer_list("motors", "u16"),
    MSPCmd.MSP_RC: _integer_list("channels", "u16"),
    MSPCmd.MSP_RAW_GPS: _with_rest((("fix", "u8"), ("num_sat", "u8"), ("lat", "i32"), ("lon", "i32"), ("altitude_m", "u16"), ("speed_cm_s", "u16"), ("ground_course_deg10", "u16"))),
    MSPCmd.MSP_COMP_GPS: _with_rest((("distance_to_home_m", "u16"), ("direction_to_home_deg", "u16"), ("update", "u8"))),
    MSPCmd.MSP_ATTITUDE: _fixed((("roll_deg10", "i16"), ("pitch_deg10", "i16"), ("yaw_deg", "i16"))),
    MSPCmd.MSP_ALTITUDE: _with_rest((("altitude_cm", "i32"), ("vario_cm_s", "i16"))),
    MSPCmd.MSP_ANALOG: _fixed((("voltage_01v", "u8"), ("mah_drawn", "u16"), ("rssi", "u16"), ("amperage_001a", "i16"), ("voltage_001v", "u16"))),
    MSPCmd.MSP_RC_TUNING: _available(_RC_TUNING),
    MSPCmd.MSP_PID: _chunked("pids", (("p", "u8"), ("i", "u8"), ("d", "u8"))),
    MSPCmd.MSP_BOXNAMES: _text("names"),
    MSPCmd.MSP_PIDNAMES: _text("names"),
    MSPCmd.MSP_WP: _with_rest((("wp_no", "u8"), ("lat", "i32"), ("lon", "i32"), ("altitude_cm", "i32"), ("flags", "u16"))),
    MSPCmd.MSP_BOXIDS: _bytes_list("ids"),
    MSPCmd.MSP_SERVO_CONFIGURATIONS: _chunked("servos", (("min", "u16"), ("max", "u16"), ("middle", "u16"), ("rate", "i8"), ("forward_from_channel", "u8"), ("reversed_sources", "u32"))),
    MSPCmd.MSP_NAV_STATUS: _raw,
    MSPCmd.MSP_NAV_CONFIG: _raw,
    MSPCmd.MSP_MOTOR_3D_CONFIG: _fixed((("deadband_low", "u16"), ("deadband_high", "u16"), ("neutral", "u16"))),
    MSPCmd.MSP_RC_DEADBAND: _fixed((("deadband", "u8"), ("yaw_deadband", "u8"), ("alt_hold_deadband", "u8"), ("deadband_3d_throttle", "u16"))),
    MSPCmd.MSP_SENSOR_ALIGNMENT: _with_rest((("gyro_alignment", "u8"), ("acc_alignment", "u8"), ("mag_alignment", "u8"), ("gyro_detected_flags", "u8"), ("gyro_enabled_bitmask", "u8"), ("mag_roll", "i16"), ("mag_pitch", "i16"), ("mag_yaw", "i16"))),
    MSPCmd.MSP_LED_STRIP_MODECOLOR: _chunked("colors", (("mode", "u8"), ("direction", "u8"), ("color", "u8"))),
    MSPCmd.MSP_VOLTAGE_METERS: _chunked("meters", (("id", "u8"), ("voltage_01v", "u8"))),
    MSPCmd.MSP_CURRENT_METERS: _chunked("meters", (("id", "u8"), ("mah_drawn", "u16"), ("amperage_001a", "u16"))),
    MSPCmd.MSP_BATTERY_STATE: _fixed((("cell_count", "u8"), ("capacity_mah", "u16"), ("voltage_01v", "u8"), ("mah_drawn", "u16"), ("amperage_001a", "i16"), ("state", "u8"), ("voltage_001v", "u16"))),
    MSPCmd.MSP_MOTOR_CONFIG: _with_rest((("min_throttle", "u16"), ("max_throttle", "u16"), ("min_command", "u16"), ("motor_count", "u8"), ("motor_pole_count", "u8"), ("use_dshot_telemetry", "u8"), ("esc_sensor", "u8"))),
    MSPCmd.MSP_GPS_CONFIG: _available((("provider", "u8"), ("sbas_mode", "u8"), ("auto_config", "u8"), ("auto_baud", "u8"), ("set_home_point_once", "u8"), ("ublox_use_galileo", "u8"))),
    MSPCmd.MSP_COMPASS_CONFIG: _available((("mag_declination", "u16"),)),
    MSPCmd.MSP_ESC_SENSOR_DATA: _esc_sensor_data,
    MSPCmd.MSP_GPS_RESCUE: _available(_GPS_RESCUE),
    MSPCmd.MSP_GPS_RESCUE_PIDS: _available((("altitude_p", "u16"), ("altitude_i", "u16"), ("altitude_d", "u16"), ("position_p", "u16"), ("position_i", "u16"), ("position_d", "u16"), ("yaw_p", "u16"))),
    MSPCmd.MSP_VTXTABLE_BAND: _vtxtable_band,
    MSPCmd.MSP_VTXTABLE_POWERLEVEL: _vtxtable_powerlevel,
    MSPCmd.MSP_MOTOR_TELEMETRY: _motor_telemetry,
    MSPCmd.MSP_SIMPLIFIED_TUNING: _with_rest(_SIMPLIFIED_TUNING),
    MSPCmd.MSP_CALCULATE_SIMPLIFIED_PID: _chunked("pidfs", (("p", "u8"), ("i", "u8"), ("d", "u8"), ("d_max", "u8"), ("f", "u16"))),
    MSPCmd.MSP_CALCULATE_SIMPLIFIED_GYRO: _with_rest(_CALCULATED_FILTER),
    MSPCmd.MSP_CALCULATE_SIMPLIFIED_DTERM: _with_rest(_CALCULATED_DTERM),
    MSPCmd.MSP_VALIDATE_SIMPLIFIED_TUNING: _fixed((("pids_match", "u8"), ("gyro_filters_match", "u8"), ("dterm_filters_match", "u8"))),
    MSPCmd.MSP_STATUS_EX: _status_ex,
    MSPCmd.MSP_UID: _fixed((("uid0", "u32"), ("uid1", "u32"), ("uid2", "u32"))),
}


MSP2_RESPONSE_PARSERS: dict[MSP2Cmd, Parser] = {
    MSP2Cmd.MSP2_COMMON_SERIAL_CONFIG: _serial_config_v2,
    MSP2Cmd.MSP2_COMMON_SET_SERIAL_CONFIG: _ack,
    MSP2Cmd.MSP2_SENSOR_RANGEFINDER_LIDARMT: _ack,
    MSP2Cmd.MSP2_SENSOR_OPTICALFLOW_MT: _ack,
    MSP2Cmd.MSP2_SENSOR_GPS: _ack,
    MSP2Cmd.MSP2_BETAFLIGHT_BIND: _ack,
    MSP2Cmd.MSP2_MOTOR_OUTPUT_REORDERING: _msp2_motor_output_reordering,
    MSP2Cmd.MSP2_SET_MOTOR_OUTPUT_REORDERING: _ack,
    MSP2Cmd.MSP2_SEND_DSHOT_COMMAND: _ack,
    MSP2Cmd.MSP2_GET_VTX_DEVICE_STATUS: _msp2_vtx_device_status,
    MSP2Cmd.MSP2_GET_OSD_WARNINGS: lambda p: _length_prefixed_text(p, "display_attr", "message"),
    MSP2Cmd.MSP2_GET_TEXT: lambda p: _length_prefixed_text(p, "type", "text"),
    MSP2Cmd.MSP2_SET_TEXT: _ack,
    MSP2Cmd.MSP2_GET_LED_STRIP_CONFIG_VALUES: _fixed((("brightness", "u8"), ("rainbow_delta", "u16"), ("rainbow_freq", "u16"))),
    MSP2Cmd.MSP2_SET_LED_STRIP_CONFIG_VALUES: _ack,
    MSP2Cmd.MSP2_SENSOR_CONFIG_ACTIVE: _fixed((("gyro", "u8"), ("acc", "u8"), ("baro", "u8"), ("mag", "u8"), ("rangefinder", "u8"), ("opticalflow", "u8"))),
    MSP2Cmd.MSP2_SENSOR_OPTICALFLOW: _bytes_list("values"),
    MSP2Cmd.MSP2_MCU_INFO: lambda p: _length_prefixed_text(p, "type_id", "name"),
    MSP2Cmd.MSP2_GYRO_SENSOR_ACTIVE: lambda p: _counted_bytes(p, "gyros"),
    MSP2Cmd.MSP2_BATTERY_PROFILE: _fixed((("profile_index", "u8"), ("min_cell_voltage_mv", "u16"), ("max_cell_voltage_mv", "u16"), ("warning_cell_voltage_mv", "u16"), ("full_cell_voltage_mv", "u16"), ("capacity_mah", "u16"), ("force_cell_count", "u8"), ("consumption_warning_percent", "u8"))),
    MSP2Cmd.MSP2_SET_BATTERY_PROFILE: _ack,
    MSP2Cmd.MSP2_CLI_SETTING: _text("setting"),
    MSP2Cmd.MSP2_CLI_SETTING_INFO: _msp2_cli_setting_info,
}


def _counted_bytes(payload: bytes, name: str) -> DecodedPayload:
    r = _Reader(payload)
    count = r.u8() if r.remaining else 0
    return {"count": count, name: list(r.data(min(count, r.remaining)))}


def register_bft_compatibility_codecs(
    registry: CodecRegistry, *, replace: bool = False
) -> None:
    """Register the response parsers formerly maintained by BFT."""

    for command, parser in (*MSP_RESPONSE_PARSERS.items(), *MSP2_RESPONSE_PARSERS.items()):
        registry.register(command, DictionaryReplyCodec(parser), replace=replace)


def create_bft_compatibility_registry() -> CodecRegistry:
    registry = CodecRegistry()
    register_bft_compatibility_codecs(registry)
    return registry


def decode_bft_reply(command: int, payload: bytes) -> DecodedPayload:
    """Decode one response with the broad BFT-compatible parser table."""

    try:
        enum_command: MSPCmd | MSP2Cmd = MSPCmd(command) if command <= 0xFF else MSP2Cmd(command)
    except ValueError as exc:
        if command > 0xFF:
            return {"payload": payload}
        raise PayloadDecodeError(f"no compatibility codec for command {command}") from exc
    if isinstance(enum_command, MSPCmd):
        parser = MSP_RESPONSE_PARSERS.get(enum_command)
    else:
        parser = MSP2_RESPONSE_PARSERS.get(enum_command)
    if parser is None:
        if command > 0xFF:
            return {"payload": payload}
        raise PayloadDecodeError(f"no compatibility codec for command {command}")
    return DictionaryReplyCodec(parser).decode_reply(payload)
