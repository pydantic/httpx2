from __future__ import annotations

import asyncio
import gzip
import json
import threading
from typing import TYPE_CHECKING, Any

import pytest
import wsproto

import httpcore2
import httpx2
from httpcore2 import NetworkStream
from httpx2._decoders import GZipDecoder, LineDecoder
from httpx2.websockets import WebSocketSession

if TYPE_CHECKING:
    from pytest_codspeed import BenchmarkFixture

pytestmark = pytest.mark.benchmark

TYPICAL_URL = "https://www.example.org:8443/path/to/resource?key=value&other=1#frag"

HEADERS: list[tuple[str, str]] = [
    ("host", "example.org"),
    ("user-agent", "httpx2-bench/1.0"),
    ("accept", "*/*"),
    ("accept-encoding", "gzip, deflate, br"),
    *[(f"x-custom-{i}", f"value-{i}") for i in range(16)],
]

SMALL_JSON: dict[str, Any] = {
    "id": 12345,
    "items": [{"sku": f"SKU-{i}", "qty": i, "price": i * 1.5} for i in range(50)],
}
MEDIUM_JSON: dict[str, Any] = {
    "records": [
        {"id": i, "name": f"record-{i}", "tags": [f"t{j}" for j in range(8)], "active": bool(i % 2)} for i in range(256)
    ],
}
MEDIUM_JSON_BODY = json.dumps(MEDIUM_JSON).encode()

QUERY_STRING = "key=value&other=1&" + "&".join(f"f{i}={i}" for i in range(16))

GZIP_BODY = gzip.compress(MEDIUM_JSON_BODY)

SET_COOKIE_HEADERS: list[tuple[str, str]] = [
    ("set-cookie", f"session{i}=value{i}; Path=/; Domain=example.org; HttpOnly") for i in range(8)
]

DIGEST_CHALLENGE = 'Digest realm="httpx@example.org", qop="auth", nonce="abc123nonce", opaque="xyz789opaque"'


# --- Micro: pure httpx2 hot paths -------------------------------------------------


def test_bench_url_parse(benchmark: BenchmarkFixture) -> None:
    benchmark(httpx2.URL, TYPICAL_URL)


def test_bench_url_join(benchmark: BenchmarkFixture) -> None:
    base = httpx2.URL(TYPICAL_URL)
    benchmark(base.join, "/path/to/resource?key=value")


def test_bench_headers_construct(benchmark: BenchmarkFixture) -> None:
    benchmark(httpx2.Headers, HEADERS)


def test_bench_headers_raw(benchmark: BenchmarkFixture) -> None:
    headers = httpx2.Headers(HEADERS)
    benchmark(lambda: headers.raw)


def test_bench_headers_lookup(benchmark: BenchmarkFixture) -> None:
    headers = httpx2.Headers(HEADERS)
    benchmark(lambda: headers["accept-encoding"])


def test_bench_queryparams_parse(benchmark: BenchmarkFixture) -> None:
    benchmark(httpx2.QueryParams, QUERY_STRING)


def test_bench_queryparams_merge(benchmark: BenchmarkFixture) -> None:
    params = httpx2.QueryParams(QUERY_STRING)
    benchmark(lambda: params.merge({"added": "1", "other": "2"}))


def test_bench_gzip_decode(benchmark: BenchmarkFixture) -> None:
    def decode() -> bytes:
        decoder = GZipDecoder()
        return b"".join(decoder.decode(GZIP_BODY)) + b"".join(decoder.flush())

    assert benchmark(decode) == MEDIUM_JSON_BODY


@pytest.mark.parametrize("member_size", [len(MEDIUM_JSON_BODY), 1024], ids=["single", "multiple"])
def test_bench_gzip_stream_json(benchmark: BenchmarkFixture, member_size: int) -> None:
    compressed = b"".join(
        gzip.compress(MEDIUM_JSON_BODY[start : start + member_size], mtime=0)
        for start in range(0, len(MEDIUM_JSON_BODY), member_size)
    )
    chunks = [compressed[start : start + 512] for start in range(0, len(compressed), 512)]

    def decode() -> bytes:
        response = httpx2.Response(200, headers={"Content-Encoding": "gzip"}, content=iter(chunks))
        return response.read()

    assert benchmark(decode) == MEDIUM_JSON_BODY


@pytest.mark.parametrize("record_count", [100, 1000])
def test_bench_gzip_stream_records(benchmark: BenchmarkFixture, record_count: int) -> None:
    records = [json.dumps({"id": i, "name": f"record-{i}"}).encode() + b"\n" for i in range(record_count)]
    chunks = [gzip.compress(record, mtime=0) for record in records]

    def decode() -> bytes:
        response = httpx2.Response(200, headers={"Content-Encoding": "gzip"}, content=iter(chunks))
        return response.read()

    assert benchmark(decode) == b"".join(records)


def test_bench_line_decoder(benchmark: BenchmarkFixture) -> None:
    text = "\n".join(f"line number {i} with some content" for i in range(256)) + "\n"

    def split() -> list[str]:
        decoder = LineDecoder()
        return decoder.decode(text) + decoder.flush()

    benchmark(split)


def test_bench_sse_many_chunks_without_line_separator(benchmark: BenchmarkFixture) -> None:
    chunks = [b"data: ", *([b"A" * 16] * 10_000), b"\n\n"]
    request = httpx2.Request("GET", "https://example.org/sse")

    def decode() -> int:
        response = httpx2.Response(
            200,
            content=iter(chunks),
            headers={"content-type": "text/event-stream"},
            request=request,
        )
        (event,) = list(httpx2.EventSource(response, max_event_size=None))
        return len(event.data)

    assert benchmark(decode) == 10_000 * 16


def test_bench_websocket_fragment_reassembly(benchmark: BenchmarkFixture) -> None:
    fragment_count = 65_536
    server = wsproto.connection.Connection(wsproto.connection.ConnectionType.SERVER)
    fragments = b"".join(
        server.send(wsproto.events.BytesMessage(b"x", message_finished=index == fragment_count - 1))
        for index in range(fragment_count)
    )

    class MockNetworkStream(NetworkStream):
        def __init__(self) -> None:
            self._sent = False
            self._closed = threading.Event()

        def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
            if self._sent:
                self._closed.wait()
                return b""
            self._sent = True
            return fragments

        def write(self, buffer: bytes, timeout: float | None = None) -> None: ...

        def close(self) -> None:
            self._closed.set()

    def receive() -> bytes:
        with WebSocketSession(MockNetworkStream(), keepalive_ping_interval_seconds=None) as websocket:
            return websocket.receive_bytes()

    assert benchmark(receive) == b"x" * fragment_count


def test_bench_extract_cookies(benchmark: BenchmarkFixture) -> None:
    request = httpx2.Request("GET", "https://example.org/")

    def extract() -> None:
        response = httpx2.Response(200, headers=SET_COOKIE_HEADERS, request=request)
        httpx2.Cookies().extract_cookies(response)

    benchmark(extract)


def test_bench_digest_auth_flow(benchmark: BenchmarkFixture) -> None:
    challenge = httpx2.Response(
        401,
        headers=[("www-authenticate", DIGEST_CHALLENGE)],
        request=httpx2.Request("GET", "https://example.org/path/to/resource"),
    )

    def flow() -> None:
        auth = httpx2.DigestAuth(username="user", password="password123")
        generator = auth.sync_auth_flow(httpx2.Request("GET", "https://example.org/path/to/resource"))
        next(generator)
        try:
            generator.send(challenge)
        except StopIteration:
            pass

    benchmark(flow)


def test_bench_request_json_post(benchmark: BenchmarkFixture) -> None:
    benchmark(lambda: httpx2.Request("POST", TYPICAL_URL, headers=HEADERS, json=SMALL_JSON))


def test_bench_request_multipart(benchmark: BenchmarkFixture) -> None:
    def build() -> None:
        request = httpx2.Request(
            "POST",
            "https://example.org/upload",
            data={"name": "value", "other": "field", "description": "a longer text field"},
            files={"small": ("hello.txt", b"x" * 4096, "text/plain")},
        )
        request.read()

    benchmark(build)


def test_bench_response_read_json(benchmark: BenchmarkFixture) -> None:
    def build() -> Any:
        response = httpx2.Response(
            200,
            headers=[("content-type", "application/json")],
            content=MEDIUM_JSON_BODY,
        )
        return response.json()

    benchmark(build)


# --- Macro: end-to-end client cycle via MockTransport -----------------------------


def _json_handler(request: httpx2.Request) -> httpx2.Response:
    return httpx2.Response(200, content=MEDIUM_JSON_BODY, headers=[("content-type", "application/json")])


def test_bench_client_post_json(benchmark: BenchmarkFixture) -> None:
    with httpx2.Client(transport=httpx2.MockTransport(_json_handler)) as client:
        benchmark(lambda: client.post(TYPICAL_URL, json=MEDIUM_JSON).json())


def test_bench_client_get_with_large_cookie_jar(benchmark: BenchmarkFixture) -> None:
    with httpx2.Client(transport=httpx2.MockTransport(lambda request: httpx2.Response(204))) as client:
        for i in range(1000):
            client.cookies.set(f"session{i}", f"value{i}", domain=f"site{i % 500}.example.org")
        response = benchmark(lambda: client.get("https://site0.example.org/"))
    assert response.request.headers["Cookie"] == "session0=value0; session500=value500"


# --- Async streaming via AsyncMockBackend -----------------------------------------

STREAM_CHUNK_COUNT = 500
STREAM_TEXT_CHUNK = b"a" * 1023 + b"\n"
STREAM_SSE_CHUNK = b"data: hello world\n\n"


def _http11_chunked_frames(content_type: bytes, chunk: bytes, count: int) -> list[bytes]:
    framed = b"%x\r\n%s\r\n" % (len(chunk), chunk)
    return [
        b"HTTP/1.1 200 OK\r\n",
        b"Content-Type: " + content_type + b"\r\n",
        b"Transfer-Encoding: chunked\r\n",
        b"Connection: close\r\n",
        b"\r\n",
        *([framed] * count),
        b"0\r\n\r\n",
    ]


def test_bench_async_stream_aiter_bytes(benchmark: BenchmarkFixture) -> None:
    frames = _http11_chunked_frames(b"application/octet-stream", STREAM_TEXT_CHUNK, STREAM_CHUNK_COUNT)
    transport = httpx2.AsyncHTTPTransport()
    transport._pool = httpcore2.AsyncConnectionPool(network_backend=httpcore2.AsyncMockBackend(frames))

    async def fetch(client: httpx2.AsyncClient) -> int:
        total = 0
        async with client.stream("GET", "http://example.org/stream") as response:
            async for chunk in response.aiter_bytes():
                total += len(chunk)
        return total

    with asyncio.Runner() as runner:
        client = httpx2.AsyncClient(transport=transport)
        try:
            assert benchmark(lambda: runner.run(fetch(client))) == len(STREAM_TEXT_CHUNK) * STREAM_CHUNK_COUNT
        finally:
            runner.run(client.aclose())


def test_bench_async_stream_aiter_lines(benchmark: BenchmarkFixture) -> None:
    frames = _http11_chunked_frames(b"text/plain", STREAM_TEXT_CHUNK, STREAM_CHUNK_COUNT)
    transport = httpx2.AsyncHTTPTransport()
    transport._pool = httpcore2.AsyncConnectionPool(network_backend=httpcore2.AsyncMockBackend(frames))

    async def fetch(client: httpx2.AsyncClient) -> int:
        count = 0
        async with client.stream("GET", "http://example.org/stream") as response:
            async for _line in response.aiter_lines():
                count += 1
        return count

    with asyncio.Runner() as runner:
        client = httpx2.AsyncClient(transport=transport)
        try:
            assert benchmark(lambda: runner.run(fetch(client))) == STREAM_CHUNK_COUNT
        finally:
            runner.run(client.aclose())


def test_bench_async_stream_sse(benchmark: BenchmarkFixture) -> None:
    frames = _http11_chunked_frames(b"text/event-stream", STREAM_SSE_CHUNK, STREAM_CHUNK_COUNT)
    transport = httpx2.AsyncHTTPTransport()
    transport._pool = httpcore2.AsyncConnectionPool(network_backend=httpcore2.AsyncMockBackend(frames))

    async def fetch(client: httpx2.AsyncClient) -> int:
        count = 0
        async with client.sse("http://example.org/sse") as source:
            async for _event in source:
                count += 1
        return count

    with asyncio.Runner() as runner:
        client = httpx2.AsyncClient(transport=transport)
        try:
            assert benchmark(lambda: runner.run(fetch(client))) == STREAM_CHUNK_COUNT
        finally:
            runner.run(client.aclose())
