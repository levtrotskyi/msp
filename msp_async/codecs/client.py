"""Typed codec adapters layered over the raw asynchronous MSP session."""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any, TypeVar, cast

from msp_async.commands import MSPCmd
from msp_async.protocol import MSPFrame, MSPVersion
from msp_async.session.client import MSPClient as RawMSPClient
from msp_async.session.dispatcher import MSPHandlerResult
from msp_async.session.exceptions import MSPRemoteError, MSPRequestTimeoutError

from .base import PayloadCodec
from .common import (
    ApiVersion,
    FCVariant,
    FCVersion,
    create_default_registry,
)
from .exceptions import CodecNotFoundError, MSPCodecError
from .registry import CodecContext, CodecRegistry

logger = logging.getLogger(__name__)

RequestT = TypeVar("RequestT")
ReplyT = TypeVar("ReplyT")
TypedCallback = Callable[[object], object]


@dataclass(frozen=True, slots=True)
class MSPPeerInfo:
    """Negotiated API and firmware identity, distinct from wire framing."""

    protocol_version: int
    api_major: int
    api_minor: int
    fc_variant: str | None
    fc_version: tuple[int, int, int] | None


class TypedMSPClient(RawMSPClient):
    """Raw MSP client augmented by explicit payload-codec adapters."""

    def __init__(
        self,
        *args: object,
        codec_registry: CodecRegistry | None = None,
        codec_context: CodecContext | None = None,
        **kwargs: object,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.codec_registry = (
            codec_registry if codec_registry is not None else create_default_registry()
        )
        self.codec_context = codec_context or CodecContext()
        self.peer_info: MSPPeerInfo | None = None

    async def request_typed(
        self,
        command: int,
        codec: PayloadCodec[RequestT, ReplyT],
        request_value: RequestT | None = None,
        version: MSPVersion = MSPVersion.V1,
        timeout: float = 1.0,
        *,
        flags: int = 0,
    ) -> ReplyT:
        """Encode and decode with an explicitly supplied codec."""

        payload = codec.encode_request(request_value)
        frame = await self.request_raw(command, payload, version, timeout, flags=flags)
        try:
            return codec.decode_reply(frame.payload)
        except MSPCodecError:
            logger.exception("failed to decode reply payload for command %d", command)
            raise

    async def request_decoded(
        self,
        command: int,
        request_value: object | None = None,
        version: MSPVersion = MSPVersion.V1,
        timeout: float = 1.0,
        *,
        flags: int = 0,
    ) -> object:
        """Select a codec from this client's registry and perform a typed request."""

        context = replace(self.codec_context, protocol_version=version)
        codec = self.codec_registry.get(command, context)
        return await self.request_typed(
            command,
            codec,
            request_value,
            version,
            timeout,
            flags=flags,
        )

    def register_typed_request_handler(
        self,
        command: int,
        codec: PayloadCodec[RequestT, ReplyT],
        callback: Callable[[RequestT], ReplyT | MSPHandlerResult | Any],
        *,
        version: MSPVersion | None = None,
        replace: bool = False,
    ) -> None:
        """Adapt decoded callback values to the generic raw handler contract."""

        async def raw_handler(frame: MSPFrame) -> bytes | MSPHandlerResult:
            try:
                request = codec.decode_request(frame.payload)
            except MSPCodecError:
                logger.exception(
                    "failed to decode incoming request payload for command %d", command
                )
                raise
            result = await _invoke_typed_callback(callback, request)
            if isinstance(result, MSPHandlerResult):
                return result
            try:
                return codec.encode_reply(cast(ReplyT, result))
            except MSPCodecError:
                logger.exception(
                    "failed to encode outgoing reply payload for command %d", command
                )
                raise

        self.register_request_handler(
            command, raw_handler, version=version, replace=replace
        )

    async def negotiate(
        self,
        *,
        version: MSPVersion = MSPVersion.V1,
        timeout: float = 1.0,
    ) -> MSPPeerInfo:
        """Query API version and optional firmware identity information."""

        initial_context = replace(self.codec_context, protocol_version=version)
        api = await self.request_typed(
            MSPCmd.MSP_API_VERSION,
            self.codec_registry.get(MSPCmd.MSP_API_VERSION, initial_context),
            version=version,
            timeout=timeout,
        )
        if not isinstance(api, ApiVersion):
            raise TypeError("API_VERSION codec returned an unexpected value")

        selection_context = replace(
            self.codec_context,
            api_major=api.api_major,
            api_minor=api.api_minor,
            protocol_version=version,
        )
        variant: FCVariant | None = await self._optional_query(
            MSPCmd.MSP_FC_VARIANT, selection_context, version, timeout, FCVariant
        )
        if variant is not None:
            selection_context = replace(
                selection_context,
                fc_variant=variant.identifier,
                firmware_family=variant.identifier,
            )
        fc_version: FCVersion | None = await self._optional_query(
            MSPCmd.MSP_FC_VERSION,
            selection_context,
            version,
            timeout,
            FCVersion,
        )
        info = MSPPeerInfo(
            protocol_version=api.protocol_version,
            api_major=api.api_major,
            api_minor=api.api_minor,
            fc_variant=variant.identifier if variant else None,
            fc_version=fc_version.as_tuple() if fc_version else None,
        )
        self.codec_context = selection_context
        self.peer_info = info
        return info

    async def _optional_query(
        self,
        command: int,
        context: CodecContext,
        version: MSPVersion,
        timeout: float,
        expected_type: type[ReplyT],
    ) -> ReplyT | None:
        try:
            codec = self.codec_registry.get(command, context)
            result = await self.request_typed(
                command, codec, version=version, timeout=timeout
            )
        except (CodecNotFoundError, MSPRemoteError, MSPRequestTimeoutError):
            logger.info("optional negotiation command %d is unsupported", command)
            return None
        if not isinstance(result, expected_type):
            raise TypeError(f"command {command} codec returned an unexpected value")
        return result


async def _invoke_typed_callback(callback: TypedCallback, value: object) -> object:
    if inspect.iscoroutinefunction(callback):
        return await callback(value)
    result = await asyncio.to_thread(callback, value)
    if inspect.isawaitable(result):
        return await result
    return result
