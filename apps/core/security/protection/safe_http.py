"""SSRF-safe outbound HTTP for user-supplied URLs (stdlib only).

বাংলা মন্তব্য (#1580, browser SSRF hardening): আগের প্যাটার্ন ছিল
"hostname resolve করে চেক → তারপর urllib/httpx দিয়ে URL ফেচ"। এতে দুটো ফাঁক:

1. **DNS rebinding (TOCTOU):** চেকের সময় public IP, ফেচের সময় আবার resolve হয়ে
   ``127.0.0.1``/``169.254.169.254`` — চেক অর্থহীন।
2. **Redirect:** urllib/httpx নিজে থেকেই redirect অনুসরণ করে; প্রথম hostname-ই কেবল
   চেক হতো, ``302 → http://10.0.0.5/`` সরাসরি internal নেটওয়ার্কে যেত।

এখানে সমাধান: host resolve → **প্রতিটি** address ``core.url_policy`` (একমাত্র policy
SSOT) দিয়ে যাচাই → যাচাইকৃত IP-তেই সরাসরি connect (TLS SNI ও certificate যাচাই আসল
hostname-এ) → redirect হাতে, প্রতিটি hop পুনরায় একই যাচাই। env proxy ব্যবহার হয় না।
"""

from __future__ import annotations

import http.client
import logging
import socket
import ssl
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit

from core.url_policy import host_literal_is_blocked, ip_is_blocked, parse_url

logger = logging.getLogger(__name__)

# বাংলা: কেবল প্রচলিত web port — internal সার্ভিসের অদ্ভুত port (6379, 5432 ...) স্ক্যান রোধ।
ALLOWED_PORTS: frozenset[int] = frozenset({80, 443, 8080, 8443})
DEFAULT_MAX_REDIRECTS = 5
DEFAULT_BODY_LIMIT = 5 * 1024 * 1024
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_READ_CHUNK = 64 * 1024


class BlockedDestinationError(ValueError):
    """The URL (or a redirect hop) points somewhere the platform may never dial."""


class ResponseTooLargeError(ValueError):
    """Upstream body exceeded the caller's limit (read was aborted early)."""


@dataclass
class FetchResult:
    url: str  # final URL after validated redirects
    status: int
    headers: list[tuple[str, str]] = field(default_factory=list)
    body: bytes = b""

    def header(self, name: str, default: str = "") -> str:
        lowered = name.lower()
        for key, value in self.headers:
            if key.lower() == lowered:
                return value
        return default


@dataclass(frozen=True)
class _Target:
    scheme: str
    host: str
    port: int
    ip: str
    path: str  # path + query, never empty


def resolve_public_ip(host: str, port: int) -> str:
    """Resolve ``host`` and return one address — only if EVERY address is public.

    Fail-closed: DNS error, empty answer or any blocked address → error. (একটি
    address-ও private হলে পুরো host বাতিল — round-robin দিয়ে rebinding ঠেকাতে।)
    """
    if host_literal_is_blocked(host):
        raise BlockedDestinationError("blocked host")
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as exc:
        raise BlockedDestinationError("unresolvable host") from exc
    addresses = [str(info[4][0]).split("%", 1)[0] for info in infos]
    if not addresses or any(ip_is_blocked(addr) for addr in addresses):
        raise BlockedDestinationError("blocked or unresolvable host")
    return addresses[0]


def host_is_public(host: str, port: int = 443) -> bool:
    try:
        resolve_public_ip(host, port)
    except BlockedDestinationError as exc:
        logger.debug("safe_http: host %s blocked by policy: %s", host, exc)
        return False
    return True


def _target(url: str) -> _Target:
    parsed = parse_url(url)  # scheme allowlist, no credentials, host present
    if parsed is None:
        raise BlockedDestinationError("only absolute http(s) URLs without credentials are allowed")
    scheme, host, port = parsed
    port = port or (443 if scheme == "https" else 80)
    if port not in ALLOWED_PORTS:
        raise BlockedDestinationError("port not allowed")
    parts = urlsplit(url)
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    return _Target(scheme, host, port, resolve_public_ip(host, port), path)


def url_is_public(url: str) -> bool:
    """True when ``url`` passes scheme/credential/port policy and resolves only to public IPs."""
    try:
        _target(url)
    except BlockedDestinationError as exc:
        logger.debug("safe_http: url blocked by policy: %s", exc)
        return False
    return True


class _PinnedHTTPConnection(http.client.HTTPConnection):
    """Connects to the pre-validated IP — never re-resolves the hostname."""


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """TCP to the pre-validated IP; TLS SNI + certificate check against the real hostname."""

    def __init__(self, ip: str, port: int, *, server_hostname: str, timeout: float) -> None:
        super().__init__(ip, port, timeout=timeout, context=ssl.create_default_context())
        self._server_hostname = server_hostname

    def connect(self) -> None:
        sock = socket.create_connection((self.host, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self._server_hostname)


def _send(target: _Target, method: str, headers: dict[str, str], timeout: float):
    """Open a pinned connection and return the raw ``http.client.HTTPResponse``."""
    if target.scheme == "https":
        conn: http.client.HTTPConnection = _PinnedHTTPSConnection(
            target.ip, target.port, server_hostname=target.host, timeout=timeout
        )
    else:
        conn = _PinnedHTTPConnection(target.ip, target.port, timeout=timeout)
    default_port = 443 if target.scheme == "https" else 80
    host_header = target.host if target.port == default_port else f"{target.host}:{target.port}"
    # বাংলা: Host header স্পষ্টভাবে আসল hostname — http.client তখন নিজে IP বসায় না।
    conn.request(method, target.path, headers={**headers, "Host": host_header})
    return conn.getresponse()


def fetch_public(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    timeout: float = 20.0,
    max_redirects: int = DEFAULT_MAX_REDIRECTS,
    body_limit: int = DEFAULT_BODY_LIMIT,
    read_body: bool = True,
) -> FetchResult:
    """Fetch a user-supplied URL with SSRF protection on every hop.

    Raises :class:`BlockedDestinationError` (caller → 4xx), :class:`ResponseTooLargeError`
    and ``OSError`` / ``http.client.HTTPException`` for transport failures (caller → 502).
    HTTP error statuses are returned, not raised — the caller decides.
    """
    request_headers = dict(headers or {})
    current = url
    for _hop in range(max_redirects + 1):
        target = _target(current)
        resp = _send(target, method, request_headers, timeout)
        try:
            location = resp.getheader("Location")
            if resp.status in _REDIRECT_STATUSES and location:
                # বাংলা: redirect-এর গন্তব্যও পরের লুপে পুরো যাচাইয়ের মধ্য দিয়ে যায়।
                current = urljoin(current, location)
                if resp.status == 303:
                    method = "GET"
                continue
            body = b""
            if read_body:
                chunks: list[bytes] = []
                total = 0
                while True:
                    chunk = resp.read(_READ_CHUNK)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > body_limit:
                        raise ResponseTooLargeError("response too large")
                    chunks.append(chunk)
                body = b"".join(chunks)
            return FetchResult(
                url=current, status=resp.status, headers=list(resp.getheaders()), body=body
            )
        finally:
            resp.close()
    raise BlockedDestinationError("too many redirects")


def _playwright_request_allowed(request_url: str) -> bool:
    scheme = urlsplit(request_url).scheme.lower()
    if scheme in {"data", "blob", "about"}:
        return True  # বাংলা: নেটওয়ার্কে যায় না
    return url_is_public(request_url)


def guard_playwright_route_sync(route) -> None:
    """``page.route("**/*", ...)`` handler (sync API): abort requests to blocked destinations.

    সীমাবদ্ধতা (সৎ ঘোষণা): Playwright redirect-এর প্রথম URL-এই কেবল handler ডাকে, আর
    Chromium নিজে DNS resolve করে — তাই caller-কে navigation শেষে ``page.url``-ও যাচাই
    করতে হবে (internal পেজের কনটেন্ট যেন ফেরত না যায়)।
    """
    if _playwright_request_allowed(route.request.url):
        route.continue_()
    else:
        route.abort("blockedbyclient")


async def guard_playwright_route_async(route) -> None:
    """Async-API twin of :func:`guard_playwright_route_sync` (DNS lookup off the event loop)."""
    import asyncio

    if await asyncio.to_thread(_playwright_request_allowed, route.request.url):
        await route.continue_()
    else:
        await route.abort("blockedbyclient")


__all__ = [
    "ALLOWED_PORTS",
    "BlockedDestinationError",
    "FetchResult",
    "ResponseTooLargeError",
    "fetch_public",
    "guard_playwright_route_async",
    "guard_playwright_route_sync",
    "host_is_public",
    "resolve_public_ip",
    "url_is_public",
]
