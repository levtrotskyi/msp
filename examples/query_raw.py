"""Query a raw command without applying a payload codec."""

import asyncio
import logging

from msp_async import MSPClient, MSPVersion, MSPCmd

logger = logging.getLogger(__name__)


async def main() -> None:
    async with MSPClient(port="/dev/ttyACM0", baudrate=115200) as client:
        client.subscribe_all(lambda frame: logger.info("observed %r", frame))
        frame = await client.request_raw(
            command=MSPCmd.MSP_API_VERSION,
            version=MSPVersion.V1,
            timeout=1.0,
        )
        print(frame)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
