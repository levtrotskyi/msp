# msp-async

An asynchronous Python implementation of the MultiWii Serial Protocol. The
project is intentionally independent of Betaflight source code.

The library has three explicit layers:

1. `msp_async.protocol` frames opaque bytes and knows no command meanings.
2. `msp_async.session` manages full-duplex transport, correlation, and raw frames.
3. `msp_async.codecs` translates selected command payloads to typed values.

Unknown and future commands remain accessible through the raw session APIs.
Nothing in the package imports, vendors, or compiles Betaflight source code.

```python
from msp_async.protocol import (
    MSPDirection,
    MSPFrame,
    MSPParser,
    MSPVersion,
    encode_frame,
)

frame = MSPFrame(MSPVersion.V2, MSPDirection.REQUEST, 0x1001, b"\x01")
wire_bytes = encode_frame(frame)
assert MSPParser().feed(wire_bytes) == [frame]
```

## Parser recovery

The parser consumes input once, byte by byte, and retains only the state and
payload of the current candidate frame. Before a complete header is accepted,
an invalid byte returns the parser to scanning for `$`; if that byte is itself
`$`, it is retained as the beginning of a new candidate. Declared lengths are
validated before a payload buffer is populated. A bad checksum discards the
candidate and resumes scanning, also treating a rejected `$` checksum byte as a
possible new header. Once a valid length is accepted, `$` bytes in the payload
are opaque data and do not trigger recovery.

Native v2 and v1 frames are supported. The frame model deliberately describes
the logical protocol version independently of its transport envelope, allowing
v2-over-v1 support to be added later without changing session-facing frame
objects or the future asynchronous client API.

## Asynchronous client

```python
from msp_async import MSPClient, MSPVersion

async with MSPClient(port="/dev/ttyACM0", baudrate=115200) as client:
    response = await client.request_raw(
        command=1,
        payload=b"",
        version=MSPVersion.V1,
        timeout=1.0,
    )
    print(response.payload)
```

The RX parser and TX writer are independent tasks. All writes pass through one
bounded priority queue: incoming-request replies are scheduled before ordinary
requests, and ordinary requests before polling traffic. Producers wait for
queue capacity by default, providing backpressure; `send_frame(...,
block=False)` instead raises `TXQueueFullError` when full.

Handlers registered with `register_request_handler()` receive raw frames and
may be synchronous or asynchronous. Returning `bytes` sends a successful reply;
`MSPHandlerResult` controls error direction and other reply fields; returning
`None` suppresses the reply. `subscribe()` and `subscribe_all()` observe generic
frames without codecs, including unmatched and unsolicited traffic.

UART is full duplex: either peer may initiate a request while the other has a
request outstanding. Consequently, the next frame received cannot safely be
assumed to be the response to the last write. Reader, writer, incoming-handler,
subscriber, and polling tasks operate independently.

## Correlation and late replies

MSP has no transaction identifier. Replies are correlated by wire version and
command, and duplicate pending requests for the same key are rejected. Optional
global single-outstanding mode is available for simpler devices.

After a transmitted request times out or is cancelled, its key is quarantined
for `late_reply_quarantine` seconds (one second by default). Late replies remain
visible to subscribers, while new requests with that key raise
`RequestQuarantinedError` until the interval expires. This reduces accidental
mis-correlation but cannot prove that a late reply will not arrive after the
quarantine; applications should choose a period appropriate to their device
and link latency.

Periodic cycles use `start_polling()` with `PollingRequest` and `PollingPolicy`.
They use normal reply correlation and can configure interval, timeout, spacing,
skip-on-pending behavior, and whether timeouts terminate the cycle.

## Typed payloads and negotiation

MSP wire version and MSP API version are different concepts. `MSPVersion.V1`
and `MSPVersion.V2` select framing. `MSP_API_VERSION` returns API compatibility
metadata used for payload selection; neither implies the other. Firmware
identity such as `BTFL` is a third, separate selection input.

```python
from msp_async import MSPClient, MSPCmd

async with MSPClient(port="/dev/ttyACM0") as client:
    peer = await client.negotiate()
    status = await client.request_decoded(MSPCmd.MSP_STATUS)
```

`request_raw()` always returns a generic `MSPFrame` and never consults a codec.
`request_typed()` uses an explicit codec, while `request_decoded()` selects one
from the client's `CodecRegistry`. Registries are per-client, not hidden global
state. `CodecKey` can constrain selection by API major/minor range, FC variant,
firmware family, and optionally wire version; a wire-version constraint alone
does not describe a payload format.

The initial strict codec set covers API version, FC variant, FC version, classic
and extended status, and eight-channel `SET_RAW_RC`. Strict codecs reject
truncated and unexpected trailing data. Firmware/API-specific extensions can
register a more specific codec without changing framing or raw access.

The local BFT diagnostics parser set has also been ported into standalone,
bounds-checked compatibility codecs. It covers 83 MSP and 23 MSP2 response
payloads and returns dictionaries for commands whose layouts are extensively
version-dependent. These codecs are included in the default registry, with the
stable typed codecs taking precedence. `create_bft_compatibility_registry()`
creates a dictionary-only registry, while `decode_bft_reply()` decodes one
payload directly. This is a static implementation extraction: `msp_async` does
not import or depend on the `bft` package at runtime.

## One-shot query utility

`msp_async.query` provides the one-command diagnostic workflow formerly
implemented in BFT, using the asynchronous client and the standalone
compatibility codecs. Commands may be enum names, decimal numbers, or `0x`-prefixed numbers;
the serial port is auto-detected when omitted.

```console
msp-query --list
msp-query MSP_API_VERSION /dev/ttyACM0
python -m msp_async.query MSP2_GET_TEXT -p "01" --hex
```

Use `--list` to see known MSP and MSP v2 command names, hexadecimal IDs, and
brief descriptions without connecting to a device. Use `--baud` and `--timeout`
to override the 115200 baud and two-second
defaults. The utility clears the serial input buffer before sending its request.

## Traffic proxy

The proxy monitors a serial MSP connection, prints each received frame, and
sends its complete wire representation to a UDP destination. Automatic replies
can be loaded from YAML:

```yaml
MSP_API_VERSION:
  MSP_API_VERSION:
    protocol_version: 0
    api_major: 1
    api_minor: 47
MSP_BOARD_INFO:
  MSP_BOARD_INFO: "42 54 46 4c"
```

The outer key is the received request command. Its single nested key is the
transmitted response command. A mapping is encoded by the registered reply
codec; a string is always interpreted as raw hexadecimal bytes, which works for
commands without a reply encoder. A YAML sequence of single-entry mappings is
also accepted.

```console
msp-proxy /dev/ttyACM0 --udp 127.0.0.1:9000 --responses responses.yaml
python -m msp_async.proxy --udp 127.0.0.1:9000
```

The UDP destination defaults to `127.0.0.1:12345`. Add `--debug` to include
flags, payload lengths, complete wire bytes, decoded values where codecs are
available, and explicit `UNRECOGNIZED` lines for unknown command frames.

`negotiate()` requires `MSP_API_VERSION` and treats FC variant/version as
optional. It stores `MSPPeerInfo` and codec-selection context on the client.
Negotiation is never required for raw usage or generic peripherals.

Typed incoming handlers are adapters over raw handlers: they decode the request,
invoke the application callback, encode its result, and send a generic reply.
Codec failures produce an MSP error reply and do not terminate the reader.

## Backend boundary and diagnostics

`MSPProtocolBackend` defines only `feed()` and `encode()`; implementations may
also expose `reset()` to discard an incomplete candidate between connections.
`PurePythonMSPBackend` is the default. A future independently built native or
Betaflight-derived validation backend can implement that contract and be passed
as `protocol_backend=` without changing raw or typed client APIs. The present
standalone implementation deliberately avoids a Betaflight dependency to keep
licensing, builds, portability, and testing independent.

Library diagnostics use Python `logging`. Debug logs cover bounded raw RX/TX
data and parsed frames; lifecycle, timeouts, unmatched/late replies, codec
selection/failures, handler errors, backpressure, and disconnects are also
reported. Binary diagnostics are truncated to `diagnostic_bytes_limit` (64 by
default) so large payloads are not logged accidentally.
