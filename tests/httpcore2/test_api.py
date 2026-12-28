import json
import sys
from collections.abc import Iterable

import anyio
import anyio.abc
import pytest
from pytest_httpbin.serve import Server

import httpcore2


def test_request(httpbin: Server) -> None:
    response = httpcore2.request("GET", httpbin.url)
    assert response.status == 200


def test_stream(httpbin: Server) -> None:
    with httpcore2.stream("GET", httpbin.url) as response:
        assert response.status == 200


def test_request_with_content(httpbin: Server) -> None:
    url = f"{httpbin.url}/post"
    response = httpcore2.request("POST", url, content=b'{"hello":"world"}')
    assert response.status == 200
    assert json.loads(response.content)["json"] == {"hello": "world"}


def test_public_names_report_httpcore2_module() -> None:
    for name in httpcore2.__all__:
        if name != "SOCKET_OPTION":
            assert getattr(httpcore2, name).__module__ == "httpcore2"


@pytest.mark.anyio
async def test_auto_backend_subclass(httpbin: Server) -> None:
    connected: list[tuple[str, int]] = []

    class RecordingAutoBackend(httpcore2.AutoBackend):
        async def connect_tcp(
            self,
            host: str,
            port: int,
            timeout: float | None = None,
            local_address: str | None = None,
            socket_options: Iterable[httpcore2.SOCKET_OPTION] | None = None,
        ) -> httpcore2.AsyncNetworkStream:
            connected.append((host, port))
            return await super().connect_tcp(
                host=host,
                port=port,
                timeout=timeout,
                local_address=local_address,
                socket_options=socket_options,
            )

    async with httpcore2.AsyncConnectionPool(network_backend=RecordingAutoBackend()) as pool:
        response = await pool.request("GET", httpbin.url)
        assert response.status == 200
        assert connected == [(httpbin.host, httpbin.port)]


@pytest.fixture
def unloaded_httpcore2(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in list(sys.modules):
        if name.split(".")[0] == "httpcore2":
            monkeypatch.delitem(sys.modules, name)


def test_fallback_classes_report_httpcore2_module(unloaded_httpcore2: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "h2", None)
    monkeypatch.setitem(sys.modules, "socksio", None)

    import httpcore2 as without_extras

    for name in without_extras.__all__:
        if name != "SOCKET_OPTION":
            assert getattr(without_extras, name).__module__ == "httpcore2"


if sys.version_info >= (3, 15):  # pragma: no cover - lazy imports are new in Python 3.15

    def test_public_names_report_httpcore2_module_with_lazy_imports(unloaded_httpcore2: None) -> None:
        previous = sys.get_lazy_imports()
        sys.set_lazy_imports("all")
        try:
            import httpcore2 as lazy

            for name in lazy.__all__:
                if name != "SOCKET_OPTION":
                    assert getattr(lazy, name).__module__ == "httpcore2"
        finally:
            sys.set_lazy_imports(previous)


@pytest.mark.anyio
async def test_cancelled_tls_handshake_closes_connection() -> None:
    client_hello_received = anyio.Event()
    closed = anyio.Event()

    async def never_answer(stream: anyio.abc.SocketStream) -> None:
        async with stream:
            await stream.receive()
            client_hello_received.set()
            with pytest.raises((anyio.EndOfStream, anyio.BrokenResourceError)):
                await stream.receive()
            closed.set()

    async with await anyio.create_tcp_listener(local_host="127.0.0.1") as listener:
        port = listener.extra(anyio.abc.SocketAttribute.local_port)
        async with anyio.create_task_group() as server, httpcore2.AsyncConnectionPool() as pool:
            server.start_soon(listener.serve, never_answer)
            async with anyio.create_task_group() as client:
                client.start_soon(pool.request, "GET", f"https://127.0.0.1:{port}/")
                await client_hello_received.wait()
                client.cancel_scope.cancel()
            with anyio.fail_after(5):
                await closed.wait()
            server.cancel_scope.cancel()
