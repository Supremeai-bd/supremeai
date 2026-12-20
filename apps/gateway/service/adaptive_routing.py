"""Small, deterministic adaptive routing primitives for free-tier routes.

The scorer deliberately has no configured priority order. A route's score is
based on the remaining free budget and its observed latency; unknown quota is
neutral rather than treated as unlimited. Callers own the actual quota source
(headers, env-backed estimate, or provider telemetry).
"""

from __future__ import annotations

from dataclasses import dataclass


def split_key_members(raw: str) -> list[str]:
    """বাংলা: serving pool ও nightly audit একই CSV/quote/whitespace parsing মানে।"""
    return [part.strip().strip("'\"").strip() for part in raw.strip().strip("'\"").split(",")]


def is_valid_secret(value: str) -> bool:
    """Reject empty/placeholder credentials before they enter a provider pool."""
    if not value or len(value) < 8:
        return False
    low = value.lower()
    if low in ("dummy", "unset", "none", "placeholder", "changeme", "undefined", "null"):
        return False
    return set(low) != {"x"} and not low.startswith("x*")


# বাংলা মন্তব্য (#1506 A2): provider pool দুই জায়গায় wildcard (`^PREFIX(?:_.*)?$`) দিয়ে key খোঁজে —
# gateway/provider_chain.py ও gateway/service/pool.py। ফলে নির্দিষ্ট কাজের জন্য আলাদা রাখা key
# (যেমন GROQ_API_KEY_DEPLOYMENT_MONITOR) সাধারণ chat pool-এ ঢুকে ইউজার ট্রাফিকের সাথে একই
# RPM/TPD কোটা ভাগ করত। config-এর নাম (_MODEL/_URL) ও dedicated key দুটোই pool থেকে বাদ।
NON_KEY_ENV_SUFFIXES: tuple[str, ...] = ("_MODEL", "_BASE_URL", "_URL")
DEDICATED_KEY_ENV_SUFFIXES: tuple[str, ...] = ("_MONITOR",)


def is_shared_pool_key_env(env_name: str) -> bool:
    """True when a wildcard-matched env var may join the shared chat key pool.

    Excludes config names (``*_MODEL``, ``*_URL``) and dedicated keys reserved
    for a single job (``*_MONITOR``, e.g. ``GROQ_API_KEY_DEPLOYMENT_MONITOR``).
    """
    upper = (env_name or "").upper()
    return not upper.endswith(NON_KEY_ENV_SUFFIXES + DEDICATED_KEY_ENV_SUFFIXES)


@dataclass(frozen=True)
class RouteSnapshot:
    """A point-in-time route view used for one selection decision."""

    name: str
    available: bool = True
    latency_ms: float = 0.0
    remaining: int | None = None
    limit: int | None = None
    failures: int = 0


def route_score(route: RouteSnapshot, latency_target_ms: float = 1000.0) -> float:
    """Return a higher-is-better score using quota first, then latency.

    ``remaining=None`` means the provider did not expose a free-tier budget;
    it receives a neutral quota component and is never preferred merely because
    its quota is unknown. The small failure penalty prevents repeatedly trying
    a flapping route without introducing a fixed priority.
    """
    if not route.available:
        return float("-inf")

    if route.limit is not None and route.limit > 0 and route.remaining is not None:
        quota_score = min(1.0, max(0.0, route.remaining / route.limit))
    else:
        quota_score = 0.5

    if route.latency_ms > 0:
        latency_score = 1.0 / (1.0 + route.latency_ms / latency_target_ms)
    else:
        latency_score = 0.5

    failure_penalty = min(0.25, max(0, route.failures) * 0.05)
    return (quota_score * 0.6) + (latency_score * 0.4) - failure_penalty


def choose_route(routes: list[RouteSnapshot]) -> str | None:
    """Choose the best route without a fixed tie-breaking priority."""
    eligible = [route for route in routes if route_score(route) != float("-inf")]
    if not eligible:
        return None
    # Name is only a deterministic final tie-breaker; it is not a priority.
    return max(eligible, key=lambda route: (route_score(route), route.name)).name


@dataclass
class RouteState:
    """Runtime EWMA/failure state for a logical route."""

    name: str
    latency_ms: float = 0.0
    failures: int = 0
    remaining: int | None = None
    limit: int | None = None

    def snapshot(self, available: bool = True) -> RouteSnapshot:
        return RouteSnapshot(
            name=self.name,
            available=available and (self.remaining is None or self.remaining > 0),
            latency_ms=self.latency_ms,
            remaining=self.remaining,
            limit=self.limit,
            failures=self.failures,
        )

    def record(self, latency_ms: float, success: bool, remaining: int | None = None) -> None:
        if latency_ms > 0:
            self.latency_ms = float(latency_ms) if self.latency_ms <= 0 else self.latency_ms * 0.7 + latency_ms * 0.3
        if success:
            self.failures = 0
            if self.remaining is not None:
                self.remaining = max(0, self.remaining - 1)
        else:
            self.failures += 1
        if remaining is not None:
            self.remaining = max(0, remaining)
