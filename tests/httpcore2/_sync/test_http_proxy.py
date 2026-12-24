import ssl
from collections.abc import Iterable
from typing import Any

import hpack
import hyperframe.frame
import pytest

from httpcore2 import (
    SOCKET_OPTION,
    ConnectionPool,
    HTTPProxy,
    MockBackend,
    MockStream,
    NetworkStream,
    ConnectError,
    Origin,
    Proxy,
    ProxyError,
)

from .test_connection import NeedsRetryBackend



def test_proxy_forwarding() -> None:
    """
    Send an HTTP request via a proxy.
    """
    network_backend = MockBackend(
        [
            b"HTTP/1.1 200 OK\r\n",
            b"Content-Type: plain/text\r\n",
            b"Content-Length: 13\r\n",
            b"\r\n",
            b"Hello, world!",
        ]
    )

    with ConnectionPool(
        proxy=Proxy("http://localhost:8080/"),
        max_connections=10,
        network_backend=network_backend,
    ) as proxy:
        # Sending an initial request, which once complete will return to the pool, IDLE.
        with proxy.stream("GET", "http://example.com/") as response:
            info = [repr(c) for c in proxy.connections]
            assert info == [
                "<ForwardHTTPConnection ['http://localhost:8080', HTTP/1.1, ACTIVE, Request Count: 1]>"
            ]
            response.read()

        assert response.status == 200
        assert response.content == b"Hello, world!"
        info = [repr(c) for c in proxy.connections]
        assert info == ["<ForwardHTTPConnection ['http://localhost:8080', HTTP/1.1, IDLE, Request Count: 1]>"]
        assert proxy.connections[0].is_idle()
        assert proxy.connections[0].is_available()
        assert not proxy.connections[0].is_closed()

        # A connection on a forwarding proxy can only handle HTTP requests to the same origin.
        assert proxy.connections[0].can_handle_request(Origin(b"http", b"example.com", 80))
        assert not proxy.connections[0].can_handle_request(Origin(b"http", b"other.com", 80))
        assert not proxy.connections[0].can_handle_request(Origin(b"https", b"example.com", 443))
        assert not proxy.connections[0].can_handle_request(Origin(b"https", b"other.com", 443))



def test_proxy_tunneling() -> None:
    """
    Send an HTTPS request via a proxy.
    """
    network_backend = MockBackend(
        [
            # The initial response to the proxy CONNECT
            b"HTTP/1.1 200 OK\r\n\r\n",
            # The actual response from the remote server
            b"HTTP/1.1 200 OK\r\n",
            b"Content-Type: plain/text\r\n",
            b"Content-Length: 13\r\n",
            b"\r\n",
            b"Hello, world!",
        ]
    )

    with ConnectionPool(
        proxy=Proxy("http://localhost:8080/"),
        network_backend=network_backend,
    ) as proxy:
        # Sending an initial request, which once complete will return to the pool, IDLE.
        with proxy.stream("GET", "https://example.com/") as response:
            info = [repr(c) for c in proxy.connections]
            assert info == [
                "<TunnelHTTPConnection ['https://example.com:443', HTTP/1.1, ACTIVE, Request Count: 1]>"
            ]
            response.read()

        assert response.status == 200
        assert response.content == b"Hello, world!"
        info = [repr(c) for c in proxy.connections]
        assert info == ["<TunnelHTTPConnection ['https://example.com:443', HTTP/1.1, IDLE, Request Count: 1]>"]
        assert proxy.connections[0].is_idle()
        assert proxy.connections[0].is_available()
        assert not proxy.connections[0].is_closed()

        # A connection on a tunneled proxy can only handle HTTPS requests to the same origin.
        assert not proxy.connections[0].can_handle_request(Origin(b"http", b"example.com", 80))
        assert not proxy.connections[0].can_handle_request(Origin(b"http", b"other.com", 80))
        assert proxy.connections[0].can_handle_request(Origin(b"https", b"example.com", 443))
        assert not proxy.connections[0].can_handle_request(Origin(b"https", b"other.com", 443))


# We need to adapt the mock backend here slightly in order to deal
# with the proxy case. We do not want the initial connection to the proxy
# to indicate an HTTP/2 connection, but we do want it to indicate HTTP/2
# once the SSL upgrade has taken place.
class HTTP1ThenHTTP2Stream(MockStream):
    def start_tls(
        self,
        ssl_context: ssl.SSLContext,
        server_hostname: str | None = None,
        timeout: float | None = None,
    ) -> NetworkStream:
        self._http2 = True
        return self


class HTTP1ThenHTTP2Backend(MockBackend):
    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[SOCKET_OPTION] | None = None,
    ) -> NetworkStream:
        return HTTP1ThenHTTP2Stream(list(self._buffer))



def test_proxy_tunneling_http2() -> None:
    """
    Send an HTTP/2 request via a proxy.
    """
    network_backend = HTTP1ThenHTTP2Backend(
        [
            # The initial response to the proxy CONNECT
            b"HTTP/1.1 200 OK\r\n\r\n",
            # The actual response from the remote server
            hyperframe.frame.SettingsFrame().serialize(),
            hyperframe.frame.HeadersFrame(
                stream_id=1,
                data=hpack.Encoder().encode(
                    [
                        (b":status", b"200"),
                        (b"content-type", b"plain/text"),
                    ]
                ),
                flags=["END_HEADERS"],
            ).serialize(),
            hyperframe.frame.DataFrame(stream_id=1, data=b"Hello, world!", flags=["END_STREAM"]).serialize(),
        ],
    )

    with ConnectionPool(
        proxy=Proxy("http://localhost:8080/"),
        network_backend=network_backend,
        http2=True,
    ) as proxy:
        # Sending an initial request, which once complete will return to the pool, IDLE.
        with proxy.stream("GET", "https://example.com/") as response:
            info = [repr(c) for c in proxy.connections]
            assert info == ["<TunnelHTTPConnection ['https://example.com:443', HTTP/2, ACTIVE, Request Count: 1]>"]
            response.read()

        assert response.status == 200
        assert response.content == b"Hello, world!"
        info = [repr(c) for c in proxy.connections]
        assert info == ["<TunnelHTTPConnection ['https://example.com:443', HTTP/2, IDLE, Request Count: 1]>"]
        assert proxy.connections[0].is_idle()
        assert proxy.connections[0].is_available()
        assert not proxy.connections[0].is_closed()

        # A connection on a tunneled proxy can only handle HTTPS requests to the same origin.
        assert not proxy.connections[0].can_handle_request(Origin(b"http", b"example.com", 80))
        assert not proxy.connections[0].can_handle_request(Origin(b"http", b"other.com", 80))
        assert proxy.connections[0].can_handle_request(Origin(b"https", b"example.com", 443))
        assert not proxy.connections[0].can_handle_request(Origin(b"https", b"other.com", 443))



def test_proxy_tunneling_with_403() -> None:
    """
    Send an HTTPS request via a proxy.
    """
    network_backend = MockBackend(
        [
            b"HTTP/1.1 403 Permission Denied\r\n\r\n",
        ]
    )

    with ConnectionPool(
        proxy=Proxy("http://localhost:8080/"),
        network_backend=network_backend,
    ) as proxy:
        with pytest.raises(ProxyError) as exc_info:
            proxy.request("GET", "https://example.com/")
        assert str(exc_info.value) == "403 Permission Denied"
        assert not proxy.connections


class FailingTLSStream(MockStream):
    def start_tls(
        self,
        ssl_context: ssl.SSLContext,
        server_hostname: str | None = None,
        timeout: float | None = None,
    ) -> NetworkStream:
        self.close()
        raise ConnectError("simulated TLS handshake failure")


class FailingTLSBackend(MockBackend):
    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[SOCKET_OPTION] | None = None,
    ) -> NetworkStream:
        return FailingTLSStream(list(self._buffer))



def test_proxy_tunneling_with_tls_failure() -> None:
    """
    Regression test for https://github.com/pydantic/httpx2/discussions/1175.

    A TLS handshake failure after a successful proxy CONNECT must not leave
    the tunnel connection in the pool. Otherwise every failure consumes a
    connection-pool slot, and once `max_connections` failures have
    accumulated, further requests raise `PoolTimeout` instead of the
    underlying `ConnectError`.
    """
    network_backend = FailingTLSBackend(
        [
            # The CONNECT itself succeeds; it's the subsequent TLS upgrade
            # over that tunnel that fails.
            b"HTTP/1.1 200 OK\r\n\r\n",
        ]
    )

    with ConnectionPool(
        proxy=Proxy("http://localhost:8080/"),
        max_connections=2,
        network_backend=network_backend,
    ) as proxy:
        for _ in range(3):
            with pytest.raises(ConnectError):
                proxy.request("GET", "https://example.com/")
            assert not proxy.connections


class FailingCloseStream(MockStream):
    def start_tls(
        self,
        ssl_context: ssl.SSLContext,
        server_hostname: str | None = None,
        timeout: float | None = None,
    ) -> NetworkStream:
        raise ConnectError("simulated TLS handshake failure")

    def close(self) -> None:
        # Simulate the cleanup close (triggered by the TLS failure above)
        # itself failing, e.g. because the socket was already reset.
        raise RuntimeError("simulated close failure")


class FailingCloseBackend(MockBackend):
    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[SOCKET_OPTION] | None = None,
    ) -> NetworkStream:
        return FailingCloseStream(list(self._buffer))



def test_proxy_tunneling_with_tls_failure_and_failing_close() -> None:
    """
    A failure while closing the tunnel connection after a TLS handshake
    failure must not mask the original ConnectError.
    """
    network_backend = FailingCloseBackend(
        [
            b"HTTP/1.1 200 OK\r\n\r\n",
        ]
    )

    with ConnectionPool(
        proxy=Proxy("http://localhost:8080/"),
        network_backend=network_backend,
    ) as proxy:
        with pytest.raises(ConnectError, match="simulated TLS handshake failure"):
            proxy.request("GET", "https://example.com/")



def test_proxy_tunneling_with_auth() -> None:
    """
    Send an authenticated HTTPS request via a proxy.
    """
    network_backend = MockBackend(
        [
            # The initial response to the proxy CONNECT
            b"HTTP/1.1 200 OK\r\n\r\n",
            # The actual response from the remote server
            b"HTTP/1.1 200 OK\r\n",
            b"Content-Type: plain/text\r\n",
            b"Content-Length: 13\r\n",
            b"\r\n",
            b"Hello, world!",
        ]
    )

    with ConnectionPool(
        proxy=Proxy(
            url="http://localhost:8080/",
            auth=("username", "password"),
        ),
        network_backend=network_backend,
    ) as proxy:
        response = proxy.request("GET", "https://example.com/")
        assert response.status == 200
        assert response.content == b"Hello, world!"



def test_proxy_forwarding_retries() -> None:
    """
    The `retries` option is honored when connecting to a forwarding proxy.
    """
    network_backend = NeedsRetryBackend(
        [
            b"HTTP/1.1 200 OK\r\n",
            b"Content-Type: plain/text\r\n",
            b"Content-Length: 13\r\n",
            b"\r\n",
            b"Hello, world!",
        ]
    )

    with ConnectionPool(
        proxy=Proxy("http://localhost:8080/"),
        retries=3,
        network_backend=network_backend,
    ) as proxy:
        response = proxy.request("GET", "http://example.com/")
        assert response.status == 200
        assert response.content == b"Hello, world!"



def test_proxy_tunneling_retries() -> None:
    """
    The `retries` option is honored when connecting to a tunneling proxy.
    """
    network_backend = NeedsRetryBackend(
        [
            # The initial response to the proxy CONNECT
            b"HTTP/1.1 200 OK\r\n\r\n",
            # The actual response from the remote server
            b"HTTP/1.1 200 OK\r\n",
            b"Content-Type: plain/text\r\n",
            b"Content-Length: 13\r\n",
            b"\r\n",
            b"Hello, world!",
        ]
    )

    with HTTPProxy(
        proxy_url="http://localhost:8080/",
        retries=3,
        network_backend=network_backend,
    ) as proxy:
        response = proxy.request("GET", "https://example.com/")
        assert response.status == 200
        assert response.content == b"Hello, world!"


def test_proxy_headers() -> None:
    proxy = Proxy(
        url="http://localhost:8080/",
        auth=("username", "password"),
    )
    assert proxy.headers == [(b"Proxy-Authorization", b"Basic dXNlcm5hbWU6cGFzc3dvcmQ=")]



@pytest.mark.parametrize(
    "method, target, forwarding_target",
    [
        ("GET", b"/custom^path", b"http://example.com/custom^path"),
        ("OPTIONS", b"*", b"*"),
        ("CONNECT", b"example.com:443", b"example.com:443"),
        ("GET", b"http://example.com/custom^path", b"http://example.com/custom^path"),
    ],
)
def test_proxy_forwarding_preserves_target_extension(
    method: str, target: bytes, forwarding_target: bytes
) -> None:
    events: dict[str, dict[str, Any]] = {}

    def trace(name: str, info: dict[str, Any]) -> None:
        events[name] = info

    network_backend = MockBackend([b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n"])
    extensions = {"target": target, "trace": trace}
    expected_extensions = extensions.copy()
    with ConnectionPool(proxy=Proxy("http://localhost:8080"), network_backend=network_backend) as pool:
        pool.request(method, "http://example.com/", extensions=extensions)

    request = events["http11.send_request_headers.started"]["request"]
    assert request.url.target == forwarding_target
    assert extensions == expected_extensions



def test_proxy_tunneling_preserves_target_extension() -> None:
    events: dict[str, list[dict[str, Any]]] = {}

    def trace(name: str, info: dict[str, Any]) -> None:
        events.setdefault(name, []).append(info)

    network_backend = MockBackend(
        [
            b"HTTP/1.1 200 Connection established\r\n\r\n",
            b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n",
        ]
    )
    extensions = {"target": b"/custom^path", "trace": trace}
    expected_extensions = extensions.copy()
    with ConnectionPool(proxy=Proxy("http://localhost:8080"), network_backend=network_backend) as pool:
        pool.request("GET", "https://example.com/", extensions=extensions)

    requests = [info["request"] for info in events["http11.send_request_headers.started"]]
    assert [(request.method, request.url.target) for request in requests] == [
        (b"CONNECT", b"example.com:443"),
        (b"GET", b"/custom^path"),
    ]
    assert extensions == expected_extensions



def test_proxy_forwarding_uses_proxy_tls_hostname() -> None:
    events: dict[str, dict[str, Any]] = {}

    def trace(name: str, info: dict[str, Any]) -> None:
        events[name] = info

    network_backend = MockBackend([b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nOK"])
    extensions = {"sni_hostname": "example.com", "trace": trace}
    expected_extensions = extensions.copy()
    with ConnectionPool(proxy=Proxy("https://localhost:8080"), network_backend=network_backend) as pool:
        pool.request("GET", "http://192.0.2.1/", extensions=extensions)

    assert events["connection.start_tls.started"]["server_hostname"] == "localhost"
    assert extensions == expected_extensions



@pytest.mark.parametrize(
    "sni_extensions, expected_hostname",
    [({}, "192.0.2.1"), ({"sni_hostname": "example.com"}, "example.com")],
)
def test_proxy_tunneling_respects_sni_hostname(sni_extensions: dict[str, str], expected_hostname: str) -> None:
    events: dict[str, dict[str, Any]] = {}

    def trace(name: str, info: dict[str, Any]) -> None:
        events[name] = info

    network_backend = MockBackend(
        [
            b"HTTP/1.1 200 Connection established\r\n\r\n",
            b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nOK",
        ]
    )
    extensions = {"trace": trace, **sni_extensions}
    expected_extensions = extensions.copy()
    with ConnectionPool(proxy=Proxy("https://localhost:8080"), network_backend=network_backend) as pool:
        pool.request("GET", "https://192.0.2.1/", extensions=extensions)

    assert events["connection.start_tls.started"]["server_hostname"] == "localhost"
    assert events["proxy.start_tls.started"]["server_hostname"] == expected_hostname
    assert extensions == expected_extensions
