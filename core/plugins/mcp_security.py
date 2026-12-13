import ipaddress
import json
import logging
import os
import socket
from pathlib import Path
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

_NETWORK_POLICY_CACHE: dict | None = None


def load_network_policy() -> dict:
    """বাংলা মন্তব্য (#2226 A4/A7): canonical network-boundary contract পড়া।

    `packages/contracts/network-policy.json` — একটাই সত্য-সূত্র; edge (TS) ও
    অন্য Python reader (`gateway.service.url_open`) একই JSON ব্যবহার করে।
    একবার লোড করে cache করা হয় (প্রথম কলে, import-সময় I/O নয়)।
    """
    global _NETWORK_POLICY_CACHE
    if _NETWORK_POLICY_CACHE is None:
        spec_path = (
            Path(__file__).resolve().parents[2]
            / "public-mirror"
            / "packages"
            / "contracts"
            / "network-policy.json"
        )
        with spec_path.open(encoding="utf-8") as fh:
            _NETWORK_POLICY_CACHE = json.load(fh)
    return _NETWORK_POLICY_CACHE


class MCPSecurityGuard:
    """
    Enforces security policies for MCP Server connections (SSRF prevention).
    - Prevents connecting to localhost / loopback addresses
    - Prevents connecting to private IP ranges (10.x, 192.168.x, 172.16.x)
    - Enforces HTTPS for external connections in production
    """

    @staticmethod
    def _local_loopback_opt_in() -> bool:
        # বাংলা মন্তব্য (audit V4, SSRF-guard ফিক্স): আগে loopback-ছাড় আনুমানিক
        # হতো `settings.env == "local"` থেকে — কিন্তু settings সিঙ্গেলটন test-ইনফ্রায়
        # pollute/reload হয়ে 'local' হয়ে যেত (pytest-এ SSRF গার্ড 127.0.0.1 পাস
        # করিয়ে দিচ্ছিল), আর প্রোডাকশনে ENV ছাড়া reload হলেও একই ভাবে ভুলভাবে
        # 'local' হয়ে গার্ড খুলে যেত। এখন ছাড় শুধুমাত্র **স্পষ্ট opt-in**
        # SUPREMEAI_ALLOW_LOCAL_MCP=1 দিলেই — কোনো আনুমানিক অবস্থা নেই,
        # fail-closed ডিফল্ট (SSRF-নিরাপদ)।
        return os.getenv("SUPREMEAI_ALLOW_LOCAL_MCP", "").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }

    @staticmethod
    def is_safe_url(url: str, enforce_https: bool = True) -> bool:
        try:
            parsed = urlparse(url)

            policy = load_network_policy()["trustedHost"]

            # Enforce scheme (contract `trustedHost.requireHttps` + caller override)
            if enforce_https and policy.get("requireHttps", True) and parsed.scheme != "https":
                logger.warning(f"MCP Security: Denied non-HTTPS URL {url}")
                return False

            if parsed.scheme not in ("http", "https"):
                logger.warning(f"MCP Security: Denied invalid scheme {parsed.scheme}")
                return False

            hostname = parsed.hostname
            if not hostname or parsed.username or parsed.password:
                return False
            allowed_ports = set(policy.get("allowedPorts") or [80, 443])
            if parsed.port is not None and parsed.port not in allowed_ports:
                logger.warning("MCP Security: Denied non-standard port for %s", hostname)
                return False

            # বাংলা মন্তব্য (#2226 A4): contract-এর restricted নাম/suffix — DNS আগেই
            # না করে সরাসরি আটকাও (edge `isRestrictedEdgeHost`-এর সমতুল্য অংশ)।
            host_l = hostname.lower().rstrip(".")
            if host_l in set(policy.get("restrictedNames") or []) or any(
                host_l.endswith(suffix) for suffix in (policy.get("restrictedSuffixes") or [])
            ):
                logger.warning("MCP Security: Denied restricted hostname %s", hostname)
                return False

            # Resolve every address so DNS rebinding cannot hide a private target.
            try:
                addresses = socket.getaddrinfo(
                    hostname, parsed.port or 443, type=socket.SOCK_STREAM
                )
            except socket.gaierror:
                logger.warning("MCP Security: Could not resolve hostname %s", hostname)
                return False

            for address in {item[4][0] for item in addresses}:
                ip = ipaddress.ip_address(address)
                if (
                    ip.is_private
                    or ip.is_loopback
                    or ip.is_reserved
                    or ip.is_multicast
                    or ip.is_link_local
                ):
                    if not (ip.is_loopback and MCPSecurityGuard._local_loopback_opt_in()):
                        logger.warning("MCP Security: Denied private/reserved IP for %s", hostname)
                        return False

            return True

        except Exception as e:
            logger.error(f"MCP Security: Error validating URL {url}: {e}")
            return False
