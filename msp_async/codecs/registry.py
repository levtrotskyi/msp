"""Explicit, context-aware payload codec registry."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from msp_async.protocol import MSPVersion

from .base import PayloadCodec
from .exceptions import (
    CodecAmbiguityError,
    CodecNotFoundError,
    CodecRegistrationError,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class CodecKey:
    command: int
    api_major: int | None = None
    api_minor_min: int | None = None
    api_minor_max: int | None = None
    fc_variant: str | None = None
    firmware_family: str | None = None
    protocol_version: MSPVersion | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.command, int) or isinstance(self.command, bool):
            raise ValueError("command must be an integer")
        if (
            self.api_minor_min is not None
            and self.api_minor_max is not None
            and self.api_minor_min > self.api_minor_max
        ):
            raise ValueError("api_minor_min must not exceed api_minor_max")


@dataclass(frozen=True, slots=True)
class CodecContext:
    api_major: int | None = None
    api_minor: int | None = None
    fc_variant: str | None = None
    firmware_family: str | None = None
    protocol_version: MSPVersion | None = None


class CodecRegistry:
    """Per-client registry selecting codecs independently of wire framing."""

    def __init__(self) -> None:
        self._codecs: dict[CodecKey, PayloadCodec[object, object]] = {}

    def __len__(self) -> int:
        return len(self._codecs)

    def register(
        self,
        key: CodecKey | int,
        codec: PayloadCodec[object, object],
        *,
        replace: bool = False,
    ) -> None:
        if isinstance(key, int):
            key = CodecKey(key)
        if key in self._codecs and not replace:
            raise CodecRegistrationError(f"a codec is already registered for {key}")
        self._codecs[key] = codec

    def unregister(self, key: CodecKey | int) -> None:
        if isinstance(key, int):
            key = CodecKey(key)
        self._codecs.pop(key, None)

    def get(
        self, command: int, context: CodecContext | None = None
    ) -> PayloadCodec[object, object]:
        context = context or CodecContext()
        candidates = [
            (self._specificity(key), key, codec)
            for key, codec in self._codecs.items()
            if key.command == command and self._matches(key, context)
        ]
        if not candidates:
            raise CodecNotFoundError(
                f"no payload codec registered for command {command} and context {context}"
            )
        best_score = max(score for score, _, _ in candidates)
        best = [(key, codec) for score, key, codec in candidates if score == best_score]
        if len(best) != 1:
            raise CodecAmbiguityError(
                f"multiple equally specific codecs match command {command}: "
                + ", ".join(str(key) for key, _ in best)
            )
        key, codec = best[0]
        logger.debug("selected payload codec %s for %s", type(codec).__name__, key)
        return codec

    @staticmethod
    def _matches(key: CodecKey, context: CodecContext) -> bool:
        if key.api_major is not None and key.api_major != context.api_major:
            return False
        if key.api_minor_min is not None and (
            context.api_minor is None or context.api_minor < key.api_minor_min
        ):
            return False
        if key.api_minor_max is not None and (
            context.api_minor is None or context.api_minor > key.api_minor_max
        ):
            return False
        if key.fc_variant is not None and key.fc_variant != context.fc_variant:
            return False
        if (
            key.firmware_family is not None
            and key.firmware_family != context.firmware_family
        ):
            return False
        return (
            key.protocol_version is None
            or key.protocol_version is context.protocol_version
        )

    @staticmethod
    def _specificity(key: CodecKey) -> tuple[int, int]:
        qualifiers = sum(
            value is not None
            for value in (
                key.api_major,
                key.api_minor_min,
                key.api_minor_max,
                key.fc_variant,
                key.firmware_family,
                key.protocol_version,
            )
        )
        if key.api_minor_min is not None and key.api_minor_max is not None:
            range_width = key.api_minor_max - key.api_minor_min
        else:
            range_width = 1 << 30
        return qualifiers, -range_width

