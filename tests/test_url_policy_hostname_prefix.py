"""# বাংলা মন্তব্য (regression, অডিট 2026-12-30): url_policy-র PRIVATE_PREFIXES-এ
"fc" (IPv6 unique-local fc00::/7) bare startswith-এ সব hostname-এ প্রযোজ্য হচ্ছিল —
fcbayern.com / fcbarcelona.com-এর মতো বৈধ ডোমেইন "private" ধরে ব্লক হতো (false
positive)। ফিক্স: "fc" শুধু IPv6-literal (colon থাকা) হোস্টে। এই টেস্ট দুই দিকই
পিন করে — বৈধ hostname পাস, ULA/link-local IPv6 এখনো ব্লক।"""

from __future__ import annotations

from core.url_policy import host_literal_is_blocked


def test_hostname_starting_with_fc_is_not_blocked() -> None:
    # আগের false-positive শ্রেণি — এখন অবশ্যই পাস করতে হবে
    for host in ("fcbayern.com", "fcbarcelona.com", "fcdallas.net", "fc", "fcloud.io"):
        assert host_literal_is_blocked(host) is False, f"{host} ভুলভাবে private ধরা হচ্ছে"


def test_ipv6_unique_local_and_link_local_still_blocked() -> None:
    # ফিক্স-পরেও IPv6 ULA (fc00::/7) ও link-local ব্লক থাকতে হবে
    for host in ("fc00::1", "fd12:3456::1", "fe80::1", "[fc00::abcd]"):
        assert host_literal_is_blocked(host) is True, f"{host} এখন ফাঁক দিচ্ছে"


def test_private_ipv4_prefixes_unchanged() -> None:
    for host in ("10.0.0.1", "192.168.1.1", "172.16.0.1", "169.254.1.1"):
        assert host_literal_is_blocked(host) is True
