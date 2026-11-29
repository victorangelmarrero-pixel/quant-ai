"""Small injectable JSON transport for market data providers."""

import json
import socket
import ssl
from contextlib import suppress
from threading import Lock, current_thread
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from quant_ai.data.providers.base import PermanentProviderError, RateLimitError, TransientProviderError

USER_AGENT = "quant-ai/0.1 (historical market data research)"


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def json_transport(url, headers):
    try:
        with build_opener(_NoRedirect()).open(Request(url, headers=headers), timeout=20) as response:
            return response.status, json.load(response)
    except HTTPError as exc:
        status = exc.code
        exc.close()
        return status, None
    except (URLError, TimeoutError, OSError) as exc:
        raise TransientProviderError("market data HTTP transport failed") from exc
    except ValueError as exc:
        raise PermanentProviderError("market data response is not valid JSON") from exc


def get_json(transport, url, headers):
    status, payload = transport(url, {"User-Agent": USER_AGENT, **headers})
    if status == 429:
        raise RateLimitError("market data HTTP 429")
    if 500 <= status < 600:
        raise TransientProviderError(f"market data HTTP {status}")
    if not 200 <= status < 300:
        raise PermanentProviderError(f"market data HTTP {status}")
    return payload


def _tls_connect(address, timeout):
    context = ssl.create_default_context()
    raw = socket.create_connection(address, timeout=timeout)
    try:
        return context.wrap_socket(raw, server_hostname=address[0])
    except BaseException:
        raw.close()
        raise


class KeepAliveJSONTransport:
    """Single-origin HTTPS over verified TLS, with one connection per calling thread."""

    def __init__(self, host, *, connect=_tls_connect, timeout=20):
        self._host, self._connect, self._timeout = host, connect, timeout
        self._connections = {}
        self._lock = Lock()

    @staticmethod
    def _close(connection):
        sock, reader = connection
        with suppress(OSError):
            reader.close()
        with suppress(OSError):
            sock.close()

    def _discard(self, thread):
        with self._lock:
            connection = self._connections.pop(thread, None)
        if connection is not None:
            self._close(connection)

    def close(self):
        """Close all connections after their callers have finished."""
        with self._lock:
            connections = tuple(self._connections.values())
            self._connections.clear()
        for connection in connections:
            self._close(connection)

    def __call__(self, url, headers):
        target = urlsplit(url)
        if target.scheme != "https" or target.netloc != self._host or target.fragment:
            raise PermanentProviderError("market data URL must match the HTTPS origin")
        path = target.path or "/"
        if target.query:
            path += f"?{target.query}"
        if any(ord(char) <= 32 or ord(char) >= 127 for char in path):
            raise PermanentProviderError("invalid market data request target")
        standard = {
            "Host": self._host,
            "Connection": "keep-alive",
            "Accept": "application/json",
            "Accept-Encoding": "identity",
        }
        lines = [f"GET {path} HTTP/1.1", *(f"{key}: {value}" for key, value in (headers | standard).items())]
        if any("\r" in line or "\n" in line for line in lines):
            raise PermanentProviderError("invalid market data request headers")
        thread = current_thread()
        try:
            with self._lock:
                connection = self._connections.get(thread)
            if connection is None:
                sock = self._connect((self._host, 443), self._timeout)
                try:
                    reader = sock.makefile("rb")
                except BaseException:
                    sock.close()
                    raise
                connection = sock, reader
                with self._lock:
                    self._connections[thread] = connection
            sock, reader = connection
            sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("ascii"))
            version, status, response_headers = _response_head(reader)
            if not 200 <= status < 300:
                self._discard(thread)  # Report status to get_json, including redirects, without following it.
                return status, None
            wire, framed = _response_body(reader, response_headers)
            directives = {
                part.strip().lower() for part in response_headers.get(b"connection", b"").split(b",")
            }
            if (
                not framed
                or b"close" in directives
                or (version == b"HTTP/1.0" and b"keep-alive" not in directives)
            ):
                self._discard(thread)
            return status, json.loads(wire)
        except OSError as exc:
            self._discard(thread)
            raise TransientProviderError("market data HTTP transport failed") from exc
        except ValueError as exc:
            self._discard(thread)
            raise PermanentProviderError("market data response is not valid JSON") from exc


_MAX_LINE = 16_384
_MAX_HEADERS = 100
_MAX_BODY = 4 * 1024 * 1024


def _read_line(reader):
    line = reader.readline(_MAX_LINE + 1)
    if not line.endswith(b"\r\n") or len(line) > _MAX_LINE:
        raise OSError("invalid or truncated HTTP line")
    return line[:-2]


def _headers(reader):
    fields = {}
    for _ in range(_MAX_HEADERS):
        if not (line := _read_line(reader)):
            return fields
        name, colon, value = line.partition(b":")
        name = name.lower()
        if not colon or not name or name != name.strip():
            raise OSError("invalid HTTP header")
        if name in fields:
            fields[name] += b", " + value.strip()
        else:
            fields[name] = value.strip()
    raise OSError("too many HTTP headers")


def _response_head(reader):
    for _ in range(5):
        parts = _read_line(reader).split(maxsplit=2)
        if len(parts) < 2 or parts[0] not in {b"HTTP/1.0", b"HTTP/1.1"}:
            raise OSError("invalid HTTP status line")
        version, code = parts[:2]
        if len(code) != 3 or not code.isdigit() or not 100 <= int(code) <= 599:
            raise OSError("invalid HTTP status")
        status = int(code)
        fields = _headers(reader)
        if not 100 <= status < 200 or status == 101:
            return version, status, fields
    raise OSError("too many informational responses")


def _exact(reader, size):
    data = reader.read(size)
    if len(data) != size:
        raise OSError("truncated HTTP body")
    return data


def _response_body(reader, headers):
    if transfer := headers.get(b"transfer-encoding"):
        if transfer.lower() != b"chunked" or b"content-length" in headers:
            raise OSError("unsupported HTTP body framing")
        body = bytearray()
        while True:
            size_token = _read_line(reader).split(b";", 1)[0].strip()
            if not size_token or any(char not in b"0123456789abcdefABCDEF" for char in size_token):
                raise OSError("invalid HTTP chunk size")
            if len(size_token.lstrip(b"0")) > 6:
                raise OSError("HTTP body exceeds limit")
            size = int(size_token, 16)
            if size == 0:
                _headers(reader)  # consume trailers before reusing the connection
                return body, True
            if size + len(body) > _MAX_BODY:
                raise OSError("HTTP body exceeds limit")
            body.extend(_exact(reader, size))
            if _exact(reader, 2) != b"\r\n":
                raise OSError("invalid HTTP chunk boundary")
    if b"content-length" in headers:
        length = headers[b"content-length"].lstrip(b"0") or b"0"
        if not length.isdigit() or len(length) > 7 or int(length) > _MAX_BODY:
            raise OSError("invalid or excessive HTTP body length")
        return _exact(reader, int(length)), True
    body = reader.read(_MAX_BODY + 1)
    if len(body) > _MAX_BODY:
        raise OSError("HTTP body exceeds limit")
    return body, False
