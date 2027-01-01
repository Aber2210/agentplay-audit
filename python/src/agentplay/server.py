"""Local viewer server: the bundled web viewer plus a small read-only JSON API.

Binds to 127.0.0.1 only. Serves the static viewer from the package's
``viewer/`` directory and these endpoints over the local store:

``GET /api/status``            ``{available, mapCount, latestSessionDate}``
``GET /api/sessions``          paged session rows (``from``, ``to``, ``search``, ``pageSize``, ``cursor``)
``GET /api/map``               one entry per ``session_id`` param, each with a ``url``
``GET /api/map-doc?id=...``    the map document itself
``GET /api/account``           whether to offer the email signup card (see ``account.py``)
``GET /api/prompt-images?id=...``  per-turn metadata for images pasted into Claude Code prompts (this machine only)
``GET /api/prompt-image?id=...&turn=...&i=...``  one such image, read from the transcript on demand (this machine only)
``GET /api/hook-detail?id=...&uuid=...``  the message and command of one hook failure, read from the transcript on demand (this machine only)
``POST /api/account``          ``{"action": "signup", "email": ...}``, ``{"action": "skip"}``, ``{"action": "disconnect"}``

Pasted images are read from the original transcript when asked for and never
stored in a map, the index or an export; see ``prompt_images.py``. Hook failure
messages and commands are read the same way; see ``hook_detail.py``.

The only write is ``~/.agentplay/account.json``, and the only thing that can leave
the machine is an email the user typed into the signup card.
"""

from __future__ import annotations

import base64
import errno
import hashlib
import ipaddress
import json
import logging
import mimetypes
import os
import re
import socket
import socketserver
import sys
import threading
import time
from collections import OrderedDict
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit

from . import account, discover, hook_detail, prompt_images
from .store import Store

logger = logging.getLogger("agentplay.server")

MAX_PAGE = 200
MAP_SCHEMA_VERSION = 1
SESSION_MAP_BATCH_MAX = 20
DEFAULT_PAGE = 50
MAX_BODY = 4096
# How much of a request body the handler reads before dispatching. Deliberately 16x
# MAX_BODY: this is about leaving no bytes unread on a socket that is about to close
# (N-15), not about what an endpoint accepts. Tying the two together revives N-15 for
# every body between MAX_BODY and this cap (round-08 MQ), which is why they are named
# separately and asserted separately.
MAX_READ_BODY = 65536
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}
# Extra origins allowed to post (comma-separated), e.g. the viewer's Vite dev
# server at http://localhost:5173. Nothing else but this server's own origin.
DEV_ORIGINS_ENV = "AGENTPLAY_DEV_ORIGINS"
_FETCH_SITES = {"same-origin", "none"}
_INLINE_SCRIPT_RE = re.compile(rb"<script>(.*?)</script>", re.S)


@lru_cache(maxsize=128)
def _static_entry(path_str: str, mtime_ns: int, size: int) -> tuple[bytes, str, str]:
    """Bytes, ETag and Content-Type for one immutable/stat-keyed static file."""
    path = Path(path_str)
    data = path.read_bytes()
    etag = '"' + hashlib.sha256(data).hexdigest()[:32] + '"'
    ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return data, etag, ctype


def viewer_root() -> Path | None:
    """Directory holding the built viewer (``index.html``), or None if not bundled."""
    try:
        root = Path(str(resources.files("agentplay") / "viewer"))
    except (ModuleNotFoundError, TypeError):
        return None
    return root if (root / "index.html").is_file() else None


def _session_sort_key(r: dict[str, Any]) -> tuple[str, str]:
    """Total sort key for /api/sessions: startedAt desc, sessionId desc (reverse=True).

    Missing/None startedAt normalizes to the empty string so every comparison is a
    plain string comparison (never str vs None). sessionId breaks startedAt ties.
    """
    return (str(r.get("startedAt") or ""), str(r.get("sessionId") or ""))


def _cursor_encode(key: tuple[str, str]) -> str:
    """Opaque v2 keyset cursor for the last row's ``(startedAt, sessionId)`` key."""
    payload = json.dumps({"v": 2, "k": [key[0], key[1]]}, separators=(",", ":"), allow_nan=False)
    return base64.urlsafe_b64encode(payload.encode("utf-8")).decode().rstrip("=")


def _cursor_decode(raw: str | None) -> tuple[str, str] | int | None:
    """Position from a cursor: 0 for none/empty, a keyset tuple, or legacy non-negative int.

    Returns None (caller answers 400 invalid_input) for malformed base64, non-JSON,
    non-object JSON, non-finite numbers, bool/float/negative ``o``, or a malformed
    v2 keyset. Legacy ``{"o": <non-negative int>}`` is still accepted on input, but
    responses always emit v2 keyset cursors.
    """
    if not raw:
        return 0

    def _no_const(_name: str) -> Any:
        raise ValueError("non-finite constant in cursor")

    try:
        pad = "=" * (-len(raw) % 4)
        decoded = base64.b64decode(raw + pad, altchars=b"-_", validate=True)
        obj = json.loads(decoded.decode("utf-8"), parse_constant=_no_const)
    except ValueError:  # includes binascii.Error and UnicodeDecodeError
        return None
    if not isinstance(obj, dict):
        return None
    if obj.get("v") == 2 and set(obj.keys()) == {"v", "k"}:
        k = obj["k"]
        if isinstance(k, list) and len(k) == 2 and all(isinstance(x, str) for x in k) and k[1]:
            return (k[0], k[1])
        return None
    if set(obj.keys()) == {"o"}:
        o = obj["o"]
        # bool is a subclass of int in Python: reject it explicitly, and reject
        # floats (1.5, 1.0, 1e999) instead of coercing them to an offset.
        if isinstance(o, bool) or not isinstance(o, int) or o < 0:
            return None
        return o
    return None


_GET_API_PATHS = frozenset({
    "/api/status",
    "/api/sessions",
    "/api/map",
    "/api/map-doc",
    "/api/prompt-images",
    "/api/prompt-image",
    "/api/hook-detail",
})


def _allowed_methods_for(path: str) -> str | None:
    """``Allow`` value for a known route, or None for an unknown ``/api/`` route."""
    if path == "/api/account":
        return "GET, HEAD, POST, OPTIONS"
    if path in _GET_API_PATHS:
        return "GET, HEAD, OPTIONS"
    if not path.startswith("/api/"):
        return "GET, HEAD, OPTIONS"
    return None


_UUID_RE = re.compile(r"[A-Za-z0-9-]{1,64}")


def _non_negative_int(raw: str) -> int | None:
    """``raw`` as an int if it is 1-9 plain ASCII digits, else None (no sign, space or underscore)."""
    return int(raw) if 0 < len(raw) <= 9 and raw.isascii() and raw.isdigit() else None


def _public_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        k: v
        for k, v in row.items()
        if k not in ("key", "sourcePath", "sourceMtime", "signals", "imported", "taskTitles")
    }


def _is_loopback(address: Any) -> bool:
    """Whether a peer address belongs to this machine's loopback interface.

    Fails closed: anything unparseable is treated as remote.

    Args:
        address: a ``(host, port, ...)`` tuple as ``client_address`` gives it,
            or a bare host string.

    Returns:
        True for ``127.0.0.0/8``, ``::1`` and IPv4-mapped forms of them.
    """
    host = address[0] if isinstance(address, tuple) and address else address
    try:
        ip = ipaddress.ip_address(str(host).split("%", 1)[0])
    except ValueError:
        return False
    return (getattr(ip, "ipv4_mapped", None) or ip).is_loopback


_HOST_RE = re.compile(r"^(\[[0-9a-fA-F:]+\]|[A-Za-z0-9.-]+)(?::(\d{1,5}))?$")


def _local_origin(value: str | None) -> bool:
    """Whether a ``Host`` value names this machine (any port).

    Any port, because the viewer's dev server proxies to this one with its own
    Host. ``Origin`` is held to a stricter rule: see ``_Handler._allowed_origin``.

    Parsed as ``host[:port]``, not as a URL: a value carrying ``/`` is not a Host
    (``//127.0.0.1`` used to reach the ``urlsplit`` URL branch and pass the check
    while naming a different thing than the header does).
    """
    if not value or "/" in value:
        return False
    match = _HOST_RE.fullmatch(value.strip())
    if match is None:
        return False
    port = match.group(2)
    if port is not None and not 0 < int(port) <= 65535:
        return False
    # Host is case-insensitive (RFC 9110); `urlsplit` used to lowercase it for us.
    return match.group(1).lower() in _LOCAL_HOSTS


def _with_task_titles(doc: dict[str, Any], row: dict[str, Any]) -> dict[str, Any]:
    """Label a served map's tasks from the local index.

    Task labels are prompt text, so they live in the index and are merged here, at
    serve time, rather than being built into the map. `store.get` keeps returning a
    map with no prompt text in it, which is what `agentplay export` writes and what
    the format contract promises — see `discover.local_task_titles`.

    Callers must merge only for a loopback peer (`_is_loopback`): the API is
    unauthenticated, so on a server bound to a non-loopback host this would hand
    the user's prompt text to anyone who can reach the port.

    Only fills a task whose name is empty, so a name the builder derived from a
    named span still wins.
    """
    titles = row.get("taskTitles")
    tasks = doc.get("tasks")
    if not titles or not tasks:
        return doc
    out = []
    for t in tasks:
        turn = t.get("firstTurn")
        if not t.get("name") and isinstance(turn, int) and 1 <= turn <= len(titles):
            label = titles[turn - 1]
            if label:
                t = {**t, "name": label}
        out.append(t)
    return {**doc, "tasks": out}


def _page_csp(html: bytes) -> str:
    """The viewer's Content-Security-Policy, allowing exactly the inline scripts ``html`` carries.

    The only inline script is the theme-before-first-paint snippet in
    ``index.html``; hashing it at serve time keeps the policy right when it changes.
    Styles stay ``'unsafe-inline'``: the UI libraries set ``style`` attributes and
    inject positioning styles. Fonts are bundled, some as ``data:`` URLs in the CSS.
    """
    hashes = " ".join(
        "'sha256-" + base64.b64encode(hashlib.sha256(m).digest()).decode() + "'"
        for m in _INLINE_SCRIPT_RE.findall(html)
    )
    return (
        f"default-src 'self'; script-src 'self' {hashes}".rstrip() + "; "
        "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; "
        "connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    )


class _Server(ThreadingHTTPServer):
    # POSIX SO_REUSEADDR avoids TIME_WAIT rebind errors without allowing a second
    # active listener on the same port. On Windows SO_REUSEADDR DOES allow two live
    # sockets to bind the same port, so it is disabled and SO_EXCLUSIVEADDRUSE set.
    allow_reuse_address = os.name != "nt"
    # The default backlog of 5 resets connections when the viewer fires a burst
    # of requests (about ten at once on a cold load).
    request_queue_size = 128
    # `ThreadingHTTPServer` starts one thread per connection with no ceiling, so
    # any page that can reach 127.0.0.1 could open sockets until the process runs
    # out of memory. Past this many live connections further ones are shed: the
    # viewer never needs more than a handful.
    MAX_CONNECTIONS = 32

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._slots = threading.BoundedSemaphore(self.MAX_CONNECTIONS)
        # Per-server LRU cache of serialized map documents (never on the Handler
        # class, so two servers sharing one handler class cannot cross-contaminate).
        self._map_doc_cache: OrderedDict[tuple[Any, ...], tuple[str, bytes]] = OrderedDict()

    def server_bind(self):
        if os.name == "nt":
            excl = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
            if excl is not None:
                self.socket.setsockopt(socket.SOL_SOCKET, excl, 1)
        # Bind via TCPServer directly instead of HTTPServer.server_bind: the stdlib
        # HTTPServer calls socket.getfqdn(host) -> gethostbyaddr(), a reverse-DNS
        # lookup that can stall silently for 30s+ on macOS runners. This server
        # binds loopback only and never uses an FQDN (server_name is unused here).
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = host
        self.server_port = port

    def _finish_shed_connection(self, request) -> None:
        """Drain a shed peer until it closes (or a short deadline) before close().

        On Windows, closesocket with unread receive bytes - or closing before the
        peer has consumed our FIN - resets the connection and makes the client
        fail with WinError 10053 instead of reading the 503 body it was sent.
        """
        try:
            deadline = time.monotonic() + 0.5
            request.settimeout(0.05)
            while time.monotonic() < deadline:
                try:
                    chunk = request.recv(65536)
                except TimeoutError:
                    continue
                except OSError:
                    break
                if not chunk:
                    break
        except OSError:
            pass
        finally:
            self.shutdown_request(request)

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            # Shed load with a real answer: a bare close reads as "the server
            # died" to anything polling it. Written straight to the socket
            # because starting a handler is exactly what there is no slot for.
            body = b'{"success":false,"code":"overloaded","error":"Too many concurrent connections."}'
            handed_off = False
            try:
                # Non-blocking drain of request bytes that already arrived.
                try:
                    request.setblocking(False)
                    while True:
                        chunk = request.recv(65536)
                        if not chunk:
                            break
                except OSError:
                    pass
                request.settimeout(2.0)
                request.sendall(
                    b"HTTP/1.1 503 Service Unavailable\r\n"
                    b"Content-Type: application/json\r\n"
                    b"Retry-After: 1\r\n"
                    b"Content-Length: " + str(len(body)).encode() + b"\r\n"
                    b"Connection: close\r\n\r\n" + body
                )
                try:
                    request.shutdown(socket.SHUT_WR)
                except OSError:
                    pass
                # Hand off the socket drain-and-close to a short-lived daemon
                # thread so the accept loop never blocks on slow shed peers.
                threading.Thread(target=self._finish_shed_connection, args=(request,), daemon=True).start()
                handed_off = True
            except OSError:
                pass
            finally:
                if not handed_off:
                    self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()

    def handle_error(self, request, client_address):  # socketserver hook
        exc = sys.exc_info()[1]
        if isinstance(exc, ConnectionError):
            # Browser refresh/navigation closes sockets mid-response; not a bug.
            return
        super().handle_error(request, client_address)


def _transfer_codings(header: str | None) -> set[str]:
    """The lowercased transfer-coding tokens, parameters dropped.

    `Transfer-Encoding: chunked;q=1` and `gzip, chunked` are both legal spellings of
    "the body is chunked"; comparing the whole string misses them and the frames are
    then never read, which is the N-15 failure on those spellings (N-04).
    """
    return {token.split(";")[0].strip().lower() for token in (header or "").split(",") if token.strip()}


BODY_READ_TIMEOUT = 2.0  # seconds to wait for a declared request body
MAX_TRAILER_LINES = 64  # bounded chunked-trailer drain (see _drain_chunked)


class _Handler(BaseHTTPRequestHandler):
    server_version = "agentplay"
    # A client that stalls mid-request gives up its thread instead of holding it forever.
    timeout = 15
    store: Store
    static: Path | None
    scan_state: dict | None = None
    lock = threading.Lock()

    def log_message(self, fmt: str, *args: Any) -> None:  # quiet by default
        return

    # ------------------------------------------------------------------ io
    def end_headers(self) -> None:
        # On every response, http.server's own error pages included.
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        super().end_headers()

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        """JSON error body for http.server's own protocol errors (400, 414, 431, ...).

        Never emits the default HTML error page. Safe to call during parse_request
        when headers may not have been fully read yet; closes the connection so
        leftover protocol bytes cannot desynchronize a subsequent request.
        """
        self.close_connection = True
        short, _ = self.responses.get(code, ("Error", ""))
        text = " ".join(str(message if message is not None else short).split())[:200] or short
        data = json.dumps(
            {"success": False, "code": str(code), "error": text},
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
        try:
            self.send_response(code, short)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            if not getattr(self, "_head_only", False) and getattr(self, "command", None) != "HEAD":
                self.wfile.write(data)
        except OSError:
            pass

    def parse_request(self) -> bool:
        """Read the request body up front so the socket is never closed with unread data.

        HTTP/1.0 closes the connection after the response. If the client sent a body
        this handler never read -- the 403 paths for a rejected Origin, and every
        GET -- Windows answers the close with RST instead of FIN, and that RST can
        destroy the response before the client reads it (N-15).

        Capped on purpose: a body too large to buffer is left to the endpoint that
        asked for it, so uploads keep streaming from `rfile` as before.
        """
        if not super().parse_request():
            return False
        try:
            size = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            size = 0
        # `get` returns only the first header field. A client may send several
        # (`identity` then `chunked`); reading just the first leaves the chunked
        # body unread and the close resets the connection on the client.
        te = ", ".join(self.headers.get_all("Transfer-Encoding") or [])
        if "chunked" in _transfer_codings(te):
            self._body = b""
            self._drain_chunked()
            return True
        if 0 < size <= MAX_READ_BODY:
            # Bounded wait: a client that declares more body than it sends must not
            # hold this handler for the full 15 s request timeout. Before the bound,
            # `Content-Length: 100` with 10 bytes sent produced no response at all for
            # 15 s (measured), and MAX_CONNECTIONS such clients stalled the server.
            previous = self.connection.gettimeout()
            try:
                self.connection.settimeout(BODY_READ_TIMEOUT)
                self._body = self.rfile.read(size)
            except (TimeoutError, OSError):
                self._body = b""
                self.close_connection = True
            finally:
                try:
                    self.connection.settimeout(previous)
                except OSError:
                    self.close_connection = True
        return True

    def _drain_chunked(self) -> None:
        """Consume a chunked body so closing the socket does not answer with RST.

        No endpoint accepts chunked (the only POST wants a JSON `Content-Length`), but
        leaving the frames unread destroys the 400 that says so -- the same failure as
        N-15, on a path the pre-read cannot cover because it does not know the length.
        Bounded by the same timeout and by MAX_READ_BODY of decoded payload.
        """
        previous = self.connection.gettimeout()
        total = 0
        try:
            self.connection.settimeout(BODY_READ_TIMEOUT)
            while total <= MAX_READ_BODY:
                line = self.rfile.readline(64)
                if not line:
                    break
                try:
                    size = int(line.split(b";")[0].strip() or b"0", 16)
                except ValueError:
                    self.close_connection = True
                    break
                if size < 0:
                    self.close_connection = True
                    return
                if size == 0:
                    trails = 0
                    trailer_bytes = 0
                    while True:  # trailers
                        trailer = self.rfile.readline(256)
                        if trailer in (b"\r\n", b"\n", b""):
                            return
                        trails += 1
                        trailer_bytes += len(trailer)
                        if trails > MAX_TRAILER_LINES or trailer_bytes > MAX_READ_BODY:
                            self.close_connection = True
                            return
                total += size
                if total > MAX_READ_BODY:
                    self.close_connection = True
                    return
                self.rfile.read(size)
                self.rfile.read(2)  # CRLF after each chunk
        except (TimeoutError, OSError):
            self.close_connection = True
        finally:
            try:
                self.connection.settimeout(previous)
            except OSError:
                self.close_connection = True

    def _json(self, body: Any, status: int = 200, *, headers: dict[str, str] | None = None) -> None:
        data = json.dumps(body, separators=(",", ":"), allow_nan=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self._send_cors_headers()
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if not getattr(self, "_head_only", False):
            self.wfile.write(data)

    def _send_cors_headers(self) -> None:
        """Echo CORS only for an explicitly allowed dev Origin on this machine."""
        origin = self.headers.get("Origin")
        if (
            origin
            and _is_loopback(self.client_address)
            and _local_origin(self.headers.get("Host"))
            and self._allowed_origin(origin)
        ):
            self.send_header("Access-Control-Allow-Origin", origin.strip())
            self.send_header("Vary", "Origin")

    def _bytes(self, content_type: str, data: bytes, *, cross_origin: bool = False) -> None:
        """Send a user's image: private, and inert if a browser is steered into rendering it as a page.

        ``cross_origin=True`` (only after the allowed-origin image gate passed)
        relaxes CORP to ``cross-origin`` and echoes CORS for an allowed Origin so
        both plain ``<img>`` and ``<img crossorigin="anonymous">`` can load.
        """
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Security-Policy", "default-src 'none'; sandbox")
        self.send_header("Cross-Origin-Resource-Policy", "cross-origin" if cross_origin else "same-origin")
        if cross_origin:
            self._send_cors_headers()
        self.send_header("Cache-Control", "private, max-age=3600")
        self.end_headers()
        if not getattr(self, "_head_only", False):
            self.wfile.write(data)

    def _error(self, status: int, code: str, message: str, *, headers: dict[str, str] | None = None) -> None:
        self._json({"success": False, "code": code, "error": message}, status, headers=headers)

    def _static(self, path: str) -> None:
        if self.static is None:
            self._error(404, "not_found", "The viewer is not bundled in this install. Build it with `make viewer`.")
            return
        rel = path.lstrip("/") or "index.html"
        root = self.static.resolve()
        try:
            target = (root / rel).resolve()
            found = target.is_relative_to(root) and target.is_file()
        except (OSError, ValueError):  # e.g. a name too long for the filesystem
            found = False
        if not found:
            target = root / "index.html"  # SPA fallback
        try:
            st = target.stat()
            data, etag, ctype = _static_entry(str(target), st.st_mtime_ns, st.st_size)
        except OSError:
            return self._error(404, "not_found", "That file was not found.")
        # Vite fingerprints everything under assets/, so a name there is immutable;
        # HTML (and the SPA fallback) must revalidate so a rebuild is picked up.
        cache = (
            "public, max-age=31536000, immutable"
            if target.parent.name == "assets"
            else "no-cache"
        )
        if_none_match = self.headers.get("If-None-Match") or ""
        if etag in {tag.strip() for tag in if_none_match.split(",")}:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", cache)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", cache)
        # Only an HTML page runs anything, so only it needs the script hashes.
        html = data if target.suffix == ".html" else b""
        self.send_header("Content-Security-Policy", _page_csp(html))
        self.end_headers()
        if not getattr(self, "_head_only", False):
            self.wfile.write(data)

    def _from_this_machine(self) -> bool:
        """Whether a read may include the user's own data (task labels, the email).

        A loopback peer is not enough: a DNS-rebinding page reaches 127.0.0.1 under
        its own hostname and reads the answer as same-origin. So the Host must name
        this machine, and so must the Origin whenever a browser sends one.
        """
        origin = self.headers.get("Origin")
        return (_is_loopback(self.client_address) and _local_origin(self.headers.get("Host"))
                and (origin is None or self._allowed_origin(origin)))

    def _allowed_origin(self, origin: str | None) -> bool:
        """Whether ``origin`` is this server's own, or one listed in ``AGENTPLAY_DEV_ORIGINS``.

        Not any local port: another local web app (or anything a page can make
        listen on localhost) would otherwise be trusted too.
        """
        if not origin:
            return False
        port = self.server.server_address[1]
        allowed = {f"http://{h}:{port}" for h in _LOCAL_HOSTS}
        allowed.update(o.strip().rstrip("/").lower() for o in os.environ.get(DEV_ORIGINS_ENV, "").split(","))
        allowed.discard("")
        return origin.strip().lower() in allowed

    def _referer_origin(self) -> str | None:
        ref = self.headers.get("Referer")
        if not ref:
            return None
        try:
            parts = urlsplit(ref)
            if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
                return None
            if parts.username or parts.password or not parts.hostname:
                return None
            port = parts.port
            if port is not None and not 0 < port <= 65535:
                return None
            return f"{parts.scheme.lower()}://{parts.netloc.lower()}"
        except ValueError:
            return None

    def _image_request_check(self) -> tuple[bool, bool]:
        """``(allowed, cross_origin_corp)`` for ``/api/prompt-image``.

        Only callers whose Origin (or, for ``Sec-Fetch-Dest: image``, Referer
        origin) is in the same ``_allowed_origin`` allowlist as CORS may cross
        origins, and get ``Cross-Origin-Resource-Policy: cross-origin`` (plus CORS
        echo when Origin is present). Other sites' origins or unconfigured local
        ports are refused with 403; direct/origin-less non-cross-site reads keep
        same-origin CORP.
        """
        origin = self.headers.get("Origin")
        if origin:
            ok = self._allowed_origin(origin)
            return ok, ok
        dest = (self.headers.get("Sec-Fetch-Dest") or "").strip().lower()
        if dest != "image":
            return True, False
        if self.headers.get("Referer") is not None:
            ref_origin = self._referer_origin()
            if ref_origin is None or not self._allowed_origin(ref_origin):
                return False, False
            return True, True
        site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if site in ("cross-site", "same-site"):
            return False, False
        return True, False

    # ------------------------------------------------------------------ routes
    def do_HEAD(self) -> None:  # http.server naming
        self._head_only = True
        try:
            self.do_GET()
        finally:
            self._head_only = False

    def _reject_method(self) -> None:
        path = urlsplit(self.path).path
        allow = _allowed_methods_for(path)
        if allow is None:
            return self._error(404, "not_found", "Unknown endpoint.")
        return self._error(405, "method_not_allowed", "That method is not allowed on this endpoint.",
                           headers={"Allow": allow})

    def do_PUT(self) -> None:  # http.server naming
        self._reject_method()

    def do_PATCH(self) -> None:  # http.server naming
        self._reject_method()

    def do_DELETE(self) -> None:  # http.server naming
        self._reject_method()

    def do_TRACE(self) -> None:  # http.server naming
        self._reject_method()

    def do_CONNECT(self) -> None:  # http.server naming
        self._reject_method()

    def do_GET(self) -> None:  # http.server naming
        # Every read is the user's own data (session titles are prompt text, maps
        # name private repos and files), so a DNS-rebinding page gets nothing.
        if not self._from_this_machine():
            return self._error(403, "forbidden", "Only the local viewer can read this.")
        url = urlsplit(self.path)
        q = parse_qs(url.query)
        image_corp_cross = False
        if url.path == "/api/prompt-image":
            ok, image_corp_cross = self._image_request_check()
            if not ok:
                return self._error(403, "forbidden", "Only the local viewer can read this.")
            self._image_corp_cross = image_corp_cross
        # A browser labels every fetch with where it came from. The viewer's own
        # calls are same-origin; anything else (an <img> or <script> on another
        # site) gets nothing unless it is an <img> from an allowlisted origin.
        site = self.headers.get("Sec-Fetch-Site")
        if (
            url.path.startswith("/api/")
            and site is not None
            and site.lower() not in _FETCH_SITES
            and not self._allowed_origin(self.headers.get("Origin"))
            and not image_corp_cross
        ):
            return self._error(403, "forbidden", "Only the local viewer can read this.")
        if url.path.startswith("/api/"):
            # `agentplay view` scans in the background, so the index can change
            # while we are serving. Cheap: one stat unless it actually moved.
            with self.lock:
                self.store.reload_if_changed()
        try:
            if url.path == "/api/status":
                return self._status()
            if url.path == "/api/sessions":
                return self._sessions(q)
            if url.path == "/api/map":
                return self._maps(q)
            if url.path == "/api/map-doc":
                return self._map_doc(q)
            if url.path == "/api/prompt-images":
                return self._prompt_images(q)
            if url.path == "/api/prompt-image":
                return self._prompt_image(q)
            if url.path == "/api/hook-detail":
                return self._hook_detail(q)
            if url.path == "/api/account":
                # The email is the user's; do_GET's `_from_this_machine` gate above
                # already limits this route to the viewer on this machine.
                return self._json({"success": True, **account.public_state()})
            if url.path.startswith("/api/"):
                return self._error(404, "not_found", "Unknown endpoint.")
            return self._static(url.path)
        except ConnectionError:
            return None
        except Exception:  # never leak a traceback to the page
            logger.exception("unhandled error handling GET %s", url.path)
            try:
                return self._error(500, "internal_error", "Something went wrong reading your local sessions.")
            except OSError:
                return None

    def do_OPTIONS(self) -> None:  # http.server naming
        """CORS preflight for the viewer's documented cross-origin ?server= mode."""
        url = urlsplit(self.path)
        origin = self.headers.get("Origin")
        if not (
            _is_loopback(self.client_address)
            and _local_origin(self.headers.get("Host"))
            and self._allowed_origin(origin)
        ):
            return self._error(403, "forbidden", "Only the local viewer can read this.")
        if not url.path.startswith("/api/"):
            return self._error(404, "not_found", "Unknown endpoint.")
        self.send_response(204)
        self._send_cors_headers()
        if (self.headers.get("Access-Control-Request-Private-Network") or "").strip().lower() == "true":
            self.send_header("Access-Control-Allow-Private-Network", "true")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Accept")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self) -> None:  # http.server naming
        url = urlsplit(self.path)
        if url.path != "/api/account":
            return self._reject_method()
        # The only write this server takes. A browser on another site can reach
        # 127.0.0.1, so: same machine, a local Origin and Host (no DNS rebinding),
        # and a JSON body, which a cross-site form can't send without a preflight
        # this server never answers.
        if not (_is_loopback(self.client_address) and self._allowed_origin(self.headers.get("Origin"))
                and _local_origin(self.headers.get("Host"))):
            return self._error(403, "forbidden", "Only the local viewer can do this.")
        if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
            return self._error(415, "unsupported_media_type", "Send JSON.")
        try:
            size = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            size = -1
        if not 0 < size <= MAX_BODY:
            return self._error(400, "invalid_input", "Bad request body.")
        try:
            raw = getattr(self, "_body", None)
            body = json.loads(raw if raw is not None else self.rfile.read(size))
        except ValueError:
            return self._error(400, "invalid_input", "Bad request body.")
        action = body.get("action") if isinstance(body, dict) else None
        try:
            if action == "skip":
                return self._json({"success": True, **account.skip()})
            if action == "disconnect":
                return self._json({"success": True, **account.disconnect()})
            if action == "signup":
                email = str(body.get("email") or "").strip()
                if not account.valid_email(email):
                    return self._error(400, "invalid_email", "That doesn't look like an email address.")
                if (
                    not account.signup_opted_in()
                    or account.network_disabled()
                    or not account.allowed_url(account.signup_url())
                ):
                    return self._error(403, "signup_disabled", "Email signup is turned off on this server.")
                try:
                    return self._json({"success": True, **account.sign_up(email)})
                except (OSError, ValueError):
                    return self._error(502, "unreachable", "We couldn't reach Entelligence. Check your connection and try again.")
            return self._error(400, "invalid_input", "Unknown action.")
        except ConnectionError:
            return None
        except Exception:  # never leak a traceback to the page
            logger.exception("unhandled error handling POST %s", url.path)
            try:
                return self._error(500, "internal_error", "Something went wrong saving that.")
            except OSError:
                return None

    def _rows(self) -> list[dict[str, Any]]:
        with self.lock:
            return [r for r in self.store.rows() if r.get("role") not in ("subagent", "helper") and r.get("calls")]

    def _status(self) -> None:
        rows = self._rows()
        latest = max((r.get("sessionDate") or "" for r in rows), default="") or None
        payload = {"success": True, "available": bool(rows), "mapCount": len(rows), "latestSessionDate": latest}
        if self.scan_state is not None:
            payload["build"] = dict(self.scan_state)
        self._json(payload)

    def _sessions(self, q: dict[str, list[str]]) -> None:
        rows = self._rows()
        lo = (q.get("from") or [""])[0]
        hi = (q.get("to") or [""])[0]
        search = (q.get("search") or [""])[0].strip().lower()
        try:
            size = min(MAX_PAGE, max(1, int((q.get("pageSize") or [DEFAULT_PAGE])[0])))
        except ValueError:
            size = DEFAULT_PAGE
        out = []
        for r in rows:
            day = r.get("sessionDate") or ""
            if lo and day and day < lo:
                continue
            if hi and day and day > hi:
                continue
            if search:
                hay = " ".join(
                    [str(r.get("sessionTitle") or ""), str(r.get("sessionId") or ""), str(r.get("agentTool") or ""),
                     " ".join(map(str, r.get("repos") or [])), " ".join(map(str, r.get("models") or []))]
                ).lower()
                if search not in hay:
                    continue
            out.append(r)
        # Deterministic total order: startedAt desc, sessionId desc tie-break.
        out.sort(key=_session_sort_key, reverse=True)
        pos = _cursor_decode((q.get("cursor") or [None])[0])
        if pos is None:
            return self._error(400, "invalid_input", "That page cursor is not valid.")
        if isinstance(pos, tuple):
            # Keyset: strictly after the previous page's last key, immune to
            # concurrent inserts/removals shifting offsets.
            rest = [r for r in out if _session_sort_key(r) < pos]
        else:
            rest = out[pos:]
        page = rest[:size]
        more = len(rest) > size
        last_key = _session_sort_key(page[-1]) if page else ("", "")
        self._json({
            "success": True,
            "sessions": [_public_row(r) for r in page],
            "nextCursor": _cursor_encode(last_key) if more and page else None,
            "hasMore": bool(more and page),
        })

    def _maps(self, q: dict[str, list[str]]) -> None:
        all_ids = q.get("session_id") or []
        if len(all_ids) > SESSION_MAP_BATCH_MAX:
            return self._error(
                400, "invalid_input", f"Pass at most {SESSION_MAP_BATCH_MAX} session_id values per request."
            )
        ids = all_ids
        if not ids:
            return self._error(400, "invalid_input", "Pass at least one session_id.")
        index = self.store.index
        maps = []
        for sid in ids:
            row = index.get(sid)
            if row is None:
                maps.append({"sessionId": sid, "status": "not_found"})
                continue
            maps.append({
                "sessionId": sid,
                "url": f"/api/map-doc?id={quote(sid, safe='')}",
                "schemaVersion": MAP_SCHEMA_VERSION,
                "contentHash": row.get("contentHash") or sid,
                "bytesGz": None,
            })
        self._json({"success": True, "expiresIn": 3600, "maps": maps})

    def _map_doc(self, q: dict[str, list[str]]) -> None:
        sid = (q.get("id") or [""])[0]
        row = self.store.index.get(sid)
        if row is None:
            return self._error(404, "not_found", "We couldn't find that session.")
        mstamp = None
        rkey = row.get("key")
        if isinstance(rkey, str):
            try:
                mstat = (self.store.maps_dir / f"{rkey}.json").stat()
                mstamp = (mstat.st_mtime_ns, mstat.st_size)
            except OSError:
                mstamp = None
        tt = row.get("taskTitles")
        ckey = (
            str(self.store.maps_dir), sid, row.get("contentHash"), rkey, row.get("sessionTitle"),
            tuple(tt) if isinstance(tt, list) else None, mstamp,
        )
        with self.lock:
            cache = getattr(self.server, "_map_doc_cache", None)
            if cache is None:
                cache = self.server._map_doc_cache = OrderedDict()
            cached = cache.get(ckey)
            if cached is not None:
                cache.move_to_end(ckey)
        if cached is None:
            doc = self.store.get(sid)
            if doc is None:
                return self._error(404, "not_found", "We couldn't find that session.")
            # Task labels are prompt text and never stored in the map; merge them for
            # the local viewer only (do_GET's gate above already rejected other peers).
            doc = _with_task_titles(doc, row)
            data = json.dumps(doc, separators=(",", ":"), allow_nan=False).encode("utf-8")
            etag = '"' + hashlib.sha256(data).hexdigest()[:32] + '"'
            with self.lock:
                cache = getattr(self.server, "_map_doc_cache", None)
                if cache is None:
                    cache = self.server._map_doc_cache = OrderedDict()
                cache[ckey] = (etag, data)
                while len(cache) > 32:
                    cache.popitem(last=False)
        else:
            etag, data = cached
        tags = {tag.strip() for tag in (self.headers.get("If-None-Match") or "").split(",")}
        not_modified = "*" in tags or etag in tags
        self.send_response(304 if not_modified else 200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", "0" if not_modified else str(len(data)))
        self.send_header("ETag", etag)
        # Client caches still get no-store (sensitive local content); the bounded
        # server-side memo above avoids repeat disk reads and serialization.
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self._send_cors_headers()
        self.end_headers()
        if not not_modified and not getattr(self, "_head_only", False):
            self.wfile.write(data)

    def _image_source(self, sid: str) -> str | None:
        """Transcript path for a session whose transcript extras may be read, else None after replying.

        Pasted images and hook failure details are the user's own data, so only
        the viewer on this machine gets them. Only a Claude Code session built from a local transcript has any:
        the path comes from the index row alone, never from the request.
        """
        if not self._from_this_machine():
            self._error(403, "forbidden", "Only the local viewer can read this.")
            return None
        if not sid:
            self._error(400, "invalid_input", "Missing session id.")
            return None
        row = self.store.index.get(sid) or {}
        path = row.get("sourcePath")
        if (row.get("imported") or row.get("agentTool") != "claude-code"
                or not isinstance(path, str) or not path.endswith(".jsonl")):
            self._error(404, "not_found", "We couldn't find that session.")
            return None
        # The index is user-writable, `store.get` already refuses a planted `key`
        # outside `maps/`; the same rule has to hold for the transcript the index
        # names, or a forged row turns this endpoint into an arbitrary `.jsonl` reader.
        try:
            target = Path(path).expanduser().resolve()
        except OSError:
            target = Path(path).expanduser().absolute()
        if not any(target.is_relative_to(root) for root in discover.claude_roots()):
            self._error(404, "not_found", "We couldn't find that session.")
            return None
        return str(target)

    def _prompt_images(self, q: dict[str, list[str]]) -> None:
        path = self._image_source((q.get("id") or [""])[0])
        if path is None:
            return
        try:
            turns = prompt_images.list_images(path)
        except prompt_images.Unavailable as e:
            return self._error(e.status, e.code, e.message)
        self._json({"success": True, "turns": turns})

    def _prompt_image(self, q: dict[str, list[str]]) -> None:
        path = self._image_source((q.get("id") or [""])[0])
        if path is None:
            return
        turn, index = (_non_negative_int((q.get(k) or [""])[0]) for k in ("turn", "i"))
        if turn is None or index is None:
            return self._error(400, "invalid_input", "turn and i must be non-negative integers.")
        try:
            content_type, data = prompt_images.read_image(path, turn, index)
        except prompt_images.Unavailable as e:
            return self._error(e.status, e.code, e.message)
        self._bytes(content_type, data, cross_origin=bool(getattr(self, "_image_corp_cross", False)))

    def _hook_detail(self, q: dict[str, list[str]]) -> None:
        path = self._image_source((q.get("id") or [""])[0])
        if path is None:
            return
        uuid = (q.get("uuid") or [""])[0]
        if not _UUID_RE.fullmatch(uuid):
            return self._error(400, "invalid_input", "uuid must be a transcript record id.")
        try:
            message, command = hook_detail.read_hook_detail(path, uuid)
        except prompt_images.Unavailable as e:
            return self._error(e.status, e.code, e.message)
        self._json({"success": True, "message": message, "command": command})


def serve(
    port: int = 7317, *, store: Store | None = None, host: str = "127.0.0.1", scan_state: dict | None = None
) -> ThreadingHTTPServer:
    """Create (but do not start) the local server. Call ``serve_forever()`` on the result.

    ``scan_state`` is an optional shared dict from ``agentplay view``'s background
    scanner, surfaced read-only on ``/api/status`` as ``build`` so the viewer can
    show progress and refresh itself when scanning finishes.
    """
    handler = type("Handler", (_Handler,), {"store": store or Store(), "static": viewer_root(), "scan_state": scan_state})
    try:
        return _Server((host, port), handler)
    except OSError as exc:
        # Only a genuinely busy port falls back to a free port. On Windows binding
        # to an already-bound or port-excluded range can report WSAEACCES (10013)
        # rather than WSAEADDRINUSE (10048); privileged-port EACCES on POSIX and
        # other permission errors still surface to the caller.
        busy = exc.errno == errno.EADDRINUSE or (os.name == "nt" and getattr(exc, "winerror", None) == 10013)
        if port == 0 or not busy:
            raise
        return _Server((host, 0), handler)


__all__ = ["serve", "viewer_root"]
