import pytest

from msp_async.protocol import (
    MSPDirection,
    MSPFrame,
    MSPProtocolBackend,
    MSPVersion,
    PurePythonMSPBackend,
)


@pytest.mark.parametrize(
    "frame",
    [
        MSPFrame(MSPVersion.V1, MSPDirection.REQUEST, 1, b"v1"),
        MSPFrame(MSPVersion.V2, MSPDirection.REPLY, 0x1001, b"v2", 3),
    ],
)
def test_backend_contract_round_trip_in_arbitrary_chunks(frame: MSPFrame) -> None:
    backend: MSPProtocolBackend = PurePythonMSPBackend()
    encoded = backend.encode(frame)
    assert backend.feed(encoded[:2]) == []
    assert backend.feed(encoded[2:]) == [frame]

