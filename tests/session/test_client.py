import asyncio

import pytest

from msp_async.protocol import MSPDirection, MSPFrame, MSPParser, MSPVersion, encode_frame
from msp_async.session import (
    DuplicatePendingRequestError,
    MSPClient,
    MSPRequestTimeoutError,
    MSPRemoteError,
    PollingPolicy,
    PollingRequest,
    RequestQuarantinedError,
    TXPriority,
    TXQueueFullError,
)

from .helpers import MemoryTransport, wait_until


def test_connect_option_resets_transport_input_buffer() -> None:
    async def scenario() -> None:
        class ResettableMemoryTransport(MemoryTransport):
            reset = False

            def reset_input_buffer(self) -> None:
                self.reset = True

        transport = ResettableMemoryTransport()
        client = MSPClient(
            transport=transport,
            reset_input_buffer_on_connect=True,
        )
        await client.connect()
        assert transport.reset
        await client.close()

    asyncio.run(scenario())


def test_raw_request_correlates_around_unsolicited_traffic() -> None:
    async def scenario() -> None:
        transport = MemoryTransport()
        client = MSPClient(transport=transport)
        observed: list[MSPFrame] = []

        async def observe(frame: MSPFrame) -> None:
            observed.append(frame)

        client.subscribe_all(observe)
        await client.connect()
        task = asyncio.create_task(client.request_raw(42, b"ask", timeout=1))
        await wait_until(lambda: len(transport.writes) == 1)
        assert MSPParser().feed(transport.writes[0]) == [
            MSPFrame(MSPVersion.V1, MSPDirection.REQUEST, 42, b"ask")
        ]
        unsolicited = MSPFrame(MSPVersion.V1, MSPDirection.REPLY, 99, b"news")
        reply = MSPFrame(MSPVersion.V1, MSPDirection.REPLY, 42, b"answer")
        transport.receive(encode_frame(unsolicited) + encode_frame(reply))
        assert await task == reply
        await wait_until(lambda: len(observed) == 2)
        assert observed == [unsolicited, reply]
        await client.close()
        assert transport.closed

    asyncio.run(scenario())


def test_duplicate_pending_request_is_rejected() -> None:
    async def scenario() -> None:
        transport = MemoryTransport()
        client = MSPClient(transport=transport)
        await client.connect()
        first = asyncio.create_task(client.request_raw(1, timeout=5))
        await wait_until(lambda: len(transport.writes) == 1)
        with pytest.raises(DuplicatePendingRequestError):
            await client.request_raw(1, timeout=1)
        first.cancel()
        await asyncio.gather(first, return_exceptions=True)
        await client.close()

    asyncio.run(scenario())


def test_error_reply_completes_request_with_remote_exception() -> None:
    async def scenario() -> None:
        transport = MemoryTransport()
        client = MSPClient(transport=transport)
        await client.connect()
        task = asyncio.create_task(client.request_raw(8, timeout=1))
        await wait_until(lambda: len(transport.writes) == 1)
        error_frame = MSPFrame(MSPVersion.V1, MSPDirection.ERROR, 8, b"denied")
        transport.receive(encode_frame(error_frame))
        with pytest.raises(MSPRemoteError) as caught:
            await task
        assert caught.value.frame == error_frame
        await client.close()

    asyncio.run(scenario())


def test_timeout_quarantines_key_and_late_reply_is_observable() -> None:
    async def scenario() -> None:
        transport = MemoryTransport()
        client = MSPClient(transport=transport, late_reply_quarantine=10)
        observed: list[MSPFrame] = []

        async def observe(frame: MSPFrame) -> None:
            observed.append(frame)

        client.subscribe_all(observe)
        await client.connect()
        with pytest.raises(MSPRequestTimeoutError):
            await client.request_raw(101, timeout=0.01)
        late = MSPFrame(MSPVersion.V1, MSPDirection.REPLY, 101, b"late")
        transport.receive(encode_frame(late))
        await wait_until(lambda: observed == [late])
        with pytest.raises(RequestQuarantinedError):
            await client.request_raw(101, timeout=1)
        await client.close()

    asyncio.run(scenario())


def test_incoming_handler_does_not_block_outgoing_reply_correlation() -> None:
    async def scenario() -> None:
        transport = MemoryTransport()
        client = MSPClient(transport=transport)
        release = asyncio.Event()

        async def handler(frame: MSPFrame) -> bytes:
            await release.wait()
            return b"handled"

        client.register_request_handler(77, handler)
        await client.connect()
        outgoing = asyncio.create_task(client.request_raw(5, timeout=1))
        await wait_until(lambda: len(transport.writes) == 1)
        incoming = MSPFrame(MSPVersion.V1, MSPDirection.REQUEST, 77, b"hello")
        response = MSPFrame(MSPVersion.V1, MSPDirection.REPLY, 5, b"world")
        transport.receive(encode_frame(incoming) + encode_frame(response))
        assert await outgoing == response
        assert len(transport.writes) == 1
        release.set()
        await wait_until(lambda: len(transport.writes) == 2)
        assert MSPParser().feed(transport.writes[1])[0].payload == b"handled"
        await client.close()

    asyncio.run(scenario())


def test_priority_writer_keeps_frames_complete_and_prioritizes_replies() -> None:
    async def scenario() -> None:
        transport = MemoryTransport()
        transport.drain_gate = asyncio.Event()
        client = MSPClient(transport=transport)
        await client.connect()
        first = MSPFrame(MSPVersion.V1, MSPDirection.REQUEST, 1, b"first")
        poll = MSPFrame(MSPVersion.V1, MSPDirection.REQUEST, 2, b"poll")
        reply = MSPFrame(MSPVersion.V1, MSPDirection.REPLY, 3, b"reply")
        await client.send_frame(first)
        await wait_until(lambda: len(transport.writes) == 1)
        await client.send_frame(poll, priority=TXPriority.POLLING)
        await client.send_frame(reply, priority=TXPriority.REPLY)
        transport.drain_gate.set()
        await wait_until(lambda: len(transport.writes) == 3)
        parsed = [MSPParser().feed(chunk)[0] for chunk in transport.writes]
        assert parsed == [first, reply, poll]
        await client.close()

    asyncio.run(scenario())


def test_nonblocking_send_reports_bounded_queue_overflow() -> None:
    async def scenario() -> None:
        transport = MemoryTransport()
        transport.drain_gate = asyncio.Event()
        client = MSPClient(transport=transport, tx_queue_maxsize=1)
        await client.connect()
        frame = MSPFrame(MSPVersion.V1, MSPDirection.REQUEST, 1, b"")
        await client.send_frame(frame)
        await wait_until(lambda: len(transport.writes) == 1)
        await client.send_frame(frame)
        with pytest.raises(TXQueueFullError):
            await client.send_frame(frame, block=False)
        transport.drain_gate.set()
        await client.close()

    asyncio.run(scenario())


def test_periodic_cycle_uses_normal_correlation_in_declared_order() -> None:
    async def scenario() -> None:
        transport = MemoryTransport()
        client = MSPClient(transport=transport)
        await client.connect()
        polling = client.start_polling(
            [PollingRequest(10), PollingRequest(20, b"request")],
            policy=PollingPolicy(interval=100, timeout=1, spacing=0),
        )
        await wait_until(lambda: len(transport.writes) == 1)
        first = MSPParser().feed(transport.writes[0])[0]
        assert (first.command, first.payload) == (10, b"")
        transport.receive(
            encode_frame(MSPFrame(MSPVersion.V1, MSPDirection.REPLY, 10, b"a"))
        )
        await wait_until(lambda: len(transport.writes) == 2)
        second = MSPParser().feed(transport.writes[1])[0]
        assert (second.command, second.payload) == (20, b"request")
        transport.receive(
            encode_frame(MSPFrame(MSPVersion.V1, MSPDirection.REPLY, 20, b"b"))
        )
        polling.cancel()
        await asyncio.gather(polling, return_exceptions=True)
        await client.close()

    asyncio.run(scenario())
