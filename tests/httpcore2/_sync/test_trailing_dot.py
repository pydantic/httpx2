"""Trailing-dot FQDNs: keep the dot for DNS, strip it for TLS SNI (encode/httpcore#1063)."""

from __future__ import annotations

import ssl
import typing

import pytest

import httpcore2
from httpcore2 import (
    SOCKET_OPTION,
    MockBackend,
    MockStream,
    NetworkStream,
    Origin,
)


class RecordingAsyncStream(MockStream):
    def __init__(self, buffer: list[bytes]) -> None:
        super().__init__(buffer)
        self.written = b""
        self.start_tls_hostname: str | None = None

    def write(self, buffer: bytes, timeout: float | None = None) -> None:
        self.written += buffer

    def start_tls(
        self,
        ssl_context: ssl.SSLContext,
        server_hostname: str | None = None,
        timeout: float | None = None,
    ) -> NetworkStream:
        self.start_tls_hostname = server_hostname
        return self


class RecordingAsyncBackend(MockBackend):
    def __init__(self, buffer: list[bytes]) -> None:
        super().__init__(buffer)
        self.stream: RecordingAsyncStream | None = None
        self.connect_host: str | None = None

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: typing.Iterable[SOCKET_OPTION] | None = None,
    ) -> NetworkStream:
        self.connect_host = host
        self.stream = RecordingAsyncStream(list(self._buffer))
        return self.stream


RESPONSE = [b"HTTP/1.1 200 OK\r\n", b"Content-Length: 0\r\n", b"\r\n"]



def test_trailing_dot_kept_for_dns_stripped_for_sni() -> None:
    origin = Origin(b"https", b"myhost.internal.", 443)
    network_backend = RecordingAsyncBackend(RESPONSE)
    with httpcore2.HTTPConnection(origin=origin, network_backend=network_backend) as conn:
        with conn.stream("GET", "https://myhost.internal./") as response:
            response.read()

    assert network_backend.connect_host == "myhost.internal."
    assert network_backend.stream is not None
    assert network_backend.stream.start_tls_hostname == "myhost.internal"



def test_sni_hostname_extension_strips_trailing_dot() -> None:
    origin = Origin(b"https", b"example.com", 443)
    network_backend = RecordingAsyncBackend(RESPONSE)
    with httpcore2.HTTPConnection(origin=origin, network_backend=network_backend) as conn:
        with conn.stream(
            "GET", "https://example.com/", extensions={"sni_hostname": "myhost.internal."}
        ) as response:
            response.read()

    assert network_backend.stream is not None
    assert network_backend.stream.start_tls_hostname == "myhost.internal"



def test_socks5_trailing_dot_kept_for_connect_stripped_for_sni() -> None:
    network_backend = RecordingAsyncBackend(
        [
            # v5 NOAUTH
            b"\x05\x00",
            # v5 SUC RSV IP4 127.0.0.1:80
            b"\x05\x00\x00\x01\xff\x00\x00\x01\x00\x50",
            *RESPONSE,
        ]
    )
    with httpcore2.ConnectionPool(
        proxy=httpcore2.Proxy("socks5://localhost:8080/"),
        network_backend=network_backend,
    ) as pool:
        with pool.stream("GET", "https://myhost.internal./") as response:
            response.read()

    assert network_backend.stream is not None
    # SOCKS5 CONNECT with a domain name address: ATYP 0x03, length, name.
    assert b"\x03\x10myhost.internal.\x01\xbb" in network_backend.stream.written
    assert network_backend.stream.start_tls_hostname == "myhost.internal"
