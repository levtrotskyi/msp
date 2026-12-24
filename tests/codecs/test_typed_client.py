import asyncio

import pytest

from msp_async import MSPClient
from msp_async.codecs import (
    ApiVersion,
    CodecRegistry,
    MSPPeerInfo,
    RCChannels,
    SetRawRCCodec,
)
from msp_async.commands import MSPCmd
from msp_async.protocol import MSPDirection, MSPFrame, MSPParser, MSPVersion, encode_frame


class MemoryTransport:
    def __init__(self) -> None:
        self.reads: asyncio.Queue[bytes] = asyncio.Queue()
        self.writes: list[bytes] = []

    async def read(self, max_bytes: int) -> bytes:
        return await self.reads.get()

    def write(self, data: bytes) -> None:
        self.writes.append(bytes(data))

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        return None

    async def wait_closed(self) -> None:
        return None

    def receive(self, data: bytes) -> None:
        self.reads.put_nowait(data)


async def wait_until(predicate, timeout: float = 1.0) -> None:
    async def check() -> None:
        while not predicate():
            await asyncio.sleep(0)

    await asyncio.wait_for(check(), timeout)


def test_decoded_request_uses_registry_but_raw_request_does_not_need_one() -> None:
    async def scenario() -> None:
        transport = MemoryTransport()
        client = MSPClient(transport=transport)
        await client.connect()
        typed = asyncio.create_task(
            client.request_decoded(MSPCmd.MSP_API_VERSION, timeout=1)
        )
        await wait_until(lambda: len(transport.writes) == 1)
        transport.receive(
            encode_frame(
                MSPFrame(MSPVersion.V1, MSPDirection.REPLY, 1, b"\x00\x01\x2e")
            )
        )
        assert await typed == ApiVersion(0, 1, 46)

        client.codec_registry = CodecRegistry()
        raw = asyncio.create_task(client.request_raw(199, timeout=1))
        await wait_until(lambda: len(transport.writes) == 2)
        reply = MSPFrame(MSPVersion.V1, MSPDirection.REPLY, 199, b"opaque")
        transport.receive(encode_frame(reply))
        assert await raw == reply
        await client.close()

    asyncio.run(scenario())


def test_typed_incoming_handler_decodes_and_encodes() -> None:
    async def scenario() -> None:
        transport = MemoryTransport()
        client = MSPClient(transport=transport)
        received: list[RCChannels] = []

        async def handler(value: RCChannels) -> None:
            received.append(value)
            return None

        client.register_typed_request_handler(200, SetRawRCCodec(), handler)
        await client.connect()
        channels = RCChannels((1000,) * 8)
        request_payload = SetRawRCCodec().encode_request(channels)
        transport.receive(
            encode_frame(
                MSPFrame(MSPVersion.V1, MSPDirection.REQUEST, 200, request_payload)
            )
        )
        await wait_until(lambda: len(transport.writes) == 1)
        assert received == [channels]
        assert MSPParser().feed(transport.writes[0]) == [
            MSPFrame(MSPVersion.V1, MSPDirection.REPLY, 200, b"")
        ]
        await client.close()

    asyncio.run(scenario())


def test_codec_failure_sends_error_and_reader_keeps_running() -> None:
    async def scenario() -> None:
        transport = MemoryTransport()
        client = MSPClient(transport=transport)

        async def handler(value: RCChannels) -> None:
            raise AssertionError("must not be called")

        client.register_typed_request_handler(200, SetRawRCCodec(), handler)
        await client.connect()
        malformed = MSPFrame(MSPVersion.V1, MSPDirection.REQUEST, 200, b"short")
        transport.receive(encode_frame(malformed))
        await wait_until(lambda: len(transport.writes) == 1)
        error = MSPParser().feed(transport.writes[0])[0]
        assert error.direction is MSPDirection.ERROR
        assert client.connected

        raw = asyncio.create_task(client.request_raw(7, timeout=1))
        await wait_until(lambda: len(transport.writes) == 2)
        response = MSPFrame(MSPVersion.V1, MSPDirection.REPLY, 7, b"still alive")
        transport.receive(encode_frame(response))
        assert await raw == response
        await client.close()

    asyncio.run(scenario())


def test_negotiate_stores_distinct_api_and_firmware_metadata() -> None:
    async def scenario() -> None:
        transport = MemoryTransport()
        client = MSPClient(transport=transport)
        await client.connect()
        task = asyncio.create_task(client.negotiate(timeout=1))
        replies = [(1, b"\x00\x01\x2e"), (2, b"BTFL"), (3, b"\x04\x05\x01")]
        for index, (command, payload) in enumerate(replies, start=1):
            await wait_until(lambda: len(transport.writes) == index)
            transport.receive(
                encode_frame(
                    MSPFrame(MSPVersion.V1, MSPDirection.REPLY, command, payload)
                )
            )
        expected = MSPPeerInfo(0, 1, 46, "BTFL", (4, 5, 1))
        assert await task == expected
        assert client.peer_info == expected
        assert client.codec_context.api_minor == 46
        assert client.codec_context.fc_variant == "BTFL"
        await client.close()

    asyncio.run(scenario())
