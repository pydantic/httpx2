from __future__ import annotations

import asyncio
import contextlib
import gc
import sys
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Iterator
from datetime import timedelta
from types import TracebackType
from typing import TYPE_CHECKING, Any, Self

import anyio
import pytest

import httpx2

if TYPE_CHECKING:
    from conftest import TestServer


@pytest.mark.anyio
async def test_get(server: TestServer) -> None:
    url = server.url
    async with httpx2.AsyncClient(http2=True) as client:
        response = await client.get(url)
    assert response.status_code == 200
    assert response.text == "Hello, world!"
    assert response.http_version == "HTTP/1.1"
    assert response.headers
    assert repr(response) == "<Response [200 OK]>"
    assert response.elapsed > timedelta(seconds=0)


@pytest.mark.parametrize(
    "url",
    [
        pytest.param("invalid://example.org", id="scheme-not-http(s)"),
        pytest.param("://example.org", id="no-scheme"),
        pytest.param("http://", id="no-host"),
    ],
)
@pytest.mark.anyio
async def test_get_invalid_url(server: TestServer, url: str) -> None:
    async with httpx2.AsyncClient() as client:
        with pytest.raises((httpx2.UnsupportedProtocol, httpx2.LocalProtocolError)):
            await client.get(url)


@pytest.mark.anyio
async def test_build_request(server: TestServer) -> None:
    url = server.url.copy_with(path="/echo_headers")
    headers = {"Custom-header": "value"}
    async with httpx2.AsyncClient() as client:
        request = client.build_request("GET", url)
        request.headers.update(headers)
        response = await client.send(request)

    assert response.status_code == 200
    assert response.url == url

    assert response.json()["Custom-header"] == "value"


@pytest.mark.anyio
async def test_post(server: TestServer) -> None:
    url = server.url
    async with httpx2.AsyncClient() as client:
        response = await client.post(url, content=b"Hello, world!")
    assert response.status_code == 200


@pytest.mark.anyio
async def test_post_json(server: TestServer) -> None:
    url = server.url
    async with httpx2.AsyncClient() as client:
        response = await client.post(url, json={"text": "Hello, world!"})
    assert response.status_code == 200


@pytest.mark.anyio
async def test_stream_response(server: TestServer) -> None:
    async with httpx2.AsyncClient() as client:
        async with client.stream("GET", server.url) as response:
            body = await response.aread()

    assert response.status_code == 200
    assert body == b"Hello, world!"
    assert response.content == b"Hello, world!"


def test_abandon_streamed_response(server: TestServer) -> None:
    async def request() -> None:
        client = httpx2.AsyncClient()
        request = client.build_request("GET", server.url.copy_with(path="/stream_response"))
        response = await client.send(request, stream=True)
        generators: list[AsyncGenerator[object, None]] = []
        hooks = sys.get_asyncgen_hooks()

        def firstiter(generator: AsyncGenerator[object, None]) -> None:
            generators.append(generator)
            if hooks.firstiter is not None:
                hooks.firstiter(generator)

        sys.set_asyncgen_hooks(firstiter=firstiter)
        try:
            async for _line in response.aiter_lines():
                break
        finally:
            sys.set_asyncgen_hooks(*hooks)
            try:
                for generator in reversed(generators):
                    await generator.aclose()
            finally:
                await response.aclose()
                await client.aclose()

    asyncio.run(request())


@pytest.mark.parametrize(
    "iterate",
    [httpx2.Response.aiter_raw, httpx2.Response.aiter_bytes, httpx2.Response.aiter_text, httpx2.Response.aiter_lines],
)
def test_streamed_responses_open_at_event_loop_shutdown(
    server: TestServer, iterate: Callable[[httpx2.Response], AsyncIterator[bytes | str]]
) -> None:
    errors: list[dict[str, Any]] = []
    streams: list[AsyncIterator[bytes | str]] = []

    async def request() -> None:
        loop = asyncio.get_running_loop()
        loop.set_exception_handler(lambda loop, context: errors.append(context))
        client = httpx2.AsyncClient()
        for _ in range(5):
            request = client.build_request("GET", server.url.copy_with(path="/stream_response"))
            response = await client.send(request, stream=True)
            stream = iterate(response)
            await anext(stream)
            streams.append(stream)
        await loop.shutdown_asyncgens()
        assert errors == []

    asyncio.run(request())


@pytest.mark.anyio
@pytest.mark.parametrize(
    "iterate",
    [httpx2.Response.aiter_raw, httpx2.Response.aiter_bytes, httpx2.Response.aiter_text, httpx2.Response.aiter_lines],
)
async def test_stream_response_early_exit(
    server: TestServer, iterate: Callable[[httpx2.Response], AsyncGenerator[bytes | str, None]]
) -> None:
    url = server.url.copy_with(path="/stream_response")
    async with httpx2.AsyncClient() as client, client.stream("GET", url) as response:
        async with contextlib.aclosing(iterate(response)) as stream:
            first = await anext(stream)
            assert first in (b"Hello\n", "Hello\n", "Hello")
    gc.collect()
    await anyio.lowlevel.checkpoint()


@pytest.mark.anyio
async def test_cancel_during_stream_iteration(server: TestServer) -> None:
    url = server.url.copy_with(path="/stream_response")
    async with httpx2.AsyncClient() as client:
        with anyio.CancelScope() as scope:
            async with client.stream("GET", url) as response:
                async with contextlib.aclosing(response.aiter_lines()) as lines:
                    async for line in lines:
                        assert line == "Hello"
                        scope.cancel()
                        await anyio.lowlevel.checkpoint()
        assert response.is_closed
        next_response = await client.get(server.url)
        assert next_response.status_code == 200
    gc.collect()
    await anyio.lowlevel.checkpoint()


@pytest.mark.anyio
async def test_stream_response_read_timeout() -> None:
    import httpcore2

    class TimeoutOnSecondReadStream(httpcore2.AsyncNetworkStream):
        def __init__(self) -> None:
            self._chunks = [
                b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n6\r\nHello\n\r\n",
            ]

        async def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
            if self._chunks:
                return self._chunks.pop(0)
            raise httpcore2.ReadTimeout("timed out")

        async def write(self, buffer: bytes, timeout: float | None = None) -> None:
            pass

        async def aclose(self) -> None:
            pass

    class TimeoutBackend(httpcore2.AsyncNetworkBackend):
        async def connect_tcp(self, *args: Any, **kwargs: Any) -> httpcore2.AsyncNetworkStream:
            return TimeoutOnSecondReadStream()

    transport = httpx2.AsyncHTTPTransport()
    transport._pool = httpcore2.AsyncConnectionPool(network_backend=TimeoutBackend())
    async with httpx2.AsyncClient(transport=transport) as client:
        async with client.stream("GET", "http://example.com/") as response:
            with pytest.raises(httpx2.ReadTimeout):
                [chunk async for chunk in response.aiter_bytes()]


@pytest.mark.anyio
async def test_access_content_stream_response(server: TestServer) -> None:
    async with httpx2.AsyncClient() as client:
        async with client.stream("GET", server.url) as response:
            pass

    assert response.status_code == 200
    with pytest.raises(httpx2.ResponseNotRead):
        response.content  # noqa: B018


@pytest.mark.anyio
async def test_stream_request(server: TestServer) -> None:
    async def hello_world() -> AsyncIterator[bytes]:
        yield b"Hello, "
        yield b"world!"

    async with httpx2.AsyncClient() as client:
        response = await client.post(server.url, content=hello_world())
    assert response.status_code == 200


@pytest.mark.anyio
async def test_cannot_stream_sync_request(server: TestServer) -> None:
    def hello_world() -> Iterator[bytes]:  # pragma: no cover
        yield b"Hello, "
        yield b"world!"

    async with httpx2.AsyncClient() as client:
        with pytest.raises(RuntimeError):
            await client.post(server.url, content=hello_world())


@pytest.mark.anyio
async def test_raise_for_status(server: TestServer) -> None:
    async with httpx2.AsyncClient() as client:
        for status_code in (200, 400, 404, 500, 505):
            response = await client.request("GET", server.url.copy_with(path=f"/status/{status_code}"))

            if 400 <= status_code < 600:
                with pytest.raises(httpx2.HTTPStatusError) as exc_info:
                    response.raise_for_status()
                assert exc_info.value.response == response
            else:
                assert response.raise_for_status() is response


@pytest.mark.anyio
async def test_options(server: TestServer) -> None:
    async with httpx2.AsyncClient() as client:
        response = await client.options(server.url)
    assert response.status_code == 200
    assert response.text == "Hello, world!"


@pytest.mark.anyio
async def test_head(server: TestServer) -> None:
    async with httpx2.AsyncClient() as client:
        response = await client.head(server.url)
    assert response.status_code == 200
    assert response.text == ""


@pytest.mark.anyio
async def test_put(server: TestServer) -> None:
    async with httpx2.AsyncClient() as client:
        response = await client.put(server.url, content=b"Hello, world!")
    assert response.status_code == 200


@pytest.mark.anyio
async def test_patch(server: TestServer) -> None:
    async with httpx2.AsyncClient() as client:
        response = await client.patch(server.url, content=b"Hello, world!")
    assert response.status_code == 200


@pytest.mark.anyio
async def test_delete(server: TestServer) -> None:
    async with httpx2.AsyncClient() as client:
        response = await client.delete(server.url)
    assert response.status_code == 200
    assert response.text == "Hello, world!"


@pytest.mark.anyio
async def test_query(server: TestServer) -> None:
    async with httpx2.AsyncClient() as client:
        response = await client.query(server.url, content=b"Hello, world!")
    assert response.status_code == 200


@pytest.mark.anyio
async def test_100_continue(server: TestServer) -> None:
    headers = {"Expect": "100-continue"}
    content = b"Echo request body"

    async with httpx2.AsyncClient() as client:
        response = await client.post(server.url.copy_with(path="/echo_body"), headers=headers, content=content)

    assert response.status_code == 200
    assert response.content == content


@pytest.mark.anyio
async def test_context_managed_transport() -> None:
    class Transport(httpx2.AsyncBaseTransport):
        def __init__(self) -> None:
            self.events: list[str] = []

        async def aclose(self) -> None:
            # The base implementation of httpx2.AsyncBaseTransport just
            # calls into `.aclose`, so simple transport cases can just override
            # this method for any cleanup, where more complex cases
            # might want to additionally override `__aenter__`/`__aexit__`.
            self.events.append("transport.aclose")

        async def __aenter__(self) -> Self:
            await super().__aenter__()
            self.events.append("transport.__aenter__")
            return self

        async def __aexit__(
            self,
            exc_type: type[BaseException] | None = None,
            exc_value: BaseException | None = None,
            traceback: TracebackType | None = None,
        ) -> None:
            await super().__aexit__(exc_type, exc_value, traceback)
            self.events.append("transport.__aexit__")

    transport = Transport()
    async with httpx2.AsyncClient(transport=transport):
        pass

    assert transport.events == [
        "transport.__aenter__",
        "transport.aclose",
        "transport.__aexit__",
    ]


@pytest.mark.anyio
async def test_context_managed_transport_and_mount() -> None:
    class Transport(httpx2.AsyncBaseTransport):
        def __init__(self, name: str) -> None:
            self.name: str = name
            self.events: list[str] = []

        async def aclose(self) -> None:
            # The base implementation of httpx2.AsyncBaseTransport just
            # calls into `.aclose`, so simple transport cases can just override
            # this method for any cleanup, where more complex cases
            # might want to additionally override `__aenter__`/`__aexit__`.
            self.events.append(f"{self.name}.aclose")

        async def __aenter__(self) -> Self:
            await super().__aenter__()
            self.events.append(f"{self.name}.__aenter__")
            return self

        async def __aexit__(
            self,
            exc_type: type[BaseException] | None = None,
            exc_value: BaseException | None = None,
            traceback: TracebackType | None = None,
        ) -> None:
            await super().__aexit__(exc_type, exc_value, traceback)
            self.events.append(f"{self.name}.__aexit__")

    transport = Transport(name="transport")
    mounted = Transport(name="mounted")
    async with httpx2.AsyncClient(transport=transport, mounts={"http://www.example.org": mounted}):
        pass

    assert transport.events == [
        "transport.__aenter__",
        "transport.aclose",
        "transport.__aexit__",
    ]
    assert mounted.events == [
        "mounted.__aenter__",
        "mounted.aclose",
        "mounted.__aexit__",
    ]


def hello_world(request: httpx2.Request) -> httpx2.Response:
    return httpx2.Response(200, text="Hello, world!")


@pytest.mark.anyio
async def test_elapsed_is_set_for_a_preloaded_response() -> None:
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(hello_world)) as client:
        response = await client.get("http://example.com")

    assert response.elapsed >= timedelta(0)


@pytest.mark.anyio
async def test_client_closed_state_using_implicit_open() -> None:
    client = httpx2.AsyncClient(transport=httpx2.MockTransport(hello_world))

    assert not client.is_closed
    await client.get("http://example.com")

    assert not client.is_closed
    await client.aclose()

    assert client.is_closed
    # Once we're close we cannot make any more requests.
    with pytest.raises(RuntimeError):
        await client.get("http://example.com")

    # Once we're closed we cannot reopen the client.
    with pytest.raises(RuntimeError):
        async with client:
            pass  # pragma: no cover


@pytest.mark.anyio
async def test_client_closed_state_using_with_block() -> None:
    transport = httpx2.MockTransport(hello_world)
    async with httpx2.AsyncClient(transport=transport) as client:
        assert not client.is_closed
        await client.get("http://example.com")

    assert client.is_closed
    with pytest.raises(RuntimeError):
        await client.get("http://example.com")


def unmounted(request: httpx2.Request) -> httpx2.Response:
    data = {"app": "unmounted"}
    return httpx2.Response(200, json=data)


def mounted(request: httpx2.Request) -> httpx2.Response:
    data = {"app": "mounted"}
    return httpx2.Response(200, json=data)


@pytest.mark.anyio
async def test_mounted_transport() -> None:
    transport = httpx2.MockTransport(unmounted)
    mounts = {"custom://": httpx2.MockTransport(mounted)}

    async with httpx2.AsyncClient(transport=transport, mounts=mounts) as client:
        response = await client.get("https://www.example.com")
        assert response.status_code == 200
        assert response.json() == {"app": "unmounted"}

        response = await client.get("custom://www.example.com")
        assert response.status_code == 200
        assert response.json() == {"app": "mounted"}


@pytest.mark.anyio
async def test_async_mock_transport() -> None:
    async def hello_world(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, text="Hello, world!")

    transport = httpx2.MockTransport(hello_world)

    async with httpx2.AsyncClient(transport=transport) as client:
        response = await client.get("https://www.example.com")
        assert response.status_code == 200
        assert response.text == "Hello, world!"


@pytest.mark.anyio
async def test_cancellation_during_stream() -> None:
    """
    If any BaseException is raised during streaming the response, then the
    stream should be closed.

    This includes:

    * `asyncio.CancelledError` (A subclass of BaseException from Python 3.8 onwards.)
    * `trio.Cancelled`
    * `KeyboardInterrupt`
    * `SystemExit`

    See https://github.com/encode/httpx/issues/2139
    """
    stream_was_closed = False

    def response_with_cancel_during_stream(request: httpx2.Request) -> httpx2.Response:
        class CancelledStream(httpx2.AsyncByteStream):
            async def __aiter__(self) -> AsyncIterator[bytes]:
                yield b"Hello"
                raise KeyboardInterrupt()
                yield b", world"  # pragma: no cover

            async def aclose(self) -> None:
                nonlocal stream_was_closed
                stream_was_closed = True

        return httpx2.Response(200, headers={"Content-Length": "12"}, stream=CancelledStream())

    transport = httpx2.MockTransport(response_with_cancel_during_stream)

    async with httpx2.AsyncClient(transport=transport) as client:
        with pytest.raises(KeyboardInterrupt):
            await client.get("https://www.example.com")
        assert stream_was_closed


@pytest.mark.anyio
async def test_server_extensions(server: TestServer) -> None:
    url = server.url
    async with httpx2.AsyncClient(http2=True) as client:
        response = await client.get(url)
    assert response.status_code == 200
    assert response.extensions["http_version"] == b"HTTP/1.1"
