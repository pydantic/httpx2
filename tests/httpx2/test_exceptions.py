from __future__ import annotations

import contextlib
import socket
import ssl
import threading
from collections.abc import Iterator
from typing import TYPE_CHECKING

import anyio
import pytest
import trustme

import httpcore2
import httpx2

if TYPE_CHECKING:
    from conftest import TestServer


def test_httpcore_all_exceptions_mapped() -> None:
    """
    All exception classes exposed by HTTPCore are properly mapped to an HTTPX-specific
    exception class.
    """
    expected_mapped_httpcore_exceptions = {
        value.__name__
        for _, value in vars(httpcore2).items()
        if isinstance(value, type) and issubclass(value, Exception) and value is not httpcore2.ConnectionNotAvailable
    }

    httpx_exceptions = {
        value.__name__ for _, value in vars(httpx2).items() if isinstance(value, type) and issubclass(value, Exception)
    }

    unmapped_exceptions = expected_mapped_httpcore_exceptions - httpx_exceptions

    if unmapped_exceptions:  # pragma: no cover
        pytest.fail(f"Unmapped httpcore exceptions: {unmapped_exceptions}")


def test_httpcore_exception_mapping(server: TestServer) -> None:
    """
    HTTPCore exception mapping works as expected.
    """
    impossible_port = 123456
    with pytest.raises(httpx2.ConnectError):
        httpx2.get(server.url.copy_with(port=impossible_port))

    with pytest.raises(httpx2.ReadTimeout):
        httpx2.get(
            server.url.copy_with(path="/slow_response"),
            timeout=httpx2.Timeout(5, read=0.01),
        )


def test_request_attribute() -> None:
    # Exception without request attribute
    exc = httpx2.ReadTimeout("Read operation timed out")
    with pytest.raises(RuntimeError):
        exc.request  # noqa: B018

    # Exception with request attribute
    request = httpx2.Request("GET", "https://www.example.com")
    exc = httpx2.ReadTimeout("Read operation timed out", request=request)
    assert exc.request == request


@pytest.fixture
def ragged_eof_tls_server(cert_authority: trustme.CA) -> Iterator[int]:
    server_context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    cert_authority.issue_cert("localhost").configure_cert(server_context)

    def serve() -> None:
        raw, _ = listener.accept()
        with server_context.wrap_socket(raw, server_side=True) as conn:
            # Ends the TCP stream without sending a TLS `close_notify`.
            conn.shutdown(socket.SHUT_WR)
            while conn.recv(65536):
                pass  # pragma: no cover

    with socket.create_server(("127.0.0.1", 0)) as listener:
        thread = threading.Thread(target=serve)
        thread.start()
        yield listener.getsockname()[1]
        thread.join()


@pytest.mark.anyio
async def test_anyio_write_after_ragged_tls_eof(cert_authority: trustme.CA, ragged_eof_tls_server: int) -> None:
    client_context = ssl.create_default_context()
    cert_authority.configure_trust(client_context)

    stream = await httpcore2.AnyIOBackend().connect_tcp("127.0.0.1", ragged_eof_tls_server)
    stream = await stream.start_tls(client_context, server_hostname="localhost")
    try:
        assert await stream.read(65536) == b""
        with pytest.raises(httpcore2.WriteError):
            await stream.write(b"GET / HTTP/1.1\r\n\r\n")
    finally:
        await stream.aclose()


@pytest.fixture
def corrupted_tls_record_server(cert_authority: trustme.CA) -> Iterator[int]:
    server_context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    cert_authority.issue_cert("localhost").configure_cert(server_context)

    def serve() -> None:
        raw, _ = listener.accept()
        with server_context.wrap_socket(raw, server_side=True) as conn:
            conn.recv(65536)
            # Bypass TLS framing so the client fails record decryption mid-read.
            socket.socket.sendall(conn, b"\x17\x03\x03\x00\x20" + b"\x00" * 32)

    with socket.create_server(("127.0.0.1", 0)) as listener:
        thread = threading.Thread(target=serve)
        thread.start()
        yield listener.getsockname()[1]
        thread.join()


@pytest.fixture
def tls_server(cert_authority: trustme.CA) -> Iterator[int]:
    server_context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    cert_authority.issue_cert("localhost").configure_cert(server_context)

    def serve() -> None:
        raw, _ = listener.accept()
        with contextlib.suppress(OSError), server_context.wrap_socket(raw, server_side=True) as conn:
            conn.recv(65536)

    with socket.create_server(("127.0.0.1", 0)) as listener:
        thread = threading.Thread(target=serve)
        thread.start()
        yield listener.getsockname()[1]
        thread.join()


@pytest.mark.anyio
async def test_anyio_write_maps_ssl_error(cert_authority: trustme.CA, tls_server: int) -> None:
    client_context = ssl.create_default_context()
    cert_authority.configure_trust(client_context)

    stream = await httpcore2.AnyIOBackend().connect_tcp("127.0.0.1", tls_server)
    stream = await stream.start_tls(client_context, server_hostname="localhost")
    try:
        ssl_object = stream.get_extra_info("ssl_object")
        with pytest.raises(ssl.SSLWantReadError):
            ssl_object.unwrap()
        with pytest.raises(httpcore2.WriteError) as exc_info:
            await stream.write(b"GET / HTTP/1.1\r\n\r\n")
        assert isinstance(exc_info.value.__cause__, ssl.SSLError)
    finally:
        await stream.aclose()


@pytest.mark.anyio
async def test_async_client_maps_mid_stream_ssl_error(
    cert_authority: trustme.CA, corrupted_tls_record_server: int
) -> None:
    client_context = ssl.create_default_context()
    cert_authority.configure_trust(client_context)

    async with httpx2.AsyncClient(verify=client_context) as client:
        with pytest.raises(httpx2.ReadError):
            await client.get(f"https://localhost:{corrupted_tls_record_server}/")


# More than the socket buffers hold, so that the write blocks until the server reads.
WRITE_SIZE = 16_000_000


@pytest.fixture
def post_handshake_auth_tls_server(cert_authority: trustme.CA) -> Iterator[tuple[int, threading.Event]]:
    server_context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    cert_authority.issue_cert("localhost").configure_cert(server_context)
    server_context.verify_mode = ssl.CERT_OPTIONAL
    start_reading = threading.Event()

    def serve() -> None:
        raw, _ = listener.accept()
        with contextlib.suppress(OSError), server_context.wrap_socket(raw, server_side=True) as conn:
            # The client has to answer the `CertificateRequest` from inside its next read.
            conn.verify_client_post_handshake()
            conn.sendall(b"ping")
            start_reading.wait()
            unread = WRITE_SIZE
            while unread and (chunk := conn.recv(65536)):
                unread -= len(chunk)
            conn.sendall(b"pong")

    with socket.create_server(("127.0.0.1", 0)) as listener:
        thread = threading.Thread(target=serve)
        thread.start()
        yield listener.getsockname()[1], start_reading
        start_reading.set()
        thread.join()


@pytest.mark.anyio
async def test_anyio_tls_read_sends_while_write_is_blocked(
    cert_authority: trustme.CA, post_handshake_auth_tls_server: tuple[int, threading.Event]
) -> None:
    port, start_reading = post_handshake_auth_tls_server
    client_context = ssl.create_default_context()
    cert_authority.configure_trust(client_context)
    client_context.post_handshake_auth = True
    received: list[bytes] = []

    async def read() -> None:
        received.append(await stream.read(65536))

    stream = await httpcore2.AnyIOBackend().connect_tcp("127.0.0.1", port)
    stream = await stream.start_tls(client_context, server_hostname="localhost")
    try:
        async with anyio.create_task_group() as task_group:
            task_group.start_soon(stream.write, b"x" * WRITE_SIZE)
            await anyio.wait_all_tasks_blocked()
            # The read has to send the TLS answer to the server while the write is still in progress.
            task_group.start_soon(read)
            await anyio.wait_all_tasks_blocked()
            start_reading.set()
        assert received == [b"ping"]
        assert await stream.read(65536) == b"pong"
    finally:
        await stream.aclose()


@pytest.mark.anyio
async def test_anyio_maps_busy_resource_error() -> None:
    # Over TLS a read can collide with a write that has to read, such as during a TLS 1.2 renegotiation.
    # Two reads and two writes on a plain stream collide in the same way.
    # The listener never accepts, so the first read and the first write stay blocked.
    with socket.create_server(("127.0.0.1", 0)) as listener:
        stream = await httpcore2.AnyIOBackend().connect_tcp("127.0.0.1", listener.getsockname()[1])
        try:
            async with anyio.create_task_group() as task_group:
                task_group.start_soon(stream.read, 65536)
                task_group.start_soon(stream.write, b"x" * WRITE_SIZE)
                await anyio.wait_all_tasks_blocked()
                with pytest.raises(httpcore2.ReadError) as read_exc_info:
                    await stream.read(65536)
                assert isinstance(read_exc_info.value.__cause__, anyio.BusyResourceError)
                with pytest.raises(httpcore2.WriteError) as write_exc_info:
                    await stream.write(b"x")
                assert isinstance(write_exc_info.value.__cause__, anyio.BusyResourceError)
                task_group.cancel_scope.cancel()
        finally:
            await stream.aclose()
