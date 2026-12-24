import asyncio


class MemoryTransport:
    def __init__(self) -> None:
        self.reads: asyncio.Queue[bytes] = asyncio.Queue()
        self.writes: list[bytes] = []
        self.closed = False
        self.drain_gate: asyncio.Event | None = None
        self.write_event = asyncio.Event()

    async def read(self, max_bytes: int) -> bytes:
        return await self.reads.get()

    def write(self, data: bytes) -> None:
        self.writes.append(bytes(data))
        self.write_event.set()

    async def drain(self) -> None:
        if self.drain_gate is not None:
            await self.drain_gate.wait()

    def close(self) -> None:
        self.closed = True

    async def wait_closed(self) -> None:
        return None

    def receive(self, data: bytes) -> None:
        self.reads.put_nowait(data)


async def wait_until(predicate, timeout: float = 1.0) -> None:
    async def check() -> None:
        while not predicate():
            await asyncio.sleep(0)

    await asyncio.wait_for(check(), timeout)

