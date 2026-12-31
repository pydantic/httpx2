from __future__ import annotations

import dataclasses
import platform
import ssl
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
import trustme

import httpx2

if TYPE_CHECKING:
    from conftest import TestServer


def test_load_ssl_config() -> None:
    context = httpx2.create_ssl_context()
    assert context.verify_mode == ssl.VerifyMode.CERT_REQUIRED
    assert context.check_hostname is True


def test_load_ssl_config_verify_non_existing_file() -> None:
    with pytest.raises(IOError):
        context = httpx2.create_ssl_context()
        context.load_verify_locations(cafile="/path/to/nowhere")


def test_load_ssl_config_cert_and_key(cert_pem_file: str, cert_private_key_file: str) -> None:
    context = httpx2.create_ssl_context()
    context.load_cert_chain(cert_pem_file, cert_private_key_file)
    assert context.verify_mode == ssl.VerifyMode.CERT_REQUIRED
    assert context.check_hostname is True


@pytest.mark.parametrize("password", [b"password", "password"])
def test_load_ssl_config_cert_and_encrypted_key(
    cert_pem_file: str, cert_encrypted_private_key_file: str, password: bytes | str
) -> None:
    context = httpx2.create_ssl_context()
    context.load_cert_chain(cert_pem_file, cert_encrypted_private_key_file, password)
    assert context.verify_mode == ssl.VerifyMode.CERT_REQUIRED
    assert context.check_hostname is True


def test_load_ssl_config_cert_and_key_invalid_password(
    cert_pem_file: str, cert_encrypted_private_key_file: str
) -> None:
    with pytest.raises(ssl.SSLError):
        context = httpx2.create_ssl_context()
        context.load_cert_chain(cert_pem_file, cert_encrypted_private_key_file, "password1")


def test_load_ssl_config_cert_without_key_raises(cert_pem_file: str) -> None:
    with pytest.raises(ssl.SSLError):
        context = httpx2.create_ssl_context()
        context.load_cert_chain(cert_pem_file)


def test_load_ssl_config_no_verify() -> None:
    context = httpx2.create_ssl_context(verify=False)
    assert context.verify_mode == ssl.VerifyMode.CERT_NONE
    assert context.check_hostname is False


@pytest.mark.parametrize("trust_env", [True, False])
def test_create_ssl_context_trust_env(
    trust_env: bool, cert_authority: trustme.CA, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ca_file = tmp_path / "ca.pem"
    cert_authority.cert_pem.write_to_path(str(ca_file))
    monkeypatch.setenv("SSL_CERT_FILE", str(ca_file))
    # `truststore`'s Windows and macOS contexts do not implement `get_ca_certs()`.
    monkeypatch.setattr(platform, "system", lambda: "Linux")

    context = httpx2.create_ssl_context(trust_env=trust_env)

    ca_der = ssl.PEM_cert_to_DER_cert(cert_authority.cert_pem.bytes().decode())
    assert (ca_der in context.get_ca_certs(binary_form=True)) is trust_env


def test_default_ssl_context_linux_verify_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)
    monkeypatch.setattr(platform, "system", lambda: "Linux")

    context = httpx2.create_ssl_context()

    expected = sys.version_info >= (3, 13)
    assert bool(context.verify_flags & ssl.VERIFY_X509_PARTIAL_CHAIN) is expected
    assert bool(context.verify_flags & ssl.VERIFY_X509_STRICT) is expected


def test_create_ssl_context_verify_str(cert_pem_file: str) -> None:
    with pytest.warns(DeprecationWarning, match="`verify=<str>` is deprecated"):
        context = httpx2.create_ssl_context(verify=cert_pem_file)
    assert context.verify_mode == ssl.VerifyMode.CERT_REQUIRED


def test_create_ssl_context_verify_str_with_cert_raises(cert_pem_file: str, cert_private_key_file: str) -> None:
    with pytest.raises(TypeError, match="cannot be combined with `cert=...`"):
        httpx2.create_ssl_context(verify=cert_pem_file, cert=(cert_pem_file, cert_private_key_file))


def test_SSLContext_with_get_request(server: TestServer, cert_pem_file: str) -> None:
    context = httpx2.create_ssl_context()
    context.load_verify_locations(cert_pem_file)
    response = httpx2.get(server.url, verify=context)
    assert response.status_code == 200


def test_limits_repr() -> None:
    limits = httpx2.Limits(max_connections=100)
    expected = "Limits(max_connections=100, max_keepalive_connections=None, keepalive_expiry=5.0)"
    assert repr(limits) == expected


def test_limits_eq() -> None:
    limits = httpx2.Limits(max_connections=100)
    assert limits == httpx2.Limits(max_connections=100)


def test_limits_frozen_and_replace() -> None:
    assert httpx2.DEFAULT_LIMITS == httpx2.Limits(
        max_connections=100,
        max_keepalive_connections=20,
        keepalive_expiry=5.0,
    )
    assert hash(httpx2.DEFAULT_LIMITS) == hash(
        httpx2.Limits(max_connections=100, max_keepalive_connections=20, keepalive_expiry=5.0)
    )
    assert dataclasses.replace(httpx2.DEFAULT_LIMITS, keepalive_expiry=30.0) == httpx2.Limits(
        max_connections=100,
        max_keepalive_connections=20,
        keepalive_expiry=30.0,
    )
    with pytest.raises(dataclasses.FrozenInstanceError):
        httpx2.DEFAULT_LIMITS.max_connections = 50  # type: ignore[misc]


def test_timeout_eq() -> None:
    timeout = httpx2.Timeout(timeout=5.0)
    assert timeout == httpx2.Timeout(timeout=5.0)


def test_timeout_frozen_and_replace() -> None:
    assert httpx2.DEFAULT_TIMEOUT == httpx2.Timeout(timeout=5.0)
    assert hash(httpx2.DEFAULT_TIMEOUT) == hash(httpx2.Timeout(timeout=5.0))
    assert dataclasses.replace(httpx2.DEFAULT_TIMEOUT, read=30.0) == httpx2.Timeout(5.0, read=30.0)
    with pytest.raises(dataclasses.FrozenInstanceError):
        httpx2.DEFAULT_TIMEOUT.read = 30.0  # type: ignore[misc]


def test_timeout_all_parameters_set() -> None:
    timeout = httpx2.Timeout(connect=5.0, read=5.0, write=5.0, pool=5.0)
    assert timeout == httpx2.Timeout(timeout=5.0)


def test_timeout_from_nothing() -> None:
    timeout = httpx2.Timeout(None)
    assert timeout.connect is None
    assert timeout.read is None
    assert timeout.write is None
    assert timeout.pool is None


def test_timeout_from_none() -> None:
    timeout = httpx2.Timeout(timeout=None)
    assert timeout == httpx2.Timeout(None)


def test_timeout_from_one_none_value() -> None:
    timeout = httpx2.Timeout(None, read=None)
    assert timeout == httpx2.Timeout(None)


def test_timeout_from_one_value() -> None:
    timeout = httpx2.Timeout(None, read=5.0)
    assert timeout == httpx2.Timeout(timeout=(None, 5.0, None, None))


def test_timeout_from_one_value_and_default() -> None:
    timeout = httpx2.Timeout(5.0, pool=60.0)
    assert timeout == httpx2.Timeout(timeout=(5.0, 5.0, 5.0, 60.0))


def test_timeout_missing_default() -> None:
    with pytest.raises(ValueError):
        httpx2.Timeout(pool=60.0)


def test_timeout_from_unsupported_type() -> None:
    with pytest.raises(TypeError, match="got <class 'object'>"):
        httpx2.Timeout(object())  # type: ignore[arg-type]


def test_timeout_from_tuple() -> None:
    timeout = httpx2.Timeout(timeout=(5.0, 5.0, 5.0, 5.0))
    assert timeout == httpx2.Timeout(timeout=5.0)


def test_timeout_from_config_instance() -> None:
    timeout = httpx2.Timeout(timeout=5.0)
    assert httpx2.Timeout(timeout) == httpx2.Timeout(timeout=5.0)


def test_timeout_repr() -> None:
    timeout = httpx2.Timeout(timeout=5.0)
    assert repr(timeout) == "Timeout(timeout=5.0)"

    timeout = httpx2.Timeout(None, read=5.0)
    assert repr(timeout) == "Timeout(connect=None, read=5.0, write=None, pool=None)"


def test_proxy_from_url() -> None:
    proxy = httpx2.Proxy("https://example.com")

    assert str(proxy.url) == "https://example.com"
    assert proxy.auth is None
    assert proxy.headers == {}
    assert repr(proxy) == "Proxy('https://example.com')"


def test_proxy_with_auth_from_url() -> None:
    proxy = httpx2.Proxy("https://username:password@example.com")

    assert str(proxy.url) == "https://example.com"
    assert proxy.auth == ("username", "password")
    assert proxy.headers == {}
    assert repr(proxy) == "Proxy('https://example.com', auth=('username', '********'))"


def test_proxy_with_headers() -> None:
    headers = {"Proxy-Authorization": "Bearer secret", "X-Custom": "value"}
    proxy = httpx2.Proxy("https://example.com", headers=headers)

    assert proxy.headers == headers
    assert (
        repr(proxy) == "Proxy('https://example.com', headers={'proxy-authorization': '[secure]', 'x-custom': 'value'})"
    )


def test_invalid_proxy_scheme() -> None:
    with pytest.raises(ValueError):
        httpx2.Proxy("invalid://example.com")
