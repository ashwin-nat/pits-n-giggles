# MIT License
#
# Copyright (c) [2025] [Ashwin Natarajan]
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
# pylint: skip-file

import asyncio
import gzip
import logging
from http import HTTPStatus
from unittest.mock import AsyncMock, MagicMock

import allure
import httpx
import pytest

from apps.web import save_viewer_routes
from lib.logger import PngLogger
from lib.web_server.client_types import ClientType
from lib.web_server.server import BaseWebServer

# ----------------------------------------------------------------------------------------------------------------------

pytestmark = [allure.epic("Web app"), allure.feature("Base web server")]

logging.setLoggerClass(PngLogger)

pytestmark = [allure.epic("Web server"), allure.feature("Base web server")]


def _make_server(**kwargs) -> BaseWebServer:
    logger = logging.getLogger("test_web_server")
    defaults = dict(
        port=8080,
        ver_str="0.0.0-test",
        logger=logger,
        bind_address="127.0.0.1",
    )
    defaults.update(kwargs)
    return BaseWebServer(**defaults)


@allure.story("Construction, callbacks and parameter validation")
class TestBaseWebServer:

    def test_constructor_stores_port(self):
        server = _make_server(port=1234)
        assert server.m_port == 1234

    def test_constructor_stores_bind_address(self):
        server = _make_server(bind_address="0.0.0.0")
        assert server.m_bind_address == "0.0.0.0"

    def test_constructor_stores_ver_str(self):
        server = _make_server(ver_str="1.2.3")
        assert server.m_ver_str == "1.2.3"

    def test_constructor_stores_cert_and_key_paths(self):
        server = _make_server(cert_path="/cert.pem", key_path="/key.pem")
        assert server.m_cert_path == "/cert.pem"
        assert server.m_key_path == "/key.pem"

    def test_constructor_defaults_cert_key_to_none(self):
        server = _make_server()
        assert server.m_cert_path is None
        assert server.m_key_path is None

    def test_constructor_socketio_enabled_by_default(self):
        server = _make_server()
        assert server.m_sio is not None

    def test_constructor_socketio_disabled(self):
        server = _make_server(enable_socketio=False)
        assert server.m_sio is None

    def test_constructor_empty_client_event_mappings_when_none(self):
        server = _make_server()
        assert server.m_client_event_mappings == {}

    def test_constructor_stores_client_event_mappings(self):
        mappings = {ClientType.RACE_TABLE: ["event-a", "event-b"]}
        server = _make_server(client_event_mappings=mappings)
        assert server.m_client_event_mappings == mappings

    def test_get_stats_returns_dict(self):
        server = _make_server()
        stats = server.get_stats()
        assert isinstance(stats, dict)

    def test_get_stats_initially_empty(self):
        server = _make_server()
        assert server.get_stats() == {}

    def test_register_post_start_callback(self):
        server = _make_server()
        cb = AsyncMock()
        server.register_post_start_callback(cb)
        assert server._post_start_callback is cb

    def test_register_on_client_register_callback(self):
        server = _make_server()
        cb = AsyncMock()
        server.register_on_client_register_callback(cb)
        assert server._on_client_register_callback is cb

    def test_register_on_client_disconnect_callback(self):
        server = _make_server()
        cb = AsyncMock()
        server.register_on_client_disconnect_callback(cb)
        assert server._on_client_disconnect_callback is cb

    def test_is_client_of_type_connected_false_when_no_clients(self):
        server = _make_server()
        assert server.is_client_of_type_connected(ClientType.RACE_TABLE) is False
        assert server.is_client_of_type_connected(ClientType.PLAYER_STREAM_OVERLAY) is False

    def test_is_any_client_interested_in_event_false_for_unknown_event(self):
        server = _make_server()
        assert server.is_any_client_interested_in_event("some-event") is False

    # ---- validate_int_get_request_param --------------------------------------------------------

    def test_validate_int_get_request_param_returns_none_for_valid_int(self):
        server = _make_server()
        assert server.validate_int_get_request_param(42, "index") is None

    def test_validate_int_get_request_param_returns_none_for_numeric_string(self):
        server = _make_server()
        assert server.validate_int_get_request_param("7", "index") is None

    def test_validate_int_get_request_param_returns_error_for_none(self):
        server = _make_server()
        result = server.validate_int_get_request_param(None, "index")
        assert result is not None
        assert "index" in result.get("message", "")

    def test_validate_int_get_request_param_returns_error_for_non_numeric_string(self):
        server = _make_server()
        result = server.validate_int_get_request_param("abc", "index")
        assert result is not None
        assert "index" in result.get("message", "")

    def test_validate_int_get_request_param_returns_error_for_float_string(self):
        server = _make_server()
        result = server.validate_int_get_request_param("3.14", "index")
        assert result is not None

    @pytest.mark.parametrize("value", [0, 1, 100, "0", "999"])
    def test_validate_int_get_request_param_valid_values(self, value):
        server = _make_server()
        assert server.validate_int_get_request_param(value, "param") is None

    @pytest.mark.parametrize("value", [None, "abc", "3.14", "", "12x"])
    def test_validate_int_get_request_param_invalid_values(self, value):
        server = _make_server()
        assert server.validate_int_get_request_param(value, "param") is not None


# ---- http_route_compressed -------------------------------------------------------------------------------------------

_LAP = b'{"speed": [' + b"287.5," * 1000 + b"0]}"


def _compressed_server() -> BaseWebServer:
    server = _make_server()

    @server.http_route_compressed("/lap")
    async def lap():
        return _LAP, HTTPStatus.OK, {"Content-Type": "application/json"}

    @server.http_route_compressed("/missing")
    async def missing():
        return {"error": "Not found"}, HTTPStatus.NOT_FOUND

    return server


@pytest.mark.parametrize("accept_encoding, gzipped", [
    ("gzip, deflate, br", True),
    ("*", True),
    ("identity", False),
    ("gzip;q=0", False),
    (None, False),
])
@allure.title("A compressed route answers Accept-Encoding {accept_encoding} gzipped: {gzipped}")
@allure.story("Compressed routes")
async def test_compressed_route_gzips_only_when_accepted(accept_encoding, gzipped):
    """GET a compressed route's 200 response with various Accept-Encoding headers.

    Expected: the body gzipped with Content-Encoding and a matching Content-Length when the client accepts gzip,
    the plain body otherwise, and Vary: Accept-Encoding either way."""
    headers = {} if accept_encoding is None else {"Accept-Encoding": accept_encoding}
    response = await _compressed_server().m_app.test_client().get("/lap", headers=headers)
    body = await response.get_data()

    assert response.status_code == HTTPStatus.OK
    assert response.headers.get("Content-Encoding") == ("gzip" if gzipped else None)
    assert (gzip.decompress(body) if gzipped else body) == _LAP
    assert response.content_length == len(body)
    assert "Accept-Encoding" in response.vary


@allure.title("A compressed route leaves an error response uncompressed")
@allure.story("Compressed routes")
async def test_compressed_route_leaves_errors_alone():
    """GET a compressed route that answers 404, accepting gzip.

    Expected: the JSON error body as it is, no Content-Encoding, and Vary: Accept-Encoding."""
    response = await _compressed_server().m_app.test_client().get("/missing", headers={"Accept-Encoding": "gzip"})

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert "Content-Encoding" not in response.headers
    assert await response.get_json() == {"error": "Not found"}
    assert "Accept-Encoding" in response.vary


@pytest.mark.parametrize("filename, gzipped", [
    ("chunk.js", True),
    ("style.css", True),
    ("still.avif", False),
    ("font.woff2", False),
])
@allure.title("A compressed route serving {filename} gzips it: {gzipped}")
@allure.story("Compressed routes")
async def test_compressed_route_gzips_only_text_files(tmp_path, filename, gzipped):
    """GET a file through a compressed route, accepting gzip.

    Expected: text files gzipped, images and fonts sent as they are; the file's contents intact either way."""
    (tmp_path / filename).write_bytes(_LAP)
    server = _make_server()

    @server.http_route_compressed("/file")
    async def file():
        return await server.send_from_directory(tmp_path, filename)

    response = await server.m_app.test_client().get("/file", headers={"Accept-Encoding": "gzip"})
    body = await response.get_data()

    assert response.status_code == HTTPStatus.OK
    assert response.headers.get("Content-Encoding") == ("gzip" if gzipped else None)
    assert (gzip.decompress(body) if gzipped else body) == _LAP


@allure.title("A compressed file's ETag is weak with gzip, and still revalidates")
@allure.story("Compressed routes")
async def test_compressed_file_etag_is_weak_and_revalidates(tmp_path):
    """GET a file through a compressed route with and without gzip, then revalidate the gzipped one.

    Expected: a weak ETag on the gzipped response, a strong one on the plain one, and an empty 304 repeating
    the weak ETag."""
    (tmp_path / "chunk.js").write_bytes(_LAP)
    server = _make_server()

    @server.http_route_compressed("/file")
    async def file():
        return await server.send_from_directory(tmp_path, "chunk.js")

    client = server.m_app.test_client()
    plain = await client.get("/file")
    gzipped = await client.get("/file", headers={"Accept-Encoding": "gzip"})
    revalidated = await client.get("/file", headers={"Accept-Encoding": "gzip",
                                                     "If-None-Match": gzipped.headers["ETag"]})

    assert not plain.headers["ETag"].startswith("W/")
    assert gzipped.headers["ETag"] == f'W/{plain.headers["ETag"]}'
    assert revalidated.status_code == HTTPStatus.NOT_MODIFIED
    assert revalidated.headers["ETag"] == gzipped.headers["ETag"]
    assert await revalidated.get_data() == b""


@pytest.mark.parametrize("url", ["/save-viewer/", "/save-viewer/sessions/some-slug", "/save-viewer/assets/chunk.js"])
@allure.title("The save viewer gzips {url}")
@allure.story("Compressed routes")
async def test_save_viewer_pages_and_assets_are_gzipped(tmp_path, url):
    """GET the save viewer's index, a client-side route and a built asset, accepting gzip.

    Expected: each one gzipped, with the file's contents in it."""
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "chunk.js").write_bytes(_LAP)
    (tmp_path / "index.html").write_bytes(_LAP)

    server = _make_server()
    server.m_headless = True
    server.m_save_viewer_poll_interval_secs = None
    save_viewer_routes.init_save_viewer_routes(tmp_path)
    save_viewer_routes.define_save_viewer_routes(server)

    response = await server.m_app.test_client().get(url, headers={"Accept-Encoding": "gzip"})

    assert response.status_code == HTTPStatus.OK
    assert response.headers.get("Content-Encoding") == "gzip"
    assert _LAP in gzip.decompress(await response.get_data())


# ---- Socket.IO origin check ----------------------------------------------------------------

async def _handshake(page_url: str, origin: str | None) -> httpx.Response:
    """Open a Socket.IO connection to the server at page_url, sending the given Origin header."""
    transport = httpx.ASGITransport(app=_make_server().m_sio_app)
    headers = {} if origin is None else {"Origin": origin}
    async with httpx.AsyncClient(transport=transport, base_url=page_url) as client:
        response = await client.get("/socket.io/", params={"EIO": "4", "transport": "polling"}, headers=headers)
    # engineio's ping and monitor tasks would outlive the test
    leftover = asyncio.all_tasks() - {asyncio.current_task()}
    for task in leftover:
        task.cancel()
    await asyncio.gather(*leftover, return_exceptions=True)
    return response


@allure.story("Socket.IO origin check")
@allure.title("A page served from {address} can connect")
@pytest.mark.parametrize("address", [
    "http://localhost:4768",
    "http://127.0.0.1:4768",
    "http://192.168.1.20:4768",
    "https://localhost:4768",
    "https://192.168.1.20:4768",
    "http://localhost",
])
async def test_own_page_can_connect(address):
    """Connects from a page the server itself served (dashboard, OBS overlay, phone on the LAN), over HTTP and
    HTTPS. The handshake is expected to be accepted."""
    response = await _handshake(address, origin=address)
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == address


@allure.story("Socket.IO origin check")
@allure.title("A page from {origin} cannot connect")
@pytest.mark.parametrize("origin", [
    "https://example.com",
    "http://localhost:3000",
    "http://localhost.example.com:4768",
    "null",
])
async def test_foreign_page_cannot_connect(origin):
    """Connects from another website, another port, a lookalike host and a local HTML file (origin "null"). The
    handshake is expected to be rejected."""
    response = await _handshake("http://localhost:4768", origin=origin)
    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


@allure.story("Socket.IO origin check")
@allure.title("A client that sends no origin can connect")
async def test_client_without_origin_can_connect():
    """Connects without an Origin header, as scripts and other non-browser clients do. The handshake is expected to
    be accepted."""
    response = await _handshake("http://localhost:4768", origin=None)
    assert response.status_code == 200
