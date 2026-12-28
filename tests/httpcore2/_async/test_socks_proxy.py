import pytest

import httpcore2

from .test_connection import NeedsRetryBackend


@pytest.mark.anyio
async def test_socks5_request() -> None:
    """
    Send an HTTP request via a SOCKS proxy.
    """
    network_backend = httpcore2.AsyncMockBackend(
        [
            # The initial socks CONNECT
            #   v5 NOAUTH
            b"\x05\x00",
            #   v5 SUC RSV IP4 127  .0  .0  .1     :80
            b"\x05\x00\x00\x01\xff\x00\x00\x01\x00\x50",
            # The actual response from the remote server
            b"HTTP/1.1 200 OK\r\n",
            b"Content-Type: plain/text\r\n",
            b"Content-Length: 13\r\n",
            b"\r\n",
            b"Hello, world!",
        ]
    )

    async with httpcore2.AsyncConnectionPool(
        proxy=httpcore2.Proxy("socks5://localhost:8080/"),
        network_backend=network_backend,
    ) as proxy:
        # Sending an initial request, which once complete will return to the pool, IDLE.
        async with proxy.stream("GET", "https://example.com/") as response:
            info = [repr(c) for c in proxy.connections]
            assert info == ["<AsyncSocks5Connection ['https://example.com:443', HTTP/1.1, ACTIVE, Request Count: 1]>"]
            await response.aread()

        assert response.status == 200
        assert response.content == b"Hello, world!"
        info = [repr(c) for c in proxy.connections]
        assert info == ["<AsyncSocks5Connection ['https://example.com:443', HTTP/1.1, IDLE, Request Count: 1]>"]
        assert proxy.connections[0].is_idle()
        assert proxy.connections[0].is_available()
        assert not proxy.connections[0].is_closed()

        # A connection on a tunneled proxy can only handle HTTPS requests to the same origin.
        assert not proxy.connections[0].can_handle_request(httpcore2.Origin(b"http", b"example.com", 80))
        assert not proxy.connections[0].can_handle_request(httpcore2.Origin(b"http", b"other.com", 80))
        assert proxy.connections[0].can_handle_request(httpcore2.Origin(b"https", b"example.com", 443))
        assert not proxy.connections[0].can_handle_request(httpcore2.Origin(b"https", b"other.com", 443))


@pytest.mark.anyio
async def test_authenticated_socks5_request() -> None:
    """
    Send an HTTP request via a SOCKS proxy.
    """
    network_backend = httpcore2.AsyncMockBackend(
        [
            # The initial socks CONNECT
            #   v5 USERNAME/PASSWORD
            b"\x05\x02",
            #   v1 VALID USERNAME/PASSWORD
            b"\x01\x00",
            #   v5 SUC RSV IP4 127  .0  .0  .1     :80
            b"\x05\x00\x00\x01\xff\x00\x00\x01\x00\x50",
            # The actual response from the remote server
            b"HTTP/1.1 200 OK\r\n",
            b"Content-Type: plain/text\r\n",
            b"Content-Length: 13\r\n",
            b"\r\n",
            b"Hello, world!",
        ]
    )

    async with httpcore2.AsyncConnectionPool(
        proxy=httpcore2.Proxy(
            url="socks5://localhost:8080/",
            auth=(b"username", b"password"),
        ),
        network_backend=network_backend,
    ) as proxy:
        # Sending an initial request, which once complete will return to the pool, IDLE.
        async with proxy.stream("GET", "https://example.com/") as response:
            info = [repr(c) for c in proxy.connections]
            assert info == ["<AsyncSocks5Connection ['https://example.com:443', HTTP/1.1, ACTIVE, Request Count: 1]>"]
            await response.aread()

        assert response.status == 200
        assert response.content == b"Hello, world!"
        info = [repr(c) for c in proxy.connections]
        assert info == ["<AsyncSocks5Connection ['https://example.com:443', HTTP/1.1, IDLE, Request Count: 1]>"]
        assert proxy.connections[0].is_idle()
        assert proxy.connections[0].is_available()
        assert not proxy.connections[0].is_closed()


@pytest.mark.anyio
@pytest.mark.parametrize(
    "connect_reply",
    [
        pytest.param(b"\x05\x00\x00\x01" + bytes(4) + b"\x00\x50", id="ipv4"),
        pytest.param(b"\x05\x00\x00\x04" + bytes(16) + b"\x00\x50", id="ipv6"),
        pytest.param(b"\x05\x00\x00\x03\x09localhost\x00\x50", id="domain"),
    ],
)
async def test_socks5_fragmented_replies(connect_reply: bytes) -> None:
    replies = b"\x05\x02" + b"\x01\x00" + connect_reply
    response = b"HTTP/1.1 200 OK\r\nContent-Length: 13\r\n\r\nHello, world!"
    proxy = httpcore2.Proxy("socks5://localhost:8080/", auth=(b"username", b"password"))
    network_backend = httpcore2.AsyncMockBackend([bytes([byte]) for byte in replies] + [response])
    async with httpcore2.AsyncConnectionPool(proxy=proxy, network_backend=network_backend) as pool:
        assert (await pool.request("GET", "https://example.com/")).content == b"Hello, world!"


@pytest.mark.anyio
async def test_socks5_request_connect_failed() -> None:
    """
    Attempt to send an HTTP request via a SOCKS proxy, resulting in a connect failure.
    """
    network_backend = httpcore2.AsyncMockBackend(
        [
            # The initial socks CONNECT
            #   v5 NOAUTH
            b"\x05\x00",
            #   v5  NO RSV IP4   0  .0  .0  .0     :00
            b"\x05\x05\x00\x01\x00\x00\x00\x00\x00\x00",
        ]
    )

    async with httpcore2.AsyncConnectionPool(
        proxy=httpcore2.Proxy("socks5://localhost:8080/"),
        network_backend=network_backend,
    ) as proxy:
        # Sending a request, which the proxy rejects
        with pytest.raises(httpcore2.ProxyError) as exc_info:
            await proxy.request("GET", "https://example.com/")
        assert str(exc_info.value) == "Proxy Server could not connect: Connection refused."

        assert not proxy.connections


@pytest.mark.anyio
async def test_socks5_request_failed_to_provide_auth() -> None:
    """
    Attempt to send an HTTP request via an authenticated SOCKS proxy,
    without providing authentication credentials.
    """
    network_backend = httpcore2.AsyncMockBackend(
        [
            #   v5 USERNAME/PASSWORD
            b"\x05\x02",
        ]
    )

    async with httpcore2.AsyncConnectionPool(
        proxy=httpcore2.Proxy("socks5://localhost:8080/"),
        network_backend=network_backend,
    ) as proxy:
        # Sending a request, which the proxy rejects
        with pytest.raises(httpcore2.ProxyError) as exc_info:
            await proxy.request("GET", "https://example.com/")
        assert (
            str(exc_info.value) == "Requested NO AUTHENTICATION REQUIRED from proxy server, but got USERNAME/PASSWORD."
        )

        assert not proxy.connections


@pytest.mark.anyio
async def test_socks5_request_incorrect_auth() -> None:
    """
    Attempt to send an HTTP request via an authenticated SOCKS proxy,
    with incorrect authentication credentials.
    """
    network_backend = httpcore2.AsyncMockBackend(
        [
            #   v5 USERNAME/PASSWORD
            b"\x05\x02",
            #   v1 INVALID USERNAME/PASSWORD
            b"\x01\x01",
        ]
    )

    async with httpcore2.AsyncConnectionPool(
        proxy=httpcore2.Proxy(
            url="socks5://localhost:8080/",
            auth=(b"invalid", b"invalid"),
        ),
        network_backend=network_backend,
    ) as proxy:
        # Sending a request, which the proxy rejects
        with pytest.raises(httpcore2.ProxyError) as exc_info:
            await proxy.request("GET", "https://example.com/")
        assert str(exc_info.value) == "Invalid username/password"

        assert not proxy.connections


@pytest.mark.anyio
async def test_socks5_request_retries() -> None:
    """
    The `retries` option is honored when connecting to a SOCKS proxy.
    """
    network_backend = NeedsRetryBackend(
        [
            # The initial socks CONNECT
            #   v5 NOAUTH
            b"\x05\x00",
            #   v5 SUC RSV IP4 127  .0  .0  .1     :80
            b"\x05\x00\x00\x01\xff\x00\x00\x01\x00\x50",
            # The actual response from the remote server
            b"HTTP/1.1 200 OK\r\n",
            b"Content-Type: plain/text\r\n",
            b"Content-Length: 13\r\n",
            b"\r\n",
            b"Hello, world!",
        ]
    )

    async with httpcore2.AsyncSOCKSProxy(
        proxy_url="socks5://localhost:8080/",
        retries=3,
        network_backend=network_backend,
    ) as proxy:
        response = await proxy.request("GET", "https://example.com/")
        assert response.status == 200
        assert response.content == b"Hello, world!"

    # Without retries the connect failure is raised.
    network_backend = NeedsRetryBackend([])
    async with httpcore2.AsyncSOCKSProxy(
        proxy_url="socks5://localhost:8080/",
        network_backend=network_backend,
    ) as proxy:
        with pytest.raises(httpcore2.ConnectError):
            await proxy.request("GET", "https://example.com/")


@pytest.mark.anyio
@pytest.mark.parametrize(
    "buffer",
    [
        pytest.param([], id="closed-before-auth-reply"),
        pytest.param([b"HTTP/1.1 400 Bad Request\r\n\r\n"], id="auth-reply-not-socks"),
        pytest.param([b"\x05\x80"], id="unassigned-auth-method"),
        pytest.param([b"\x05\x00"], id="closed-before-connect-reply"),
        pytest.param([b"\x05\x00", b"HTTP/1.1 400 Bad Request\r\n\r\n"], id="connect-reply-not-socks"),
        pytest.param([b"\x05\x00", b"\x05\x63\x00\x01\x00\x00\x00\x00\x00\x00"], id="unassigned-reply-code"),
    ],
)
async def test_socks5_malformed_reply(buffer: list[bytes]) -> None:
    proxy = httpcore2.Proxy("socks5://localhost:8080/")
    network_backend = httpcore2.AsyncMockBackend(buffer)
    async with httpcore2.AsyncConnectionPool(proxy=proxy, network_backend=network_backend) as pool:
        with pytest.raises(httpcore2.ProxyError, match="Malformed reply"):
            await pool.request("GET", "https://example.com/")
        assert not pool.connections


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("host", "port"),
    [pytest.param(b"a" * 256, 443, id="host"), pytest.param(b"example.com", 65536, id="port")],
)
async def test_socks5_address_too_large(host: bytes, port: int) -> None:
    proxy = httpcore2.Proxy("socks5://localhost:8080/")
    network_backend = httpcore2.AsyncMockBackend([b"\x05\x00"])
    async with httpcore2.AsyncConnectionPool(proxy=proxy, network_backend=network_backend) as pool:
        with pytest.raises(httpcore2.LocalProtocolError):
            await pool.request("GET", httpcore2.URL(scheme=b"https", host=host, port=port, target=b"/"))
        assert not pool.connections


@pytest.mark.anyio
async def test_socks5_credentials_too_large() -> None:
    proxy = httpcore2.Proxy("socks5://localhost:8080/", auth=(b"username", b"p" * 256))
    network_backend = httpcore2.AsyncMockBackend([b"\x05\x02"])
    async with httpcore2.AsyncConnectionPool(proxy=proxy, network_backend=network_backend) as pool:
        with pytest.raises(httpcore2.LocalProtocolError):
            await pool.request("GET", "https://example.com/")
        assert not pool.connections
