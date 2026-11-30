import json
import subprocess
import sys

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


def test_fallback_classes_report_httpcore2_module() -> None:
    code = (
        "import sys; sys.modules['h2'] = sys.modules['socksio'] = None; import httpcore2; "
        "assert all(getattr(httpcore2, n).__module__ == 'httpcore2' for n in httpcore2.__all__ if n != 'SOCKET_OPTION')"
    )
    assert subprocess.run([sys.executable, "-c", code], capture_output=True).returncode == 0
