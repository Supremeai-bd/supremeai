"""# বাংলা মন্তব্য (অডিট 2026-12-30, XFF last-hop regression): admin-auth
rate-limiter-এর client-IP নিষ্কাশন এখন spoof-প্রতিরোধী শেষ-hop নীতি মানে —
gateway/main.py::_client_ip-এর মতোই। আগে বাম-প্রান্তের (leftmost, spoof-যোগ্য)
hop নিত — attacker প্রতি fake XFF value-তে নতুন 20-attempt/min budget
পেত; এখন পাবে না।"""

from __future__ import annotations

from types import SimpleNamespace

from gateway.service.admin_auth import _rate_limit_client_ip


def test_xff_last_hop_used_not_spoofable_leftmost() -> None:
    req = SimpleNamespace(client=None, headers={"x-forwarded-for": "9.9.9.9, 10.0.0.1"})
    assert _rate_limit_client_ip(req) == "10.0.0.1"


def test_single_value_xff_passes_through() -> None:
    req = SimpleNamespace(client=None, headers={"x-forwarded-for": "203.0.113.7"})
    assert _rate_limit_client_ip(req) == "203.0.113.7"


def test_direct_client_host_wins_over_headers() -> None:
    req = SimpleNamespace(client=SimpleNamespace(host="192.168.1.5"),
                          headers={"x-forwarded-for": "9.9.9.9"})
    assert _rate_limit_client_ip(req) == "192.168.1.5"


def test_missing_everything_is_unknown() -> None:
    req = SimpleNamespace(client=None, headers={})
    assert _rate_limit_client_ip(req) == "unknown"
