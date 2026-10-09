"""Small command codec set shared by common MSP implementations."""

from dataclasses import dataclass

from msp_async.commands import MSPCmd

from .base import PayloadCodec, PayloadReader, PayloadWriter
from .exceptions import PayloadDecodeError, PayloadEncodeError
from .registry import CodecRegistry


@dataclass(frozen=True, slots=True)
class ApiVersion:
    protocol_version: int
    api_major: int
    api_minor: int


@dataclass(frozen=True, slots=True)
class FCVariant:
    identifier: str


@dataclass(frozen=True, slots=True)
class FCVersion:
    major: int
    minor: int
    patch: int

    def as_tuple(self) -> tuple[int, int, int]:
        return self.major, self.minor, self.patch


@dataclass(frozen=True, slots=True)
class Status:
    cycle_time_us: int
    i2c_error_count: int
    sensor_flags: int
    flight_mode_flags: int
    profile: int
    system_load: int | None = None
    gyro_cycle_time_or_profiles: int | None = None
    flight_mode_flags_extra: bytes = b""
    arming_disable_flags_count: int | None = None
    arming_disable_flags: int | None = None
    config_state_flags: int | None = None
    cpu_temp_celsius: int | None = None
    control_rate_profile_count: int | None = None
    battery_profile_count: int | None = None
    battery_profile: int | None = None


@dataclass(frozen=True, slots=True)
class RCChannels:
    channels: tuple[int, ...]

    def __post_init__(self) -> None:
        if len(self.channels) != 8:
            raise ValueError("SET_RAW_RC requires exactly eight channel values")


def _encode_empty_request(value: object | None) -> bytes:
    if value is not None:
        raise PayloadEncodeError("this query command does not accept a request value")
    return b""


class ApiVersionCodec(PayloadCodec[None, ApiVersion]):
    def encode_request(self, value: None = None) -> bytes:
        return _encode_empty_request(value)

    def decode_reply(self, payload: bytes) -> ApiVersion:
        reader = PayloadReader(payload)
        result = ApiVersion(reader.read_u8(), reader.read_u8(), reader.read_u8())
        reader.ensure_consumed()
        return result

    def encode_reply(self, value: ApiVersion) -> bytes:
        if not isinstance(value, ApiVersion):
            raise PayloadEncodeError("API_VERSION reply requires an ApiVersion value")
        return (
            PayloadWriter()
            .write_u8(value.protocol_version)
            .write_u8(value.api_major)
            .write_u8(value.api_minor)
            .to_bytes()
        )


class FCVariantCodec(PayloadCodec[None, FCVariant]):
    def encode_request(self, value: None = None) -> bytes:
        return _encode_empty_request(value)

    def decode_reply(self, payload: bytes) -> FCVariant:
        reader = PayloadReader(payload)
        result = FCVariant(reader.read_ascii(4))
        reader.ensure_consumed()
        return result

    def encode_reply(self, value: FCVariant) -> bytes:
        if not isinstance(value, FCVariant):
            raise PayloadEncodeError("FC_VARIANT reply requires an FCVariant value")
        return PayloadWriter().write_ascii(value.identifier, length=4).to_bytes()


class FCVersionCodec(PayloadCodec[None, FCVersion]):
    def encode_request(self, value: None = None) -> bytes:
        return _encode_empty_request(value)

    def decode_reply(self, payload: bytes) -> FCVersion:
        reader = PayloadReader(payload)
        result = FCVersion(reader.read_u8(), reader.read_u8(), reader.read_u8())
        reader.ensure_consumed()
        return result

    def encode_reply(self, value: FCVersion) -> bytes:
        if not isinstance(value, FCVersion):
            raise PayloadEncodeError("FC_VERSION reply requires an FCVersion value")
        return (
            PayloadWriter()
            .write_u8(value.major)
            .write_u8(value.minor)
            .write_u8(value.patch)
            .to_bytes()
        )


class StatusCodec(PayloadCodec[None, Status]):
    """Strict codec for the classic 11-byte MSP_STATUS payload."""

    def encode_request(self, value: None = None) -> bytes:
        return _encode_empty_request(value)

    def decode_reply(self, payload: bytes) -> Status:
        reader = PayloadReader(payload)
        values: dict[str, object] = {
            "cycle_time_us": reader.read_u16(),
            "i2c_error_count": reader.read_u16(),
            "sensor_flags": reader.read_u16(),
            "flight_mode_flags": reader.read_u32(),
            "profile": reader.read_u8(),
        }
        if reader.remaining_length:
            if reader.remaining_length < 4:
                raise PayloadDecodeError(
                    "extended MSP_STATUS requires system-load and profile fields"
                )
            values["system_load"] = reader.read_u16()
            values["gyro_cycle_time_or_profiles"] = reader.read_u16()
        if reader.remaining_length:
            extra_length = reader.read_u8() & 0x0F
            values["flight_mode_flags_extra"] = reader.read_bytes(
                min(extra_length, reader.remaining_length)
            )
        if reader.remaining_length >= 5:
            values["arming_disable_flags_count"] = reader.read_u8()
            values["arming_disable_flags"] = reader.read_u32()
        optional_fields = (
            ("config_state_flags", "read_u8", 1),
            ("cpu_temp_celsius", "read_u16", 2),
            ("control_rate_profile_count", "read_u8", 1),
            ("battery_profile_count", "read_u8", 1),
            ("battery_profile", "read_u8", 1),
        )
        for name, method, size in optional_fields:
            if reader.remaining_length >= size:
                values[name] = getattr(reader, method)()
        reader.ensure_consumed()
        return Status(**values)  # type: ignore[arg-type]

    def encode_reply(self, value: Status) -> bytes:
        if not isinstance(value, Status):
            raise PayloadEncodeError("STATUS reply requires a Status value")
        writer = (
            PayloadWriter()
            .write_u16(value.cycle_time_us)
            .write_u16(value.i2c_error_count)
            .write_u16(value.sensor_flags)
            .write_u32(value.flight_mode_flags)
            .write_u8(value.profile)
        )
        extended = (value.system_load, value.gyro_cycle_time_or_profiles)
        if any(item is not None for item in extended):
            if not all(item is not None for item in extended):
                raise PayloadEncodeError("extended STATUS fields must be specified together")
            writer.write_u16(value.system_load).write_u16(  # type: ignore[arg-type]
                value.gyro_cycle_time_or_profiles  # type: ignore[arg-type]
            )
        trailing = (
            value.arming_disable_flags_count,
            value.arming_disable_flags,
            value.config_state_flags,
            value.cpu_temp_celsius,
            value.control_rate_profile_count,
            value.battery_profile_count,
            value.battery_profile,
        )
        if value.flight_mode_flags_extra or any(item is not None for item in trailing):
            if not all(item is not None for item in extended):
                raise PayloadEncodeError("STATUS trailing fields require extended fields")
            if len(value.flight_mode_flags_extra) > 15:
                raise PayloadEncodeError("STATUS extra flight-mode flags exceed 15 bytes")
            writer.write_u8(len(value.flight_mode_flags_extra)).write_bytes(
                value.flight_mode_flags_extra
            )
        arming = (value.arming_disable_flags_count, value.arming_disable_flags)
        later = trailing[2:]
        if any(item is not None for item in arming) or any(item is not None for item in later):
            if not all(item is not None for item in arming):
                raise PayloadEncodeError("STATUS arming fields must be specified together")
            writer.write_u8(value.arming_disable_flags_count).write_u32(  # type: ignore[arg-type]
                value.arming_disable_flags  # type: ignore[arg-type]
            )
        optional_writers = (
            (value.config_state_flags, writer.write_u8),
            (value.cpu_temp_celsius, writer.write_u16),
            (value.control_rate_profile_count, writer.write_u8),
            (value.battery_profile_count, writer.write_u8),
            (value.battery_profile, writer.write_u8),
        )
        missing = False
        for item, write in optional_writers:
            if item is None:
                missing = True
            elif missing:
                raise PayloadEncodeError("STATUS optional fields must not contain gaps")
            else:
                write(item)
        return writer.to_bytes()


class SetRawRCCodec(PayloadCodec[RCChannels, None]):
    def encode_request(self, value: RCChannels | None = None) -> bytes:
        if not isinstance(value, RCChannels):
            raise PayloadEncodeError("SET_RAW_RC requires an RCChannels value")
        writer = PayloadWriter()
        for channel in value.channels:
            writer.write_u16(channel)
        return writer.to_bytes()

    def decode_request(self, payload: bytes) -> RCChannels:
        if len(payload) != 16:
            raise PayloadDecodeError("SET_RAW_RC request payload must be 16 bytes")
        reader = PayloadReader(payload)
        return RCChannels(tuple(reader.read_u16() for _ in range(8)))

    def decode_reply(self, payload: bytes) -> None:
        PayloadReader(payload).ensure_consumed()
        return None

    def encode_reply(self, value: None) -> bytes:
        if value is not None:
            raise PayloadEncodeError("SET_RAW_RC reply value must be None")
        return b""


def create_default_registry() -> CodecRegistry:
    """Create a new registry; no mutable process-global registry is used."""

    from .bft import register_bft_compatibility_codecs

    registry = CodecRegistry()
    register_bft_compatibility_codecs(registry)
    registry.register(MSPCmd.MSP_API_VERSION, ApiVersionCodec(), replace=True)
    registry.register(MSPCmd.MSP_FC_VARIANT, FCVariantCodec(), replace=True)
    registry.register(MSPCmd.MSP_FC_VERSION, FCVersionCodec(), replace=True)
    registry.register(MSPCmd.MSP_STATUS, StatusCodec(), replace=True)
    registry.register(MSPCmd.MSP_SET_RAW_RC, SetRawRCCodec())
    return registry
