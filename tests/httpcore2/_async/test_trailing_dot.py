"""Trailing-dot FQDNs: keep the dot for DNS, strip it for TLS SNI (encode/httpcore#1063)."""

from __future__ import annotations

import ssl
import typing

import pytest

import httpcore2
from httpcore2 import (
    SOCKET_OPTION,
    AsyncMockBackend,
    AsyncMockStream,
    AsyncNetworkStream,
    Origin,
)


class RecordingAsyncStream(AsyncMockStream):
    def __init__(self, buffer: list[bytes]) -> None:
        super().__init__(buffer)
        self.written = b""
        self.start_tls_hostname: str | None = None

    async def write(self, buffer: bytes, timeout: float | None = None) -> None:
        self.written += buffer

    async def start_tls(
        self,
        ssl_context: ssl.SSLContext,
        server_hostname: str | None = None,
        timeout: float | None = None,
    ) -> AsyncNetworkStream:
        self.start_tls_hostname = server_hostname
        return self


class RecordingAsyncBackend(AsyncMockBackend):
    def __init__(self, buffer: list[bytes]) -> None:
        super().__init__(buffer)
        self.stream: RecordingAsyncStream | None = None
        self.connect_host: str | None = None

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: typing.Iterable[SOCKET_OPTION] | None = None,
    ) -> AsyncNetworkStream:
        self.connect_host = host
        self.stream = RecordingAsyncStream(list(self._buffer))
        return self.stream


RESPONSE = [b"HTTP/1.1 200 OK\r\n", b"Content-Length: 0\r\n", b"\r\n"]


@pytest.mark.anyio
async def test_trailing_dot_kept_for_dns_stripped_for_sni() -> None:
    origin = Origin(b"https", b"myhost.internal.", 443)
    network_backend = RecordingAsyncBackend(RESPONSE)
    async with httpcore2.AsyncHTTPConnection(origin=origin, network_backend=network_backend) as conn:
        async with conn.stream("GET", "https://myhost.internal./") as response:
            await response.aread()

    assert network_backend.connect_host == "myhost.internal."
    assert network_backend.stream is not None
    assert network_backend.stream.start_tls_hostname == "myhost.internal"


@pytest.mark.anyio
async def test_sni_hostname_extension_strips_trailing_dot() -> None:
    origin = Origin(b"https", b"example.com", 443)
    network_backend = RecordingAsyncBackend(RESPONSE)
    async with httpcore2.AsyncHTTPConnection(origin=origin, network_backend=network_backend) as conn:
        async with conn.stream(
            "GET", "https://example.com/", extensions={"sni_hostname": "myhost.internal."}
        ) as response:
            await response.aread()

    assert network_backend.stream is not None
    assert network_backend.stream.start_tls_hostname == "myhost.internal"


@pytest.mark.anyio
async def test_socks5_trailing_dot_kept_for_connect_stripped_for_sni() -> None:
    network_backend = RecordingAsyncBackend(
        [
            # v5 NOAUTH
            b"\x05\x00",
            # v5 SUC RSV IP4 127.0.0.1:80
            b"\x05\x00\x00\x01\xff\x00\x00\x01\x00\x50",
            *RESPONSE,
        ]
    )
    async with httpcore2.AsyncConnectionPool(
        proxy=httpcore2.Proxy("socks5://localhost:8080/"),
        network_backend=network_backend,
    ) as pool:
        async with pool.stream("GET", "https://myhost.internal./") as response:
            await response.aread()

    assert network_backend.stream is not None
    # SOCKS5 CONNECT with a domain name address: ATYP 0x03, length, name.
    assert b"\x03\x10myhost.internal.\x01\xbb" in network_backend.stream.written
    assert network_backend.stream.start_tls_hostname == "myhost.internal"
