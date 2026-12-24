"""Negotiate peer identity and make typed queries while remaining full duplex."""

import asyncio
import logging

from msp_async import MSPClient, MSPCodecError, MSPCmd

logger = logging.getLogger(__name__)


async def main() -> None:
    async with MSPClient(port="/dev/ttyACM0", baudrate=115200) as client:
        async def incoming(frame):
            logger.info("remote request while polling: %r", frame)
            return None

        client.register_fallback_handler(incoming)
        client.subscribe_all(lambda frame: logger.debug("frame: %r", frame))

        try:
            peer = await client.negotiate(timeout=1.0)
            logger.info("peer: %s", peer)
        except MSPCodecError:
            logger.exception("peer identity payload was malformed")
            return

        while True:
            for command in (MSPCmd.MSP_STATUS, MSPCmd.MSP_FC_VERSION):
                try:
                    value = await client.request_decoded(command, timeout=1.0)
                    logger.info("%s: %s", command.name, value)
                except MSPCodecError:
                    logger.exception("could not decode %s", command.name)
            await asyncio.sleep(1.0)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
