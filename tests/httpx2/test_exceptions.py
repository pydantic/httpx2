from __future__ import annotations

import contextlib
import copy
import pickle
import socket
import ssl
import threading
from collections.abc import Callable, Iterator
from typing import TYPE_CHECKING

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


def test_http_status_error_pickle_and_copy() -> None:
    request = httpx2.Request("GET", "https://www.example.com")
    exc = httpx2.HTTPStatusError("Not found", request=request, response=httpx2.Response(404, request=request))

    unpickled = pickle.loads(pickle.dumps(exc))

    assert isinstance(unpickled, httpx2.HTTPStatusError)
    assert str(unpickled) == "Not found"
    assert unpickled.request.url == request.url
    assert unpickled.response.status_code == 404
    assert copy.copy(exc).response is exc.response


@pytest.mark.parametrize(
    "exc_class", [httpx2.StreamConsumed, httpx2.StreamClosed, httpx2.ResponseNotRead, httpx2.RequestNotRead]
)
def test_stream_error_pickle(exc_class: Callable[[], httpx2.StreamError]) -> None:
    exc = exc_class()

    unpickled = pickle.loads(pickle.dumps(exc))

    assert type(unpickled) is exc_class
    assert str(unpickled) == str(exc)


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
