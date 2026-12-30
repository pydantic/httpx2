from __future__ import annotations

import concurrent.futures
import queue
import sys
import threading
import time
from typing import Any
from unittest.mock import MagicMock, call, patch

import anyio
import pytest
import wsproto
from starlette.websockets import WebSocket, WebSocketDisconnect as StarletteWebSocketDisconnect

import httpcore2 as httpcore
import httpx2 as httpx
from httpcore2 import AsyncNetworkStream, NetworkStream
from httpx2.websockets import WebSocketSession, _api
from httpx2.websockets._api import (
    AsyncWebSocketClient,
    AsyncWebSocketSession,
    JSONMode,
    WebSocketClient,
    aconnect_ws,
    connect_ws,
)
from httpx2.websockets._exceptions import (
    HTTPXWSException,
    WebSocketDisconnect,
    WebSocketInvalidTypeReceived,
    WebSocketNetworkError,
    WebSocketUpgradeError,
)
from tests.httpx2.websockets.conftest import ServerFactoryFixture


@pytest.mark.anyio
async def test_upgrade_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400)

    with httpx.Client(base_url="http://localhost:8000", transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(WebSocketUpgradeError):
            with connect_ws("http://socket/ws", client):
                pass  # pragma: no cover

    async with httpx.AsyncClient(base_url="http://localhost:8000", transport=httpx.MockTransport(handler)) as aclient:
        with pytest.raises(WebSocketUpgradeError):
            async with aconnect_ws("http://socket/ws", aclient):
                pass  # pragma: no cover


@pytest.mark.anyio
class TestSend:
    async def test_send_error(self) -> None:
        class MockNetworkStream(NetworkStream):
            def __init__(self) -> None:
                self.connection = wsproto.connection.Connection(wsproto.connection.ConnectionType.SERVER)
                self._should_close = False

            def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
                while not self._should_close:  # pragma: no cover
                    time.sleep(0.1)
                raise httpcore.ReadError()  # pragma: no cover

            def write(self, buffer: bytes, timeout: float | None = None) -> None:
                raise httpcore.WriteError()

            def close(self) -> None:
                self._should_close = True

        stream = MockNetworkStream()
        with pytest.raises(WebSocketNetworkError):
            with WebSocketSession(stream) as websocket_session:
                websocket_session.send(wsproto.events.Ping())

    async def test_async_send_error(self) -> None:
        class AsyncMockNetworkStream(AsyncNetworkStream):
            def __init__(self) -> None:
                self.connection = wsproto.connection.Connection(wsproto.connection.ConnectionType.SERVER)
                self._should_close = False

            async def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
                while not self._should_close:  # pragma: no cover
                    await anyio.sleep(0.1)
                raise httpcore.ReadError()  # pragma: no cover

            async def write(self, buffer: bytes, timeout: float | None = None) -> None:
                raise httpcore.WriteError()

            async def aclose(self) -> None:
                self._should_close = True

        stream = AsyncMockNetworkStream()
        with pytest.RaisesGroup(WebSocketNetworkError):
            async with AsyncWebSocketSession(stream) as websocket_session:
                await websocket_session.send(wsproto.events.Ping())

    async def test_send(
        self,
        server_factory: ServerFactoryFixture,
        on_receive_message: MagicMock,
    ) -> None:
        async def websocket_endpoint(websocket: WebSocket) -> None:
            await websocket.accept()

            message = await websocket.receive_text()
            on_receive_message(message)

            await websocket.close()

        with server_factory(websocket_endpoint) as socket:
            with httpx.Client(transport=httpx.HTTPTransport(uds=socket)) as client:
                with connect_ws("http://socket/ws", client) as ws:
                    ws.send(wsproto.events.TextMessage(data="CLIENT_MESSAGE"))

            async with httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=socket)) as aclient:
                async with aconnect_ws("http://socket/ws", aclient) as aws:
                    await aws.send(wsproto.events.TextMessage(data="CLIENT_MESSAGE"))

        on_receive_message.assert_has_calls([call("CLIENT_MESSAGE"), call("CLIENT_MESSAGE")])

    async def test_send_text(
        self,
        server_factory: ServerFactoryFixture,
        on_receive_message: MagicMock,
    ) -> None:
        async def websocket_endpoint(websocket: WebSocket) -> None:
            await websocket.accept()

            message = await websocket.receive_text()
            on_receive_message(message)

            await websocket.close()

        with server_factory(websocket_endpoint) as socket:
            with httpx.Client(transport=httpx.HTTPTransport(uds=socket)) as client:
                with connect_ws("http://socket/ws", client) as ws:
                    ws.send_text("CLIENT_MESSAGE")

            async with httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=socket)) as aclient:
                async with aconnect_ws("http://socket/ws", aclient) as aws:
                    await aws.send_text("CLIENT_MESSAGE")

        on_receive_message.assert_has_calls([call("CLIENT_MESSAGE"), call("CLIENT_MESSAGE")])

    async def test_send_bytes(
        self,
        server_factory: ServerFactoryFixture,
        on_receive_message: MagicMock,
    ) -> None:
        async def websocket_endpoint(websocket: WebSocket) -> None:
            await websocket.accept()

            message = await websocket.receive_bytes()
            on_receive_message(message)

            await websocket.close()

        with server_factory(websocket_endpoint) as socket:
            with httpx.Client(transport=httpx.HTTPTransport(uds=socket)) as client:
                with connect_ws("http://socket/ws", client) as ws:
                    ws.send_bytes(b"CLIENT_MESSAGE")

            async with httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=socket)) as aclient:
                async with aconnect_ws("http://socket/ws", aclient) as aws:
                    await aws.send_bytes(b"CLIENT_MESSAGE")

        on_receive_message.assert_has_calls([call(b"CLIENT_MESSAGE"), call(b"CLIENT_MESSAGE")])

    @pytest.mark.parametrize("mode", ["text", "binary"])
    async def test_send_json(
        self,
        mode: JSONMode,
        server_factory: ServerFactoryFixture,
        on_receive_message: MagicMock,
    ) -> None:
        async def websocket_endpoint(websocket: WebSocket) -> None:
            await websocket.accept()

            message = await websocket.receive_json(mode=mode)
            on_receive_message(message)

            await websocket.close()

        with server_factory(websocket_endpoint) as socket:
            with httpx.Client(transport=httpx.HTTPTransport(uds=socket)) as client:
                with connect_ws("http://socket/ws", client) as ws:
                    ws.send_json({"message": "CLIENT_MESSAGE"}, mode=mode)

            async with httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=socket)) as aclient:
                async with aconnect_ws("http://socket/ws", aclient) as aws:
                    await aws.send_json({"message": "CLIENT_MESSAGE"}, mode=mode)

        on_receive_message.assert_has_calls([call({"message": "CLIENT_MESSAGE"}), call({"message": "CLIENT_MESSAGE"})])


@pytest.mark.anyio
class TestReceive:
    async def test_receive_error(self) -> None:
        class MockNetworkStream(NetworkStream):
            def __init__(self) -> None:
                self.connection = wsproto.connection.Connection(wsproto.connection.ConnectionType.SERVER)

            def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
                raise httpcore.ReadError()

            def write(self, buffer: bytes, timeout: float | None = None) -> None:
                pass

            def close(self) -> None:
                pass

        stream = MockNetworkStream()
        with pytest.raises(WebSocketNetworkError):
            with WebSocketSession(stream) as websocket_session:
                websocket_session.receive()

    def test_receive_closed_socket(self) -> None:
        class MockNetworkStream(NetworkStream):
            def __init__(self) -> None:
                self.connection = wsproto.connection.Connection(wsproto.connection.ConnectionType.SERVER)

            def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
                return b""

            def write(self, buffer: bytes, timeout: float | None = None) -> None:
                pass

            def close(self) -> None:
                pass

        stream = MockNetworkStream()
        with pytest.raises(WebSocketNetworkError):
            with WebSocketSession(stream) as websocket_session:
                websocket_session.receive()

    def test_receive_timeout(self) -> None:
        class MockNetworkStream(NetworkStream):
            def __init__(self) -> None:
                self.connection = wsproto.connection.Connection(wsproto.connection.ConnectionType.SERVER)

            def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
                time.sleep(0.2)
                return b""

            def write(self, buffer: bytes, timeout: float | None = None) -> None:
                pass

            def close(self) -> None:
                pass

        stream = MockNetworkStream()
        with pytest.raises(TimeoutError):
            with WebSocketSession(stream) as websocket_session:
                websocket_session.receive(timeout=0.1)

    async def test_async_receive_error(self) -> None:
        class AsyncMockNetworkStream(AsyncNetworkStream):
            def __init__(self) -> None:
                self.connection = wsproto.connection.Connection(wsproto.connection.ConnectionType.SERVER)

            async def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
                raise httpcore.ReadError()

            async def write(self, buffer: bytes, timeout: float | None = None) -> None:
                pass

            async def aclose(self) -> None:
                pass

        stream = AsyncMockNetworkStream()
        with pytest.RaisesGroup(WebSocketNetworkError):
            async with AsyncWebSocketSession(stream) as websocket_session:
                await websocket_session.receive()

    async def test_async_receive_closed_socket(self) -> None:
        class AsyncMockNetworkStream(AsyncNetworkStream):
            def __init__(self) -> None:
                self.connection = wsproto.connection.Connection(wsproto.connection.ConnectionType.SERVER)

            async def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
                return b""

            async def write(self, buffer: bytes, timeout: float | None = None) -> None:
                pass

            async def aclose(self) -> None:
                pass

        stream = AsyncMockNetworkStream()
        with pytest.RaisesGroup(WebSocketNetworkError):
            async with AsyncWebSocketSession(stream) as websocket_session:
                await websocket_session.receive()

    def test_receive_ended_session(self) -> None:
        class MockNetworkStream(NetworkStream):
            def __init__(self) -> None:
                self.connection = wsproto.connection.Connection(wsproto.connection.ConnectionType.SERVER)
                self.closing = threading.Event()

            def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
                self.closing.wait()
                return self.connection.send(wsproto.events.CloseConnection(1000))

            def write(self, buffer: bytes, timeout: float | None = None) -> None:
                pass

            def close(self) -> None:
                pass

        def receive() -> None:
            try:
                websocket_session.receive()
            except WebSocketDisconnect as e:
                codes.append(e.code)

        codes: list[int] = []
        stream = MockNetworkStream()
        with WebSocketSession(stream, keepalive_ping_interval_seconds=None) as websocket_session:
            threads = [threading.Thread(target=receive, daemon=True) for _ in range(3)]
            for thread in threads:
                thread.start()
            # Let the threads wait for an event: the end of the session has to wake up all of them.
            time.sleep(0.1)
            stream.closing.set()
            for thread in threads:
                thread.join(timeout=5)
            assert codes == [1000, 1000, 1000]
            # A call made after the end of the session doesn't wait for an event that never comes.
            with pytest.raises(WebSocketDisconnect):
                websocket_session.receive(timeout=5)
        with pytest.raises(WebSocketDisconnect):
            websocket_session.receive(timeout=5)

    def test_receive_ended_session_with_full_queue(self) -> None:
        """The keepalive ping times out while the queue is full: messages that are still pending don't hide the end."""

        class MockNetworkStream(NetworkStream):
            def __init__(self) -> None:
                connection = wsproto.connection.Connection(wsproto.connection.ConnectionType.SERVER)
                self.data = [b"".join(connection.send(wsproto.events.TextMessage("message")) for _ in range(5))]
                self.closed = threading.Event()

            def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
                return self.data.pop() if self.data else b""

            def write(self, buffer: bytes, timeout: float | None = None) -> None:
                pass

            def close(self) -> None:
                self.closed.set()

        stream = MockNetworkStream()
        with WebSocketSession(
            stream,
            queue_size=1,
            keepalive_ping_interval_seconds=0.01,
            keepalive_ping_timeout_seconds=0.01,
        ) as websocket_session:
            assert stream.closed.wait(5)
            with pytest.raises(WebSocketNetworkError):
                while True:
                    websocket_session.receive(timeout=5)
            for _ in range(5):
                with pytest.raises(WebSocketNetworkError):
                    websocket_session.receive(timeout=5)

    async def test_async_receive_ended_session(self) -> None:
        class AsyncMockNetworkStream(AsyncNetworkStream):
            def __init__(self) -> None:
                self.connection = wsproto.connection.Connection(wsproto.connection.ConnectionType.SERVER)
                self.closing = anyio.Event()

            async def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
                await self.closing.wait()
                return self.connection.send(wsproto.events.CloseConnection(1000))

            async def write(self, buffer: bytes, timeout: float | None = None) -> None:
                pass

            async def aclose(self) -> None:
                pass

        async def receive() -> None:
            try:
                await websocket_session.receive()
            except WebSocketDisconnect as e:
                codes.append(e.code)

        codes: list[int] = []
        stream = AsyncMockNetworkStream()
        async with AsyncWebSocketSession(stream, keepalive_ping_interval_seconds=None) as websocket_session:
            with anyio.fail_after(5):
                async with anyio.create_task_group() as task_group:
                    for _ in range(3):
                        task_group.start_soon(receive)
                    # Let the tasks wait for an event: the end of the session has to wake up all of them.
                    await anyio.wait_all_tasks_blocked()
                    stream.closing.set()
            assert codes == [1000, 1000, 1000]
            # A call made after the end of the session doesn't wait for an event that never comes.
            with pytest.raises(WebSocketDisconnect):
                await websocket_session.receive(timeout=5)
        with pytest.raises(WebSocketDisconnect):
            await websocket_session.receive(timeout=5)

    async def test_async_receive_ended_session_with_full_queue(self) -> None:
        """The keepalive ping times out while the queue is full: messages that are still pending don't hide the end."""

        class AsyncMockNetworkStream(AsyncNetworkStream):
            def __init__(self) -> None:
                connection = wsproto.connection.Connection(wsproto.connection.ConnectionType.SERVER)
                self.data = [b"".join(connection.send(wsproto.events.TextMessage("message")) for _ in range(5))]
                self.closed = anyio.Event()

            async def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
                return self.data.pop() if self.data else b""

            async def write(self, buffer: bytes, timeout: float | None = None) -> None:
                pass

            async def aclose(self) -> None:
                self.closed.set()

        stream = AsyncMockNetworkStream()
        async with AsyncWebSocketSession(
            stream,
            queue_size=1,
            keepalive_ping_interval_seconds=0.01,
            keepalive_ping_timeout_seconds=0.01,
        ) as websocket_session:
            with anyio.fail_after(5):
                await stream.closed.wait()
            await anyio.wait_all_tasks_blocked()
            with pytest.raises(WebSocketNetworkError):
                while True:
                    await websocket_session.receive(timeout=5)
            for _ in range(5):
                with pytest.raises(WebSocketNetworkError):
                    await websocket_session.receive(timeout=5)

    async def test_receive_after_send_error(self) -> None:
        class MockNetworkStream(NetworkStream):
            def __init__(self) -> None:
                self.closed = threading.Event()

            def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
                self.closed.wait()
                raise httpcore.ReadError()

            def write(self, buffer: bytes, timeout: float | None = None) -> None:
                raise httpcore.WriteError()

            def close(self) -> None:
                self.closed.set()

        with WebSocketSession(MockNetworkStream(), keepalive_ping_interval_seconds=None) as session:
            with pytest.raises(WebSocketNetworkError):
                session.send_text("message")
            with pytest.raises(WebSocketNetworkError):
                session.receive(timeout=5)

        class AsyncMockNetworkStream(AsyncNetworkStream):
            def __init__(self) -> None:
                self.closed = anyio.Event()

            async def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
                await self.closed.wait()
                raise httpcore.ReadError()

            async def write(self, buffer: bytes, timeout: float | None = None) -> None:
                raise httpcore.WriteError()

            async def aclose(self) -> None:
                self.closed.set()

        async with AsyncWebSocketSession(AsyncMockNetworkStream(), keepalive_ping_interval_seconds=None) as asession:
            with pytest.raises(WebSocketNetworkError):
                await asession.send_text("message")
            with pytest.raises(WebSocketNetworkError):
                await asession.receive(timeout=5)

    @pytest.mark.parametrize(
        ("frames_before_close", "expected"), [(1, WebSocketDisconnect), (2, WebSocketNetworkError)]
    )
    async def test_receive_first_end_of_session(
        self, frames_before_close: int, expected: type[HTTPXWSException]
    ) -> None:
        """The server closes the session before or after the keepalive ping times out: what came first is raised."""

        class AsyncMockNetworkStream(AsyncNetworkStream):
            def __init__(self) -> None:
                self.connection = wsproto.connection.Connection(wsproto.connection.ConnectionType.SERVER)
                self.frames = 0
                self.closing = anyio.Event()
                self.closed = anyio.Event()

            async def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
                await self.closing.wait()
                return self.connection.send(wsproto.events.CloseConnection(1001))

            async def write(self, buffer: bytes, timeout: float | None = None) -> None:
                self.frames += 1
                if self.frames == frames_before_close:
                    self.closing.set()
                    await anyio.wait_all_tasks_blocked()

            async def aclose(self) -> None:
                self.closed.set()

        stream = AsyncMockNetworkStream()
        async with AsyncWebSocketSession(
            stream, keepalive_ping_interval_seconds=0.01, keepalive_ping_timeout_seconds=0.01
        ) as websocket_session:
            with anyio.fail_after(5):
                await stream.closed.wait()
            with pytest.raises(expected):
                await websocket_session.receive(timeout=5)

    async def test_receive_locally_closed_session(self, server_factory: ServerFactoryFixture) -> None:
        async def websocket_endpoint(websocket: WebSocket) -> None:
            await websocket.accept()
            with pytest.raises(StarletteWebSocketDisconnect):
                await websocket.receive_text()

        with server_factory(websocket_endpoint) as socket:
            with httpx.Client(transport=httpx.HTTPTransport(uds=socket)) as client:
                with client.websocket("http://socket/ws") as ws:
                    ws.close()
                    for _ in range(2):
                        with pytest.raises(WebSocketDisconnect):
                            ws.receive(timeout=5)

            async with httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=socket)) as aclient:
                async with aclient.websocket("http://socket/ws") as aws:
                    await aws.close()
                    for _ in range(2):
                        with pytest.raises(WebSocketDisconnect):
                            await aws.receive(timeout=5)

    async def test_receive(self, server_factory: ServerFactoryFixture) -> None:
        async def websocket_endpoint(websocket: WebSocket) -> None:
            await websocket.accept()

            await websocket.send_text("SERVER_MESSAGE")

            await websocket.close()

        with server_factory(websocket_endpoint) as socket:
            with httpx.Client(transport=httpx.HTTPTransport(uds=socket)) as client:
                with connect_ws("http://socket/ws", client) as ws:
                    event = ws.receive()
                    assert isinstance(event, wsproto.events.TextMessage)
                    assert event.data == "SERVER_MESSAGE"

            async with httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=socket)) as aclient:
                async with aconnect_ws("http://socket/ws", aclient) as aws:
                    event = await aws.receive()
                    assert isinstance(event, wsproto.events.TextMessage)
                    assert event.data == "SERVER_MESSAGE"

    @pytest.mark.parametrize(
        "full_message,send_method",
        [
            pytest.param(b"A" * 1024 * 4, "send_bytes", id="bytes"),
            pytest.param("A" * 1024 * 4, "send_text", id="text"),
        ],
    )
    async def test_receive_oversized_message(
        self,
        full_message: str | bytes,
        send_method: str,
        server_factory: ServerFactoryFixture,
    ) -> None:
        async def websocket_endpoint(websocket: WebSocket) -> None:
            await websocket.accept()

            method = getattr(websocket, send_method)
            await method(full_message)

            await websocket.close()

        with server_factory(websocket_endpoint) as socket:
            with httpx.Client(transport=httpx.HTTPTransport(uds=socket)) as client:
                with connect_ws("http://socket/ws", client, max_message_size_bytes=1024) as ws:
                    with pytest.raises(WebSocketDisconnect) as excinfo:
                        ws.receive()
                    assert excinfo.value.code == wsproto.frame_protocol.CloseReason.MESSAGE_TOO_BIG

            async with httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=socket)) as aclient:
                async with aconnect_ws("http://socket/ws", aclient, max_message_size_bytes=1024) as aws:
                    with pytest.raises(WebSocketDisconnect) as aexcinfo:
                        await aws.receive()
                    assert aexcinfo.value.code == wsproto.frame_protocol.CloseReason.MESSAGE_TOO_BIG

    @pytest.mark.parametrize(
        "fragment_event",
        [
            pytest.param(wsproto.events.BytesMessage(data=b"A" * 8, message_finished=False), id="binary"),
            pytest.param(wsproto.events.TextMessage(data="é" * 4, message_finished=False), id="multibyte-text"),
        ],
    )
    async def test_receive_oversized_fragmented_message(
        self,
        fragment_event: wsproto.events.Message[Any],
    ) -> None:
        server_connection = wsproto.connection.Connection(wsproto.connection.ConnectionType.SERVER)
        fragments = [server_connection.send(fragment_event) for _ in range(3)]

        class MockNetworkStream(NetworkStream):
            def __init__(self) -> None:
                self._fragments = list(fragments)

            def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
                if self._fragments:
                    return self._fragments.pop(0)
                time.sleep(0.1)  # pragma: no cover
                return b""  # pragma: no cover

            def write(self, buffer: bytes, timeout: float | None = None) -> None:
                pass

            def close(self) -> None:
                pass

        with WebSocketSession(MockNetworkStream(), max_message_size_bytes=16) as websocket_session:
            with pytest.raises(WebSocketDisconnect) as excinfo:
                websocket_session.receive()
            assert excinfo.value.code == wsproto.frame_protocol.CloseReason.MESSAGE_TOO_BIG

    @pytest.mark.parametrize(
        "fragment_event",
        [
            pytest.param(wsproto.events.BytesMessage(data=b"A" * 8, message_finished=False), id="binary"),
            pytest.param(wsproto.events.TextMessage(data="é" * 4, message_finished=False), id="multibyte-text"),
        ],
    )
    async def test_async_receive_oversized_fragmented_message(
        self,
        fragment_event: wsproto.events.Message[Any],
    ) -> None:
        server_connection = wsproto.connection.Connection(wsproto.connection.ConnectionType.SERVER)
        fragments = [server_connection.send(fragment_event) for _ in range(3)]

        class AsyncMockNetworkStream(AsyncNetworkStream):
            def __init__(self) -> None:
                self._fragments = list(fragments)

            async def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
                if self._fragments:
                    return self._fragments.pop(0)
                await anyio.sleep(0.1)  # pragma: no cover
                return b""  # pragma: no cover

            async def write(self, buffer: bytes, timeout: float | None = None) -> None:
                pass

            async def aclose(self) -> None:
                pass

        async with AsyncWebSocketSession(AsyncMockNetworkStream(), max_message_size_bytes=16) as websocket_session:
            with pytest.raises(WebSocketDisconnect) as excinfo:
                await websocket_session.receive()
            assert excinfo.value.code == wsproto.frame_protocol.CloseReason.MESSAGE_TOO_BIG

    async def test_receive_text(self, server_factory: ServerFactoryFixture) -> None:
        async def websocket_endpoint(websocket: WebSocket) -> None:
            await websocket.accept()

            await websocket.send_text("SERVER_MESSAGE")

            await websocket.close()

        with server_factory(websocket_endpoint) as socket:
            with httpx.Client(transport=httpx.HTTPTransport(uds=socket)) as client:
                with connect_ws("http://socket/ws", client) as ws:
                    data = ws.receive_text()
                    assert data == "SERVER_MESSAGE"

            async with httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=socket)) as aclient:
                async with aconnect_ws("http://socket/ws", aclient) as aws:
                    data = await aws.receive_text()
                    assert data == "SERVER_MESSAGE"

    async def test_receive_text_invalid_type(self, server_factory: ServerFactoryFixture) -> None:
        async def websocket_endpoint(websocket: WebSocket) -> None:
            await websocket.accept()

            await websocket.send_bytes(b"SERVER_MESSAGE")

            await websocket.close()

        with server_factory(websocket_endpoint) as socket:
            with httpx.Client(transport=httpx.HTTPTransport(uds=socket)) as client:
                with connect_ws("http://socket/ws", client) as ws:
                    with pytest.raises(WebSocketInvalidTypeReceived):
                        ws.receive_text()

            async with httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=socket)) as aclient:
                async with aconnect_ws("http://socket/ws", aclient) as aws:
                    with pytest.raises(WebSocketInvalidTypeReceived):
                        await aws.receive_text()

    async def test_receive_bytes(self, server_factory: ServerFactoryFixture) -> None:
        async def websocket_endpoint(websocket: WebSocket) -> None:
            await websocket.accept()

            await websocket.send_bytes(b"SERVER_MESSAGE")

            await websocket.close()

        with server_factory(websocket_endpoint) as socket:
            with httpx.Client(transport=httpx.HTTPTransport(uds=socket)) as client:
                with connect_ws("http://socket/ws", client) as ws:
                    data = ws.receive_bytes()
                    assert data == b"SERVER_MESSAGE"

            async with httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=socket)) as aclient:
                async with aconnect_ws("http://socket/ws", aclient) as aws:
                    data = await aws.receive_bytes()
                    assert data == b"SERVER_MESSAGE"

    async def test_receive_bytes_invalid_type(self, server_factory: ServerFactoryFixture) -> None:
        async def websocket_endpoint(websocket: WebSocket) -> None:
            await websocket.accept()

            await websocket.send_text("SERVER_MESSAGE")

            await websocket.close()

        with server_factory(websocket_endpoint) as socket:
            with httpx.Client(transport=httpx.HTTPTransport(uds=socket)) as client:
                with connect_ws("http://socket/ws", client) as ws:
                    with pytest.raises(WebSocketInvalidTypeReceived):
                        ws.receive_bytes()

            async with httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=socket)) as aclient:
                async with aconnect_ws("http://socket/ws", aclient) as aws:
                    with pytest.raises(WebSocketInvalidTypeReceived):
                        await aws.receive_bytes()

    @pytest.mark.parametrize("mode", ["text", "binary"])
    async def test_receive_json(self, mode: JSONMode, server_factory: ServerFactoryFixture) -> None:
        async def websocket_endpoint(websocket: WebSocket) -> None:
            await websocket.accept()

            await websocket.send_json({"message": "SERVER_MESSAGE"}, mode=mode)

            await websocket.close()

        with server_factory(websocket_endpoint) as socket:
            with httpx.Client(transport=httpx.HTTPTransport(uds=socket)) as client:
                with connect_ws("http://socket/ws", client) as ws:
                    data = ws.receive_json(mode=mode)
                    assert data == {"message": "SERVER_MESSAGE"}

            async with httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=socket)) as aclient:
                async with aconnect_ws("http://socket/ws", aclient) as aws:
                    data = await aws.receive_json(mode=mode)
                    assert data == {"message": "SERVER_MESSAGE"}


@pytest.mark.anyio
class TestReceivePing:
    async def test_receive_ping(self) -> None:
        class MockNetworkStream(NetworkStream):
            def __init__(self) -> None:
                self.connection = wsproto.connection.Connection(wsproto.connection.ConnectionType.SERVER)
                self.events_to_send = [
                    wsproto.events.Ping(b"SERVER_PING"),
                    wsproto.events.CloseConnection(1000),
                ]

            def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
                try:
                    event = self.events_to_send.pop(0)
                    return self.connection.send(event)
                except IndexError:  # pragma: no cover
                    raise httpcore.ReadError()

            def write(self, buffer: bytes, timeout: float | None = None) -> None:
                self.connection.receive_data(buffer)

            def close(self) -> None:
                pass

        stream = MockNetworkStream()
        with WebSocketSession(stream):
            await anyio.sleep(0.1)

        received_events = list(stream.connection.events())
        assert received_events == [
            wsproto.events.Pong(b"SERVER_PING"),
            wsproto.events.CloseConnection(1000, ""),
        ]

    async def test_async_receive_ping(self) -> None:
        class MockAsyncNetworkStream(AsyncNetworkStream):
            def __init__(self) -> None:
                self.connection = wsproto.connection.Connection(wsproto.connection.ConnectionType.SERVER)
                self.events_to_send = [
                    wsproto.events.Ping(b"SERVER_PING"),
                    wsproto.events.CloseConnection(1000),
                ]

            async def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
                try:
                    event = self.events_to_send.pop(0)
                    return self.connection.send(event)
                except IndexError:  # pragma: no cover
                    raise httpcore.ReadError()

            async def write(self, buffer: bytes, timeout: float | None = None) -> None:
                self.connection.receive_data(buffer)

            async def aclose(self) -> None:
                pass

        stream = MockAsyncNetworkStream()
        async with AsyncWebSocketSession(stream):
            await anyio.sleep(0.1)

        received_events = list(stream.connection.events())
        assert received_events == [
            wsproto.events.Pong(b"SERVER_PING"),
            wsproto.events.CloseConnection(1000, ""),
        ]

    async def test_async_receive_ping_with_buffered_messages(self) -> None:
        class MockAsyncNetworkStream(AsyncNetworkStream):
            def __init__(self) -> None:
                self.connection = wsproto.connection.Connection(wsproto.connection.ConnectionType.SERVER)
                self.events_to_send = [
                    wsproto.events.TextMessage("first"),
                    wsproto.events.Ping(b"first"),
                    wsproto.events.TextMessage("second"),
                    wsproto.events.Ping(b"second"),
                    wsproto.events.CloseConnection(1000),
                ]

            async def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
                try:
                    event = self.events_to_send.pop(0)
                    return self.connection.send(event)
                except IndexError:  # pragma: no cover
                    raise httpcore.ReadError()

            async def write(self, buffer: bytes, timeout: float | None = None) -> None:
                self.connection.receive_data(buffer)

            async def aclose(self) -> None:
                pass

        stream = MockAsyncNetworkStream()
        async with AsyncWebSocketSession(stream, queue_size=1, keepalive_ping_interval_seconds=None) as session:
            await anyio.wait_all_tasks_blocked()
            assert list(stream.connection.events()) == [wsproto.events.Pong(b"first")]
            assert await session.receive_text(timeout=1) == "first"

            await anyio.wait_all_tasks_blocked()
            assert list(stream.connection.events()) == [wsproto.events.Pong(b"second")]
            assert await session.receive_text(timeout=1) == "second"

        assert list(stream.connection.events()) == [wsproto.events.CloseConnection(1000, "")]

    async def test_receive_unsolicited_pong(self) -> None:
        class MockNetworkStream(NetworkStream):
            def __init__(self) -> None:
                self.connection = wsproto.connection.Connection(wsproto.connection.ConnectionType.SERVER)
                self.events_to_send = [
                    wsproto.events.Pong(b"UNSOLICITED"),
                    wsproto.events.TextMessage("SERVER_MESSAGE"),
                    wsproto.events.CloseConnection(1000),
                ]

            def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
                try:
                    event = self.events_to_send.pop(0)
                    return self.connection.send(event)
                except IndexError:  # pragma: no cover
                    raise httpcore.ReadError()

            def write(self, buffer: bytes, timeout: float | None = None) -> None:
                self.connection.receive_data(buffer)

            def close(self) -> None:
                pass

        stream = MockNetworkStream()
        with WebSocketSession(stream) as session:
            assert session.receive_text(timeout=1) == "SERVER_MESSAGE"

    async def test_async_receive_unsolicited_pong(self) -> None:
        class MockAsyncNetworkStream(AsyncNetworkStream):
            def __init__(self) -> None:
                self.connection = wsproto.connection.Connection(wsproto.connection.ConnectionType.SERVER)
                self.events_to_send = [
                    wsproto.events.Pong(b"UNSOLICITED"),
                    wsproto.events.TextMessage("SERVER_MESSAGE"),
                    wsproto.events.CloseConnection(1000),
                ]

            async def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
                try:
                    event = self.events_to_send.pop(0)
                    return self.connection.send(event)
                except IndexError:  # pragma: no cover
                    raise httpcore.ReadError()

            async def write(self, buffer: bytes, timeout: float | None = None) -> None:
                self.connection.receive_data(buffer)

            async def aclose(self) -> None:
                pass

        stream = MockAsyncNetworkStream()
        async with AsyncWebSocketSession(stream) as session:
            assert await session.receive_text(timeout=1) == "SERVER_MESSAGE"


@pytest.mark.anyio
class TestKeepalivePing:
    async def test_keepalive_ping(self) -> None:
        class MockNetworkStream(NetworkStream):
            def __init__(self) -> None:
                self.connection = wsproto.connection.Connection(wsproto.connection.ConnectionType.SERVER)
                self._should_close = False
                self.ping_received = 0
                self.ping_answered = 0
                self.events_to_send: queue.Queue[wsproto.events.Event] = queue.Queue()

            def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
                while not self._should_close:
                    try:
                        event = self.events_to_send.get_nowait()
                        self.ping_answered += 1
                        return self.connection.send(event)
                    except queue.Empty:
                        pass
                raise httpcore.ReadError()

            def write(self, buffer: bytes, timeout: float | None = None) -> None:
                self.connection.receive_data(buffer)
                for event in self.connection.events():
                    if isinstance(event, wsproto.events.Ping):
                        self.ping_received += 1
                        self.events_to_send.put(event.response())

            def close(self) -> None:
                self._should_close = True

        stream = MockNetworkStream()
        with WebSocketSession(
            stream,
            keepalive_ping_interval_seconds=0.1,
            keepalive_ping_timeout_seconds=0.1,
        ):
            await anyio.sleep(0.2)

        assert stream.ping_received >= 1
        assert stream.ping_answered >= 1

    def test_keepalive_ping_exits_when_closing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        read_started = threading.Event()
        closed = threading.Event()
        writes: list[bytes] = []

        class MockNetworkStream(NetworkStream):
            def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
                read_started.set()
                assert closed.wait(5)
                return b""

            def write(self, buffer: bytes, timeout: float | None = None) -> None:
                writes.append(buffer)

            def close(self) -> None:
                closed.set()

        session = WebSocketSession(MockNetworkStream(), keepalive_ping_interval_seconds=0)
        ping = session.ping

        def ping_while_closing(payload: bytes = b"") -> threading.Event:
            assert read_started.wait(5)
            session.close()
            return ping(payload)

        monkeypatch.setattr(session, "ping", ping_while_closing)
        with session:
            assert closed.wait(5)

        assert len(writes) == 1

    async def test_keepalive_ping_timeout(self) -> None:
        class MockNetworkStream(NetworkStream):
            def __init__(self) -> None:
                self.connection = wsproto.connection.Connection(wsproto.connection.ConnectionType.SERVER)
                self._should_close = False

            def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
                while not self._should_close:  # pragma: no cover
                    time.sleep(0.1)
                raise httpcore.ReadError()  # pragma: no cover

            def write(self, buffer: bytes, timeout: float | None = None) -> None:
                pass

            def close(self) -> None:
                self._should_close = True

        stream = MockNetworkStream()
        with pytest.raises(WebSocketNetworkError):
            with WebSocketSession(
                stream,
                keepalive_ping_interval_seconds=0.1,
                keepalive_ping_timeout_seconds=0.1,
            ) as websocket_session:
                websocket_session.receive()

    async def test_async_keepalive_ping(self) -> None:
        class MockAsyncNetworkStream(AsyncNetworkStream):
            def __init__(self) -> None:
                self.connection = wsproto.connection.Connection(wsproto.connection.ConnectionType.SERVER)
                self._should_close = False
                self.ping_received = 0
                self.ping_answered = 0
                (
                    self.send_events,
                    self.receive_events,
                ) = anyio.create_memory_object_stream[wsproto.events.Event]()

            async def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
                while not self._should_close:
                    try:
                        event = self.receive_events.receive_nowait()
                        self.ping_answered += 1
                        return self.connection.send(event)
                    except anyio.WouldBlock:
                        await anyio.sleep(0.1)
                raise httpcore.ReadError()  # pragma: no cover

            async def write(self, buffer: bytes, timeout: float | None = None) -> None:
                self.connection.receive_data(buffer)
                for event in self.connection.events():
                    if isinstance(event, wsproto.events.Ping):
                        self.ping_received += 1
                        await self.send_events.send(event.response())

            async def aclose(self) -> None:
                self._should_close = True
                await self.send_events.aclose()
                await self.receive_events.aclose()

        stream = MockAsyncNetworkStream()
        async with AsyncWebSocketSession(
            stream,
            keepalive_ping_interval_seconds=0.1,
            keepalive_ping_timeout_seconds=0.1,
        ):
            await anyio.sleep(0.3)

        assert stream.ping_received >= 1
        assert stream.ping_answered >= 1

    async def test_async_keepalive_ping_exits_when_closing(self) -> None:
        writes = 0

        class MockAsyncNetworkStream(AsyncNetworkStream):
            async def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
                return b""  # pragma: no cover

            async def write(self, buffer: bytes, timeout: float | None = None) -> None:
                nonlocal writes
                writes += 1  # pragma: no cover

            async def aclose(self) -> None: ...  # pragma: no cover

        session = AsyncWebSocketSession(MockAsyncNetworkStream(), keepalive_ping_interval_seconds=0.1)
        session.connection.send(wsproto.events.CloseConnection(1000))
        with anyio.fail_after(1):
            await session._background_keepalive_ping(0.01)

        assert writes == 0

    async def test_async_keepalive_ping_timeout(self) -> None:
        class MockAsyncNetworkStream(AsyncNetworkStream):
            def __init__(self) -> None:
                self.connection = wsproto.connection.Connection(wsproto.connection.ConnectionType.SERVER)
                self._should_close = False

            async def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
                while not self._should_close:  # pragma: no cover
                    await anyio.sleep(0.1)
                raise httpcore.ReadError()  # pragma: no cover

            async def write(self, buffer: bytes, timeout: float | None = None) -> None:
                pass

            async def aclose(self) -> None:
                self._should_close = True

        stream = MockAsyncNetworkStream()
        with pytest.RaisesGroup(WebSocketNetworkError):
            async with AsyncWebSocketSession(
                stream,
                keepalive_ping_interval_seconds=0.1,
                keepalive_ping_timeout_seconds=0.1,
            ) as websocket_session:
                await websocket_session.receive()


@pytest.mark.anyio
async def test_ping_pong(server_factory: ServerFactoryFixture) -> None:
    async def websocket_endpoint(websocket: WebSocket) -> None:
        await websocket.accept()
        try:
            await websocket.receive_text()
        except StarletteWebSocketDisconnect:
            pass

    with server_factory(websocket_endpoint) as socket:
        with httpx.Client(transport=httpx.HTTPTransport(uds=socket)) as client:
            with connect_ws("http://socket/ws", client) as ws:
                ping_callback = ws.ping()
                result = ping_callback.wait()
                assert result is True

        async with httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=socket)) as aclient:
            async with aconnect_ws("http://socket/ws", aclient) as aws:
                aping_callback = await aws.ping()
                await aping_callback.wait()
                assert aping_callback.is_set()


@pytest.mark.anyio
async def test_send_close(server_factory: ServerFactoryFixture, on_receive_message: MagicMock) -> None:
    async def websocket_endpoint(websocket: WebSocket) -> None:
        await websocket.accept()
        try:
            await websocket.receive_text()
        except StarletteWebSocketDisconnect as e:
            print(e)
            on_receive_message(e.code, e.reason)

    with server_factory(websocket_endpoint) as socket:
        with httpx.Client(transport=httpx.HTTPTransport(uds=socket)) as client:
            with connect_ws("http://socket/ws", client) as ws:
                ws.close(code=1001, reason="CLOSE_REASON")

        async with httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=socket)) as aclient:
            async with aconnect_ws("http://socket/ws", aclient) as aws:
                await aws.close(code=1001, reason="CLOSE_REASON")

    on_receive_message.assert_has_calls([call(1001, "CLOSE_REASON"), call(1001, "CLOSE_REASON")])


@pytest.mark.anyio
async def test_receive_close(server_factory: ServerFactoryFixture) -> None:
    async def websocket_endpoint(websocket: WebSocket) -> None:
        await websocket.accept()
        await websocket.close()

    with server_factory(websocket_endpoint) as socket:
        with httpx.Client(transport=httpx.HTTPTransport(uds=socket)) as client:
            with connect_ws("http://socket/ws", client) as ws:
                with pytest.raises(WebSocketDisconnect):
                    ws.receive()

        async with httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=socket)) as aclient:
            async with aconnect_ws("http://socket/ws", aclient) as aws:
                with pytest.raises(WebSocketDisconnect):
                    await aws.receive()


@pytest.mark.anyio
async def test_default_httpx_client() -> None:
    with patch.object(_api, "WebSocketClient") as mock_client:
        with connect_ws("http://socket/ws"):
            pass
    mock_client.return_value.connect.assert_called_once()
    httpx_client = mock_client.call_args[1]["client"]
    assert isinstance(httpx_client, httpx.Client)
    assert httpx_client.is_closed

    with patch.object(_api, "AsyncWebSocketClient") as mock_async_client:
        async with aconnect_ws("http://socket/ws"):
            pass
    mock_async_client.return_value.connect.assert_called_once()
    httpx_client = mock_async_client.call_args[1]["client"]
    assert isinstance(httpx_client, httpx.AsyncClient)
    assert httpx_client.is_closed


@pytest.mark.anyio
async def test_subprotocol_and_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["sec-websocket-protocol"] == "custom_protocol, unsupported_protocol"

        return httpx.Response(
            101,
            headers={"sec-websocket-protocol": "custom_protocol"},
            extensions={"network_stream": MagicMock(spec=NetworkStream)},
        )

    def async_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["sec-websocket-protocol"] == "custom_protocol, unsupported_protocol"

        return httpx.Response(
            101,
            headers={"sec-websocket-protocol": "custom_protocol"},
            extensions={"network_stream": MagicMock(spec=AsyncNetworkStream)},
        )

    with httpx.Client(base_url="http://localhost:8000", transport=httpx.MockTransport(handler)) as client:
        with connect_ws(
            "http://socket/ws",
            client,
            subprotocols=["custom_protocol", "unsupported_protocol"],
        ) as ws:
            assert isinstance(ws.response, httpx.Response)
            assert ws.subprotocol == "custom_protocol"
            assert ws.response.headers["sec-websocket-protocol"] == ws.subprotocol

    async with httpx.AsyncClient(
        base_url="http://localhost:8000", transport=httpx.MockTransport(async_handler)
    ) as aclient:
        async with aconnect_ws(
            "http://socket/ws",
            aclient,
            subprotocols=["custom_protocol", "unsupported_protocol"],
        ) as aws:
            assert isinstance(aws.response, httpx.Response)
            assert aws.subprotocol == "custom_protocol"
            assert aws.response.headers["sec-websocket-protocol"] == aws.subprotocol


@pytest.mark.anyio
async def test_threads_wont_hang(server_factory: ServerFactoryFixture) -> None:
    """
    Check that all threads spawned in WebSocketSession are properly terminated during
    a series of messages exchange. This used to be the cause of a memory leak in the
    connect_ws client, see https://github.com/frankie567/httpx-ws/issues/76.
    """

    async def websocket_endpoint(websocket: WebSocket) -> None:
        await websocket.accept()
        for _ in range(50):
            await websocket.send_text("SERVER_MESSAGE")
            await websocket.receive_text()
        await websocket.close()

    def session_threads() -> set[threading.Thread]:
        return set(threading.enumerate()) - threads_before

    def wait_for_session_threads(expected: int) -> None:
        for _ in range(100):
            if len(session_threads()) == expected:
                return
            time.sleep(0.05)  # pragma: no cover - only runs if the threads are still exiting
        assert len(session_threads()) == expected  # pragma: no cover

    with server_factory(websocket_endpoint) as socket:
        with httpx.Client(transport=httpx.HTTPTransport(uds=socket)) as client:
            threads_before = set(threading.enumerate())
            with connect_ws("http://socket/ws", client, keepalive_ping_interval_seconds=None) as ws:
                for _ in range(50):
                    ws.receive()
                    ws.send_text("CLIENT_MESSAGE")
                wait_for_session_threads(2)
            wait_for_session_threads(0)


@pytest.mark.anyio
async def test_exit_with_full_queue(server_factory: ServerFactoryFixture) -> None:
    """
    Check that exiting the session doesn't deadlock when the background receive
    thread is blocked on a full events queue.
    """

    async def websocket_endpoint(websocket: WebSocket) -> None:
        await websocket.accept()
        for _ in range(10):
            await websocket.send_text("SERVER_MESSAGE")
        try:
            await websocket.receive_text()
        except StarletteWebSocketDisconnect:
            pass

    with server_factory(websocket_endpoint) as socket:
        with httpx.Client(transport=httpx.HTTPTransport(uds=socket)) as client:
            with connect_ws("http://socket/ws", client, queue_size=1, keepalive_ping_interval_seconds=None) as ws:
                assert ws.receive_text() == "SERVER_MESSAGE"


@pytest.mark.skipif(sys.version_info < (3, 13), reason="`Queue.shutdown()` is new in Python 3.13")
@pytest.mark.anyio
async def test_receive_after_exit(server_factory: ServerFactoryFixture) -> None:  # pragma: no cover
    async def websocket_endpoint(websocket: WebSocket) -> None:
        await websocket.accept()
        try:
            await websocket.receive_text()
        except StarletteWebSocketDisconnect:
            pass

    with server_factory(websocket_endpoint) as socket:
        with httpx.Client(transport=httpx.HTTPTransport(uds=socket)) as client:
            with connect_ws("http://socket/ws", client, keepalive_ping_interval_seconds=None) as ws:
                pass
            with pytest.raises(WebSocketDisconnect):
                ws.receive(timeout=1)


@pytest.mark.anyio
async def test_concurrency_write(server_factory: ServerFactoryFixture) -> None:
    """
    Check that there is no error because of two tasks trying to write the stream at the
    same time. Typically, this is when a background ping tries to send a ping while the
    main task is sending a message.

    See: https://github.com/frankie567/httpx-ws/issues/29
    """

    async def websocket_endpoint(websocket: WebSocket) -> None:
        await websocket.accept()
        while True:
            message = await websocket.receive_text()
            await websocket.send_text(message)

    with server_factory(websocket_endpoint) as socket:
        # Added for completeness, but were not able to reproduce the issue with the sync client
        with httpx.Client(transport=httpx.HTTPTransport(uds=socket)) as client:
            with connect_ws("http://socket/ws", client) as ws:
                with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
                    for _ in range(10):
                        executor.submit(ws.send_text, "CLIENT_MESSAGE")

        async with httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=socket)) as aclient:
            async with aconnect_ws("http://socket/ws", aclient) as aws:
                async with anyio.create_task_group() as tg:
                    for _ in range(10):
                        tg.start_soon(aws.send_text, "CLIENT_MESSAGE")


@pytest.mark.anyio
async def test_client() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(101, extensions={"network_stream": MagicMock(spec=NetworkStream)})

    def async_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(101, extensions={"network_stream": MagicMock(spec=AsyncNetworkStream)})

    with httpx.Client(base_url="http://localhost:8000", transport=httpx.MockTransport(handler)) as client:
        ws_client = WebSocketClient(client)
        with ws_client.connect("http://socket/ws") as ws:
            assert isinstance(ws.response, httpx.Response)

    async with httpx.AsyncClient(
        base_url="http://localhost:8000", transport=httpx.MockTransport(async_handler)
    ) as aclient:
        async_ws_client = AsyncWebSocketClient(aclient)
        async with async_ws_client.connect("http://socket/ws") as aws:
            assert isinstance(aws.response, httpx.Response)
