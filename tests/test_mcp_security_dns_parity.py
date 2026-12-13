"""বাংলা মন্তব্য (#2227 P1): Python ↔ Edge network-boundary parity matrix — Python পাশ।

`MCPSecurityGuard.is_safe_url` DNS resolve করে প্রতিটি ফেরত আসা address যাচাই করে
(Edge এটি platform-সীমার কারণে করতে পারে না — বিস্তারিত
`infrastructure/edge-gateway/src/lib/networkBoundary.test.ts` হেডারে)। এখানেই
সেই expected behavior অনুযায়ী matrix: public answer allow, private/loopback/
link-local/metadata answer deny, mixed rebinding answer deny, resolve-ব্যর্থ deny।
"""

import socket
from unittest.mock import patch

from core.plugins.mcp_security import MCPSecurityGuard


def _addrinfo(ip: str, port: int = 443):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]


def test_public_dns_answer_is_allowed():
    with patch("core.plugins.mcp_security.socket.getaddrinfo", return_value=_addrinfo("93.184.216.34")):
        assert MCPSecurityGuard.is_safe_url("https://example.com/mcp") is True


def test_private_dns_answer_is_denied():
    with patch("core.plugins.mcp_security.socket.getaddrinfo", return_value=_addrinfo("10.0.0.5")):
        assert MCPSecurityGuard.is_safe_url("https://rebind.example.com/mcp") is False


def test_loopback_dns_answer_is_denied_without_opt_in(monkeypatch):
    monkeypatch.delenv("SUPREMEAI_ALLOW_LOCAL_MCP", raising=False)
    with patch("core.plugins.mcp_security.socket.getaddrinfo", return_value=_addrinfo("127.0.0.1")):
        assert MCPSecurityGuard.is_safe_url("https://loopback.example.com/mcp") is False


def test_link_local_metadata_answer_is_denied():
    with patch(
        "core.plugins.mcp_security.socket.getaddrinfo", return_value=_addrinfo("169.254.169.254")
    ):
        assert MCPSecurityGuard.is_safe_url("https://metadata.example.com/mcp") is False


def test_mixed_public_and_private_answer_is_denied():
    # DNS rebinding: একসাথে public + private answer — সব address যাচাই হয়।
    with patch(
        "core.plugins.mcp_security.socket.getaddrinfo",
        return_value=_addrinfo("93.184.216.34") + _addrinfo("192.168.1.1"),
    ):
        assert MCPSecurityGuard.is_safe_url("https://rebind.example.com/mcp") is False


def test_unresolvable_hostname_fails_closed():
    with patch(
        "core.plugins.mcp_security.socket.getaddrinfo", side_effect=socket.gaierror("NXDOMAIN")
    ):
        assert MCPSecurityGuard.is_safe_url("https://nxdomain.example.com/mcp") is False


def test_private_ip_literal_url_is_denied():
    with patch(
        "core.plugins.mcp_security.socket.getaddrinfo", return_value=_addrinfo("192.168.1.10")
    ):
        assert MCPSecurityGuard.is_safe_url("https://192.168.1.10/mcp") is False


def test_non_standard_port_is_denied():
    assert MCPSecurityGuard.is_safe_url("https://example.com:8443/mcp") is False


def test_http_is_denied_when_https_enforced():
    assert MCPSecurityGuard.is_safe_url("http://example.com/mcp", enforce_https=True) is False
