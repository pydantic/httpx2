from __future__ import annotations

import datetime
import gzip
import json
import pickle
from collections.abc import AsyncIterator, Iterator

import anyio
import chardet
import pytest

import httpx2


class StreamingBody:
    def __iter__(self) -> Iterator[bytes]:
        yield b"Hello, "
        yield b"world!"


def streaming_body() -> Iterator[bytes]:
    yield b"Hello, "
    yield b"world!"


async def async_streaming_body() -> AsyncIterator[bytes]:
    yield b"Hello, "
    yield b"world!"


def autodetect(content: bytes) -> str | None:
    return chardet.detect(content).get("encoding")


def test_response() -> None:
    response = httpx2.Response(
        200,
        content=b"Hello, world!",
        request=httpx2.Request("GET", "https://example.org"),
    )

    assert response.status_code == 200
    assert response.reason_phrase == "OK"
    assert response.text == "Hello, world!"
    assert response.request.method == "GET"
    assert response.request.url == "https://example.org"
    assert not response.is_error


def test_response_content() -> None:
    response = httpx2.Response(200, content="Hello, world!")

    assert response.status_code == 200
    assert response.reason_phrase == "OK"
    assert response.text == "Hello, world!"
    assert response.headers == {"Content-Length": "13"}


def test_response_text() -> None:
    response = httpx2.Response(200, text="Hello, world!")

    assert response.status_code == 200
    assert response.reason_phrase == "OK"
    assert response.text == "Hello, world!"
    assert response.headers == {
        "Content-Length": "13",
        "Content-Type": "text/plain; charset=utf-8",
    }


def test_response_html() -> None:
    response = httpx2.Response(200, html="<html><body>Hello, world!</html></body>")

    assert response.status_code == 200
    assert response.reason_phrase == "OK"
    assert response.text == "<html><body>Hello, world!</html></body>"
    assert response.headers == {
        "Content-Length": "39",
        "Content-Type": "text/html; charset=utf-8",
    }


def test_response_json() -> None:
    response = httpx2.Response(200, json={"hello": "world"})

    assert response.status_code == 200
    assert response.reason_phrase == "OK"
    assert str(response.json()) == "{'hello': 'world'}"
    assert response.headers == {
        "Content-Length": "17",
        "Content-Type": "application/json",
    }


def test_raise_for_status() -> None:
    request = httpx2.Request("GET", "https://example.org")

    # 2xx status codes are not an error.
    response = httpx2.Response(200, request=request)
    response.raise_for_status()

    # 1xx status codes are informational responses.
    response = httpx2.Response(101, request=request)
    assert response.is_informational
    with pytest.raises(httpx2.HTTPStatusError) as exc_info:
        response.raise_for_status()
    assert str(exc_info.value) == (
        "Informational response '101 Switching Protocols' for url 'https://example.org'\n"
        "For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/101"
    )

    # 3xx status codes are redirections.
    headers = {"location": "https://other.org"}
    response = httpx2.Response(303, headers=headers, request=request)
    assert response.is_redirect
    with pytest.raises(httpx2.HTTPStatusError) as exc_info:
        response.raise_for_status()
    assert str(exc_info.value) == (
        "Redirect response '303 See Other' for url 'https://example.org'\n"
        "Redirect location: 'https://other.org'\n"
        "For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/303"
    )

    # 4xx status codes are a client error.
    response = httpx2.Response(403, request=request)
    assert response.is_client_error
    assert response.is_error
    with pytest.raises(httpx2.HTTPStatusError) as exc_info:
        response.raise_for_status()
    assert str(exc_info.value) == (
        "Client error '403 Forbidden' for url 'https://example.org'\n"
        "For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/403"
    )

    # 5xx status codes are a server error.
    response = httpx2.Response(500, request=request)
    assert response.is_server_error
    assert response.is_error
    with pytest.raises(httpx2.HTTPStatusError) as exc_info:
        response.raise_for_status()
    assert str(exc_info.value) == (
        "Server error '500 Internal Server Error' for url 'https://example.org'\n"
        "For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/500"
    )

    # Calling .raise_for_status without setting a request instance is
    # not valid. Should raise a runtime error.
    response = httpx2.Response(200)
    with pytest.raises(RuntimeError):
        response.raise_for_status()


def test_response_repr() -> None:
    response = httpx2.Response(
        200,
        content=b"Hello, world!",
    )
    assert repr(response) == "<Response [200 OK]>"


def test_response_content_type_encoding() -> None:
    """
    Use the charset encoding in the Content-Type header if possible.
    """
    headers = {"Content-Type": "text-plain; charset=latin-1"}
    content = "Latin 1: ÿ".encode("latin-1")
    response = httpx2.Response(
        200,
        content=content,
        headers=headers,
    )
    assert response.text == "Latin 1: ÿ"
    assert response.encoding == "latin-1"


def test_response_default_to_utf8_encoding() -> None:
    """
    Default to utf-8 encoding if there is no Content-Type header.
    """
    content = "おはようございます。".encode()
    response = httpx2.Response(
        200,
        content=content,
    )
    assert response.text == "おはようございます。"
    assert response.encoding == "utf-8"


def test_response_fallback_to_utf8_encoding() -> None:
    """
    Fallback to utf-8 if we get an invalid charset in the Content-Type header.
    """
    headers = {"Content-Type": "text-plain; charset=invalid-codec-name"}
    content = "おはようございます。".encode()
    response = httpx2.Response(
        200,
        content=content,
        headers=headers,
    )
    assert response.text == "おはようございます。"
    assert response.encoding == "utf-8"


def test_response_no_charset_with_ascii_content() -> None:
    """
    A response with ascii encoded content should decode correctly,
    even with no charset specified.
    """
    content = b"Hello, world!"
    headers = {"Content-Type": "text/plain"}
    response = httpx2.Response(
        200,
        content=content,
        headers=headers,
    )
    assert response.status_code == 200
    assert response.encoding == "utf-8"
    assert response.text == "Hello, world!"


def test_response_no_charset_with_utf8_content() -> None:
    """
    A response with UTF-8 encoded content should decode correctly,
    even with no charset specified.
    """
    content = "Unicode Snowman: ☃".encode()
    headers = {"Content-Type": "text/plain"}
    response = httpx2.Response(
        200,
        content=content,
        headers=headers,
    )
    assert response.text == "Unicode Snowman: ☃"
    assert response.encoding == "utf-8"


def test_response_no_charset_with_iso_8859_1_content() -> None:
    """
    A response with ISO 8859-1 encoded content should decode correctly,
    even with no charset specified, if autodetect is enabled.
    """
    content = "Accented: Österreich abcdefghijklmnopqrstuzwxyz".encode("iso-8859-1")
    headers = {"Content-Type": "text/plain"}
    response = httpx2.Response(200, content=content, headers=headers, default_encoding=autodetect)
    assert response.text == "Accented: Österreich abcdefghijklmnopqrstuzwxyz"
    assert response.charset_encoding is None


def test_response_no_charset_with_cp_1252_content() -> None:
    """
    A response with Windows 1252 encoded content should decode correctly,
    even with no charset specified, if autodetect is enabled.
    """
    text = "Non-seulement Despréaux ne se trompait pas — mais de tous les écrivains que la France a produits."
    content = text.encode("cp1252")
    headers = {"Content-Type": "text/plain"}
    response = httpx2.Response(200, content=content, headers=headers, default_encoding=autodetect)
    assert response.text == text
    assert response.charset_encoding is None


def test_response_non_text_encoding() -> None:
    """
    Default to attempting utf-8 encoding for non-text content-type headers.
    """
    headers = {"Content-Type": "image/png"}
    response = httpx2.Response(
        200,
        content=b"xyz",
        headers=headers,
    )
    assert response.text == "xyz"
    assert response.encoding == "utf-8"


def test_response_set_explicit_encoding() -> None:
    headers = {"Content-Type": "text-plain; charset=utf-8"}  # Deliberately incorrect charset
    response = httpx2.Response(
        200,
        content="Latin 1: ÿ".encode("latin-1"),
        headers=headers,
    )
    response.encoding = "latin-1"
    assert response.text == "Latin 1: ÿ"
    assert response.encoding == "latin-1"


def test_response_force_encoding() -> None:
    response = httpx2.Response(
        200,
        content="Snowman: ☃".encode(),
    )
    response.encoding = "iso-8859-1"
    assert response.status_code == 200
    assert response.reason_phrase == "OK"
    assert response.text == "Snowman: â\x98\x83"
    assert response.encoding == "iso-8859-1"


def test_response_force_encoding_after_text_accessed() -> None:
    response = httpx2.Response(
        200,
        content=b"Hello, world!",
    )
    assert response.status_code == 200
    assert response.reason_phrase == "OK"
    assert response.text == "Hello, world!"
    assert response.encoding == "utf-8"

    with pytest.raises(ValueError):
        response.encoding = "UTF8"

    with pytest.raises(ValueError):
        response.encoding = "iso-8859-1"


def test_read() -> None:
    response = httpx2.Response(
        200,
        content=b"Hello, world!",
    )

    assert response.status_code == 200
    assert response.text == "Hello, world!"
    assert response.encoding == "utf-8"
    assert response.is_closed

    content = response.read()

    assert content == b"Hello, world!"
    assert response.content == b"Hello, world!"
    assert response.is_closed


def test_empty_read() -> None:
    response = httpx2.Response(200)

    assert response.status_code == 200
    assert response.text == ""
    assert response.encoding == "utf-8"
    assert response.is_closed

    content = response.read()

    assert content == b""
    assert response.content == b""
    assert response.is_closed


@pytest.mark.anyio
async def test_aread() -> None:
    response = httpx2.Response(
        200,
        content=b"Hello, world!",
    )

    assert response.status_code == 200
    assert response.text == "Hello, world!"
    assert response.encoding == "utf-8"
    assert response.is_closed

    content = await response.aread()

    assert content == b"Hello, world!"
    assert response.content == b"Hello, world!"
    assert response.is_closed


@pytest.mark.anyio
async def test_empty_aread() -> None:
    response = httpx2.Response(200)

    assert response.status_code == 200
    assert response.text == ""
    assert response.encoding == "utf-8"
    assert response.is_closed

    content = await response.aread()

    assert content == b""
    assert response.content == b""
    assert response.is_closed


def test_iter_raw() -> None:
    response = httpx2.Response(
        200,
        content=streaming_body(),
    )

    raw = b""
    for part in response.iter_raw():
        raw += part
    assert raw == b"Hello, world!"


def test_iter_raw_with_chunksize() -> None:
    response = httpx2.Response(200, content=streaming_body())
    parts = list(response.iter_raw(chunk_size=5))
    assert parts == [b"Hello", b", wor", b"ld!"]

    response = httpx2.Response(200, content=streaming_body())
    parts = list(response.iter_raw(chunk_size=7))
    assert parts == [b"Hello, ", b"world!"]

    response = httpx2.Response(200, content=streaming_body())
    parts = list(response.iter_raw(chunk_size=13))
    assert parts == [b"Hello, world!"]

    response = httpx2.Response(200, content=streaming_body())
    parts = list(response.iter_raw(chunk_size=20))
    assert parts == [b"Hello, world!"]


def test_iter_raw_doesnt_return_empty_chunks() -> None:
    def streaming_body_with_empty_chunks() -> Iterator[bytes]:
        yield b"Hello, "
        yield b""
        yield b"world!"
        yield b""

    response = httpx2.Response(200, content=streaming_body_with_empty_chunks())

    parts = list(response.iter_raw())
    assert parts == [b"Hello, ", b"world!"]


def test_iter_raw_on_iterable() -> None:
    response = httpx2.Response(
        200,
        content=StreamingBody(),
    )

    raw = b""
    for part in response.iter_raw():
        raw += part
    assert raw == b"Hello, world!"


def test_iter_raw_on_async() -> None:
    response = httpx2.Response(
        200,
        content=async_streaming_body(),
    )

    with pytest.raises(RuntimeError):
        list(response.iter_raw())


def test_close_on_async() -> None:
    response = httpx2.Response(
        200,
        content=async_streaming_body(),
    )

    with pytest.raises(RuntimeError):
        response.close()


def test_iter_raw_increments_updates_counter() -> None:
    response = httpx2.Response(200, content=streaming_body())

    num_downloaded = response.num_bytes_downloaded
    for part in response.iter_raw():
        assert len(part) == (response.num_bytes_downloaded - num_downloaded)
        num_downloaded = response.num_bytes_downloaded


@pytest.mark.anyio
async def test_aiter_raw() -> None:
    response = httpx2.Response(200, content=async_streaming_body())

    raw = b""
    async for part in response.aiter_raw():
        raw += part
    assert raw == b"Hello, world!"


@pytest.mark.anyio
async def test_aiter_raw_with_chunksize() -> None:
    response = httpx2.Response(200, content=async_streaming_body())

    parts = [part async for part in response.aiter_raw(chunk_size=5)]
    assert parts == [b"Hello", b", wor", b"ld!"]

    response = httpx2.Response(200, content=async_streaming_body())

    parts = [part async for part in response.aiter_raw(chunk_size=13)]
    assert parts == [b"Hello, world!"]

    response = httpx2.Response(200, content=async_streaming_body())

    parts = [part async for part in response.aiter_raw(chunk_size=20)]
    assert parts == [b"Hello, world!"]


@pytest.mark.anyio
async def test_aiter_raw_on_sync() -> None:
    response = httpx2.Response(
        200,
        content=streaming_body(),
    )

    with pytest.raises(RuntimeError):
        [part async for part in response.aiter_raw()]

    with pytest.raises(RuntimeError):
        [part async for part in response.aiter_bytes()]


@pytest.mark.anyio
async def test_aclose_on_sync() -> None:
    response = httpx2.Response(
        200,
        content=streaming_body(),
    )

    with pytest.raises(RuntimeError):
        await response.aclose()


@pytest.mark.anyio
async def test_aiter_raw_increments_updates_counter() -> None:
    response = httpx2.Response(200, content=async_streaming_body())

    num_downloaded = response.num_bytes_downloaded
    async for part in response.aiter_raw():
        assert len(part) == (response.num_bytes_downloaded - num_downloaded)
        num_downloaded = response.num_bytes_downloaded


def test_iter_bytes() -> None:
    response = httpx2.Response(200, content=b"Hello, world!")

    content = b""
    for part in response.iter_bytes():
        content += part
    assert content == b"Hello, world!"


def test_iter_bytes_with_chunk_size() -> None:
    response = httpx2.Response(200, content=streaming_body())
    parts = list(response.iter_bytes(chunk_size=5))
    assert parts == [b"Hello", b", wor", b"ld!"]

    response = httpx2.Response(200, content=streaming_body())
    parts = list(response.iter_bytes(chunk_size=13))
    assert parts == [b"Hello, world!"]

    response = httpx2.Response(200, content=streaming_body())
    parts = list(response.iter_bytes(chunk_size=20))
    assert parts == [b"Hello, world!"]


def test_iter_bytes_with_empty_response() -> None:
    response = httpx2.Response(200, content=b"")
    parts = list(response.iter_bytes())
    assert parts == []


def test_iter_bytes_doesnt_return_empty_chunks() -> None:
    def streaming_body_with_empty_chunks() -> Iterator[bytes]:
        yield b"Hello, "
        yield b""
        yield b"world!"
        yield b""

    response = httpx2.Response(200, content=streaming_body_with_empty_chunks())

    parts = list(response.iter_bytes())
    assert parts == [b"Hello, ", b"world!"]


@pytest.mark.anyio
async def test_aiter_bytes() -> None:
    response = httpx2.Response(
        200,
        content=b"Hello, world!",
    )

    content = b""
    async for part in response.aiter_bytes():
        content += part
    assert content == b"Hello, world!"


@pytest.mark.anyio
async def test_aiter_bytes_with_chunk_size() -> None:
    response = httpx2.Response(200, content=async_streaming_body())
    parts = [part async for part in response.aiter_bytes(chunk_size=5)]
    assert parts == [b"Hello", b", wor", b"ld!"]

    response = httpx2.Response(200, content=async_streaming_body())
    parts = [part async for part in response.aiter_bytes(chunk_size=13)]
    assert parts == [b"Hello, world!"]

    response = httpx2.Response(200, content=async_streaming_body())
    parts = [part async for part in response.aiter_bytes(chunk_size=20)]
    assert parts == [b"Hello, world!"]


def test_iter_text() -> None:
    response = httpx2.Response(
        200,
        content=b"Hello, world!",
    )

    content = ""
    for part in response.iter_text():
        content += part
    assert content == "Hello, world!"


def test_iter_text_with_chunk_size() -> None:
    response = httpx2.Response(200, content=b"Hello, world!")
    parts = list(response.iter_text(chunk_size=5))
    assert parts == ["Hello", ", wor", "ld!"]

    response = httpx2.Response(200, content=b"Hello, world!!")
    parts = list(response.iter_text(chunk_size=7))
    assert parts == ["Hello, ", "world!!"]

    response = httpx2.Response(200, content=b"Hello, world!")
    parts = list(response.iter_text(chunk_size=7))
    assert parts == ["Hello, ", "world!"]

    response = httpx2.Response(200, content=b"Hello, world!")
    parts = list(response.iter_text(chunk_size=13))
    assert parts == ["Hello, world!"]

    response = httpx2.Response(200, content=b"Hello, world!")
    parts = list(response.iter_text(chunk_size=20))
    assert parts == ["Hello, world!"]


@pytest.mark.anyio
async def test_aiter_text() -> None:
    response = httpx2.Response(
        200,
        content=b"Hello, world!",
    )

    content = ""
    async for part in response.aiter_text():
        content += part
    assert content == "Hello, world!"


@pytest.mark.anyio
async def test_aiter_text_with_chunk_size() -> None:
    response = httpx2.Response(200, content=b"Hello, world!")
    parts = [part async for part in response.aiter_text(chunk_size=5)]
    assert parts == ["Hello", ", wor", "ld!"]

    response = httpx2.Response(200, content=b"Hello, world!")
    parts = [part async for part in response.aiter_text(chunk_size=13)]
    assert parts == ["Hello, world!"]

    response = httpx2.Response(200, content=b"Hello, world!")
    parts = [part async for part in response.aiter_text(chunk_size=20)]
    assert parts == ["Hello, world!"]


def test_iter_lines() -> None:
    response = httpx2.Response(
        200,
        content=b"Hello,\nworld!",
    )
    content = list(response.iter_lines())
    assert content == ["Hello,", "world!"]


@pytest.mark.anyio
async def test_aiter_lines() -> None:
    response = httpx2.Response(
        200,
        content=b"Hello,\nworld!",
    )

    content = [line async for line in response.aiter_lines()]
    assert content == ["Hello,", "world!"]


def test_iter_lines_rejects_unterminated_line_over_limit() -> None:
    response = httpx2.Response(200, content=iter([b"A" * 6] * 2))
    with pytest.raises(httpx2.DecodingError, match="10 character limit"):
        list(response.iter_lines(max_line_length=10))


def test_iter_lines_rejects_complete_line_over_limit() -> None:
    response = httpx2.Response(200, content=iter([b"ok\n", b"A" * 6, b"A" * 6 + b"\nok\n"]))
    with pytest.raises(httpx2.DecodingError, match="10 character limit"):
        list(response.iter_lines(max_line_length=10))


def test_iter_lines_rejects_trailing_line_over_limit() -> None:
    response = httpx2.Response(200, content=iter([b"ok\n" + b"A" * 11]))
    with pytest.raises(httpx2.DecodingError, match="10 character limit"):
        list(response.iter_lines(max_line_length=10))


def test_iter_lines_allows_lines_within_limit() -> None:
    response = httpx2.Response(200, content=iter([b"A" * 6, b"A" * 4 + b"\n", b"B" * 10]))
    assert list(response.iter_lines(max_line_length=10)) == ["A" * 10, "B" * 10]


def test_iter_lines_default_limit() -> None:
    response = httpx2.Response(200, content=iter([b"A" * 1024 * 1024, b"A"]))
    with pytest.raises(httpx2.DecodingError, match="1048576 character limit"):
        list(response.iter_lines())


def test_iter_lines_without_limit() -> None:
    response = httpx2.Response(200, content=iter([b"A" * 1024 * 1024, b"A"]))
    assert list(response.iter_lines(max_line_length=None)) == ["A" * (1024 * 1024 + 1)]


@pytest.mark.anyio
async def test_aiter_lines_rejects_line_over_limit() -> None:
    async def content() -> AsyncIterator[bytes]:
        yield b"A" * 6
        yield b"A" * 6

    response = httpx2.Response(200, content=content())
    with pytest.raises(httpx2.DecodingError, match="10 character limit"):
        [line async for line in response.aiter_lines(max_line_length=10)]
    assert response.is_closed


def test_sync_streaming_response() -> None:
    response = httpx2.Response(
        200,
        content=streaming_body(),
    )

    assert response.status_code == 200
    assert not response.is_closed

    content = response.read()

    assert content == b"Hello, world!"
    assert response.content == b"Hello, world!"
    assert response.is_closed


@pytest.mark.anyio
async def test_async_streaming_response() -> None:
    response = httpx2.Response(
        200,
        content=async_streaming_body(),
    )

    assert response.status_code == 200
    assert not response.is_closed

    content = await response.aread()

    assert content == b"Hello, world!"
    assert response.content == b"Hello, world!"
    assert response.is_closed


def test_cannot_read_after_stream_consumed() -> None:
    response = httpx2.Response(
        200,
        content=streaming_body(),
    )

    content = b""
    for part in response.iter_bytes():
        content += part

    with pytest.raises(httpx2.StreamConsumed):
        response.read()


@pytest.mark.anyio
async def test_cannot_aread_after_stream_consumed() -> None:
    response = httpx2.Response(
        200,
        content=async_streaming_body(),
    )

    content = b""
    async for part in response.aiter_bytes():
        content += part

    with pytest.raises(httpx2.StreamConsumed):
        await response.aread()

    with pytest.raises(httpx2.StreamConsumed):
        await anext(response.aiter_raw())


def test_cannot_read_after_response_closed() -> None:
    response = httpx2.Response(
        200,
        content=streaming_body(),
    )

    response.close()
    with pytest.raises(httpx2.StreamClosed):
        response.read()


@pytest.mark.anyio
async def test_cannot_aread_after_response_closed() -> None:
    response = httpx2.Response(
        200,
        content=async_streaming_body(),
    )

    await response.aclose()
    with pytest.raises(httpx2.StreamClosed):
        await response.aread()

    with pytest.raises(httpx2.StreamClosed):
        await anext(response.aiter_raw())


@pytest.mark.anyio
async def test_cancelled_aclose_can_be_retried() -> None:
    scope = anyio.CancelScope()
    attempts = 0
    closes = 0

    class StalledStream(httpx2.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield b"Hello"
            scope.cancel()
            await anyio.sleep_forever()

        async def aclose(self) -> None:
            nonlocal attempts, closes
            attempts += 1
            await anyio.lowlevel.checkpoint()
            closes += 1

    response = httpx2.Response(200, stream=StalledStream())
    with scope:
        async for _ in response.aiter_raw():
            pass
    assert not response.is_closed
    assert (attempts, closes) == (1, 0)

    await response.aclose()
    assert response.is_closed
    assert (attempts, closes) == (2, 1)


@pytest.mark.anyio
async def test_overlapping_aclose_closes_the_stream_once() -> None:
    attempts = 0

    class SlowCloseStream(httpx2.AsyncByteStream):
        async def aclose(self) -> None:
            nonlocal attempts
            attempts += 1
            await anyio.lowlevel.checkpoint()

    response = httpx2.Response(200, stream=SlowCloseStream())
    async with anyio.create_task_group() as task_group:
        task_group.start_soon(response.aclose)
        task_group.start_soon(response.aclose)
    assert response.is_closed
    assert attempts == 1


@pytest.mark.anyio
async def test_elapsed_not_available_until_closed() -> None:
    response = httpx2.Response(
        200,
        content=async_streaming_body(),
    )

    with pytest.raises(RuntimeError):
        response.elapsed  # noqa: B018


def test_elapsed_set_directly() -> None:
    response = httpx2.Response(200)
    response.elapsed = datetime.timedelta(seconds=1)
    assert response.elapsed == datetime.timedelta(seconds=1)


def test_unknown_status_code() -> None:
    response = httpx2.Response(
        600,
    )
    assert response.status_code == 600
    assert response.reason_phrase == ""
    assert response.text == ""


def test_json_with_specified_encoding() -> None:
    data = {"greeting": "hello", "recipient": "world"}
    content = json.dumps(data).encode("utf-16")
    headers = {"Content-Type": "application/json, charset=utf-16"}
    response = httpx2.Response(
        200,
        content=content,
        headers=headers,
    )
    assert response.json() == data


def test_json_with_options() -> None:
    data = {"greeting": "hello", "recipient": "world", "amount": 1}
    content = json.dumps(data).encode("utf-16")
    headers = {"Content-Type": "application/json, charset=utf-16"}
    response = httpx2.Response(
        200,
        content=content,
        headers=headers,
    )
    assert response.json(parse_int=str)["amount"] == "1"


@pytest.mark.parametrize(
    "encoding",
    [
        "utf-8",
        "utf-8-sig",
        "utf-16",
        "utf-16-be",
        "utf-16-le",
        "utf-32",
        "utf-32-be",
        "utf-32-le",
    ],
)
def test_json_without_specified_charset(encoding: str) -> None:
    data = {"greeting": "hello", "recipient": "world"}
    content = json.dumps(data).encode(encoding)
    headers = {"Content-Type": "application/json"}
    response = httpx2.Response(
        200,
        content=content,
        headers=headers,
    )
    assert response.json() == data


@pytest.mark.parametrize(
    "encoding",
    [
        "utf-8",
        "utf-8-sig",
        "utf-16",
        "utf-16-be",
        "utf-16-le",
        "utf-32",
        "utf-32-be",
        "utf-32-le",
    ],
)
def test_json_with_specified_charset(encoding: str) -> None:
    data = {"greeting": "hello", "recipient": "world"}
    content = json.dumps(data).encode(encoding)
    headers = {"Content-Type": f"application/json; charset={encoding}"}
    response = httpx2.Response(
        200,
        content=content,
        headers=headers,
    )
    assert response.json() == data


@pytest.mark.parametrize(
    "headers, expected",
    [
        (
            {"Link": "<https://example.com>; rel='preload'"},
            {"preload": {"rel": "preload", "url": "https://example.com"}},
        ),
        (
            {"Link": '</hub>; rel="hub", </resource>; rel="self"'},
            {
                "hub": {"url": "/hub", "rel": "hub"},
                "self": {"url": "/resource", "rel": "self"},
            },
        ),
    ],
)
def test_link_headers(headers: dict[str, str], expected: dict[str, dict[str, str]]) -> None:
    response = httpx2.Response(
        200,
        content=None,
        headers=headers,
    )
    assert response.links == expected


@pytest.mark.parametrize("header_value", (b"deflate", b"gzip", b"br"))
def test_decode_error_with_request(header_value: bytes) -> None:
    headers = [(b"Content-Encoding", header_value)]
    broken_compressed_body = b"xxxxxxxxxxxxxx"
    with pytest.raises(httpx2.DecodingError):
        httpx2.Response(
            200,
            headers=headers,
            content=broken_compressed_body,
        )

    with pytest.raises(httpx2.DecodingError):
        httpx2.Response(
            200,
            headers=headers,
            content=broken_compressed_body,
            request=httpx2.Request("GET", "https://www.example.org/"),
        )


@pytest.mark.parametrize("header_value", (b"deflate", b"gzip", b"br"))
def test_value_error_without_request(header_value: bytes) -> None:
    headers = [(b"Content-Encoding", header_value)]
    broken_compressed_body = b"xxxxxxxxxxxxxx"
    with pytest.raises(httpx2.DecodingError):
        httpx2.Response(200, headers=headers, content=broken_compressed_body)


def test_response_with_unset_request() -> None:
    response = httpx2.Response(200, content=b"Hello, world!")

    assert response.status_code == 200
    assert response.reason_phrase == "OK"
    assert response.text == "Hello, world!"
    assert not response.is_error


def test_set_request_after_init() -> None:
    response = httpx2.Response(200, content=b"Hello, world!")

    response.request = httpx2.Request("GET", "https://www.example.org")

    assert response.request.method == "GET"
    assert response.request.url == "https://www.example.org"


def test_cannot_access_unset_request() -> None:
    response = httpx2.Response(200, content=b"Hello, world!")

    with pytest.raises(RuntimeError):
        response.request  # noqa: B018


def test_generator_with_transfer_encoding_header() -> None:
    def content() -> Iterator[bytes]:
        yield b"test 123"  # pragma: no cover

    response = httpx2.Response(200, content=content())
    assert response.headers == {"Transfer-Encoding": "chunked"}


def test_generator_with_content_length_header() -> None:
    def content() -> Iterator[bytes]:
        yield b"test 123"  # pragma: no cover

    headers = {"Content-Length": "8"}
    response = httpx2.Response(200, content=content(), headers=headers)
    assert response.headers == {"Content-Length": "8"}


def test_response_picklable() -> None:
    response = httpx2.Response(
        200,
        content=b"Hello, world!",
        request=httpx2.Request("GET", "https://example.org"),
    )
    pickle_response = pickle.loads(pickle.dumps(response))
    assert pickle_response.is_closed is True
    assert pickle_response.is_stream_consumed is True
    assert pickle_response.next_request is None
    assert pickle_response.stream is not None
    assert pickle_response.content == b"Hello, world!"
    assert pickle_response.status_code == 200
    assert pickle_response.request.url == response.request.url
    assert pickle_response.extensions == {}
    assert pickle_response.history == []


@pytest.mark.anyio
async def test_response_async_streaming_picklable() -> None:
    response = httpx2.Response(200, content=async_streaming_body())
    pickle_response = pickle.loads(pickle.dumps(response))
    with pytest.raises(httpx2.ResponseNotRead):
        pickle_response.content  # noqa: B018
    with pytest.raises(httpx2.StreamClosed):
        await pickle_response.aread()
    assert pickle_response.is_stream_consumed is False
    assert pickle_response.num_bytes_downloaded == 0
    assert pickle_response.headers == {"Transfer-Encoding": "chunked"}

    response = httpx2.Response(200, content=async_streaming_body())
    await response.aread()
    pickle_response = pickle.loads(pickle.dumps(response))
    assert pickle_response.is_stream_consumed is True
    assert pickle_response.content == b"Hello, world!"
    assert pickle_response.num_bytes_downloaded == 13


def test_response_decode_text_using_autodetect() -> None:
    # Ensure that a 'default_encoding="autodetect"' on the response allows for
    # encoding autodetection to be used when no "Content-Type: text/plain; charset=..."
    # info is present.
    #
    # Here we have some french text encoded with WINDOWS-1252, rather than UTF-8.
    # The curly quotes and em dash occupy bytes 0x80-0x9F, which are control
    # characters in ISO-8859-1, so the encoding is unambiguously WINDOWS-1252.
    text = (
        "Non-seulement Despréaux ne se trompait pas — mais de tous les écrivains "
        "que la France a produits, sans excepter Voltaire lui-même, imprégné de "
        "l’esprit anglais par son séjour à Londres, c’est incontestablement "
        "“Molière” ou Poquelin qui reproduit avec l’exactitude la plus vive et la "
        "plus complète le fond du génie français."
    )
    content = text.encode("WINDOWS-1252")
    response = httpx2.Response(200, content=content, default_encoding=autodetect)

    assert response.status_code == 200
    assert response.reason_phrase == "OK"
    assert response.encoding == "Windows-1252"
    assert response.text == text


def test_response_decode_text_using_explicit_encoding() -> None:
    # Ensure that a 'default_encoding="..."' on the response is used for text decoding
    # when no "Content-Type: text/plain; charset=..."" info is present.
    #
    # Here we have some french text encoded with Windows-1252, rather than UTF-8.
    # https://en.wikipedia.org/wiki/Windows-1252
    text = (
        "Non-seulement Despréaux ne se trompait pas, mais de tous les écrivains "
        "que la France a produits, sans excepter Voltaire lui-même, imprégné de "
        "l'esprit anglais par son séjour à Londres, c'est incontestablement "
        "Molière ou Poquelin qui reproduit avec l'exactitude la plus vive et la "
        "plus complète le fond du génie français."
    )
    content = text.encode("cp1252")
    response = httpx2.Response(200, content=content, default_encoding="cp1252")

    assert response.status_code == 200
    assert response.reason_phrase == "OK"
    assert response.encoding == "cp1252"
    assert response.text == text


@pytest.mark.anyio
async def test_aiter_text_and_lines_with_gzip_stream() -> None:
    compressed = gzip.compress(b"Hello\nworld!")

    async def body() -> AsyncIterator[bytes]:
        yield compressed

    text_response = httpx2.Response(200, headers={"Content-Encoding": "gzip"}, content=body())
    assert [chunk async for chunk in text_response.aiter_text()] == ["Hello\nworld!"]

    lines_response = httpx2.Response(200, headers={"Content-Encoding": "gzip"}, content=body())
    assert [line async for line in lines_response.aiter_lines()] == ["Hello", "world!"]


@pytest.mark.anyio
async def test_aiter_closes_response_when_stream_aiter_raises() -> None:
    class FailingIterStream(httpx2.AsyncByteStream):
        def __init__(self) -> None:
            self.closed = False

        def __aiter__(self) -> AsyncIterator[bytes]:
            raise RuntimeError("aiter failed")

        async def aclose(self) -> None:
            self.closed = True

    raw_stream = FailingIterStream()
    raw_response = httpx2.Response(200, stream=raw_stream)
    with pytest.raises(RuntimeError, match="aiter failed"):
        await anext(raw_response.aiter_raw())
    assert raw_stream.closed
    assert raw_response.is_closed

    bytes_stream = FailingIterStream()
    bytes_response = httpx2.Response(200, stream=bytes_stream)
    with pytest.raises(RuntimeError, match="aiter failed"):
        await anext(bytes_response.aiter_bytes())
    assert bytes_stream.closed
    assert bytes_response.is_closed


@pytest.mark.anyio
async def test_aiter_lines_closes_response_before_yielding_final_line() -> None:
    async def body() -> AsyncIterator[bytes]:
        yield b"final line without newline"

    response = httpx2.Response(200, content=body())
    seen = [(line, response.is_closed) async for line in response.aiter_lines()]

    assert seen == [("final line without newline", True)]
