"""SSRF contract for ``core.security.protection.safe_http`` (#1580).

বাংলা মন্তব্য: আসল আক্রমণের দৃশ্যপট — redirect দিয়ে cloud metadata, DNS-এ মিশ্র
public/private address, credentials-যুক্ত URL, অননুমোদিত port — প্রতিটি fail-closed কিনা,
আর connection সত্যিই যাচাইকৃত IP-তে (hostname re-resolve ছাড়া) যায় কিনা তা যাচাই করে।
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from core.security.protection import safe_http
from core.security.protection.safe_http import (
    BlockedDestinationError,
    ResponseTooLargeError,
    fetch_public,
    url_is_public,
)

PUBLIC_IP = "93.184.215.14"


def _dns(mapping: dict[str, list[str]]):
    """Fake getaddrinfo: host → list of IPs (unknown host ⇒ resolution error)."""

    def fake(host, port, *args, **kwargs):
        if host not in mapping:
            raise OSError("NXDOMAIN")
        return [(2, 1, 6, "", (ip, port)) for ip in mapping[host]]

    return patch.object(safe_http.socket, "getaddrinfo", side_effect=fake)


class _Resp:
    def __init__(self, status=200, headers=None, body=b""):
        self.status = status
        self._headers = list((headers or {}).items())
        self._chunks = [body, b""]
        self.closed = False

    def getheader(self, name, default=None):
        return next((v for k, v in self._headers if k.lower() == name.lower()), default)

    def getheaders(self):
        return list(self._headers)

    def read(self, _n=-1):
        return self._chunks.pop(0) if self._chunks else b""

    def close(self):
        self.closed = True


class TestDestinationPolicy:
    @pytest.mark.parametrize(
        "url",
        [
            "http://127.0.0.1/",
            "http://169.254.169.254/latest/meta-data/",
            "http://[::1]/",
            "http://user:pass@example.com/",
            "ftp://example.com/",
            "file:///etc/passwd",
            "https://example.com:22/",
            "http://example.com:6379/",
        ],
    )
    def test_blocked_without_any_network_call(self, url):
        with _dns({"example.com": [PUBLIC_IP]}), patch.object(safe_http, "_send") as send:
            with pytest.raises(BlockedDestinationError):
                fetch_public(url)
            send.assert_not_called()

    def test_mixed_public_and_private_dns_answer_is_blocked(self):
        # বাংলা: round-robin rebinding — একটি address-ও private হলে পুরো host বাতিল।
        with _dns({"rebind.example": [PUBLIC_IP, "10.0.0.5"]}):
            assert url_is_public("https://rebind.example/") is False

    def test_unresolvable_host_fails_closed(self):
        with _dns({}):
            assert url_is_public("https://nope.invalid/") is False

    def test_public_host_on_allowed_port_passes(self):
        with _dns({"example.com": [PUBLIC_IP]}):
            assert url_is_public("https://example.com:8443/x") is True


class TestRedirects:
    def test_redirect_to_cloud_metadata_is_blocked_before_connecting(self):
        first = _Resp(302, {"Location": "http://169.254.169.254/latest/meta-data/"})
        with (
            _dns({"example.com": [PUBLIC_IP]}),
            patch.object(safe_http, "_send", side_effect=[first]) as send,
        ):
            with pytest.raises(BlockedDestinationError):
                fetch_public("https://example.com/")
        assert send.call_count == 1  # internal hop-এ কখনো connect হয়নি
        assert first.closed

    def test_redirect_to_hostname_resolving_private_is_blocked(self):
        first = _Resp(301, {"Location": "https://internal.example/admin"})
        with (
            _dns({"example.com": [PUBLIC_IP], "internal.example": ["192.168.1.10"]}),
            patch.object(safe_http, "_send", side_effect=[first]),
        ):
            with pytest.raises(BlockedDestinationError):
                fetch_public("https://example.com/")

    def test_valid_redirect_is_followed_and_final_url_reported(self):
        hops = [
            _Resp(302, {"Location": "/landing?a=1"}),
            _Resp(200, {"Content-Type": "text/html"}, b"ok"),
        ]
        with (
            _dns({"example.com": [PUBLIC_IP]}),
            patch.object(safe_http, "_send", side_effect=hops) as send,
        ):
            result = fetch_public("https://example.com/start")
        assert result.url == "https://example.com/landing?a=1"
        assert result.body == b"ok"
        assert send.call_args_list[1].args[0].path == "/landing?a=1"

    def test_redirect_loop_is_bounded(self):
        loop = [_Resp(302, {"Location": "https://example.com/again"}) for _ in range(10)]
        with (
            _dns({"example.com": [PUBLIC_IP]}),
            patch.object(safe_http, "_send", side_effect=loop) as send,
        ):
            with pytest.raises(BlockedDestinationError):
                fetch_public("https://example.com/", max_redirects=3)
        assert send.call_count == 4

    def test_303_switches_to_get(self):
        hops = [_Resp(303, {"Location": "/done"}), _Resp(200)]
        with (
            _dns({"example.com": [PUBLIC_IP]}),
            patch.object(safe_http, "_send", side_effect=hops) as send,
        ):
            fetch_public("https://example.com/", method="POST")
        assert send.call_args_list[1].args[1] == "GET"


class TestPinnedConnection:
    def test_https_connects_to_validated_ip_with_hostname_sni_and_host_header(self):
        captured = {}

        class FakeConn:
            def __init__(self, ip, port, *, server_hostname, timeout):
                captured.update(ip=ip, port=port, sni=server_hostname)

            def request(self, method, path, headers):
                captured.update(method=method, path=path, headers=headers)

            def getresponse(self):
                return _Resp(200, {}, b"x")

        with (
            _dns({"example.com": [PUBLIC_IP]}),
            patch.object(safe_http, "_PinnedHTTPSConnection", FakeConn),
        ):
            fetch_public("https://example.com/p?q=1")
        assert captured["ip"] == PUBLIC_IP  # hostname নয় — DNS আর দ্বিতীয়বার resolve হয় না
        assert captured["sni"] == "example.com"
        assert captured["headers"]["Host"] == "example.com"
        assert captured["path"] == "/p?q=1"

    def test_http_non_default_port_keeps_port_in_host_header(self):
        captured = {}

        class FakeConn:
            def __init__(self, ip, port, *, timeout):
                captured.update(ip=ip, port=port)

            def request(self, method, path, headers):
                captured.update(headers=headers)

            def getresponse(self):
                return _Resp(200)

        with (
            _dns({"example.com": [PUBLIC_IP]}),
            patch.object(safe_http, "_PinnedHTTPConnection", FakeConn),
        ):
            fetch_public("http://example.com:8080/")
        assert (captured["ip"], captured["port"]) == (PUBLIC_IP, 8080)
        assert captured["headers"]["Host"] == "example.com:8080"


class TestBodyLimit:
    def test_oversized_body_raises(self):
        with (
            _dns({"example.com": [PUBLIC_IP]}),
            patch.object(safe_http, "_send", return_value=_Resp(200, {}, b"x" * 2048)),
        ):
            with pytest.raises(ResponseTooLargeError):
                fetch_public("https://example.com/", body_limit=1024)

    def test_read_body_false_returns_headers_only(self):
        with (
            _dns({"example.com": [PUBLIC_IP]}),
            patch.object(safe_http, "_send", return_value=_Resp(200, {"Server": "x"}, b"big")),
        ):
            result = fetch_public("https://example.com/", read_body=False)
        assert result.body == b""
        assert result.header("server") == "x"


class TestPlaywrightGuard:
    class _Route:
        def __init__(self, url):
            self.request = type("R", (), {"url": url})()
            self.outcome = None

        def continue_(self):
            self.outcome = "continue"

        def abort(self, reason):
            self.outcome = f"abort:{reason}"

    def test_internal_request_aborted_public_continued(self):
        with _dns({"example.com": [PUBLIC_IP]}):
            bad, good, inline = (
                self._Route("http://169.254.169.254/"),
                self._Route("https://example.com/app.js"),
                self._Route("data:text/plain,hi"),
            )
            for r in (bad, good, inline):
                safe_http.guard_playwright_route_sync(r)
        assert bad.outcome == "abort:blockedbyclient"
        assert good.outcome == "continue"
        assert inline.outcome == "continue"
