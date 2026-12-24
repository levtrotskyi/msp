"""Handle raw and typed requests while independently polling the peer."""

import asyncio

import logging

from msp_async import (
    MSPClient,
    MSPCmd,
    PollingPolicy,
    PollingRequest,
)
from msp_async.codecs import RCChannels, SetRawRCCodec

logger = logging.getLogger(__name__)


async def main() -> None:
    async with MSPClient(port="/dev/ttyACM0", baudrate=115200) as client:
        async def raw_handler(frame):
            return b"ack:" + frame.payload

        async def set_rc(channels: RCChannels) -> None:
            logger.info("peer supplied RC channels: %s", channels.channels)

        async def observe(frame) -> None:
            logger.info("observed frame: %r", frame)

        client.register_request_handler(42, raw_handler)
        client.register_typed_request_handler(
            MSPCmd.MSP_SET_RAW_RC, SetRawRCCodec(), set_rc
        )
        client.subscribe_all(observe)
        polling = client.start_polling(
            [PollingRequest(1), PollingRequest(101)],
            policy=PollingPolicy(interval=1.0, spacing=0.05),
        )
        try:
            await asyncio.Future()
        finally:
            polling.cancel()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
