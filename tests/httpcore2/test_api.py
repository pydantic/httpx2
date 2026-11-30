import json
import sys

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


def test_fallback_classes_report_httpcore2_module(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in list(sys.modules):
        if name.split(".")[0] == "httpcore2":
            monkeypatch.delitem(sys.modules, name)
    monkeypatch.setitem(sys.modules, "h2", None)
    monkeypatch.setitem(sys.modules, "socksio", None)

    import httpcore2 as without_extras

    for name in without_extras.__all__:
        if name != "SOCKET_OPTION":
            assert getattr(without_extras, name).__module__ == "httpcore2"
